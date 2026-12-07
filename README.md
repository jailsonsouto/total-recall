# Total Recall (v2.0 Prime)

**Memória semântica e lexical unificada para Claude Code, OpenAI Codex e Google Antigravity — multiplataforma (`macOS`, `Linux`, `Windows 11`).**

> **Total Recall não seleciona. Indexa tudo. E torna recuperável.**

Cada assistente mantém seu próprio banco SQLite isolado (`~/.total-recall-prime/stores/{claude-code,codex,antigravity}.db`) com **Schema Canônico V2** (`sqlite-vec` + `FTS5` + `Graph Lite`), permitindo busca local instantânea dentro de cada ferramenta e **busca federada crossover (`--source all`)** sob demanda com um único embedding de query.

---

## Capacidades

- **3 Harnesses, 1 CLI (`total-recall` / `trp`):**
  - `claude-code`: exchange-based + blocos seletivos (`thinking`, `tool_result`), filtro de `journal.jsonl` e eco de `/recall`.
  - `codex`: turn-based (`task_started` → `task_complete` / `turn_aborted`), sessões retomadas.
  - `antigravity`: multi-root (`~/.gemini/antigravity/brain` + legado `antigravity-ide/brain`), filtro estrito de ruído de ferramentas.
- **Busca Híbrida V03:** vetor `qwen3-embedding:4b` (1024d, instruction-aware) + FTS5 BM25 (corrigido com `rank/(1+rank)`), `rapidfuzz`, abreviações PT-BR, split de palavras compostas (`deltalake` → `delta lake`) e Graph Lite boost.
- **5 Formatos de Saída:** `table` (barra de cobertura `█ literal · ▒ fuzzy/abrev · ░ ausente`), `pointers` (dedup por sessão), `context`, `rich` e `json`.
- **Integridade Garantida:** `ON CONFLICT DO UPDATE` + trigger SQLite `trg_chunks_after_delete` (`chunks == chunks_fts == chunks_vec`, 0 órfãos).
- **Multiplataforma Real:** UTF-8 forçado no `stdout`/`stderr` (Windows `cp1252`), URIs SQLite RFC 3986 (`file:///C:/...`), parsers de paths Windows/POSIX e planos de automação nativa (`launchd`, `systemd --user`, `Windows Task Scheduler` com `pythonw.exe`).

---

## Instalação Rápida

```bash
git clone https://github.com/jailsonsouto/total-recall.git
cd total-recall
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
ollama pull qwen3-embedding:4b

total-recall init
# Opcional: importar bancos v1 existentes (read-only, zero re-embed)
total-recall import-legacy
```

Os executáveis `total-recall`, `total-recall-prime` e `trp` apontam para o mesmo motor unificado.

---

## Comandos Principais

```bash
# Indexação incremental (< 500ms em fast-path)
total-recall index --harness all
total-recall index --harness claude-code

# Busca (CLI padrão busca em todos com diversidade cross-harness; nas skills /recall cada ferramenta busca só o próprio espaço)
total-recall search "sqlite-vec WatchPaths" --source all --format table
total-recall search "qwen3-embedding:4b" --source all --format pointers --limit 8
total-recall search "auditoria dano tres safras" --source claude-code --format pointers
total-recall search "NUXEO Extensão Adobe" --source codex --clip

# Status, Diagnóstico e Manutenção
total-recall status
total-recall doctor [--fix]
total-recall backfill-embeddings --harness all

# Backup atômico dos stores (.zip via SQLite Backup API) e backup do código no Google Drive
total-recall backup --output "$HOME/Library/CloudStorage/GoogleDrive-jailsouto@gmail.com/My Drive/Projetos-AI/total-recall-backups" --keep 5
./scripts/backup_otimizado.sh
total-recall export <session_id>

# Gerar configuração de hooks e agendador para o seu SO (macos | linux | windows)
total-recall service-plan --os-target windows
```

---

## Skills `/recall` (Escopo Isolado + Crossover Opt-In)

As skills instaladas no **Claude Code**, **Codex** e **Antigravity** buscam **apenas no próprio ambiente por padrão** (rápido e sem ruído), e ativam o modo crossover quando você pede na frase:

| Frase-gatilho na pergunta | Escopo acionado |
|---|---|
| *(nenhuma)* | Apenas o assistente atual (`claude-code`, `codex` ou `antigravity`) |
| `cruzada`, `cross`, `em todos` | `--source all` (os 3 bancos juntos) |
| `buscar-no-claude` / `só claude` | `--source claude-code` |
| `buscar-no-codex` / `só codex` | `--source codex` |
| `buscar-no-antigravity` / `só antigravity` | `--source antigravity` |

---

## Documentação

- [Guia do Usuário](docs/GUIA-USUARIO.md)
- [PRD — Requisitos do Produto](docs/prime/PRD.md)
- [SPECS — Arquitetura e Matriz Cross-OS](docs/prime/SPECS.md)
- [EVALS — Relatório dos 4 Gates](docs/prime/EVALS.md)
