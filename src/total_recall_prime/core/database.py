"""
core/database.py — Schema SQLite Canônico V2 Multiplataforma
============================================================

Garantias de engenharia:
1. URI RFC 3986 (`sqlite_ro_uri`) em modo read_only (compatível com Windows `C:\\...`, macOS e Linux).
2. `PRAGMA busy_timeout = 60000`, `WAL`, `foreign_keys = ON`.
3. Trigger `trg_chunks_after_delete`: qualquer remoção em `chunks` limpa atomicamente
   `chunks_fts`, `chunks_vec` e `chunk_entities` — zero órfãos garantido a nível de banco.
4. Schema idêntico nos 3 stores (`claude-code.db`, `codex.db`, `antigravity.db`).
"""

import sqlite3
import struct
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional

import sqlite_vec

from ..platform.paths import sqlite_ro_uri
from .config import EMBEDDING_DIMENSIONS

SCHEMA_VERSION = "2"


def serialize_vector(vector: list[float]) -> bytes:
    """Converte lista de floats em bytes float32 little-endian."""
    return struct.pack(f"{len(vector)}f", *vector)


def deserialize_vector(blob: bytes) -> list[float]:
    """Converte blob float32 de volta para lista de floats."""
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


class Database:
    """Gerenciador do banco SQLite Canônico V2 com sqlite-vec + FTS5 + Graph Lite."""

    def __init__(self, db_path: Path, read_only: bool = False):
        self.db_path = Path(db_path)
        self.read_only = read_only
        if self.read_only:
            if not self.db_path.exists():
                raise FileNotFoundError(f"Banco read-only não encontrado: {self.db_path}")
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        if self.read_only:
            conn = sqlite3.connect(sqlite_ro_uri(self.db_path), uri=True, timeout=30.0)
        else:
            conn = sqlite3.connect(str(self.db_path), timeout=60.0)

        conn.row_factory = sqlite3.Row
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)

        if not self.read_only:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def connection(self) -> Generator[sqlite3.Connection, None, None]:
        conn = self._get_connection()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        if self.read_only:
            raise RuntimeError(f"Banco {self.db_path} aberto em modo read-only — escrita bloqueada.")
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self.transaction() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                [SCHEMA_VERSION],
            )

            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id        TEXT PRIMARY KEY,
                    harness           TEXT NOT NULL DEFAULT 'claude-code',
                    project_path      TEXT NOT NULL DEFAULT '',
                    project_label     TEXT,
                    title             TEXT,
                    started_at        TIMESTAMP,
                    ended_at          TIMESTAMP,
                    user_messages     INTEGER DEFAULT 0,
                    asst_messages     INTEGER DEFAULT 0,
                    file_path         TEXT NOT NULL UNIQUE,
                    file_hash         TEXT NOT NULL DEFAULT '',
                    file_size         INTEGER DEFAULT 0,
                    file_mtime        REAL DEFAULT 0,
                    is_subagent       BOOLEAN DEFAULT FALSE,
                    parent_session_id TEXT,
                    indexed_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_at)")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS chunks (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id    TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
                    role          TEXT NOT NULL,
                    content       TEXT NOT NULL,
                    timestamp     TIMESTAMP,
                    chunk_index   INTEGER NOT NULL,
                    line_start    INTEGER,
                    line_end      INTEGER,
                    has_embedding BOOLEAN DEFAULT TRUE,
                    embed_model   TEXT DEFAULT '',
                    metadata      TEXT DEFAULT '{}',
                    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_session ON chunks(session_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_timestamp ON chunks(timestamp)")

            conn.execute(f"""
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec
                USING vec0(embedding float[{EMBEDDING_DIMENSIONS}])
            """)

            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
                USING fts5(content, session_id, role)
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS embedding_cache (
                    text_hash   TEXT PRIMARY KEY,
                    embedding   BLOB NOT NULL,
                    model       TEXT NOT NULL,
                    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS entities (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    name        TEXT NOT NULL UNIQUE,
                    type        TEXT DEFAULT 'tech'
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS chunk_entities (
                    chunk_id    INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    entity_id   INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
                    PRIMARY KEY (chunk_id, entity_id)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chunk_entities_entity ON chunk_entities(entity_id)")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS indexing_runs (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    ended_at        TIMESTAMP,
                    files_scanned   INTEGER DEFAULT 0,
                    files_indexed   INTEGER DEFAULT 0,
                    chunks_created  INTEGER DEFAULT 0,
                    errors          TEXT DEFAULT '[]'
                )
            """)

            conn.execute("DROP TRIGGER IF EXISTS trg_chunks_after_delete")
            conn.execute("""
                CREATE TRIGGER trg_chunks_after_delete
                AFTER DELETE ON chunks
                BEGIN
                    DELETE FROM chunks_fts WHERE rowid = OLD.id;
                    DELETE FROM chunks_vec WHERE rowid = OLD.id;
                END
            """)

    def recreate_vec_table(self) -> None:
        with self.transaction() as conn:
            conn.execute("DROP TABLE IF EXISTS chunks_vec")
            conn.execute(f"""
                CREATE VIRTUAL TABLE chunks_vec
                USING vec0(embedding float[{EMBEDDING_DIMENSIONS}])
            """)
