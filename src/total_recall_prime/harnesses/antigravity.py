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


_PROJECT_ROOT_MARKERS = {
    "projetos-ia", "projetos", "workspaces", "repos", "projects", "code",
}

_GENERIC_SUBDIRS = {
    "docs", "src", "lib", "app", "tests", "test", "scripts",
    "openspec", "changes", "specs", "packages", "skills", "skill",
    "logs", ".system_generated",
}

_FILE_EXTENSIONS = {
    ".md", ".py", ".json", ".jsonl", ".ts", ".tsx", ".js", ".jsx",
    ".sh", ".zsh", ".bash", ".toml", ".yaml", ".yml", ".txt",
    ".html", ".htm", ".css", ".scss", ".sql", ".xml", ".csv",
    ".log", ".plist", ".cfg", ".ini", ".env", ".lock", ".pdf",
    ".png", ".jpg", ".jpeg", ".svg", ".zip", ".tar", ".gz",
}

_INTERNAL_CONFIG_SEGMENTS = {".gemini", ".agents", ".claude", ".codex"}


def _looks_like_filename(segment: str) -> bool:
    if not segment or segment.startswith("."):
        return False
    lower = segment.lower()
    if any(lower.endswith(ext) for ext in _FILE_EXTENSIONS):
        return True
    # Detecta extensões genéricas de arquivo (ex.: .ai, .psd, .indd, .eps) sem confundir com versões (v2.0)
    return bool(re.search(r"\.[a-z][a-z0-9]{0,5}$", lower))


def _is_internal_config_path(raw_path: str) -> bool:
    norm = raw_path.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    return any(p in _INTERNAL_CONFIG_SEGMENTS for p in parts)


def _project_label_from_path(raw_path: str) -> str:
    """Deriva o nome do projeto/repositório a partir de um caminho POSIX ou Windows.

    Evita retornar nomes de arquivo (`SKILL.md`, `HANDOFF.md`, `GUIA-USUARIO.md`)
    ou subpastas genéricas (`docs`, `src`, `openspec`).
    """
    if not raw_path or not isinstance(raw_path, str):
        return ""
    cleaned = raw_path.strip().strip('"').strip("'").replace("\\", "/").rstrip("/")
    parts = [p for p in cleaned.split("/") if p and not re.fullmatch(r"[A-Za-z]:", p)]
    if not parts:
        return ""

    # 1. Marcador conhecido de diretório raiz de projetos (mais profundo primeiro)
    for idx in range(len(parts) - 2, -1, -1):
        if parts[idx].lower() in _PROJECT_ROOT_MARKERS:
            candidate = parts[idx + 1]
            if not _looks_like_filename(candidate):
                return candidate

    # 2. Remove segmento final se for nome de arquivo
    trimmed = list(parts)
    if trimmed and _looks_like_filename(trimmed[-1]):
        trimmed.pop()

    # 3. Remove subpastas genéricas no final enquanto houver diretório pai significativo
    while len(trimmed) > 1 and trimmed[-1].lower() in _GENERIC_SUBDIRS:
        trimmed.pop()

    if trimmed:
        return trimmed[-1]
    return basename_any_os(cleaned)


def _extract_workspace_metadata(entries: list[dict], session_id: str) -> tuple[str, str]:
    """Extrai (project_path, project_label) das primeiras entradas do transcript."""
    scan = entries[:60]

    # Prioridade 1: Active Workspaces / Command Working Directory
    for entry in scan:
        content = entry.get("content", "")
        if not isinstance(content, str) or not content:
            continue
        m_active = re.search(
            r"(?:Active Workspaces:\s*\n\s*-\s*|Command Working Directory:\s*)((?:[A-Za-z]:[/\\]|/)[^\s\r\n]+)",
            content,
        )
        if m_active:
            p = m_active.group(1).strip().strip('"').strip("'")
            lbl = _project_label_from_path(p)
            if lbl:
                return p, lbl

    # Prioridade 2: Mapeamento explícito [URI] -> [CorpusName] (sem casar setas soltas em prosa)
    for entry in scan:
        content = entry.get("content", "")
        if not isinstance(content, str) or not content:
            continue
        m_ws = re.search(
            r"\[((?:[A-Za-z]:[/\\]|/)[^\s\]]+)\]\s*->\s*\[([A-Za-z][A-Za-z0-9._-]{1,63})\]",
            content,
        )
        if m_ws:
            p = m_ws.group(1).strip()
            corpus = m_ws.group(2).strip()
            lbl = _project_label_from_path(p) if _looks_like_filename(corpus) else _project_label_from_path(corpus)
            if lbl:
                return p, lbl

    # Prioridade 3 & 4: tool_calls — primeiro diretórios, depois arquivos;
    # priorizando sempre caminhos fora de ~/.gemini, ~/.agents, ~/.claude, ~/.codex.
    dir_keys = ("Cwd", "DirectoryPath", "SearchPath")
    file_keys = ("TargetFile", "AbsolutePath", "Path")

    fallback_dir: Optional[tuple[str, str]] = None
    fallback_file: Optional[tuple[str, str]] = None
    first_external_file: Optional[tuple[str, str]] = None

    for entry in scan:
        tcs = entry.get("tool_calls")
        if not isinstance(tcs, list):
            continue
        for tc in tcs:
            args = tc.get("args", {}) if isinstance(tc, dict) else {}
            if not isinstance(args, dict):
                continue
            for k in dir_keys:
                val = args.get(k, "")
                if isinstance(val, str) and is_absolute_any_os(val):
                    clean_v = val.strip().strip('"').strip("'")
                    lbl = _project_label_from_path(clean_v)
                    if not lbl:
                        continue
                    if not _is_internal_config_path(clean_v):
                        return clean_v, lbl
                    if fallback_dir is None:
                        fallback_dir = (clean_v, lbl)
            for k in file_keys:
                val = args.get(k, "")
                if isinstance(val, str) and is_absolute_any_os(val):
                    clean_v = val.strip().strip('"').strip("'")
                    lbl = _project_label_from_path(clean_v)
                    if not lbl:
                        continue
                    if not _is_internal_config_path(clean_v):
                        if first_external_file is None:
                            first_external_file = (clean_v, lbl)
                    elif fallback_file is None:
                        fallback_file = (clean_v, lbl)

    if first_external_file:
        return first_external_file
    if fallback_dir:
        return fallback_dir
    if fallback_file:
        return fallback_file
    return "", session_id[:8]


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

        project_path, project_label = _extract_workspace_metadata(entries, session_id)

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
