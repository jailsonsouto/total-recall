"""
indexer.py — Motor de indexação delta-based
============================================

Orquestra: discover → parse → embed → store.
Cada sessão é indexada dentro de uma transação atômica.
"""

import json
from datetime import datetime
from typing import Optional

from .database import Database, serialize_vector
from .embeddings import EmbeddingProvider
from .models import SessionInfo, Chunk
from .session_discovery import SessionDiscovery, DiscoveredFile
from .session_parser import SessionParser
from .vector_store import SQLiteVectorStore


class Indexer:
    """Indexa sessões JSONL em SQLite com delta tracking."""

    def __init__(self, db: Database, vector_store: SQLiteVectorStore,
                 embed_provider: Optional[EmbeddingProvider],
                 discovery: SessionDiscovery):
        self.db = db
        self.vector_store = vector_store
        self.embed = embed_provider
        self.discovery = discovery

    def index(self, full: bool = False) -> dict:
        """
        Executa indexação incremental (ou full).

        Retorna dict com: files_scanned, files_indexed,
        files_skipped, chunks_created, errors.
        """
        report = {
            "files_scanned": 0,
            "files_indexed": 0,
            "files_skipped": 0,
            "chunks_created": 0,
            "errors": [],
        }

        # Registra run
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO indexing_runs (started_at) VALUES (?)",
                [datetime.now().isoformat()],
            )
            run_id = cursor.lastrowid

        # Descobre arquivos (uma única varredura)
        if full:
            # Full: limpa tudo, recria vec table (pode ter mudado dimensão)
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM chunks_fts")
                conn.execute("DELETE FROM chunks")
                conn.execute("DELETE FROM sessions")
                conn.execute("DELETE FROM embedding_cache")
            self.db.recreate_vec_table()
            all_discovered = self.discovery.discover()
            files = all_discovered
        else:
            all_discovered = self.discovery.discover()
            files = [
                f for f in all_discovered
                if f.status in ("new", "changed", "changed_nonmonotonic")
            ]

        report["files_scanned"] = len(all_discovered)

        import sys
        for discovered in files:
            try:
                if discovered.status == "changed":
                    # Append-only: arquivo cresceu — insere apenas chunks novos
                    skip_until = self._get_last_chunk_index(discovered)
                    chunks_count = self._index_single_file(discovered, skip_until=skip_until)
                    label = f"+{chunks_count} novos" if skip_until >= 0 else f"{chunks_count} chunks"
                elif discovered.status == "changed_nonmonotonic":
                    # Arquivo encolheu ou foi modificado no meio — reindexação completa da sessão
                    self._delete_session_data(discovered)
                    chunks_count = self._index_single_file(discovered)
                    label = f"{chunks_count} chunks (reindexado)"
                    print(
                        f"  AVISO: {discovered.path.name} encolheu ou foi modificado — "
                        f"reindexação completa da sessão",
                        file=sys.stderr,
                    )
                else:
                    chunks_count = self._index_single_file(discovered)
                    label = f"{chunks_count} chunks"

                report["files_indexed"] += 1
                report["chunks_created"] += chunks_count

                print(
                    f"  Indexado: {discovered.path.name} "
                    f"({label})",
                    file=sys.stderr,
                )

            except Exception as e:
                error_msg = f"{discovered.path.name}: {str(e)}"
                report["errors"].append(error_msg)
                print(f"  ERRO: {error_msg}", file=sys.stderr)

        report["files_skipped"] = report["files_scanned"] - report["files_indexed"]

        # Atualiza run
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE indexing_runs SET ended_at = ?, files_scanned = ?, "
                "files_indexed = ?, chunks_created = ?, errors = ? WHERE id = ?",
                [datetime.now().isoformat(), report["files_scanned"],
                 report["files_indexed"], report["chunks_created"],
                 json.dumps(report["errors"], ensure_ascii=False), run_id],
            )

        return report

    def backfill_embeddings(self, batch_size: int = 20) -> dict:
        """Gera embeddings para chunks marcados has_embedding=0.

        Cobre o backlog deixado por falhas anteriores de conexão com o
        Ollama (timeout ou serviço fora do ar durante a indexação original).

        Diferente de `index(full=True)`: não apaga nada. Cada chunk já
        existe em `chunks`/`chunks_fts` — este método só preenche o vetor
        que faltou (`chunks_vec`) e vira a flag `has_embedding`. Commita em
        lotes pequenos (transações curtas) para não segurar lock por muito
        tempo e para que uma falha isolada não perca o progresso já feito —
        seguro para rodar com outros terminais lendo/indexando ao mesmo tempo.
        """
        report = {"chunks_checked": 0, "chunks_fixed": 0, "chunks_failed": 0}
        if not self.embed:
            return report

        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT id, content FROM chunks WHERE has_embedding = 0"
            ).fetchall()

        report["chunks_checked"] = len(rows)
        embed_model = self.embed.model_name

        for start in range(0, len(rows), batch_size):
            batch = rows[start:start + batch_size]
            with self.db.transaction() as conn:
                for row in batch:
                    vector = self.vector_store._embed_with_cache(conn, row["content"])
                    if vector is None:
                        report["chunks_failed"] += 1
                        continue
                    conn.execute(
                        "INSERT OR REPLACE INTO chunks_vec (rowid, embedding) VALUES (?, ?)",
                        [row["id"], serialize_vector(vector)],
                    )
                    conn.execute(
                        "UPDATE chunks SET has_embedding = 1, embed_model = ? WHERE id = ?",
                        [embed_model, row["id"]],
                    )
                    report["chunks_fixed"] += 1

        return report

    def _index_single_file(self, discovered: DiscoveredFile,
                           skip_until: int = -1) -> int:
        """Parseia e indexa um arquivo JSONL.

        skip_until: pula chunks com chunk_index <= skip_until
        (modo append-only para sessões que apenas cresceram).
        Retorna contagem de chunks NOVOS inseridos.
        """
        parser = SessionParser(discovered.path)
        session_info, chunks = parser.parse()

        embed_model = self.embed.model_name if self.embed else "none"
        has_embedding = self.embed is not None

        with self.db.transaction() as conn:
            # Atualiza metadados da sessão (INSERT OR REPLACE)
            conn.execute(
                "INSERT OR REPLACE INTO sessions "
                "(session_id, project_path, project_label, title, "
                " started_at, ended_at, user_messages, asst_messages, "
                " file_path, file_hash, file_size, file_mtime, is_subagent, "
                " parent_session_id, indexed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [session_info.session_id, session_info.project_path,
                 session_info.project_label, session_info.title,
                 session_info.started_at.isoformat() if session_info.started_at else None,
                 session_info.ended_at.isoformat() if session_info.ended_at else None,
                 session_info.user_messages, session_info.asst_messages,
                 str(discovered.path), discovered.file_hash,
                 session_info.file_size, discovered.file_mtime,
                 session_info.is_subagent,
                 session_info.parent_session_id,
                 datetime.now().isoformat()],
            )

            # Insere apenas chunks novos (skip_until > -1 = modo append)
            count = 0
            for chunk in chunks:
                if chunk.chunk_index <= skip_until:
                    continue
                self.vector_store.add(
                    session_id=session_info.session_id,
                    role=chunk.role,
                    content=chunk.content,
                    timestamp=chunk.timestamp.isoformat() if chunk.timestamp else None,
                    chunk_index=chunk.chunk_index,
                    line_start=chunk.line_start,
                    line_end=chunk.line_end,
                    has_embedding=has_embedding,
                    embed_model=embed_model,
                    metadata=chunk.metadata,
                    _conn=conn,
                )
                count += 1

            return count

    def _get_last_chunk_index(self, discovered: DiscoveredFile) -> int:
        """Retorna o maior chunk_index da sessão, ou -1 se não existe."""
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT session_id FROM sessions WHERE file_path = ?",
                [str(discovered.path)],
            ).fetchone()
            if not row:
                return -1
            result = conn.execute(
                "SELECT MAX(chunk_index) FROM chunks WHERE session_id = ?",
                [row[0]],
            ).fetchone()
            return result[0] if result[0] is not None else -1

    def _delete_session_data(self, discovered: DiscoveredFile):
        """Remove dados de uma sessão para reindexação."""
        with self.db.transaction() as conn:
            # Busca session_id pelo file_path
            row = conn.execute(
                "SELECT session_id FROM sessions WHERE file_path = ?",
                [str(discovered.path)],
            ).fetchone()

            if not row:
                return

            sid = row[0]

            # Remove chunks_fts e chunks_vec pelos rowids dos chunks
            chunk_ids = [
                r[0] for r in conn.execute(
                    "SELECT id FROM chunks WHERE session_id = ?", [sid]
                ).fetchall()
            ]

            for cid in chunk_ids:
                conn.execute("DELETE FROM chunks_vec WHERE rowid = ?", [cid])
                conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", [cid])

            conn.execute("DELETE FROM chunks WHERE session_id = ?", [sid])
            conn.execute("DELETE FROM sessions WHERE session_id = ?", [sid])
