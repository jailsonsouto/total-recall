---
name: recall-prime
description: |
  Busca unificada multiplataforma nas sessões do Claude Code, OpenAI Codex e Google Antigravity via Total Recall Prime (v2.0).
  Use quando quiser pesquisar nos 3 históricos simultaneamente ou testar o motor Prime isolado.
---

# Total Recall Prime (`/recall-prime`)

Executa busca híbrida (`VECTOR + FTS5 + Graph Lite`) nos stores isolados em `~/.total-recall-prime/stores/`.

## Execução

```bash
total-recall-prime search "<query>" --source all --format pointers --limit 8
```

Opções úteis:
- `--source claude-code | codex | antigravity | all`
- `--format table | pointers | context | rich | json`
- `--session <prefixo>`
- `--clip` (salva em `~/.total-recall-prime/clips/`)
