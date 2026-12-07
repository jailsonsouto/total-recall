# OpenSpec Proposal — Diversidade Cross-Harness, Highlighting Markdown Seguro e `project_label` no Antigravity

- **Change ID:** `2026-12-07-cross-diversity-highlight-labels`
- **Projeto:** `total-recall-prime` (v2.0)
- **Status:** Em implementação

## Problema Observado (Evidência Real)
Na execução real de `total-recall search "qwen3-embedding:4b" --source all --format pointers --limit 8` (2.114 sessões indexadas), foram identificados 3 defeitos concretos:
1. **Monopólio de sessão e exclusão do `[CLAUDE-CODE]` em `--source all`:** 6 dos 8 resultados vieram da mesma sessão (`019d224a` do Codex) e 2 da mesma sessão (`81c6a0a4` do Antigravity), deixando `[CLAUDE-CODE]` com 0 resultados apesar de possuir dezenas de sessões sobre `qwen3-embedding:4b` (assimetria de Graph Boost + ausência de cap por sessão no `recall_cross`).
2. **Markdown quebrado no `highlight_text(mode="markdown")`:** termos dentro de código inline (`` `qwen3-embedding:4b` ``) ou dentro de URLs (`https://ollama.com/library/qwen3-embedding:4b`) viravam `` `**`qwen3-embedding:4b`**` `` e `https://ollama.com/library/**`qwen3-embedding:4b`**`, quebrando links e formatação GFM.
3. **`project_label` de arquivo em vez de projeto no Antigravity:** sessões apareciam rotuladas como `SKILL.md` ou `GUIA-USUARIO.md` porque o parser pegava o basename do primeiro `TargetFile`/`Path` em vez da pasta do workspace/projeto.

## Objetivos
1. Garantir diversidade equilibrada por sessão e por harness em `recall_cross()` sem degradar a relevância do Top-1.
2. Tornar `highlight_text(mode="markdown")` consciente de código inline (`` `...` ``) e URLs (`https://...`), preservando links e Markdown 100% válidos.
3. Extrair `project_label` real (pasta do workspace/repositório) no `AntigravityAdapter` e atualizar os metadados das sessões afetadas no store `antigravity.db`.
