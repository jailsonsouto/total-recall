"""
harnesses/codex.py — Adapter Multiplataforma para OpenAI Codex Desktop / CLI
============================================================================

Preserva todas as regras depuradas do `total-recall-codex`:
- Turn-based chunking (`task_started` -> `task_complete` / `turn_aborted` / EOF).
- Desambiguação de sessões retomadas (`_<resume_uuid>` no filename).
- Extração de `project_label` a partir de `cwd` funcionando tanto em POSIX (`/Users/...`)
  quanto em Windows 11 (`C:\\Users\\...`) via `basename_any_os`.
"""

import json
import os
from pathlib import Path
from typing import Optional

from ..core.config import CHUNK_OVERLAP_CHARS, MAX_CHUNK_CHARS
from ..core.database import Database
from ..core.models import Chunk, SessionInfo
from ..platform.paths import basename_any_os
from .base import (
    DiscoveredItem,
    compute_sha256,
    extract_graph_entities,
    flush_mtime_updates,
    load_known_files,
    parse_timestamp,
    split_text_chunks,
)

_SELECTIVE_MARKERS = {
    "decidimos", "decisão", "decisao", "escolhemos", "optamos", "vamos usar",
    "vamos fazer", "a melhor abordagem", "a abordagem correta",
    "o problema é", "o problema era", "root cause", "a causa",
    "não funciona", "nao funciona", "não funcionou", "nao funcionou",
    "falha", "erro", "bug", "issue", "plano", "precisamos", "temos que",
    "próximo passo", "proximo passo", "next step",
    "we decided", "we chose", "the issue is", "the problem is",
    "descartamos", "descartado", "não vamos usar", "nao vamos usar",
    "rejected", "instead of", "ao invés de", "ao inves de",
}


def _extract_text_parts(content_parts) -> str:
    if isinstance(content_parts, str):
        return content_parts.strip()
    if not isinstance(content_parts, list):
        return ""
    out: list[str] = []
    for part in content_parts:
        if isinstance(part, str) and part.strip():
            out.append(part)
        elif isinstance(part, dict):
            txt = part.get("text") or part.get("content")
            if isinstance(txt, str) and txt.strip():
                out.append(txt)
    return "\n".join(out).strip()


def _extract_response_item_message(payload: dict) -> tuple[str, str]:
    msg = payload.get("message")
    if isinstance(msg, dict):
        role = msg.get("role") or payload.get("role") or ""
        parts = msg.get("content", [])
    else:
        role = payload.get("role", "")
        parts = payload.get("content", [])
    return str(role), _extract_text_parts(parts)


