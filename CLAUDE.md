> **AVISO OBRIGATÓRIO AO ABRIR ESTE PROJETO (PENDÊNCIA PRIORITÁRIA):**
> Antes de iniciar qualquer outra tarefa neste repositório, **avisar o usuário** sobre esta pendência registrada em 07/12/2026:
> 1. **Atualizar estruturalmente o projeto `total-recall` no Basecamp (`#49822507`)** com uma documentação detalhada de **o que foi feito** e **como foi feita** a unificação/migração das 3 versões legadas (`total-recall`, `total-recall-codex`, `total-recall-antigravity`) para o **Total Recall Prime v2.0** (atual).
> 2. **Não executar essa estruturação sem confirmar com o usuário primeiro** (registrado para a próxima sessão dedicada).

# Total Recall (v2.0 Prime)

Memória pesquisável para sessões do Claude Code CLI.

## O que é
Ferramenta standalone que indexa TODOS os transcripts JSONL do Claude Code em SQLite (sqlite-vec + FTS5) com embeddings locais (qwen3-embedding:4b via Ollama, 1024 dims, instruction-aware), permitindo busca semântica + keyword de qualquer conversa passada.

## Stack
- Python >= 3.11
- SQLite WAL + sqlite-vec + FTS5
- qwen3-embedding:4b via Ollama (1024 dims, multilíngue, instruction-aware)
- Click para CLI

## Estrutura
- `src/total_recall/` — módulos Python
- `skill/recall.md` — skill /recall para Claude Code
- `docs/` — documentação técnica e planos de implementação

## Convenções
- APRENDIZADOS.md é artefato obrigatório: ler no início, atualizar ao encerrar
- Runtime data vai para ~/.total-recall/ (DB, exports)
- Sessões JSONL ficam em ~/.claude/projects/ (readonly, nunca modifica)
- **Planos e documentação técnica vão em `docs/`** — persistem no git, não apenas em ~/.claude/plans/

## IMPORTANTE
Este projeto é INDEPENDENTE do Memória Viva. Não tem conexão funcional.
Pode ter padrões de código copiados de lá, mas nunca referências diretas.
