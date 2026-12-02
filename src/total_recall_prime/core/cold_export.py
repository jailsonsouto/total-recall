"""core/cold_export.py — Exportação Markdown de sessões indexadas."""

from pathlib import Path
from typing import Optional

from .config import EXPORTS_PATH, HARNESSES, store_db_path
from .database import Database


def export_session_markdown(
    session_prefix: str,
    harness: Optional[str] = None,
    output_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Path:
    targets = [harness] if harness and harness != "all" else list(HARNESSES)

    found_row = None
    found_chunks = []
    found_harness = None

    for h in targets:
        db_p = store_db_path(h, data_dir=data_dir)
        if not db_p.exists():
            continue
        db = Database(db_p, read_only=True)
        with db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id LIKE ? LIMIT 1",
                [session_prefix + "%"],
            ).fetchone()
            if row:
                found_row = row
                found_harness = h
                found_chunks = conn.execute(
                    "SELECT role, content, timestamp, chunk_index FROM chunks WHERE session_id = ? ORDER BY chunk_index",
                    [row["session_id"]],
                ).fetchall()
                break

    if not found_row:
        raise ValueError(f"Sessão '{session_prefix}' não encontrada nos stores selecionados.")

    sid = found_row["session_id"]
    out = Path(output_path) if output_path else (EXPORTS_PATH / f"{found_harness}_{sid[:8]}.md")
    out.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        f"# Exportação de Sessão — [{found_harness.upper()}] `{sid}`",
        f"- **Projeto:** {found_row['project_label'] or found_row['project_path']}",
        f"- **Título:** {found_row['title'] or sid[:8]}",
        f"- **Início:** {found_row['started_at'] or 'N/A'}",
        f"- **Fim:** {found_row['ended_at'] or 'N/A'}",
        f"- **Chunks:** {len(found_chunks)}",
        "\n---\n",
    ]

    for ch in found_chunks:
        lines.append(f"## Chunk #{ch['chunk_index']} ({ch['role']}) — {ch['timestamp'] or ''}\n")
        lines.append(ch["content"])
        lines.append("\n---\n")

    out.write_text("\n".join(lines), encoding="utf-8")
    return out
