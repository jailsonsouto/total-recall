---
name: recall
description: "Busca no histórico de conversas do Antigravity IDE / CLI para resgatar decisões, discussões de código, planos e contexto prévio. Triggers: lembra quando, total recall, em qual sessão, o que decidimos sobre, busca nas sessões, recupera o contexto."
metadata:
  author: criacao
  version: "2.0.0"
---

# Total Recall (`/recall` — Antigravity)

Por padrão, busca **APENAS nas sessões do Antigravity** (`--source antigravity`). Só ativa o modo crossover quando solicitado explicitamente.

## Flags e Gatilhos Suportados

| Flag / Gatilho | Efeito |
|----------------|--------|
| `--clip` | Salva um clip Markdown em `~/.total-recall-prime/clips/` |
| `--limit N` | Número de resultados (padrão: 5) |
| `--session <id>` | Filtrar por prefixo de sessão |
| *(padrão)* | `--source antigravity` *(somente Antigravity)* |
| `cruzada` / `cross` / `em todos` | `--source all` *(Antigravity + Claude Code + Codex)* |
| `buscar-no-claude` / `só claude` | `--source claude-code` |
| `buscar-no-codex` / `só codex` | `--source codex` |

## Execução

Remova as flags, frases-gatilho e crases (`` ` ``) da query e execute a CLI unificada `total-recall`:

```bash
total-recall search "<termo de busca>" --source <antigravity|all|claude-code|codex> --format context --limit 5 [--session <id>] [--clip]
```

## Formato de Resposta

Sintetize os achados diretamente para o usuário destacando:
- Origem (`[ANTIGRAVITY]`, `[CLAUDE-CODE]`, `[CODEX]`)
- Sessão (primeiros 8 caracteres) e data aproximada
- Projeto / Workspace
- Citação ou resumo da decisão encontrada

Se não encontrar nada no modo padrão (`antigravity`), ofereça repetir em modo crossover (`--source all`).
