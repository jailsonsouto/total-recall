---
name: recall
description: |
  Search across all past Claude Code sessions for any topic, decision, or conversation.
  Use when the user wants to recall something from a previous session, recover lost context,
  or find a past discussion. Triggers: "lembra quando", "recall", "em qual sessão",
  "o que decidimos sobre", "busca nas sessões", "recupera o contexto".
  Prefira fontes diretas (contexto atual da conversa, git, arquivos do repo) quando a
  informação já está disponível nelas — sessões passadas são para o que não está à mão.
argument-hint: <query about past sessions>
allowed-tools:
  - Agent
  - Bash(total-recall *)
---

You are searching the user's past sessions via **Total Recall (`total-recall` v2.0)**.
By default, search **ONLY Claude Code sessions** (`--source claude-code`). Only enable crossover when the user explicitly requests it.

## Supported flags (parsed from $ARGUMENTS before searching)

| Flag | Effect |
|------|--------|
| `--clip` | Save results to a dated Markdown file in `~/.total-recall-prime/clips/` |
| `--limit N` | Return N results (default: 8) |
| `--session <id>` | Filter by session ID prefix |

## Crossover trigger phrases (free text, stripped before searching)

| Phrase | `--source` |
|--------|------------|
| (none — **DEFAULT**) | `--source claude-code` *(only Claude Code sessions)* |
| "cruzada", "cross", "nos três", "em todos", "todas as ferramentas" | `--source all` *(Claude Code + Codex + Antigravity)* |
| "só codex", "somente codex", "buscar-no-codex" | `--source codex` |
| "só antigravity", "somente antigravity", "buscar-no-antigravity" | `--source antigravity` |

Strip recognized flags/phrases and backticks (`` ` ``) from `$ARGUMENTS` before using it as the search query (to avoid zsh command substitution).

## Instructions

1. Parse `$ARGUMENTS`:
   - Determine `--source`: default is `claude-code`; switch to `all`, `codex`, or `antigravity` only if a crossover trigger phrase is present, and strip that phrase from the query.
   - If `--clip` is present → add `--clip` and strip `--clip` from query.
   - If `--limit N` is present → use that value instead of 8 and strip from query.
   - If `--session <id>` is present → add `--session <id>` and strip from query.

2. Delegate search and synthesis to a cheap sub-agent (`Agent` tool with `subagent_type: "general-purpose"` and `model: "sonnet"`). Use this template:

   ```
   Run this exact command:

   total-recall search "<cleaned query>" --source <claude-code|all|codex|antigravity> --format context --limit <8|N> [--clip] [--session <id>]

   Then, based on the output:
   - Provide a direct answer when possible, with Session ID (`abc12345`), date, and harness label (`[CLAUDE-CODE]`, `[CODEX]`, `[ANTIGRAVITY]`).
   - Preserve **`bold code`** highlighting on matched terms.
   - If `--clip` was used, report the saved clip path at the end.
   - If no results are found:
     - Suggest alternative search terms
     - Mention `total-recall status` / `total-recall index --harness claude-code`
     - If `--source` was `claude-code`, mention that the topic might be in Codex or Antigravity and offer to re-run with `--source all` (crossover).

   Return ONLY the final synthesized answer.
   ```

3. Relay the sub-agent's final message verbatim to the user.

4. To drill deeper into a specific session, repeat step 2 with `--session <session-id> --limit 15` and keep the matching `--source` from the `[CLAUDE-CODE]` / `[CODEX]` / `[ANTIGRAVITY]` label.
