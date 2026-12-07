# Spec — Qualidade de Retrieval, Formatação Markdown e Rótulos de Projeto

## Requisitos Verificáveis
1. **REQ-DIV-01:** Em `recall_cross(..., limit=8)` com 3 stores populados, nenhuma única sessão `(origin, session_id)` pode ocupar mais de `2` vagas quando existirem outras sessões relevantes disponíveis.
2. **REQ-DIV-02:** Em `recall_cross(..., limit=8)` com `--source all`, toda origem cujo melhor hit tenha `score >= 0.45 * top_score` deve aparecer ao menos 1 vez no resultado final.
3. **REQ-MD-01:** `highlight_text("Use `qwen3-embedding:4b` aqui", ["qwen3-embedding:4b"], mode="markdown")` DEVE retornar ``Use **`qwen3-embedding:4b`** aqui`` (zero ocorrências de `` `**` `` ou `` `** `` quebrado).
4. **REQ-MD-02:** `highlight_text("([4b](https://ollama.com/library/qwen3-embedding:4b))", ["qwen3-embedding:4b"], mode="markdown")` NÃO pode alterar a URL dentro do link Markdown.
5. **REQ-LBL-01:** `AntigravityAdapter` ao receber `TargetFile="/Users/criacao/Desktop/Projetos-IA/nuxeo-2027/packages/adobe-cc-connector/HANDOFF.md"` DEVE derivar `project_label == "nuxeo-2027"` (nunca `"HANDOFF.md"` ou `"SKILL.md"`).
6. **REQ-LBL-02:** Nenhuma sessão ativa no `antigravity.db` após o reparo de metadados deve ter `project_label` igual a `SKILL.md` ou `GUIA-USUARIO.md`.
