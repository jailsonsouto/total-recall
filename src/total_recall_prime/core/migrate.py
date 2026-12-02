"""
core/migrate.py — Importação Zero-Reembed Read-Only dos 3 Bancos Legados
========================================================================

Lê os 3 bancos existentes (`total-recall.db`, `total-recall-codex.db`,
`total-recall-antigravity.db`) em modo ESTRITAMENTE `read-only` (`?mode=ro`)
e constrói os 3 stores isolados em `~/.total-recall-prime/stores/<harness>.db`
com Schema Canônico V2:
- Preserva 100% dos vetores já calculados (zero chamadas ao Ollama!).
- Normaliza diferenças de schema do Antigravity (`sessions.id` -> `session_id`,
  `metadata_json` -> `metadata`, `vec_chunks.id` -> `chunks_vec.rowid`).
- Reconstrói `chunks_fts` limpo com tokenizador `unicode61` padrão.
"""

import sqlite3
import time
from pathlib import Path
from typing import Optional

import sqlite_vec

from ..platform.paths import sqlite_ro_uri
from .config import HARNESSES, LEGACY_DB_PATHS, OLLAMA_EMBED_MODEL, store_db_path
from .database import Database


def import_legacy_store(
    harness: str,
    legacy_path: Optional[Path] = None,
    target_path: Optional[Path] = None,
    overwrite: bool = True,
) -> dict:
    src_path = Path(legacy_path or LEGACY_DB_PATHS[harness])
    dst_path = Path(target_path or store_db_path(harness))

    if not src_path.exists():
        return {"harness": harness, "status": "missing_source", "source": str(src_path)}

    t0 = time.time()
    if overwrite and dst_path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(dst_path) + suffix)
            if p.exists():
                p.unlink()

    target_db = Database(dst_path, read_only=False)

    # Conexão estritamente read-only no banco legado via RFC 3986 URI
    src = sqlite3.connect(sqlite_ro_uri(src_path), uri=True, timeout=30.0)
    src.row_factory = sqlite3.Row
    src.enable_load_extension(True)
    sqlite_vec.load(src)
    src.enable_load_extension(False)

    try:
        sess_cols = {r[1] for r in src.execute("PRAGMA table_info(sessions)").fetchall()}
        chunk_cols = {r[1] for r in src.execute("PRAGMA table_info(chunks)").fetchall()}
        tables = {
            r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }

        sid_col = "session_id" if "session_id" in sess_cols else "id"
        has_mtime = "file_mtime" in sess_cols
        meta_col = "metadata" if "metadata" in chunk_cols else "metadata_json"
        has_embed_model = "embed_model" in chunk_cols
        vec_table = "chunks_vec" if "chunks_vec" in tables else "vec_chunks"
        vec_id_col = "rowid" if vec_table == "chunks_vec" else "id"

        sessions_copied = 0
        chunks_copied = 0
        vecs_copied = 0
        cache_copied = 0

        with target_db.transaction() as dst:
            # 1. Sessions
            mtime_expr = "COALESCE(file_mtime, 0)" if has_mtime else "0"
            sess_rows = src.execute(
                f"""SELECT {sid_col} as sid, project_path, project_label, title,
                           started_at, ended_at, user_messages, asst_messages,
                           file_path, COALESCE(file_hash, '') as file_hash,
                           COALESCE(file_size, 0) as file_size, {mtime_expr} as file_mtime,
                           COALESCE(is_subagent, 0) as is_subagent, parent_session_id, indexed_at
                    FROM sessions"""
            ).fetchall()

            dst.executemany(
                """INSERT OR IGNORE INTO sessions
                   (session_id, harness, project_path, project_label, title,
                    started_at, ended_at, user_messages, asst_messages,
                    file_path, file_hash, file_size, file_mtime,
                    is_subagent, parent_session_id, indexed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        r["sid"],
                        harness,
                        r["project_path"] or "",
                        r["project_label"],
                        r["title"],
                        r["started_at"],
                        r["ended_at"],
                        r["user_messages"] or 0,
                        r["asst_messages"] or 0,
                        r["file_path"],
                        r["file_hash"] or "",
                        r["file_size"] or 0,
                        r["file_mtime"] or 0.0,
                        r["is_subagent"] or 0,
                        r["parent_session_id"],
                        r["indexed_at"],
                    )
                    for r in sess_rows
                ],
            )
            sessions_copied = len(sess_rows)

            # 2. Chunks + FTS5 em streaming de 4000 linhas
            em_expr = "COALESCE(embed_model, ?)" if has_embed_model else "?"
            cur_chunks = src.execute(
                f"""SELECT id, session_id, role, content, timestamp, chunk_index,
                           line_start, line_end, COALESCE(has_embedding, 0) as has_emb,
                           {em_expr} as em_model, COALESCE({meta_col}, '{{}}') as meta, created_at
                    FROM chunks ORDER BY id""",
                [OLLAMA_EMBED_MODEL],
            )
            while True:
                batch = cur_chunks.fetchmany(4000)
                if not batch:
                    break
                dst.executemany(
                    """INSERT INTO chunks
                       (id, session_id, role, content, timestamp, chunk_index,
                        line_start, line_end, has_embedding, embed_model, metadata, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        (
                            r["id"], r["session_id"], r["role"], r["content"],
                            r["timestamp"], r["chunk_index"], r["line_start"], r["line_end"],
                            r["has_emb"], r["em_model"], r["meta"], r["created_at"],
                        )
                        for r in batch
                    ],
                )
                dst.executemany(
                    "INSERT INTO chunks_fts (rowid, content, session_id, role) VALUES (?, ?, ?, ?)",
                    [(r["id"], r["content"], r["session_id"], r["role"]) for r in batch],
                )
                chunks_copied += len(batch)

            # 3. Vetores (somente IDs que existem em chunks — garante zero órfãos)
            valid_ids = {r[0] for r in dst.execute("SELECT id FROM chunks").fetchall()}
            cur_vecs = src.execute(f"SELECT {vec_id_col} as cid, embedding FROM {vec_table}")
            while True:
                vbatch = cur_vecs.fetchmany(4000)
                if not vbatch:
                    break
                filtered = [(r["cid"], r["embedding"]) for r in vbatch if r["cid"] in valid_ids]
                if filtered:
                    dst.executemany(
                        "INSERT INTO chunks_vec (rowid, embedding) VALUES (?, ?)",
                        filtered,
                    )
                    vecs_copied += len(filtered)

            # 4. Entities & chunk_entities (se existirem no banco legado)
            if "entities" in tables and "chunk_entities" in tables:
                ents = src.execute("SELECT id, name, type FROM entities").fetchall()
                dst.executemany(
                    "INSERT OR IGNORE INTO entities (id, name, type) VALUES (?, ?, ?)",
                    [(r["id"], r["name"], r["type"]) for r in ents],
                )
                valid_ents = {r[0] for r in dst.execute("SELECT id FROM entities").fetchall()}
                cur_ce = src.execute("SELECT chunk_id, entity_id FROM chunk_entities")
                while True:
                    ce_batch = cur_ce.fetchmany(8000)
                    if not ce_batch:
                        break
                    ce_valid = [
                        (r["chunk_id"], r["entity_id"])
                        for r in ce_batch
                        if r["chunk_id"] in valid_ids and r["entity_id"] in valid_ents
                    ]
                    if ce_valid:
                        dst.executemany(
                            "INSERT OR IGNORE INTO chunk_entities (chunk_id, entity_id) VALUES (?, ?)",
                            ce_valid,
                        )

            # 5. Embedding cache
            if "embedding_cache" in tables:
                cur_cache = src.execute("SELECT text_hash, embedding, model, created_at FROM embedding_cache")
                while True:
                    cbatch = cur_cache.fetchmany(4000)
                    if not cbatch:
                        break
                    dst.executemany(
                        "INSERT OR IGNORE INTO embedding_cache (text_hash, embedding, model, created_at) VALUES (?, ?, ?, ?)",
                        [(r["text_hash"], r["embedding"], r["model"], r["created_at"]) for r in cbatch],
                    )
                    cache_copied += len(cbatch)

        elapsed = round(time.time() - t0, 2)
        return {
            "harness": harness,
            "status": "ok",
            "source": str(src_path),
            "target": str(dst_path),
            "sessions": sessions_copied,
            "chunks": chunks_copied,
            "vectors": vecs_copied,
            "cache": cache_copied,
            "elapsed_sec": elapsed,
        }
    finally:
        src.close()
