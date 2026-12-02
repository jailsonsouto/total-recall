"""
core/indexer.py — Motor de Indexação Delta Unificado (Multi-Harness)
====================================================================

Garantias:
1. Uma única varredura `discover()` com fast-path `(file_size, file_mtime)` (< 500ms).
2. Embeddings computados FORA da transação SQLite em lotes com cache persistente.
3. `INSERT INTO sessions ... ON CONFLICT(session_id) DO UPDATE` (nunca `INSERT OR REPLACE`,
   impedindo deleção acidental por cascata em `chunks`).
4. `backfill_embeddings()` em lotes + `repair_integrity()` para autocura.
"""

import json
import sys
from datetime import datetime
from typing import Callable, Optional

from ..harnesses.base import DiscoveredItem, HarnessAdapter
from .config import OLLAMA_EMBED_BATCH_SIZE
from .database import Database, serialize_vector
from .embeddings import EmbeddingProvider
from .vector_store import SQLiteVectorStore


class Indexer:
    """Indexa sessões de qualquer `HarnessAdapter` no seu store SQLite dedicado."""

    def __init__(
        self,
        db: Database,
        vector_store: SQLiteVectorStore,
        embed_provider: Optional[EmbeddingProvider],
        adapter: HarnessAdapter,
        include_subagents: bool = True,
    ):
        self.db = db
        self.vector_store = vector_store
        self.embed = embed_provider
        self.adapter = adapter
        self.include_subagents = include_subagents

    def index(
        self,
        full: bool = False,
        progress: Optional[Callable[[dict], None]] = None,
    ) -> dict:
        report = {
            "harness": self.adapter.name,
            "files_scanned": 0,
            "files_indexed": 0,
            "files_skipped": 0,
            "chunks_created": 0,
            "errors": [],
        }

        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO indexing_runs (started_at) VALUES (?)",
                [datetime.now().isoformat()],
            )
            run_id = cur.lastrowid

        if full:
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM chunk_entities")
                conn.execute("DELETE FROM chunks")
                conn.execute("DELETE FROM sessions")
                conn.execute("DELETE FROM entities")
                conn.execute("DELETE FROM embedding_cache")
            self.db.recreate_vec_table()
            all_items = self.adapter.discover(db=None, include_subagents=self.include_subagents)
            changed_items = all_items
        else:
            all_items = self.adapter.discover(db=self.db, include_subagents=self.include_subagents)
            changed_items = [
                it for it in all_items if it.status in ("new", "changed", "changed_nonmonotonic")
            ]

        report["files_scanned"] = len(all_items)
        report["files_skipped"] = len(all_items) - len(changed_items)

        for item in changed_items:
            try:
                if item.status == "changed":
                    skip_until = self._get_last_chunk_index_by_path(str(item.path))
                    created = self._index_item(item, skip_until=skip_until)
                elif item.status == "changed_nonmonotonic":
                    self._delete_session_by_path(str(item.path))
                    created = self._index_item(item, skip_until=-1)
                else:
                    created = self._index_item(item, skip_until=-1)

                report["files_indexed"] += 1
                report["chunks_created"] += created
                if progress:
                    progress({"file": item.path.name, "status": item.status, "chunks": created})
            except Exception as exc:
                err_str = f"{item.path}: {exc}"
                report["errors"].append(err_str)
                if progress:
                    progress({"file": item.path.name, "status": "error", "error": str(exc)})

        with self.db.transaction() as conn:
            conn.execute(
                """UPDATE indexing_runs SET
                    ended_at = ?,
                    files_scanned = ?,
                    files_indexed = ?,
                    chunks_created = ?,
                    errors = ?
                   WHERE id = ?""",
                [
                    datetime.now().isoformat(),
                    report["files_scanned"],
                    report["files_indexed"],
                    report["chunks_created"],
                    json.dumps(report["errors"], ensure_ascii=False),
                    run_id,
                ],
            )

        return report

    def _get_last_chunk_index_by_path(self, file_path: str) -> int:
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT MAX(c.chunk_index)
                   FROM chunks c JOIN sessions s ON c.session_id = s.session_id
                   WHERE s.file_path = ?""",
                [file_path],
            ).fetchone()
            return row[0] if row and row[0] is not None else -1

    def _delete_session_by_path(self, file_path: str) -> None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT session_id FROM sessions WHERE file_path = ?",
                [file_path],
            ).fetchone()
        if row:
            self.vector_store.delete_session(row[0])

    def _index_item(self, item: DiscoveredItem, skip_until: int = -1) -> int:
        session_info, chunks = self.adapter.parse_session(item.path, item)
        new_chunks = [c for c in chunks if c.chunk_index > skip_until]

        # Se a sessão existente tinha mais chunks que o parse atual (encolheu), refaz limpa
        if skip_until >= 0 and chunks and skip_until >= len(chunks):
            self.vector_store.delete_session(session_info.session_id)
            new_chunks = chunks

        embed_model = self.embed.model_name if self.embed else "none"
        has_embedding = self.embed is not None

        # 1. Calcula embeddings em lote FORA da transação de escrita
        vectors: list[Optional[list[float]]] = [None] * len(new_chunks)
        if has_embedding and new_chunks:
            texts = [c.content for c in new_chunks]
            vectors = self.vector_store.embed_batch_with_cache(texts)

        # 2. Persiste sessão + chunks novos em transação curta e segura
        with self.db.transaction() as conn:
            # Se outro session_id ocupava o mesmo file_path, limpa antes de colidir UNIQUE(file_path)
            existing = conn.execute(
                "SELECT session_id FROM sessions WHERE file_path = ? AND session_id != ?",
                [str(item.path), session_info.session_id],
            ).fetchone()
            if existing:
                conn.execute("DELETE FROM chunks WHERE session_id = ?", [existing[0]])
                conn.execute("DELETE FROM sessions WHERE session_id = ?", [existing[0]])

            conn.execute(
                """INSERT INTO sessions
                   (session_id, harness, project_path, project_label, title,
                    started_at, ended_at, user_messages, asst_messages,
                    file_path, file_hash, file_size, file_mtime,
                    is_subagent, parent_session_id, indexed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                    harness = excluded.harness,
                    project_path = excluded.project_path,
                    project_label = excluded.project_label,
                    title = excluded.title,
                    started_at = excluded.started_at,
                    ended_at = excluded.ended_at,
                    user_messages = excluded.user_messages,
                    asst_messages = excluded.asst_messages,
                    file_path = excluded.file_path,
                    file_hash = excluded.file_hash,
                    file_size = excluded.file_size,
                    file_mtime = excluded.file_mtime,
                    is_subagent = excluded.is_subagent,
                    parent_session_id = excluded.parent_session_id,
                    indexed_at = excluded.indexed_at""",
                [
                    session_info.session_id,
                    self.adapter.name,
                    session_info.project_path,
                    session_info.project_label,
                    session_info.title,
                    session_info.started_at.isoformat() if session_info.started_at else None,
                    session_info.ended_at.isoformat() if session_info.ended_at else None,
                    session_info.user_messages,
                    session_info.asst_messages,
                    str(item.path),
                    item.file_hash,
                    item.file_size,
                    item.file_mtime,
                    session_info.is_subagent,
                    session_info.parent_session_id,
                    datetime.now().isoformat(),
                ],
            )

            for chunk, vec in zip(new_chunks, vectors):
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
                    precomputed_vector=vec,
                )

        return len(new_chunks)

    def backfill_embeddings(
        self,
        batch_size: int = OLLAMA_EMBED_BATCH_SIZE,
        progress: Optional[Callable[[int, int], None]] = None,
    ) -> dict:
        report = {"chunks_checked": 0, "chunks_fixed": 0, "chunks_failed": 0}
        if not self.embed:
            return report

        embed_model = self.embed.model_name
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT id, content FROM chunks WHERE has_embedding = 0 ORDER BY id"
            ).fetchall()

        total = len(rows)
        report["chunks_checked"] = total
        if total == 0:
            return report

        for start in range(0, total, batch_size):
            batch = rows[start : start + batch_size]
            vectors = self.vector_store.embed_batch_with_cache(
                [r["content"] for r in batch], batch_size=batch_size
            )
            with self.db.transaction() as conn:
                for row, vec in zip(batch, vectors):
                    if vec and any(vec):
                        conn.execute("DELETE FROM chunks_vec WHERE rowid = ?", [row["id"]])
                        conn.execute(
                            "INSERT INTO chunks_vec (rowid, embedding) VALUES (?, ?)",
                            [row["id"], serialize_vector(vec)],
                        )
                        conn.execute(
                            "UPDATE chunks SET has_embedding = 1, embed_model = ? WHERE id = ?",
                            [embed_model, row["id"]],
                        )
                        report["chunks_fixed"] += 1
                    else:
                        report["chunks_failed"] += 1
            if progress:
                progress(min(start + batch_size, total), total)

        return report

    def repair_integrity(self) -> dict:
        report = {"orphans_fts_removed": 0, "orphans_vec_removed": 0, "gapped_sessions": []}
        with self.db.transaction() as conn:
            report["orphans_fts_removed"] = conn.execute(
                "DELETE FROM chunks_fts WHERE rowid NOT IN (SELECT id FROM chunks)"
            ).rowcount
            report["orphans_vec_removed"] = conn.execute(
                "DELETE FROM chunks_vec WHERE rowid NOT IN (SELECT id FROM chunks)"
            ).rowcount
            gapped = conn.execute(
                """SELECT session_id FROM chunks
                   GROUP BY session_id
                   HAVING MIN(chunk_index) > 0 OR COUNT(*) < (MAX(chunk_index) + 1)"""
            ).fetchall()
            report["gapped_sessions"] = [r[0] for r in gapped]
        return report
