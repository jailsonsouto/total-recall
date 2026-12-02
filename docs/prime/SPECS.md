# Especificação Técnica (Specs) — Total Recall Prime v2.0

## 1. Arquitetura de Pacote (`src/total_recall_prime/`)
- `platform/paths.py`:
  - `configure_utf8_stdio()`: reconfigura `stdout`/`stderr` para UTF-8 no Windows 11 (`cp1252` quebrava `░▒█` e `①②③`).
  - `sqlite_ro_uri(path)`: usa `Path.resolve().as_uri() + "?mode=ro"` (RFC 3986 válido em Windows `file:///C:/...` e POSIX `file:///Users/...`).
  - `is_absolute_any_os()` / `basename_any_os()` / `derive_claude_project_label()`: parsing agnóstico para paths Windows (`C:\...`, `C--Users-...`, UNC `\\...`) e POSIX.
- `platform/automation.py`:
  - Geração dinâmica de hooks JSON usando `"{sys.executable}" -m total_recall_prime` (independe de `PATH`).
  - Backends de agendamento para Codex: `launchd` (macOS), `systemd --user` (Linux) e `Task Scheduler XML` com `pythonw.exe` e `<Hidden>true</Hidden>` (Windows 11).
- `core/`:
  - `database.py`: Schema Canônico V2 com `WAL`, `busy_timeout = 60000`, `foreign_keys = ON` e trigger `trg_chunks_after_delete`.
  - `embeddings.py`: batching nativo `/api/embed` com `"truncate": True` + fallback unitário curto.
  - `vector_store.py`: motor V03 + fix `6a0f101` (`rank / (1 + rank)`) + `rapidfuzz` + compound split + Graph Lite boost.
  - `recall_engine.py`: role weights + temporal decay (exceção arquitetural) + MMR (cosine + penalidade intra-sessão) + `recall_cross()` com vetor único compartilhado.
  - `indexer.py`: `ON CONFLICT(session_id) DO UPDATE`, cache por lote fora da transação, `backfill_embeddings()` e `repair_integrity()`.
  - `migrate.py`: streaming read-only em lotes de 4.000 registros normalizando os 3 bancos legados para o Schema Canônico V2 sem chamar o Ollama.
- `harnesses/`:
  - `claude_code.py`, `codex.py`, `antigravity.py` implementando o protocolo `HarnessAdapter`.

## 2. Schema SQLite Canônico V2
- `schema_meta(key PK, value)`
- `sessions(session_id PK, harness, project_path, project_label, title, started_at, ended_at, user_messages, asst_messages, file_path UNIQUE, file_hash, file_size, file_mtime, is_subagent, parent_session_id, indexed_at)`
- `chunks(id PK AUTOINCREMENT, session_id FK ON DELETE CASCADE, role, content, timestamp, chunk_index, line_start, line_end, has_embedding, embed_model, metadata, created_at)`
- `chunks_vec USING vec0(embedding float[1024])` (`rowid == chunks.id`)
- `chunks_fts USING fts5(content, session_id, role)` (`rowid == chunks.id`)
- `entities(id PK, name UNIQUE, type)` + `chunk_entities(chunk_id FK CASCADE, entity_id FK CASCADE)`
- `embedding_cache(text_hash PK, embedding BLOB, model, created_at)`
- `indexing_runs(id PK, started_at, ended_at, files_scanned, files_indexed, chunks_created, errors)`
- Trigger `trg_chunks_after_delete`: `AFTER DELETE ON chunks` remove `OLD.id` de `chunks_fts` e `chunks_vec`.
