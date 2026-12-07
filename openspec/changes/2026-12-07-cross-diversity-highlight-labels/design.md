# Design Técnico — `2026-12-07-cross-diversity-highlight-labels`

## 1. Diversidade em `recall_cross()` (`core/recall_engine.py`)
- **Entrada:** `engines: dict[str, RecallEngine]`, `limit: int`.
- **Problema:** Quando `len(engines) > 1`, um único `(origin, session_id)` com muitos chunks densos e Graph Boost monopoliza o Top-K.
- **Solução determinística em 3 estágios:**
  1. Coleta até `limit` candidatos por engine (mantendo o vetor único `shared_vector` compartilhado).
  2. **Garantia de representação inter-origem (soft quota):** se `len(engines) > 1` e `limit >= len(engines)`, para cada origem que tenha ao menos 1 resultado com `score >= 0.45 * global_top_score`, promove o melhor hit dessa origem para o pool prioritário (respeitando ordem por score).
  3. **Teto por sessão (`max_per_session`):** na seleção principal, cada par `(origin, session_id)` pode ocupar no máximo `max_per_session = 2` vagas (quando `limit >= 4`; `1` se `limit <= 3`). Se após essa passada restarem vagas até `limit`, preenche com os melhores resultados excedentes para nunca retornar menos que o disponível.

## 2. Highlighting Markdown Seguro (`core/models.py`)
- Tokenizar `text` em 3 tipos de segmento antes de aplicar o highlight:
  1. **URLs (`https?://[^\s)\]>]+`)**: retornadas intactas (nunca quebrar links Markdown).
  2. **Código inline (`` `[^`\n]+` ``)**: se o código inline contém algum termo buscado, envolve o bloco externo com `**` (ex.: `` **`qwen3-embedding:4b`** ``) sem injetar crases duplicadas dentro do bloco.
  3. **Texto normal**: mantém o comportamento atual (`**`termo`**`).

## 3. Extração de `project_label` no `AntigravityAdapter` (`harnesses/antigravity.py`)
- Ordem de prioridade ao inspecionar as primeiras 40 entradas do `transcript.jsonl`:
  1. Bloco `Active Workspaces:` / `Command Working Directory:` (diretório raiz do workspace).
  2. Mapeamento `[URI] -> [CorpusName]` (`path -> name`).
  3. Tool calls: priorizar chaves de diretório (`Cwd`, `DirectoryPath`, `SearchPath`) antes de chaves de arquivo (`TargetFile`, `AbsolutePath`, `Path`).
  4. Helper `_project_label_from_path(raw_path)`:
     - Se o caminho contém marcadores conhecidos de raiz de projetos (`Projetos-IA`, `projetos`, `Workspaces`, `repos`, `Desktop`), extrai o primeiro diretório imediatamente abaixo desse marcador (ex.: `.../Projetos-IA/nuxeo-2027/packages/.../HANDOFF.md` → `nuxeo-2027`).
     - Caso contrário, se o último segmento parece arquivo (possui extensão como `.md`, `.py`, `.json`, `.ts`, `.js`, `.sh`, `.toml`, `.yaml`, `.yml`, `.txt`, `.html`, `.css`), sobe para o diretório pai (ignorando subpastas genéricas como `docs`, `src`, `skill`, `skills`, `scripts`, `tests`).
- Migração de metadados no store `antigravity.db`: re-extrair `project_path`, `project_label` e `title` para sessões existentes cujo `project_label` atual contenha `.` (nome de arquivo) ou seja apenas os 8 chars do UUID, sem re-embedar chunks.
