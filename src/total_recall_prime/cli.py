"""
cli.py — CLI Unificada Multiplataforma do Total Recall Prime (`total-recall-prime` / `trp`)
===========================================================================================

100% isolada dos 3 sistemas legados (`~/.total-recall-prime/`).
Comandos:
  - status              Painel consolidado dos 3 stores + disco + Ollama
  - import-legacy       Importa read-only os 3 bancos legados preservando 100% dos embeddings
  - index               Indexação incremental ou --full (--harness claude-code|codex|antigravity|all)
  - search              Busca híbrida local ou federada (--source ..., --format rich|table|pointers|context|json)
  - backfill-embeddings Gera vetores pendentes em lote com progresso
  - doctor              Auditoria de integridade (chunks == fts == vec, zero órfãos) + --fix
  - sessions            Lista sessões por harness/projeto
  - export              Exporta conversa completa para Markdown
  - backup              Snapshot .zip seguro via SQLite Backup API
  - service-plan        Exibe configuração de automação nativa para macOS, Linux ou Windows 11
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import click

from .core.backup import backup_prime_stores
from .core.cold_export import export_session_markdown
from .core.config import (
    CLIPS_PATH,
    DATA_DIR,
    EXPORTS_PATH,
    HARNESSES,
    INDEX_SUBAGENTS,
    LEGACY_DB_PATHS,
    OLLAMA_EMBED_MODEL,
    EMBEDDING_DIMENSIONS,
    STORES_DIR,
    store_db_path,
)
from .core.database import Database
from .core.embeddings import get_embedding_provider
from .core.indexer import Indexer
from .core.migrate import import_legacy_store
from .core.models import (
    age_label,
    expansion_label,
    extract_query_terms,
    highlight_text,
    origin_label,
    preview_window,
)
from .core.recall_engine import RecallEngine, recall_cross
from .core.vector_store import SQLiteVectorStore
from .harnesses import get_adapter
from .platform.automation import automation_plan
from .platform.paths import configure_utf8_stdio, current_os, default_backup_destination


def _resolve_harnesses(target: str) -> list[str]:
    if target == "all":
        return list(HARNESSES)
    parts = [p.strip() for p in target.split(",") if p.strip()]
    for p in parts:
        if p not in HARNESSES:
            raise click.BadParameter(f"Fonte inválida: {p!r}. Use {HARNESSES} ou 'all'.")
    return parts


def _save_clip(query: str, content: str, output_arg: str) -> Path:
    CLIPS_PATH.mkdir(parents=True, exist_ok=True)
    if output_arg == "-auto-":
        slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")[:45] or "recall"
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        path = CLIPS_PATH / f"{stamp}_{slug}.md"
    else:
        path = Path(output_arg)
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@click.group()
def main():
    """Total Recall Prime v2.0 — Memória Unificada Multiplataforma (Claude Code + Codex + Antigravity)."""
    configure_utf8_stdio()


@main.command()
def init():
    """Inicializa diretórios e stores vazios em ~/.total-recall-prime/ (sem tocar nos bancos legados)."""
    STORES_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_PATH.mkdir(parents=True, exist_ok=True)
    EXPORTS_PATH.mkdir(parents=True, exist_ok=True)
    for h in HARNESSES:
        db = Database(store_db_path(h), read_only=False)
        click.echo(f"  [OK] Store inicializado: {db.db_path}")
    click.secho(f"\nTotal Recall Prime pronto em {DATA_DIR}", fg="green")


@main.command("import-legacy")
@click.option("--harness", "-H", default="all", help="claude-code | codex | antigravity | all")
def import_legacy(harness: str):
    """Importa read-only os bancos atuais para ~/.total-recall-prime/stores/ (zero re-embed)."""
    targets = _resolve_harnesses(harness)
    STORES_DIR.mkdir(parents=True, exist_ok=True)
    click.secho("Importando bancos legados em modo ESTRITAMENTE read-only...", bold=True)
    for h in targets:
        src = LEGACY_DB_PATHS[h]
        click.echo(f"  • [{h}] lendo {src} ...")
        res = import_legacy_store(h)
        if res["status"] == "ok":
            click.secho(
                f"    ✓ {res['sessions']} sessões | {res['chunks']} chunks | "
                f"{res['vectors']} vetores | {res['cache']} cache ({res['elapsed_sec']}s)",
                fg="green",
            )
        else:
            click.secho(f"    ! Fonte ausente: {res['source']}", fg="yellow")


@main.command()
@click.option("--harness", "-H", default="all", help="claude-code | codex | antigravity | all")
@click.option("--full", is_flag=True, help="Reindexação completa a partir dos JSONLs")
@click.option("--no-subagents", is_flag=True, help="Ignora sessões de subagentes")
def index(harness: str, full: bool, no_subagents: bool):
    """Indexa incrementalmente sessões novas/alteradas."""
    targets = _resolve_harnesses(harness)
    include_sub = (not no_subagents) and INDEX_SUBAGENTS
    provider = get_embedding_provider(verify_online=True)
    if provider is None:
        click.secho("  [!] Ollama indisponível — indexando em modo FTS5-only (rode backfill depois).", fg="yellow", err=True)

    for h in targets:
        db = Database(store_db_path(h), read_only=False)
        vs = SQLiteVectorStore(db, provider, origin=h)
        adapter = get_adapter(h)
        indexer = Indexer(db, vs, provider, adapter, include_subagents=include_sub)
        rep = indexer.index(
            full=full,
            progress=lambda p, _h=h: click.echo(
                f"    [{_h}] {p['file']}: {p['status']} ({p.get('chunks', 0)} chunks)", err=True
            ) if p.get("status") != "unchanged" else None,
        )
        click.echo(
            f"  [{h}] escaneados={rep['files_scanned']} | indexados={rep['files_indexed']} | "
            f"ignorados={rep['files_skipped']} | chunks_novos={rep['chunks_created']} | erros={len(rep['errors'])}"
        )


@main.command()
@click.argument("query")
@click.option("--limit", "-n", default=5, help="Número de resultados")
@click.option("--session", "-s", default=None, help="Filtrar por prefixo de session ID")
@click.option(
    "--source",
    default="all",
    help="claude-code | codex | antigravity | all | lista separada por vírgula",
)
@click.option(
    "--format", "-f", "fmt",
    type=click.Choice(["rich", "table", "pointers", "context", "json"]),
    default="table",
    help="Formato de saída (default: table com barra ░▒█)",
)
@click.option("--clip", is_flag=True, help="Salva resultado em ~/.total-recall-prime/clips/")
@click.option("--output", "-o", default=None, help="Caminho de saída do clipping (ou -auto-)")
def search(
    query: str,
    limit: int,
    session: Optional[str],
    source: str,
    fmt: str,
    clip: bool,
    output: Optional[str],
):
    """Busca semântica + lexical em um ou mais assistentes."""
    targets = _resolve_harnesses(source)
    provider = get_embedding_provider(verify_online=False)

    engines: dict[str, RecallEngine] = {}
    for h in targets:
        db_p = store_db_path(h)
        if not db_p.exists():
            continue
        db = Database(db_p, read_only=True)
        vs = SQLiteVectorStore(db, provider, origin=h)
        engines[h] = RecallEngine(db, vs)

    if not engines:
        click.secho("Nenhum store inicializado/encontrado. Rode `total-recall-prime import-legacy` ou `index`.", fg="yellow", err=True)
        sys.exit(1)

    if len(engines) == 1:
        only_origin, only_eng = next(iter(engines.items()))
        ctx = only_eng.recall(query, limit=limit, session_id=session)
        for r in ctx.results:
            r.origin = only_origin
    else:
        ctx = recall_cross(query, engines, limit=limit, session_id=session, embed_provider=provider)

    out_target = output or ("-auto-" if clip else None)

    if fmt == "table":
        click.echo(ctx.format_table(use_color=sys.stdout.isatty()))
    elif fmt == "context":
        click.echo(ctx.format_for_context())
    elif fmt == "pointers":
        click.echo(ctx.format_pointers())
    elif fmt == "json":
        payload = {
            "query": ctx.query,
            "sessions_searched": ctx.sessions_searched,
            "total_chunks": ctx.total_chunks,
            "query_info": ctx.query_info,
            "results": [r.to_dict() for r in ctx.results],
        }
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_rich(ctx)

    if out_target:
        saved = _save_clip(query, ctx.format_for_context(), out_target)
        click.echo(f"\n  Clipping salvo em: {saved}", err=True)


def _print_rich(ctx) -> None:
    if not ctx.results:
        click.echo(f"Nenhum resultado encontrado para: \"{ctx.query}\"")
        return
    click.echo(f"Resultados para: \"{ctx.query}\" ({len(ctx.results)} encontrados)\n")
    expansions = ctx.query_info.get("expansions", [])
    if expansions:
        exp_str = "; ".join(f"{expansion_label(e['type'])}: {e['original']} → {', '.join(e['expanded'][:3])}" for e in expansions)
        click.echo(f"  Expansões: {exp_str}\n")

    use_color = sys.stdout.isatty()
    q_terms = extract_query_terms(ctx.query)
    h_terms = ctx.collect_highlight_terms()
    for i, r in enumerate(ctx.results, 1):
        filled = min(10, max(0, round(r.score * 10)))
        bar = "▓" * filled + "░" * (10 - filled)
        ts = r.timestamp.strftime("%d/%m/%Y %H:%M") if r.timestamp else "?"
        srcs = " + ".join(s.upper() for s in r.sources) if r.sources else "?"
        click.echo(f"  [{i}] {bar} {r.score:.2f} | {origin_label(r.origin)} {r.project_label} — {r.session_title}")
        click.echo(f"      Sessão {r.session_id[:8]} | {ts} ({age_label(r.timestamp)}) | {srcs}")
        prev = preview_window(r.content, q_terms, h_terms, width=300)
        if use_color and h_terms:
            prev = highlight_text(prev, h_terms, mode="ansi")
        click.echo(f"      {prev}\n")


@main.command("backfill-embeddings")
@click.option("--harness", "-H", default="all", help="claude-code | codex | antigravity | all")
def backfill_embeddings(harness: str):
    """Completa embeddings pendentes (`has_embedding=0`) em lote."""
    targets = _resolve_harnesses(harness)
    provider = get_embedding_provider(verify_online=True)
    if provider is None:
        click.secho("Ollama indisponível — impossível executar backfill agora.", fg="red", err=True)
        sys.exit(1)

    for h in targets:
        db_p = store_db_path(h)
        if not db_p.exists():
            continue
        db = Database(db_p, read_only=False)
        vs = SQLiteVectorStore(db, provider, origin=h)
        indexer = Indexer(db, vs, provider, get_adapter(h))
        res = indexer.backfill_embeddings(
            progress=lambda d, t, _h=h: click.echo(f"  [{_h}] {d}/{t} processados...", err=True)
        )
        click.echo(
            f"  [{h}] verificados={res['chunks_checked']} | corrigidos={res['chunks_fixed']} | falhas={res['chunks_failed']}"
        )


@main.command()
def status():
    """Exibe status consolidado de todos os stores do Total Recall Prime."""
    click.secho(f"Total Recall Prime v2.0 — Status ({current_os()})", bold=True)
    click.echo(f"  Diretório de dados: {DATA_DIR}")
    click.echo(f"  Modelo configurado: {OLLAMA_EMBED_MODEL} ({EMBEDDING_DIMENSIONS} dims)\n")

    total_sess = 0
    total_chunks = 0
    total_emb = 0

    for h in HARNESSES:
        db_p = store_db_path(h)
        adapter = get_adapter(h)
        disk_count = len(adapter.discover(db=None, include_subagents=INDEX_SUBAGENTS))
        if not db_p.exists():
            click.echo(f"  • [{h:11s}] store ainda não criado | JSONLs no disco: {disk_count}")
            continue
        size_mb = db_p.stat().st_size / (1024 * 1024)
        db = Database(db_p, read_only=True)
        with db.connection() as conn:
            s_cnt = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            c_cnt = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            e_cnt = conn.execute("SELECT SUM(CASE WHEN has_embedding=1 THEN 1 ELSE 0 END) FROM chunks").fetchone()[0] or 0
            cache_cnt = conn.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0]
        total_sess += s_cnt
        total_chunks += c_cnt
        total_emb += e_cnt
        pct = (100.0 * e_cnt / c_cnt) if c_cnt else 100.0
        click.echo(
            f"  • [{h:11s}] {size_mb:7.2f} MB | sessões={s_cnt:4d} (disco={disk_count:3d}) | "
            f"chunks={c_cnt:6d} | emb={e_cnt:6d} ({pct:6.2f}%) | cache={cache_cnt}"
        )

    click.echo(f"\n  TOTAL: {total_sess} sessões | {total_chunks} chunks ({total_emb} com embedding)")


@main.command()
@click.option("--fix", is_flag=True, help="Remove órfãos FTS/VEC automaticamente se encontrados")
def doctor(fix: bool):
    """Audita saúde do Ollama, sincronia `chunks == fts == vec` e integridade multiplataforma."""
    click.secho("Total Recall Prime — Doctor\n", bold=True)
    all_ok = True

    provider = get_embedding_provider(verify_online=True)
    if provider:
        click.secho(f"  [OK] Embedding provider ativo: {provider.model_name} ({provider.dimensions()}d)", fg="green")
    else:
        click.secho("  [!!] Embedding provider offline (Ollama inacessível)", fg="yellow")
        all_ok = False

    for h in HARNESSES:
        db_p = store_db_path(h)
        if not db_p.exists():
            click.echo(f"  [--] Store [{h}]: ainda não inicializado ({db_p})")
            continue
        db = Database(db_p, read_only=not fix)
        if fix:
            vs = SQLiteVectorStore(db, provider, origin=h)
            rep = Indexer(db, vs, provider, get_adapter(h)).repair_integrity()
            if rep["orphans_fts_removed"] or rep["orphans_vec_removed"]:
                click.echo(
                    f"  [FIX] [{h}] removidos fts={rep['orphans_fts_removed']}, vec={rep['orphans_vec_removed']}"
                )
        with db.connection() as conn:
            c = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            he = conn.execute("SELECT SUM(CASE WHEN has_embedding=1 THEN 1 ELSE 0 END) FROM chunks").fetchone()[0] or 0
            f = conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
            v = conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0]
            of = conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE rowid NOT IN (SELECT id FROM chunks)").fetchone()[0]
            ov = conn.execute("SELECT COUNT(*) FROM chunks_vec WHERE rowid NOT IN (SELECT id FROM chunks)").fetchone()[0]
            trg = conn.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='trg_chunks_after_delete'").fetchone()

        store_ok = (of == 0 and ov == 0 and c == f and he == v and trg is not None)
        if not store_ok:
            all_ok = False
        icon = "OK" if store_ok else "!!"
        color = "green" if store_ok else "red"
        click.secho(
            f"  [{icon}] Store [{h:11s}]: chunks={c}, emb={he}, fts={f} (orph={of}), vec={v} (orph={ov}), trigger={'ON' if trg else 'OFF'}",
            fg=color,
        )

    if not all_ok:
        sys.exit(1)


@main.command()
@click.option("--harness", "-H", default="all", help="claude-code | codex | antigravity | all")
@click.option("--project", "-p", default=None, help="Filtrar por substring do projeto")
@click.option("--limit", "-n", default=30, help="Máximo de sessões listadas por store")
def sessions(harness: str, project: Optional[str], limit: int):
    """Lista sessões indexadas."""
    for h in _resolve_harnesses(harness):
        db_p = store_db_path(h)
        if not db_p.exists():
            continue
        db = Database(db_p, read_only=True)
        with db.connection() as conn:
            rows = conn.execute(
                "SELECT session_id, project_label, title, started_at, user_messages, asst_messages "
                "FROM sessions ORDER BY started_at DESC LIMIT ?",
                [limit * 3 if project else limit],
            ).fetchall()
        shown = 0
        for r in rows:
            lbl = r["project_label"] or h
            if project and project.lower() not in lbl.lower():
                continue
            dt = (r["started_at"] or "")[:16].replace("T", " ")
            click.echo(
                f"  [{h:11s}] {r['session_id'][:8]} | {dt:16s} | {lbl:22s} | "
                f"{r['user_messages']}u/{r['asst_messages']}a | {r['title'] or ''}"
            )
            shown += 1
            if shown >= limit:
                break


@main.command()
@click.argument("session_prefix")
@click.option("--harness", "-H", default="all", help="claude-code | codex | antigravity | all")
@click.option("--output", "-o", default=None, help="Arquivo Markdown de destino")
def export(session_prefix: str, harness: str, output: Optional[str]):
    """Exporta todos os chunks de uma sessão para Markdown."""
    out = export_session_markdown(
        session_prefix,
        harness=harness,
        output_path=Path(output) if output else None,
    )
    click.secho(f"Sessão exportada em: {out}", fg="green")


@main.command()
@click.option("--output", "-o", default=None, help="Diretório destino do .zip")
@click.option("--keep", default=0, type=int, help="Manter apenas os N backups mais recentes (0 = todos)")
def backup(output: Optional[str], keep: int):
    """Cria backup .zip atômico dos stores do Prime via SQLite Backup API."""
    dest = Path(output) if output else default_backup_destination()
    summary = backup_prime_stores(dest_root=dest, keep=keep)
    if not summary.zip_path:
        click.secho("Nenhum store encontrado para backup.", fg="yellow")
        return
    mb = summary.zip_path.stat().st_size / (1024 * 1024)
    click.secho(f"Backup concluído: {summary.zip_path} ({mb:.2f} MB)", fg="green")


@main.command("service-plan")
@click.option("--os-target", type=click.Choice(["macos", "linux", "windows"]), default=None)
def service_plan(os_target: Optional[str]):
    """Exibe a configuração nativa de hooks e scheduler para macOS, Linux ou Windows 11."""
    plan = automation_plan(os_name=os_target)
    click.echo(json.dumps(plan, ensure_ascii=False, indent=2))