class CodexAdapter:
    name = "codex"

    def __init__(self, sessions_root: Optional[Path] = None):
        env_root = os.getenv("TOTAL_RECALL_PRIME_CODEX_SESSIONS", "")
        codex_home = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex")))
        self.sessions_root = Path(sessions_root or env_root or (codex_home / "sessions"))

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
            try:
                st = jsonl_path.stat()
            except OSError:
                continue

            path_str = str(jsonl_path)
            file_size = st.st_size
            file_mtime = st.st_mtime
            prev = known.get(path_str)

            if prev is not None and prev[2] and prev[1] == file_size and prev[2] == file_mtime:
                items.append(DiscoveredItem(
                    path=jsonl_path,
                    file_hash=prev[0],
                    file_size=file_size,
                    file_mtime=file_mtime,
                    status="unchanged",
                ))
                continue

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

        session_meta = None
        for entry in entries:
            if entry.get("type") == "session_meta":
                session_meta = entry.get("payload", {})
                break
        if not session_meta:
            raise ValueError(f"Nenhum session_meta encontrado em: {path}")

        session_id = session_meta.get("id", "") or path.stem
        parent_session_id = None

        fn_stem = path.stem
        if "_" in fn_stem:
            candidate = fn_stem.split("_")[-1]
            if len(candidate) == 36 and candidate.count("-") == 4:
                parent_session_id = session_id
                session_id = candidate

        cwd = session_meta.get("cwd", "")
        project_label = basename_any_os(cwd) or "unknown"
        started_at = session_meta.get("timestamp")
        ended_at = None
        for entry in reversed(entries):
            ts = entry.get("payload", {}).get("timestamp") or entry.get("timestamp")
            if ts:
                ended_at = ts
                break

        turns: list[dict] = []
        current_msgs: list[dict] = []
        turn_start_ts: Optional[str] = None
        in_turn = False

        def _flush_turn() -> None:
            if not (in_turn and current_msgs):
                return
            u_parts = [f"[Usuário]: {m['content']}" for m in current_msgs if m["msg_type"] == "user"]
            a_parts = [f"[Codex]: {m['content']}" for m in current_msgs if m["msg_type"] == "assistant"]
            ag_parts = [f"[Agente]: {m['content']}" for m in current_msgs if m["msg_type"] == "agent"]
            ents = sorted({e for m in current_msgs for e in m["entities"]})

            if u_parts and a_parts:
                body_parts = u_parts + [""] + a_parts
                role = "exchange"
            elif u_parts:
                body_parts, role = u_parts, "user"
            elif a_parts:
                body_parts, role = a_parts, "assistant"
            elif ag_parts:
                body_parts, role = ag_parts, "agent"
            else:
                return

            full_content = "\n\n".join(body_parts).strip()
            if not full_content:
                return
            for piece in split_text_chunks(full_content, MAX_CHUNK_CHARS, CHUNK_OVERLAP_CHARS):
                turns.append({
                    "content": piece,
                    "role": role,
                    "timestamp": turn_start_ts,
                    "entities": ents,
                })

        for entry in entries:
            etype = entry.get("type", "")
            payload = entry.get("payload", {})
            ptype = payload.get("type", "")

            if etype == "event_msg" and ptype == "task_started":
                in_turn = True
                turn_start_ts = payload.get("timestamp")
                current_msgs = []
            elif etype == "event_msg" and ptype in ("task_complete", "turn_aborted"):
                _flush_turn()
                in_turn = False
                current_msgs = []
            elif in_turn:
                msg = None
                if etype == "response_item" and ptype == "message":
                    role, text = _extract_response_item_message(payload)
                    if text:
                        mtype = "user" if role == "user" else "assistant"
                        msg = {
                            "msg_type": mtype,
                            "content": text,
                            "timestamp": payload.get("timestamp") or entry.get("timestamp"),
                            "entities": extract_graph_entities(text),
                        }
                elif etype == "event_msg" and ptype == "agent_message":
                    text = payload.get("message", "") or payload.get("content", "")
                    if text and any(m in text.lower() for m in _SELECTIVE_MARKERS):
                        msg = {
                            "msg_type": "agent",
                            "content": text,
                            "timestamp": payload.get("timestamp"),
                            "entities": extract_graph_entities(text),
                        }
                elif etype == "event_msg" and ptype == "user_message":
                    text = payload.get("message", "") or payload.get("content", "")
                    if text:
                        msg = {
                            "msg_type": "user",
                            "content": text,
                            "timestamp": payload.get("timestamp"),
                            "entities": extract_graph_entities(text),
                        }
                if msg:
                    current_msgs.append(msg)

        _flush_turn()

        # Merge turnos consecutivos curtos (<200 chars) do mesmo role
        merged: list[dict] = []
        for t in turns:
            if merged and merged[-1]["role"] == t["role"] and len(merged[-1]["content"]) < 200:
                merged[-1]["content"] += "\n\n" + t["content"]
                merged[-1]["entities"] = sorted(set(merged[-1]["entities"] + t["entities"]))
                if t["timestamp"]:
                    merged[-1]["timestamp"] = t["timestamp"]
            else:
                merged.append(t.copy())

        user_messages = sum(1 for t in merged if t["role"] in ("user", "exchange"))
        asst_messages = sum(1 for t in merged if t["role"] in ("assistant", "agent", "exchange"))
        session_ts = parse_timestamp(started_at)

        chunks: list[Chunk] = []
        for idx, t in enumerate(merged):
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
            project_path=cwd,
            project_label=project_label,
            title=f"Codex — {project_label}",
            started_at=session_ts,
            ended_at=parse_timestamp(ended_at),
            user_messages=user_messages,
            asst_messages=asst_messages,
            file_path=str(path),
            file_size=path.stat().st_size,
            is_subagent=False,
            parent_session_id=parent_session_id,
        )
        return s_info, chunks
