# PRD — Total Recall Prime (v2.0 Unificado Multiplataforma)

## 1. Visão e Propósito
O **Total Recall Prime** consolida `total-recall` (Claude Code), `total-recall-codex` (OpenAI Codex) e `total-recall-antigravity` (Google Antigravity) em **uma única base de código multiplataforma (`macOS`, `Linux`, `Windows 11`)**, operando inicialmente de forma **100% paralela e hermética** (`~/.total-recall-prime/`, CLI `total-recall-prime` / `trp`), sem tocar nos bancos, skills ou binários legados.

## 2. Invariantes do Projeto (Anti-Loop Constraints)
1. **Isolamento físico por store (`stores/claude-code.db`, `stores/codex.db`, `stores/antigravity.db`):** preserva latência `< 1,5s` abaixo de 100k chunks por arquivo e evita contenção de lock WAL entre assistentes concorrentes no NTFS (Windows 11) e APFS/ext4.
2. **Modelo e dimensão fixos:** `qwen3-embedding:4b` via Ollama local (`1024` dimensões), queries instruction-aware, documentos embedados crus.
3. **Zero bypass silencioso de embeddings:** falhas pontuais de itens grandes usam `embed_document_fallback` com timeout curto por item e marcam apenas o chunk afetado com `has_embedding = 0` para recuperação via `backfill-embeddings`.
4. **Schema Canônico V2 único nos 3 stores:** elimina divergências de colunas (`sessions.id` vs `session_id`, `metadata_json` vs `metadata`, `vec_chunks` vs `chunks_vec`) que antes impediam busca federada real de 3 vias.

## 3. Requisitos Funcionais
- **RF-01:** Descoberta incremental fast-path `(file_size, file_mtime)` e parsing fiel para Claude Code (exchanges + selective thinking/tool_result + filtro `journal.jsonl` e `recall`), Codex (turn-based + `turn_aborted` + sessões retomadas) e Antigravity (multi-root `antigravity/brain` + `antigravity-ide/brain`).
- **RF-02:** Busca híbrida V03 (`VECTOR + FTS5 + Graph Lite`) com fix de inversão BM25 (`rank / (1 + rank)`), fuzzy (`rapidfuzz`), abreviações PT-BR e split de palavras compostas (`deltalake` → `delta lake`).
- **RF-03:** Busca federada `--source all` computando o embedding da query **uma única vez** para consultar simultaneamente os 3 stores.
- **RF-04:** Cinco formatos de saída em todos os harnesses: `table` (barra `░▒█`), `rich`, `pointers` (dedup por sessão), `context` e `json`.
- **RF-05:** Importação zero-reembed (`total-recall-prime import-legacy`) abrindo os bancos legados com `?mode=ro` (bloqueio a nível de driver SQLite).
- **RF-06:** Planos e templates de automação nativa para `macOS` (`launchd`), `Linux` (`systemd --user`) e `Windows 11` (`Task Scheduler` com `pythonw.exe` oculto).

## 4. Requisitos Não-Funcionais
- **RNF-01:** `index` incremental sem alterações `< 500ms` por harness.
- **RNF-02:** Busca local P95 `< 1500ms`; busca federada 3-vias `< 2500ms`.
- **RNF-03:** Sincronia invariável `COUNT(chunks) == COUNT(chunks_fts)` e `SUM(has_embedding) == COUNT(chunks_vec)` garantida por trigger SQLite `AFTER DELETE ON chunks` + `ON CONFLICT DO UPDATE`.
