# Guia do Usuário — Total Recall (v2.0 Unificado)

> Guia prático para uso diário do **Total Recall** no **Claude Code**, **OpenAI Codex** e **Google Antigravity** (macOS, Linux e Windows 11).

---

## 1. Como o Total Recall Organiza Sua Memória

O Total Recall indexa as conversas dos três assistentes em bancos SQLite separados dentro de `~/.total-recall-prime/stores/`:

| Assistente | Origem dos JSONLs no Disco | Store SQLite |
| :--- | :--- | :--- |
| **Claude Code** | `~/.claude/projects/**/*.jsonl` *(ignora `journal.jsonl` e eco de `/recall`)* | `claude-code.db` |
| **OpenAI Codex** | `~/.codex/sessions/**/rollout-*.jsonl` | `codex.db` |
| **Google Antigravity** | `~/.gemini/antigravity/brain/*/transcript.jsonl` + legado `antigravity-ide/brain/` | `antigravity.db` |

Manter os 3 stores fisicamente separados evita contenção de lock em disco (especialmente no Windows NTFS) e mantém a busca local instantânea.

---

## 2. Usando `/recall` Dentro de Cada Assistente

Por padrão, a skill `/recall` **procura apenas dentro do espaço do assistente onde você está** — exatamente para ser rápida e sem ruído de outras ferramentas.

* No **Claude Code**, `/recall <tema>` busca só em `claude-code.db`.
* No **Codex**, `/recall <tema>` busca só em `codex.db`.
* No **Antigravity**, `/recall <tema>` busca só em `antigravity.db`.

### Modo Crossover (Sob Demanda)
Quando quiser cruzar conversas entre ferramentas, basta incluir uma das frases-gatilho na sua pergunta:

```text
/recall cruzada: o que decidimos sobre o conector do Nuxeo
/recall cross: arquitetura sqlite-vec
/recall buscar-no-codex: snapshot da VM Nuxeo
/recall buscar-no-claude: hooks SessionStart
/recall buscar-no-antigravity: plano do conector Adobe
```

### Flags úteis no `/recall`
* `--limit 12`: retorna mais resultados.
* `--session abc123`: aprofunda dentro de uma sessão específica.
* `--clip`: salva os resultados em Markdown datado em `~/.total-recall-prime/clips/`.

---

## 3. Lendo a Barra de Cobertura (`--format table`)

No terminal (`total-recall search "termo1 termo2" --format table` ou `trp search ...`), cada resultado mostra uma barra visual verificável por termo:

* `█` **literal:** o termo exato aparece no trecho.
* `▒` **fuzzy/abrev:** uma variação corrigida (`sqilte` → `sqlite`) ou abreviação (`vc` → `você`) aparece no trecho.
* `░` **ausente:** o termo não aparece literalmente (o resultado entrou por proximidade semântica vetorial ou pelos demais termos).

---

## 4. Indexação Automática e Manutenção

### Como os gatilhos automáticos funcionam
* **Claude Code:** hooks `SessionStart` e `PreCompact` em `~/.claude/settings.json` rodam `total-recall index --harness claude-code`.
* **Antigravity:** hooks `SessionStart` e `Stop` do plugin `total-recall-plugin` rodam `total-recall index --harness antigravity`.
* **Codex:**
  * **macOS:** LaunchAgent `com.totalrecall.prime.indexer` monitorando `~/.codex/sessions` via `WatchPaths` + revisão a cada 5 min.
  * **Linux:** `systemd --user` timer a cada 5 min.
  * **Windows 11:** Task Scheduler com `pythonw.exe` oculto (para gerar os templates exatos do seu SO, rode `total-recall service-plan`).

### Comandos de diagnóstico, busca e manutenção
```bash
total-recall status                         # Visão geral dos 3 stores e arquivos no disco
total-recall doctor                         # Audita Ollama, triggers e órfãos (chunks == fts == vec)
total-recall doctor --fix                   # Limpa eventuais órfãos automaticamente
total-recall backfill-embeddings            # Gera embeddings pendentes sem reindexar do zero

# Busca federada com diversidade cross-harness (até 2 hits por sessão + garantia inter-origem)
total-recall search "qwen3-embedding:4b" --source all --format pointers --limit 8
total-recall search "NUXEO Extensão Adobe" --source all --format table --limit 6
```
> **Dica de shell (`zsh`):** nunca coloque crases (`` ` ``) dentro de aspas duplas no terminal (ex.: `"qwen3-embedding:4b"` e não `` "**`qwen3-embedding:4b`**" ``), pois o `zsh` tenta executar o conteúdo entre crases como comando.

---

## 5. Rotina de Backup no Google Drive

1. **Backup atômico dos 3 bancos SQLite** (`claude-code.db`, `codex.db`, `antigravity.db`) via SQLite Backup API:
   ```bash
   total-recall backup \
     --output "$HOME/Library/CloudStorage/GoogleDrive-jailsouto@gmail.com/My Drive/Projetos-AI/total-recall-backups" \
     --keep 5
   ```
2. **Backup compactado do código-fonte** (sem `.venv` / caches, com validação `unzip -t`):
   ```bash
   ./scripts/backup_otimizado.sh
   ```
