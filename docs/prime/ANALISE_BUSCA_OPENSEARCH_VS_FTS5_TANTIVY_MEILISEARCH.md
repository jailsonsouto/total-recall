# Análise de Viabilidade — Evolução do Motor de Busca do Total Recall Prime

> **Data:** 02/12/2026  
> **Origem:** Comparação levantada após migrar o conector Adobe CC ↔ Nuxeo DAM 2025 para o motor OpenSearch 1.3 nativo do Nuxeo.  
> **Alvo:** `total-recall-prime` v2.0 (Python 3.10+, multiplataforma macOS / Linux / Windows 11, arquitetura atual: SQLite FTS5 + `sqlite-vec` + `rapidfuzz` + `ollama`).  
> **Docs relacionados no repo:** `docs/LACUNA-LEXICA-E-FUZZY-MATCHING.md`, `docs/UPGRADE-FUZZY-FUTURO-V2.md`, `docs/GANCHO_MEILISEARCH_2026-04-14.md`.

---

## 1. Pergunta Central e Veredito Executivo

**Pergunta:** *OpenSearch 1.3 (Apache Lucene) pode ajudar a melhorar o Total Recall Prime?*

**Veredito direto:** **Não vale a pena colocar OpenSearch 1.3 no `total-recall-prime` local.**

- **Por que não OpenSearch 1.3?**
  1. **Peso desproporcional para uso pessoal/local:** exige JVM Java dedicada consumindo **2 GB a 4 GB de RAM** continuamente, daemon separado para gerenciar em macOS, Linux e Windows 11, duplicação de dados fora do SQLite e risco de dessincronização (`chunks == fts == vec` deixaria de ser atômico).
  2. **Versão 1.3 é legada (EOL):** no Nuxeo 2025 ela faz sentido apenas porque já vem empacotada e gerenciada dentro da VM Linux do servidor DAM. Para qualquer projeto novo, nunca se adotaria 1.3 (seria 2.x/3.x).
  3. **Alternativas mais leves entregam os mesmos 4 recursos sem daemon Java:** no ecossistema Python multiplataforma do `total-recall-prime`, dá para entregar *stemming* PT-BR, tolerância a typos, sinônimos, *highlight* avançado e facetas rápidas **mantendo zero daemon** (evoluindo SQLite FTS5 + Snowball PT-BR + `rapidfuzz` + `sqlite-vec`, ou embarcando **Tantivy** via `tantivy-py`).
- **Quando OpenSearch (2.x/3.x) passaria a fazer sentido?**
  - Apenas se o Total Recall Prime evoluir no futuro para um **servidor central compartilhado por toda a equipe** (multi-usuário, milhões de documentos, ACLs por usuário e dashboards analíticos).

---

## 2. Matriz Comparativa dos Motores Candidatos

| Critério | SQLite FTS5 Tunado + `rapidfuzz` + `sqlite-vec` (Atual Evoluído) | **Tantivy (`tantivy-py`)** (Lucene-like em Rust embarcado) | **Meilisearch** (Binário Rust local) | **OpenSearch 1.3** (JVM / Lucene) |
| :--- | :--- | :--- | :--- | :--- |
| **Daemon externo?** | Não (100% embarcado) | Não (100% embarcado via wheel Python) | Sim (processo HTTP local) | Sim (JVM pesada) |
| **RAM em repouso** | ~20–80 MB | ~50–150 MB | ~200–600 MB | **2 GB – 4 GB** |
| **Multiplataforma (Mac/Linux/Win11)** | Excelente (nativo) | Excelente (wheels prontos) | Bom (binário + serviço por SO) | Difícil (Java + serviço/Docker) |
| **Stemming PT-BR nativo** | Via coluna auxiliar normalizada (`snowballstemmer` PT) | **Nativo** (tokenizer/stemmer `Portuguese`) | Parcial (foco em prefixo/typo) | **Nativo** (`brazilian` analyzer) |
| **Fuzzy / Typos (`AUTO`)** | Via `rapidfuzz` (já no `pyproject.toml`) + embeddings | **Nativo** (`FuzzyTermQuery` Levenshtein 1–2) | **Nativo** (melhor UX out-of-the-box) | **Nativo** (`fuzziness: AUTO`) |
| **Sinônimos configuráveis** | Expansão de query em Python (YAML/JSON, zero reindex) | Expansão de query em Python | **Nativo** via settings | **Nativo** (`synonym_graph`) |
| **Highlight avançado** | `snippet()` / `highlight()` nativos do FTS5 | **Nativo** (`SnippetGenerator`) | **Nativo** (`_formatted`) | **Nativo** (unified/fvh) |
| **Facetas (projeto, ferramenta, período)** | SQL `GROUP BY` em índices B-Tree (`< 15 ms`) | **Nativo** (`Facet` collector) | **Nativo** (`facets`) | **Nativo** (`aggregations`) |
| **Atomicidade com `sqlite-vec`** | **Total** (mesma transação SQLite) | Índice separado (sincronizar no `index`) | Índice separado (HTTP sync) | Índice separado (HTTP sync) |

