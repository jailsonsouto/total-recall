"""
harnesses/antigravity.py — Adapter Multiplataforma para Google Antigravity IDE / 2.0
====================================================================================

Preserva e aprimora todas as regras depuradas do `total-recall-antigravity`:
- Varre múltiplos diretórios (`~/.gemini/antigravity/brain` e `~/.gemini/antigravity-ide/brain`),
  com deduplicação por `session_id` priorizando o diretório mais novo.
- Filtra estritamente `USER_INPUT` e `PLANNER_RESPONSE` (sem inflar com `TOOL_RESULT`).
- Extrai metadados de workspace funcionando tanto em POSIX (`/Users/...`) quanto em
  Windows 11 (`C:\\Users\\...` / `C:/Users/...`) via `is_absolute_any_os` + `basename_any_os`.
"""

import json
import os
import re
from pathlib import Path
from typing import Optional

from ..core.config import CHUNK_OVERLAP_CHARS, MAX_CHUNK_CHARS
from ..core.database import Database
from ..core.models import Chunk, SessionInfo
from ..platform.paths import basename_any_os, is_absolute_any_os
from .base import (
    DiscoveredItem,
    compute_sha256,
    extract_graph_entities,
    flush_mtime_updates,
    load_known_files,
    parse_timestamp,
    split_text_chunks,
)


def _clean_user_input(content: str) -> str:
    if not content or not isinstance(content, str):
        return ""
    c_str = content.strip()
    if c_str.startswith("The USER performed the following action:") or c_str.startswith("The USER changed setting"):
        return ""

    m_req = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", content, re.DOTALL)
    if m_req:
        req_text = m_req.group(1).strip()
        if req_text:
            return req_text

    for tag in (
        "ADDITIONAL_METADATA", "USER_SETTINGS_CHANGE", "SYSTEM_MESSAGE",
        "conversation_transcript", "artifacts", "skills", "knowledge_items",
        "identity", "context",
    ):
        content = re.sub(rf"<{tag}>.*?</{tag}>", "", content, flags=re.DOTALL)
    content = re.sub(r"<RULE\[.*?\]>.*?</RULE>", "", content, flags=re.DOTALL)
    cleaned = content.strip()
    if cleaned.startswith("The USER performed the following action:") or cleaned.startswith("The USER changed setting"):
        return ""
    return cleaned


def _extract_tool_summary(tool_calls: list) -> str:
    if not tool_calls or not isinstance(tool_calls, list):
        return ""
    parts: list[str] = []
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        name = tc.get("name", "")
        args = tc.get("args", {})
        if not isinstance(args, dict):
            continue
        cmd = args.get("CommandLine") or args.get("command")
        desc = args.get("Description") or args.get("toolSummary")
        target = args.get("TargetFile") or args.get("AbsolutePath") or args.get("DirectoryPath") or args.get("Path")

        call_parts = []
        if name:
            call_parts.append(f"[{name}]")
        if desc:
            call_parts.append(str(desc).strip('"')[:150])
        if cmd:
            call_parts.append(f"`{str(cmd).strip('\"')[:150]}`")
        elif target:
            call_parts.append(f"`{str(target).strip('\"')[:120]}`")
        if call_parts:
            parts.append(" ".join(call_parts))
    return "\n".join(parts[:5])


