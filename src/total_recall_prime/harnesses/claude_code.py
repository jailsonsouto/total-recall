"""
harnesses/claude_code.py — Adapter Multiplataforma para Claude Code CLI
=======================================================================

Preserva todas as regras depuradas do `total-recall`:
- Ignora `journal.jsonl` de workflows, preservando `agent-*.jsonl`.
- Filtra ruído de auto-contaminação (`attributionSkill == "recall"`).
- `isSidechain` respeitado em subagentes dedicados.
- Duas passadas: exchanges (pergunta + resposta) + blocos seletivos (`thinking` / `tool_result`).
- Deriva `project_label` de slugs macOS (`-Users-...`), Linux (`-home-...`) e Windows (`C--Users-...`).
"""

import hashlib
import json
import os
from pathlib import Path
from typing import Optional

from ..core.config import CHUNK_OVERLAP_CHARS, MAX_CHUNK_CHARS
from ..core.database import Database
from ..core.models import Chunk, SessionInfo
from ..platform.paths import derive_claude_project_label
from .base import (
    DiscoveredItem,
    compute_sha256,
    extract_graph_entities,
    flush_mtime_updates,
    load_known_files,
    parse_timestamp,
    split_text_chunks,
)

_NOISE_ATTRIBUTION_SKILLS = {"recall", "recall-prime"}

_SELECTIVE_MARKERS = {
    "decidimos", "decisao", "decisão", "adr", "trade-off", "tradeoff",
    "escolhemos", "optamos", "vs", "ao invés de",
    "descartamos", "abandonamos", "não funciona", "nao funciona",
    "não funcionou", "nao funcionou", "tentei", "tentamos",
    "não resolveu", "nao resolveu", "falhou", "revertemos",
    "decidimos não", "decidimos nao", "o problema não era", "o problema nao era",
    "na verdade", "descobrimos que", "afinal",
    "o usuário quer", "o usuario quer", "o usuário pediu", "o usuario pediu",
    "preciso", "o plano é", "a estratégia", "arquitetura", "architecture",
    "o problema é", "o bug", "a causa", "root cause",
    "schema", "create table", "migração", "migracao",
    "custo zero", "latência local", "on-premise",
}


def _has_selective_markers(text: str) -> bool:
    lower = text.lower()
    return any(m in lower for m in _SELECTIVE_MARKERS)


