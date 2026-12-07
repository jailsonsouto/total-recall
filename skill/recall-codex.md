---
name: recall
description: "Search across past Codex Desktop sessions (or cross-tool via crossover). Triggers: lembra quando, total recall, em qual sessão, o que decidimos sobre, busca nas sessões, recupera o contexto."
metadata:
  author: criacao
  version: "2.0.0"
---

# Total Recall (`/recall` — Codex)

Por padrão, busca **APENAS nas sessões do Codex** (`--source codex`). Só ativa o modo crossover quando solicitado explicitamente.

## Flags e Gatilhos Suportados

| Flag / Gatilho | Efeito |
|----------------|--------|
| `--clip` | Salva um clip Markdown em `~/.total-recall-prime/clips/` |
| `--limit N` | Número de resultados (padrão: 5) |
| `--session <id>` | Filtrar por prefixo de sessão |
| *(padrão)* | `--source codex` *(somente Codex)* |
| `cruzada` / `cross` / `em todos` | `--source all` *(Codex + Claude Code + Antigravity)* |
| `buscar-no-claude-code` / `só claude` | `--source claude-code` |
| `buscar-no-antigravity` / `só antigravity` | `--source antigravity` |

## Execução

1. Remova flags, frases-gatilho e crases (`` ` ``) de `$ARGUMENTS` antes de passar a query.
2. Execute a CLI unificada `total-recall`:

```bash
total-recall search "<query limpa>" --source <codex|all|claude-code|antigravity> --format context --limit 5 [--session <id>] [--clip]
```

3. Sintetize a resposta com ID da sessão (8 chars), data, projeto, origem (`[CODEX]`, `[CLAUDE-CODE]`, `[ANTIGRAVITY]`) e citações com **`negrito`**.
4. Se não houver resultados no modo padrão (`codex`), sugira termos alternativos e ofereça repetir em modo crossover (`--source all`).
5. Diagnóstico se necessário: `total-recall status` ou `total-recall doctor`.
