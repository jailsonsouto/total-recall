# Total Recall Prime (v2.0)

Motor unificado e multiplataforma (**macOS**, **Linux**, **Windows 11**) de memória semântica + lexical para **Claude Code**, **OpenAI Codex** e **Google Antigravity**.

> **Isolamento Hermético:** esta versão opera em paralelo (`~/.total-recall-prime/`, binários `total-recall-prime` / `trp`), sem modificar os bancos ou binários legados (`total-recall`, `total-recall-codex`, `total-recall-antigravity`).

## Documentação de Engenharia
- [PRD — Requisitos do Produto](docs/prime/PRD.md)
- [SPECS — Arquitetura, Schema Canônico V2 e Matriz Cross-OS](docs/prime/SPECS.md)
- [EVALS — Relatório dos 4 Gates de Validação](docs/prime/EVALS.md)

## Comandos Principais

```bash
# Importar read-only os 3 bancos atuais (zero re-embed)
total-recall-prime import-legacy

# Status consolidado dos 3 stores + disco
total-recall-prime status

# Diagnóstico de integridade (chunks == fts == vec, zero órfãos)
total-recall-prime doctor

# Indexação incremental de todos os assistentes (< 500ms em fast-path)
total-recall-prime index --harness all

# Busca federada simultânea nos 3 assistentes (1 único embedding de query!)
total-recall-prime search "sqlite-vec WatchPaths" --source all --format table
total-recall-prime search "auditoria dano tres safras" --source claude-code --format pointers

# Exibir plano de automação nativa para macOS, Linux ou Windows 11
total-recall-prime service-plan --os-target windows
```
