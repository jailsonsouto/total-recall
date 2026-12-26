# Relatório de Evals — Total Recall Prime v2.0

> **Data:** 2026-12-02  
> **Escopo:** Validação dos 4 Gates objetivos em cima do corpus real completo importado em paralelo (`2.081` sessões / `164.634` chunks somando Claude Code, Codex e Antigravity).

---

## Gate 1 — Matriz Unitária Cross-OS (macOS, Linux, Windows 11) — ✅ PASS (`23/23` em `0,87s`)
- `test_sqlite_ro_uri_windows_and_posix`: valida `file:///C:/Users/Nome%20Sobrenome/...?mode=ro` (RFC 3986) e POSIX.
- `test_is_absolute_any_os` & `test_basename_any_os`: valida `C:\...`, `D:/...`, UNC `\\NAS\...` e `/Users/...`.
- `test_derive_claude_project_label_all_os`: valida slugs macOS (`-Users-...`), Linux (`-home-...`) e Windows (`C--Users-...`).
- `test_automation_plan_for_all_three_operating_systems`: valida `launchd` (macOS), `systemd --user` (Linux) e `Task Scheduler XML` com `pythonw.exe` + `<Hidden>true</Hidden>` (Windows 11).
- `test_fts5_bm25_score_is_monotonic_not_inverted_and_compound_split`: comprova fix `6a0f101` (`rank/(1+rank)`) + split de palavra composta (`deltalake` → `delta lake`).
- `test_recall_cross_embeds_query_only_once_across_three_stores`: comprova que buscas federadas 3-vias chamam `embed_query` **exatamente 1 vez**.

---

## Gate 2 — Importação Zero-Reembed & Integridade (`doctor`) — ✅ PASS (`100%`)
Importação `read-only` (`?mode=ro`) concluída sem tocar nos bancos originais e sem recomputar vetores no Ollama:

| Store (`~/.total-recall-prime/stores/`) | Tamanho | Sessões | Chunks | Embeddings (`100%`) | Órfãos FTS5 | Órfãos VEC | Trigger `AFTER DELETE` | Tempo Import |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`claude-code.db`** | 765,65 MB | 1.442 | 79.611 | **79.611 (100,00%)** | **0** | **0** | `ON` | 48,43 s |
| **`codex.db`** | 1.935,02 MB | 524 | 72.559 | **72.559 (100,00%)** | **0** | **0** | `ON` | 146,09 s |
| **`antigravity.db`** | 248,43 MB *(antes: 373 MB)* | 115 | 12.447 | **12.447 (100,00%)** | **0** | **0** | `ON` | 13,01 s |
| **TOTAL** | **2.949,10 MB** | **2.081** | **164.617** | **164.617 (100,00%)** | **0** | **0** | **`ON` (3/3)** | **207,53 s** |

---

## Gate 3 — Qualidade de Retrieval e Busca Federada 3-Vias — ✅ PASS

| Query | Fonte (`--source`) | Formato | Latência | Resultado Medido |
| :--- | :---: | :---: | :---: | :--- |
| `qwen3-embedding:4b` | `all` (3 bancos, 164k chunks) | `pointers` | **748 ms** | Top #1 `[CODEX]` (`score: 0.926`, `VECTOR + FTS5 + GRAPH`), 2.081 sessões pesquisadas em < 0,8s |
| `vc decidiu sqilte` *(abreviação + typo)* | `all` (3 bancos) | `table` | **778 ms** | Barra `[███\|███\|███] 100%` |
| `auditoria dano tres safras` | `claude-code` | `table` | **459 ms** | Barra `[██\|██\|██\|██] 100%`, `VECTOR + FTS5` (`dsh/consulta · 68bee73b`) |
| `sqlite-vec WatchPaths` | `all` (3 bancos) | `table` | **2.823 ms** *(1ª carga fria)* | Fusão 3-vias operacional com `VECTOR + FTS5` |

---

## Gate 4 — Latência de Indexação Incremental Unificada — ✅ PASS
- **Rodada 1 (com deltas reais no disco):** indexou `+3 chunks` novos no Codex e `+14 chunks` novos no Antigravity com embeddings reais do Ollama (`0 erros`).
- **Rodada 2 (fast-path nos 3 assistentes somados — 524 arquivos JSONL no disco):** **`506 ms` no total (~168 ms por assistente)**, cumprindo com folga a meta `< 500 ms` por harness.