class AntigravityAdapter:
    name = "antigravity"

    def __init__(self, session_roots: Optional[list[Path]] = None):
        env_roots = os.getenv("TOTAL_RECALL_PRIME_ANTIGRAVITY_SESSIONS", "")
        if session_roots is not None:
            self.session_roots = list(session_roots)
        elif env_roots:
            self.session_roots = [Path(p) for p in env_roots.split(os.pathsep) if p.strip()]
        else:
            self.session_roots = [
                Path.home() / ".gemini" / "antigravity" / "brain",
                Path.home() / ".gemini" / "antigravity-ide" / "brain",
            ]

    @staticmethod
    def _extract_session_id(file_path: Path) -> str:
        parts = file_path.parts
        if ".system_generated" in parts:
            idx = parts.index(".system_generated")
            return parts[idx - 1]
        return file_path.parent.name

    def discover(
        self,
        db: Optional[Database] = None,
        include_subagents: bool = True,
    ) -> list[DiscoveredItem]:
        roots = [r for r in self.session_roots if r.exists()]
        if not roots:
            return []

        known = load_known_files(db)
        jsonl_files: list[Path] = []
        for root in roots:
            found = sorted(root.glob("*/.system_generated/logs/transcript.jsonl"))
            if not found:
                found = sorted(root.glob("**/*transcript*.jsonl"))
            jsonl_files.extend(found)

        items: list[DiscoveredItem] = []
        seen_ids: set[str] = set()
        mtime_updates: list[tuple[float, str]] = []

        for file_path in jsonl_files:
            sid = self._extract_session_id(file_path)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)

            try:
                st = file_path.stat()
            except OSError:
                continue

            path_str = str(file_path)
            file_size = st.st_size
            file_mtime = st.st_mtime
            prev = known.get(path_str)

            if prev is not None and prev[2] and prev[1] == file_size and prev[2] == file_mtime:
                items.append(DiscoveredItem(
                    path=file_path,
                    file_hash=prev[0],
                    file_size=file_size,
                    file_mtime=file_mtime,
                    status="unchanged",
                ))
                continue

            file_hash = compute_sha256(file_path)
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
                path=file_path,
                file_hash=file_hash,
                file_size=file_size,
                file_mtime=file_mtime,
                status=status,
            ))

        flush_mtime_updates(db, mtime_updates)
        return items

    def parse_session(
        self,
        path: Path,
        item: Optional[DiscoveredItem] = None,
    ) -> tuple[SessionInfo, list[Chunk]]:
        entries: list[dict] = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

        if not entries:
            raise ValueError(f"Arquivo vazio ou inválido: {path}")

        session_id = self._extract_session_id(path)
        started_at = None
        ended_at = None
        project_path = ""
        project_label = ""

        for entry in entries:
            ts = entry.get("created_at") or entry.get("timestamp")
            if ts and not started_at:
                started_at = ts
            if ts:
                ended_at = ts

        for entry in entries[:35]:
            content = entry.get("content", "")
            if isinstance(content, str):
                # Suporta POSIX (/Users/...) e Windows (C:\Users\... ou C:/Users/...)
                m_ws = re.search(r"((?:[A-Za-z]:[/\\]|/)[^\s\]]+)\s*->\s*([^\s\]]+)", content)
                if m_ws:
                    project_path = m_ws.group(1).strip()
                    project_label = basename_any_os(m_ws.group(2).strip())
                    break
            tcs = entry.get("tool_calls")
            if isinstance(tcs, list):
                for tc in tcs:
                    args = tc.get("args", {}) if isinstance(tc, dict) else {}
                    if isinstance(args, dict):
                        for k in ("DirectoryPath", "Cwd", "SearchPath", "TargetFile", "Path"):
                            val = args.get(k, "")
                            if isinstance(val, str) and is_absolute_any_os(val):
                                clean_v = val.strip().strip('"').strip("'")
                                project_path = clean_v
                                project_label = basename_any_os(clean_v)
                                break
                    if project_label:
                        break
            if project_label:
                break

        if not project_label:
            project_label = session_id[:8]

        turns: list[dict] = []
        current_user_msg: Optional[str] = None
        current_asst_msgs: list[str] = []
        turn_ts = started_at

        def _flush_turn() -> None:
            nonlocal current_user_msg, current_asst_msgs
            parts = []
            ents: list[str] = []
            if current_user_msg:
                parts.append(f"[Usuário]: {current_user_msg}")
                ents.extend(extract_graph_entities(current_user_msg))
            if current_asst_msgs:
                asst_body = "\n\n".join(current_asst_msgs)
                parts.append(f"[Antigravity]: {asst_body}")
                ents.extend(extract_graph_entities(asst_body))
            if not parts:
                return

            role = "exchange" if (current_user_msg and current_asst_msgs) else ("user" if current_user_msg else "assistant")
            full_text = "\n\n".join(parts)
            uniq_ents = sorted(set(ents))
            for piece in split_text_chunks(full_text, MAX_CHUNK_CHARS, CHUNK_OVERLAP_CHARS):
                turns.append({
                    "content": piece,
                    "role": role,
                    "timestamp": turn_ts,
                    "entities": uniq_ents,
                })
            current_user_msg = None
            current_asst_msgs = []

        for entry in entries:
            msg_type = entry.get("type", "")
            content = entry.get("content", "")
            tool_calls = entry.get("tool_calls", [])
            created_at = entry.get("created_at") or entry.get("timestamp")

            if msg_type == "USER_INPUT":
                _flush_turn()
                turn_ts = created_at or turn_ts
                clean_text = _clean_user_input(content) if isinstance(content, str) else ""
                if clean_text:
                    current_user_msg = clean_text
            elif msg_type == "PLANNER_RESPONSE":
                turn_ts = created_at or turn_ts
                if content and isinstance(content, str):
                    clean_model = re.sub(r"<thought>.*?</thought>", "", content, flags=re.DOTALL).strip()
                    if clean_model:
                        current_asst_msgs.append(clean_model)
                if tool_calls:
                    tc_summary = _extract_tool_summary(tool_calls)
                    if tc_summary:
                        current_asst_msgs.append(tc_summary)

        _flush_turn()

        user_messages = sum(1 for t in turns if t["role"] in ("user", "exchange"))
        asst_messages = sum(1 for t in turns if t["role"] in ("assistant", "agent", "exchange"))
        session_ts = parse_timestamp(started_at)

        chunks: list[Chunk] = []
        for idx, t in enumerate(turns):
            ts = parse_timestamp(t["timestamp"]) or session_ts
            chunks.append(Chunk(
                id=None,
                session_id=session_id,
                role=t["role"],
                content=t["content"],
                timestamp=ts,
                chunk_index=idx,
                metadata={"entities": t["entities"]} if t["entities"] else {},
            ))

        s_info = SessionInfo(
            session_id=session_id,
            harness=self.name,
            project_path=project_path,
            project_label=project_label,
            title=f"Antigravity — {project_label}",
            started_at=session_ts,
            ended_at=parse_timestamp(ended_at),
            user_messages=user_messages,
            asst_messages=asst_messages,
            file_path=str(path),
            file_size=path.stat().st_size,
            is_subagent=False,
            parent_session_id=None,
        )
        return s_info, chunks
