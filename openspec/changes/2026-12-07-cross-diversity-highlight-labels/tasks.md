# Tasks — `2026-12-07-cross-diversity-highlight-labels`

- [x] T1. Criar OpenSpec (`proposal.md`, `design.md`, `tasks.md`, `specs/retrieval-quality.md`).
- [x] T2. Executar Baseline Evals via subagente de modelo menor (`flash`) sobre as queries de referência antes de alterar código.
- [x] T3. Implementar diversidade em `recall_cross()` (`core/recall_engine.py`).
- [x] T4. Implementar `highlight_text(mode="markdown")` consciente de crases e URLs (`core/models.py`).
- [x] T5. Implementar extração robusta de `project_label` em `harnesses/antigravity.py` e atualizar labels no `antigravity.db` do Prime.
- [x] T6. Adicionar testes unitários de regressão para os 3 fixes em `tests/core/test_retrieval_quality.py` (30/30 passando).
- [x] T7. Executar Post-Fix Evals via subagente de modelo menor (`flash`) e registrar comparativo Before vs After em `evals-report.md`.
- [x] T8. Atualizar `APRENDIZADOS.md`, commitar e enviar para `origin/main`.