---

## 3. Estudo de Viabilidade dos 4 Recursos Desejados no `total-recall-prime`

### 3.1. Stemming Nativo de Português (`corrigir` / `corrigindo` / `correção`)

**Problema atual:** o tokenizer `porter unicode61` do SQLite FTS5 faz *stemming* apenas para **inglês** (`running` → `run`), mas não reduz flexões de português.

- **Opção A — Evolução dentro do próprio SQLite FTS5 (Custo baixo, risco zero):**
  - Trocar o tokenizer da tabela FTS5 para `unicode61 remove_diacritics 2` (remove acentos de forma completa em PT-BR: `correcao` == `correção`) com `prefix='2 3'`.
  - Adicionar uma coluna auxiliar indexada no FTS5 (`content_stem`) preenchida no momento da indexação usando **`snowballstemmer`** (biblioteca Python pura, ~100 KB, algoritmo *Snowball Portuguese/RSLP* — mesmo radical usado por Lucene/OpenSearch).
  - Na busca, a query passa pelo mesmo stemmer PT-BR e consulta `content` (peso maior, match exato) + `content_stem` (peso menor, match por radical) usando `bm25(chunks_fts, ...)`.
  - **Viabilidade:** **Alta (1–2 dias de trabalho)**. Mantém 1 único arquivo `.db`, funciona em macOS/Linux/Windows 11 sem compilação C.

- **Opção B — Índice lexical embarcado em Rust (`tantivy-py`):**
  - O Tantivy já vem com stemmer `Portuguese` compilado em Rust e entrega performance equivalente ao Lucene sem JVM.
  - **Viabilidade:** **Média (3–5 dias)**. Requer manter um diretório de índice Tantivy paralelo ao SQLite e adaptar `doctor` e `index`.

### 3.2. Tolerância a Erros de Digitação (`fuzzy AUTO`)

- **Na arquitetura atual (SQLite + `rapidfuzz` + `sqlite-vec`):**
  - O `pyproject.toml` do `total-recall-prime` **já inclui `rapidfuzz>=3.0`**.
  - **Estratégia prática (similar ao `fuzziness: AUTO` do OpenSearch):**
    1. Manter um dicionário/vocabulário leve dos termos frequentes + nomes de projetos/entidades/arquivos já indexados (ou tabela `fts5vocab` virtual nativa do SQLite!).
    2. Quando um termo da busca do usuário retornar poucos ou zero hits exatos no FTS5, aplicar `rapidfuzz.process.extract` (distância de edição 1 para termos de 4–5 letras, distância 2 para termos ≥ 6 letras — exatamente a regra do `AUTO` do OpenSearch) e expandir automaticamente a query FTS5 com os candidatos mais próximos.
    3. Em paralelo, a camada vetorial (`sqlite-vec`) + fusão **RRF** já absorve erros semânticos e ortográficos leves.
  - **Viabilidade:** **Alta (1–2 dias)** sem adicionar nenhuma dependência nova.

### 3.3. Sinônimos Configuráveis

