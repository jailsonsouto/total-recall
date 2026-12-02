"""
harnesses/base.py — Contrato `HarnessAdapter` e utilitários compartilhados de parsing
=====================================================================================
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, Protocol

from ..core.database import Database
from ..core.models import Chunk, SessionInfo

_PATH_NOISE = {
    "OneDrive", "CloudStorage", "MEUS", "PROJETOS", "AGENTES", "IA", "CLAUDE",
    "src", "bin", "lib", "Users", "Library", "Gemini", "Antigravity", "Desktop",
    "COMPLETO", "EM", "PARA", "COM", "DE", "NA", "NO", "DA", "DO",
}

_ACRONYM_NOISE = {
    "OK", "NEU", "PT", "BR", "REPLY", "PARENT", "THE", "AND", "FOR", "NOT",
    "GET", "SET", "NEW", "USE", "HAS", "WAS", "ALL", "OFF", "TOP", "OUT",
    "PUT", "RUN", "LOG", "END", "ERR", "STD", "ENV", "VAR", "KEY", "VAL",
    "RAW", "USER",
}


@dataclass
class DiscoveredItem:
    path: Path
    file_hash: str
    file_size: int
    file_mtime: float
    status: str  # "new" | "changed" | "changed_nonmonotonic" | "unchanged"
    is_subagent: bool = False
    parent_session_id: Optional[str] = None
    project_hint: str = ""


class HarnessAdapter(Protocol):
    name: str

    def discover(
        self,
        db: Optional[Database] = None,
        include_subagents: bool = True,
    ) -> list[DiscoveredItem]: ...

    def parse_session(
        self,
        path: Path,
        item: Optional[DiscoveredItem] = None,
    ) -> tuple[SessionInfo, list[Chunk]]: ...


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(8192), b""):
            h.update(block)
    return h.hexdigest()


def parse_timestamp(ts: Optional[str]) -> Optional[datetime]:
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def extract_graph_entities(text: str) -> list[str]:
    """Extrai entidades técnicas para Graph Lite (backticks, ADRs, CamelCase, siglas)."""
    entities: set[str] = set()
    for bt in re.findall(r"`([^`\n]{2,60})`", text):
        clean = bt.strip()
        if clean and " " not in clean:
            entities.add(clean)
    entities.update(re.findall(r"(ADR[-\s]?\d+)", text))
    for cap in re.findall(r"\b([A-Z][a-zA-Z]{2,}[A-Z][a-zA-Z]*)\b", text):
        if cap not in _PATH_NOISE:
            entities.add(cap)
    for acr in re.findall(r"\b([A-Z]{2,4})\b", text):
        if acr not in _ACRONYM_NOISE:
            entities.add(acr)
    return sorted(entities)


def split_text_chunks(text: str, max_chars: int = 1500, overlap: int = 200) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = start + max_chars
        if end < len(text):
            last_break = text.rfind("\n\n", start, end)
            if last_break > start + max_chars // 3:
                end = last_break
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        start = end - overlap if end < len(text) else len(text)
    return chunks


def load_known_files(db: Optional[Database]) -> dict[str, tuple[str, int, float]]:
    known: dict[str, tuple[str, int, float]] = {}
    if db is not None:
        with db.connection() as conn:
            for row in conn.execute(
                "SELECT file_path, file_hash, file_size, file_mtime FROM sessions"
            ):
                known[row[0]] = (row[1] or "", row[2] or 0, row[3] or 0.0)
    return known


def flush_mtime_updates(db: Optional[Database], updates: list[tuple[float, str]]) -> None:
    if updates and db is not None and not db.read_only:
        with db.transaction() as conn:
            conn.executemany(
                "UPDATE sessions SET file_mtime = ? WHERE file_path = ?",
                updates,
            )