def _extract_relevant_section(text: str, window: int = 1500) -> str:
    lower = text.lower()
    for m in _SELECTIVE_MARKERS:
        idx = lower.find(m)
        if idx >= 0:
            start = max(0, idx - window // 2)
            end = min(len(text), idx + window // 2)
            sec = text[start:end].strip()
            return ("..." if start > 0 else "") + sec + ("..." if end < len(text) else "")
    return text[:window]


def _extract_text(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts = [
        b.get("text", "").strip()
        for b in content
        if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip()
    ]
    return "\n\n".join(parts)


def _extract_selective_blocks(content) -> list[tuple[str, str]]:
    if not isinstance(content, list):
        return []
    out: list[tuple[str, str]] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type", "")
        if btype == "thinking":
            text = block.get("thinking", "").strip()
            if text and _has_selective_markers(text):
                if len(text) > MAX_CHUNK_CHARS * 2:
                    text = _extract_relevant_section(text)
                if text:
                    out.append(("thinking", text))
        elif btype == "tool_result":
            raw = block.get("content", "")
            if isinstance(raw, list):
                raw = "\n".join(b.get("text", "") for b in raw if isinstance(b, dict))
            text = str(raw).strip()
            if text and _has_selective_markers(text):
                if len(text) > MAX_CHUNK_CHARS * 2:
                    text = _extract_relevant_section(text)
                if text:
                    out.append(("tool_context", text))
    return out


class ClaudeCodeAdapter:
    name = "claude-code"

    def __init__(self, sessions_root: Optional[Path] = None):
        env_root = os.getenv("TOTAL_RECALL_PRIME_CLAUDE_SESSIONS", "")
        self.sessions_root = Path(sessions_root or env_root or (Path.home() / ".claude" / "projects"))

    @staticmethod
    def _scan_subagent(path: Path) -> tuple[str, bool]:
        h = hashlib.sha256()
        is_noise = False
        with open(path, "rb") as f:
            for raw_line in f:
                h.update(raw_line)
                if is_noise:
                    continue
                try:
                    entry = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if entry.get("attributionSkill") in _NOISE_ATTRIBUTION_SKILLS:
                    is_noise = True
        return h.hexdigest(), is_noise

    @staticmethod
    def _detect_parent_session(path: Path) -> Optional[str]:
        parts = path.parts
        for i, p in enumerate(parts):
            if p == "subagents" and i > 0:
                return parts[i - 1]
        return None

    def discover(
        self,
        db: Optional[Database] = None,
        include_subagents: bool = True,
    ) -> list[DiscoveredItem]:
        if not self.sessions_root.exists():
            return []

        known = load_known_files(db)
        items: list[DiscoveredItem] = []
        mtime_updates: list[tuple[float, str]] = []

        for jsonl_path in sorted(self.sessions_root.rglob("*.jsonl")):
            if jsonl_path.name == "journal.jsonl":
                continue

            is_subagent = "subagent" in str(jsonl_path)
            if is_subagent and not include_subagents:
                continue

            try:
                st = jsonl_path.stat()
            except OSError:
                continue

            path_str = str(jsonl_path)
            file_size = st.st_size
            file_mtime = st.st_mtime
            parent_sid = self._detect_parent_session(jsonl_path)
            rel_parts = jsonl_path.relative_to(self.sessions_root).parts
            proj_dir = rel_parts[0] if rel_parts else ""

            prev = known.get(path_str)
            if prev is not None and prev[2] and prev[1] == file_size and prev[2] == file_mtime:
                items.append(DiscoveredItem(
                    path=jsonl_path,
                    file_hash=prev[0],
                    file_size=file_size,
                    file_mtime=file_mtime,
                    status="unchanged",
                    is_subagent=is_subagent,
                    parent_session_id=parent_sid,
                    project_hint=proj_dir,
                ))
                continue

            if is_subagent:
                file_hash, is_noise = self._scan_subagent(jsonl_path)
                if is_noise:
                    continue
            else:
                file_hash = compute_sha256(jsonl_path)

            if prev is None:
                status = "new"
            elif prev[0] == file_hash:
                status = "unchanged"
                mtime_updates.append((file_mtime, path_str))
            elif file_size > prev[1]:
                status = "changed"
            else:
                status = "changed_nonmonotonic"

            items.append(DiscoveredItem(
                path=jsonl_path,
                file_hash=file_hash,
                file_size=file_size,
                file_mtime=file_mtime,
                status=status,
                is_subagent=is_subagent,
                parent_session_id=parent_sid,
                project_hint=proj_dir,
            ))

        flush_mtime_updates(db, mtime_updates)
        return items

    def parse_session(
        self,
        path: Path,
        item: Optional[DiscoveredItem] = None,
    ) -> tuple[SessionInfo, list[Chunk]]:
        entries: list[dict] = []
        line_map: dict[str, int] = {}
        is_subagent_file = "subagent" in str(path)

        with open(path, encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    uid = entry.get("uuid")
                    if uid:
                        line_map[uid] = line_num
                    entries.append(entry)
                except json.JSONDecodeError:
                    continue

        session_id = ""
        title = ""
        started_at = None
        ended_at = None
        user_count = 0
        asst_count = 0
        attr_agent = None
        attr_skill = None

        for e in entries:
            etype = e.get("type", "")
            countable = is_subagent_file or not e.get("isSidechain")
            if etype == "system" and not session_id:
                session_id = e.get("sessionId", "")
                started_at = parse_timestamp(e.get("timestamp"))
            if etype == "custom-title" and not title:
                title = e.get("title", "")
            if etype == "user" and countable:
                user_count += 1
            if etype == "assistant" and countable:
                asst_count += 1
            if not attr_agent and e.get("attributionAgent"):
                attr_agent = e["attributionAgent"]
            if not attr_skill and e.get("attributionSkill"):
                attr_skill = e["attributionSkill"]
            ts = parse_timestamp(e.get("timestamp"))
            if ts:
                ended_at = ts

        proj_dir = item.project_hint if (item and item.project_hint) else path.parent.name
        proj_label = derive_claude_project_label(proj_dir)

        if not session_id:
            session_id = path.stem
        # Evita colisão de session_id entre subagentes que herdam sessionId do pai no evento system
        if is_subagent_file and path.stem != session_id:
            parent_hint = self._detect_parent_session(path)
            if parent_hint and session_id == parent_hint:
                session_id = f"{parent_hint[:8]}-{path.stem}"

        if not title:
            if is_subagent_file and attr_agent:
                title = f"Subagent {attr_agent}" + (f" ({attr_skill})" if attr_skill else "")
            else:
                title = f"Sessão {session_id[:8]}"

        messages = [
            e for e in entries
            if e.get("type") in ("user", "assistant")
            and (is_subagent_file or not e.get("isSidechain", False))
        ]
        messages.sort(key=lambda x: x.get("timestamp", ""))

        # Passada 1: Exchanges
        by_uuid = {e.get("uuid"): e for e in messages if e.get("uuid")}
        paired: list[tuple[Optional[dict], Optional[dict]]] = []
        used: set = set()

        for msg in messages:
            if msg.get("type") != "assistant":
                continue
            pu = msg.get("parentUuid")
            if pu and pu in by_uuid:
                parent = by_uuid[pu]
                if parent.get("type") == "user" and parent.get("uuid") not in used:
                    paired.append((parent, msg))
                    used.add(parent.get("uuid"))
                    used.add(msg.get("uuid"))

        for msg in messages:
            uid = msg.get("uuid")
            if uid not in used:
                if msg.get("type") == "user":
                    paired.append((msg, None))
                elif msg.get("type") == "assistant":
                    paired.append((None, msg))

        paired.sort(key=lambda pair: (pair[0] or pair[1] or {}).get("timestamp", ""))

        chunks: list[Chunk] = []
        for ex_idx, (u_entry, a_entry) in enumerate(paired):
            u_text = _extract_text(u_entry.get("message", {}).get("content", "")) if u_entry else ""
            a_text = _extract_text(a_entry.get("message", {}).get("content", [])) if a_entry else ""
            ts = parse_timestamp((u_entry or a_entry or {}).get("timestamp"))
            l_start = line_map.get(u_entry.get("uuid")) if (u_entry and u_entry.get("uuid")) else None
            l_end = line_map.get(a_entry.get("uuid")) if (a_entry and a_entry.get("uuid")) else None

            parts = []
            if u_text:
                parts.append(f"[Usuário]: {u_text}")
            if a_text:
                parts.append(f"[Claude]: {a_text}")
            full_text = "\n\n".join(parts)
            if not full_text.strip():
                continue

            role = "exchange" if (u_text and a_text) else ("user" if u_text else "assistant")
            for ci, piece in enumerate(split_text_chunks(full_text, MAX_CHUNK_CHARS, CHUNK_OVERLAP_CHARS)):
                ents = extract_graph_entities(piece)
                meta = {"exchange_idx": ex_idx, "sub_chunk": ci}
                if ents:
                    meta["entities"] = ents
                chunks.append(Chunk(
                    id=None,
                    session_id=session_id,
                    role=role,
                    content=piece,
                    timestamp=ts,
                    chunk_index=len(chunks),
                    line_start=l_start,
                    line_end=l_end,
                    metadata=meta,
                ))

        # Passada 2: Blocos seletivos (thinking / tool_result)
        for entry in (e for e in messages if e.get("type") == "assistant"):
            raw_content = entry.get("message", {}).get("content", [])
            ts = parse_timestamp(entry.get("timestamp"))
            l_num = line_map.get(entry.get("uuid")) if entry.get("uuid") else None
            for role_suffix, text in _extract_selective_blocks(raw_content):
                for ci, piece in enumerate(split_text_chunks(text, MAX_CHUNK_CHARS, CHUNK_OVERLAP_CHARS)):
                    ents = extract_graph_entities(piece)
                    meta = {"source": role_suffix, "sub_chunk": ci}
                    if ents:
                        meta["entities"] = ents
                    chunks.append(Chunk(
                        id=None,
                        session_id=session_id,
                        role=role_suffix,
                        content=piece,
                        timestamp=ts,
                        chunk_index=len(chunks),
                        line_start=l_num,
                        line_end=l_num,
                        metadata=meta,
                    ))

        s_info = SessionInfo(
            session_id=session_id,
            harness=self.name,
            project_path=proj_dir,
            project_label=proj_label,
            title=title,
            started_at=started_at,
            ended_at=ended_at,
            user_messages=user_count,
            asst_messages=asst_count,
            file_path=str(path),
            file_size=path.stat().st_size,
            is_subagent=is_subagent_file,
            parent_session_id=self._detect_parent_session(path),
        )
        return s_info, chunks