- **Como fazer de forma superior e sem reindexar:**
  - Criar um arquivo editável pelo usuário em `~/.total-recall-prime/synonyms.yaml` (ou `.json`), por exemplo:
    ```yaml
    groups:
      - [nuxeo, dam, acervo, packshot]
      - [antigravity, agy]
      - [bug, erro, falha, excecao, crash]
      - [illustrator, ai, ilst]
    ```
  - Na hora da busca (*query-time expansion*), expandir cada termo para `(termo OR sinonimo1 OR sinonimo2)` no FTS5, aplicando peso maior ao termo original digitado pelo usuário.
  - **Vantagem:** alterar um sinônimo funciona **instantaneamente** na próxima busca, sem precisar reindexar gigabytes de conversas.
  - **Viabilidade:** **Muito alta (< 1 dia)**.

### 3.4. Highlight Avançado e Facetas/Agregações Rápidas (Projeto, Ferramenta, Período)

- **Highlight avançado:**
  - O SQLite FTS5 já possui nativamente `snippet(chunks_fts, col, '«', '»', '…', 24)` e `highlight(...)`.
  - Combinado com um pós-processador leve em Python para destacar também termos expandidos por sinônimos/fuzzy (com cores ANSI no terminal ou `**negrito**` em Markdown/JSON), entrega UX de nível OpenSearch/Meilisearch.
- **Facetas/agregações rápidas (por projeto, ferramenta/harness, período):**
  - Para o volume do `total-recall-prime` (dezenas/centenas de milhares de chunks em SQLite local), consultas agregadas sobre o conjunto filtrado rodam em **5–20 ms** com índices B-Tree compostos em `(source_harness, project, created_at)`:
    - Faceta **Ferramenta (`source`):** `claude-code (142) · codex (58) · antigravity (91)`
    - Faceta **Projeto:** `nuxeo-2027 (84) · total-recall-prime (63) · ...`
    - Faceta **Período:** `últimos 7 dias (19) · últimos 30 dias (72) · anteriores (200)`
  - Pode ser exposto direto na CLI (`trp search "nuxeo" --facets` e filtros `--project`, `--since 30d`, `--source`).
  - **Viabilidade:** **Muito alta (1–2 dias)**.

---

## 4. Recomendação de Roadmap (Pragmática)

| Fase | Escopo | Esforço | Ganho | Impacto Operacional |
| :--- | :--- | :---: | :---: | :--- |
| **Fase 1 (Recomendada agora)** | **SQLite FTS5 Turbinado:** `remove_diacritics 2` + `snowballstemmer` PT-BR (coluna `content_stem`) + `synonyms.yaml` + `fuzzy AUTO` via `fts5vocab` + `rapidfuzz` + `--facets` SQL (projeto/ferramenta/período) + highlight melhorado. | 3–5 dias | **~90% do ganho do OpenSearch** | **Zero daemon**, mantém 100% do isolamento multiplataforma e atomicidade SQLite. |
| **Fase 2 (Opcional / se o volume passar de ~1M chunks)** | Avaliar **`tantivy-py`** como engine lexical embarcada (substituindo apenas o FTS5 mantendo `sqlite-vec` para vetores). | 4–6 dias | Stemmer PT-BR + Fuzzy + Facetas nativos em Rust | Sem daemon, mas adiciona um índice secundário no disco para sincronizar. |
| **Fase 3 (Apenas se virar servidor de equipe)** | **OpenSearch 2.x/3.x** (nunca 1.3) ou **Meilisearch** em servidor dedicado. | 1–2 semanas | Multi-usuário + ACLs + escala de milhões | Exige servidor/container dedicado. |

---

## 5. Critérios de Sucesso para Validar a Fase 1 (Evals Sugeridos)

Quando decidir implementar a Fase 1 no `total-recall-prime`, vale validar com uma mini-suite de Evals:
1. **PT-BR Stemming & Acento:** buscar `correcao` ou `corrigindo` deve retornar chunks contendo `"corrigir"` / `"correção"` no top-5.
2. **Typo (`fuzzy AUTO`):** buscar `ilustrator` ou `nuxoe` deve retornar os mesmos documentos relevantes que `illustrator` / `nuxeo`.
3. **Sinônimos:** buscar `agy` com `synonyms.yaml` ativo deve encontrar sessões mencionando `antigravity`.
4. **Facetas + Latência:** `trp search "nuxeo" --facets` deve retornar contagens exatas por `source`, `project` e `period` em `< 150 ms` no fast-path lexical.
