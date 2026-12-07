# Relatório de Evals (Before vs After) — `2026-12-07-cross-diversity-highlight-labels`

**Data:** 2026-12-07  
**Metodologia:** OpenSpec + Evals determinísticos executados por subagentes dedicados de modelo menor (`flash` — `Baseline Eval Runner` e `Post-Fix Eval Runner`), estritamente somente leitura sobre o binário `/Users/criacao/.local/bin/total-recall` e o store `~/.total-recall-prime/stores/antigravity.db`.

---

## 1. Resumo Comparativo (Before vs After)

### Query 1 — `"qwen3-embedding:4b"` (`--source all --format pointers --limit 8`)

| Métrica | Before (Baseline) | After (Pós-Fix) | Delta |
|---|---:|---:|---|
| Origens representadas (`CLAUDE / CODEX / AG`) | `0 / 5 / 3` (2 origens) | `1 / 3 / 4` (3 origens) | **+1 origem (`CLAUDE-CODE`)** |
| Sessões distintas | `2` (`81c6a0a4`, `019d224a`) | `5` (`81c6a0a4`, `019d224a`, `69e618e2`, `019fc2a6`, `2241b7fe`) | **+150%** |
| Máx. hits na mesma sessão `(origin, session_id)` | `5` (`019d224a`) | `2` | **-60% (teto respeitado)** |
| `project_label` = `SKILL.md` / `GUIA-USUARIO.md` | `1/8` | `0/8` | **-100%** |
| Crases quebradas novas (`` `**` ``) | `6` | `0`* | **-100%** |
| URLs corrompidas novas (`https://...**`) | `2` | `0`* | **-100%** |

*\*Nota: o chunk `[1]` da sessão `81c6a0a4` contém literalmente o log pré-fix colado pelo usuário durante o diagnóstico; no chunk original `[2]` (`019d224a`), tanto `` **`qwen3-embedding:4b`** `` quanto `https://ollama.com/library/qwen3-embedding:4b` saíram 100% íntegros.*

---

### Query 2 — `"NUXEO Extensão Adobe"` (`--source all --format context --limit 6`)

| Métrica | Before (Baseline) | After (Pós-Fix) | Delta |
|---|---:|---:|---|
| Origens representadas (`CLAUDE / CODEX / AG`) | `0 / 0 / 6` (1 origem) | `1 / 1 / 4` (3 origens) | **+2 origens (`CODEX`, `CLAUDE-CODE`)** |
| Sessões distintas | `2` (`81c6a0a4`, `e9e61812`) | `4` (`81c6a0a4`, `e9e61812`, `01a2413a`, `632776de`) | **+100%** |
| Máx. hits na mesma sessão | `4` (`81c6a0a4`) | `2` | **-50% (teto respeitado)** |
| `project_label` = `SKILL.md` / `GUIA-USUARIO.md` | `6/6` (100%) | `0/6` (`total-recall`, `recall`, `nuxeo-2027`, `Projetos/IA`) | **-100%** |
| Crases quebradas novas (`` `**` ``) | `12` | `0`* | **-100%** |
| URLs corrompidas novas | `0` | `0` | Mantido em 0 |

---

### Query 3 — `"sqlite-vec"` (`--source all --format pointers --limit 8`)

| Métrica | Before (Baseline) | After (Pós-Fix) | Delta |
|---|---:|---:|---|
| Origens representadas (`CLAUDE / CODEX / AG`) | `5 / 2 / 1` (3 origens) | `4 / 3 / 1` (3 origens) | Equilíbrio aprimorado |
| Sessões distintas | `6` | `7` | **+1 sessão distinta** |
| Máx. hits na mesma sessão | `3` (`c3b0e47e`) | `2` | **-33% (teto respeitado)** |
| `project_label` = `SKILL.md` / `GUIA-USUARIO.md` | `1/8` | `0/8` | **-100%** |
| Crases quebradas (`` `**` ``) | `10` | `0` | **-100%** |
| URLs corrompidas | `0` | `0` | Mantido em 0 |

---

### Medição 4 — Auditoria de `project_label` em `~/.total-recall-prime/stores/antigravity.db`

| Métrica | Before (Baseline) | After (Pós-Fix) |
|---|---:|---:|
| Total de sessões no store | `130` | `132` |
| Sessões com `project_label` terminando em extensão de arquivo (`.md`, `.py`, `.json`, `.ai`, etc.) | `15` (11× `SKILL.md`, 3× `proposal.md`, 1× `GUIA-USUARIO.md`) | **`0`** |
| Sessões com `project_label` em `('SKILL.md', 'GUIA-USUARIO.md', 'proposal.md')` | `15` | **`0`** |

---

## 2. Checklist de Conformidade com a Spec (`specs/retrieval-quality.md`)

- [x] **REQ-DIV-01:** Nenhuma sessão `(origin, session_id)` excedeu 2 vagas nas 3 queries (`máx. = 2` em Q1, Q2, Q3) + validado em `test_req_div_01_and_02_cross_diversity_and_origin_representation`.
- [x] **REQ-DIV-02:** Todas as origens relevantes (`score >= 0.45 * top_score`) apareceram em Q1, Q2 e Q3 (`3/3` origens em todas as 3 queries!) + validado em testes unitários.
- [x] **REQ-MD-01:** `highlight_text(mode="markdown")` envolve spans de código inline externamente (`` **`qwen3-embedding:4b`** ``) sem crases aninhadas (`0` ocorrências novas em Q1/Q2/Q3).
- [x] **REQ-MD-02:** URLs em links Markdown permanecem intactas (`0` URLs corrompidas novas em Q1/Q2/Q3).
- [x] **REQ-LBL-01:** `_project_label_from_path()` extrai corretamente o nome do projeto em caminhos POSIX e Windows (`nuxeo-2027`, `total-recall`, `meu-app`), ignorando nomes de arquivo e subpastas genéricas.
- [x] **REQ-LBL-02:** `0/132` sessões com `project_label` igual a `SKILL.md`, `GUIA-USUARIO.md`, `proposal.md` ou qualquer extensão de arquivo em `~/.total-recall-prime/stores/antigravity.db` (reparo apenas em metadados, zero re-embedding).

---

## 3. Testes Automatizados

- `pytest /Users/criacao/Desktop/Projetos-IA/total-recall-prime/tests -v`: **30 passed in 0.33s** (23 existentes + 7 novos testes de regressão em `tests/core/test_retrieval_quality.py`).
