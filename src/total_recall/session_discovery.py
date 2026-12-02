"""
session_discovery.py — Descobre e rastreia sessões JSONL
========================================================

Escaneia ~/.claude/projects/ recursivamente, detecta arquivos
novos ou alterados via SHA-256 hash.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config import SESSIONS_ROOT
from .database import Database

# Subagentes disparados por estas skills são majoritariamente eco de busca/
# síntese (comandos e resultados brutos ecoados) — ruído de auto-contaminação
# já documentado em APRENDIZADOS.md. Excluídos da indexação de subagentes.
_NOISE_ATTRIBUTION_SKILLS = {"recall"}


@dataclass
class DiscoveredFile:
    """Um arquivo JSONL descoberto."""
    path: Path
    file_hash: str
    file_size: int
    is_subagent: bool
    parent_session_id: Optional[str]
    status: str  # 'new', 'changed', 'changed_nonmonotonic', 'unchanged'
    project_dir: str
    file_mtime: float = 0.0


class SessionDiscovery:
    """Descobre sessões JSONL e detecta mudanças via fast-path (size, mtime) + SHA-256."""

    def __init__(self, sessions_root: Optional[Path] = None,
                 db: Optional[Database] = None,
                 include_subagents: bool = False):
        self.sessions_root = sessions_root or SESSIONS_ROOT
        self.db = db
        self.include_subagents = include_subagents

    def discover(self) -> list[DiscoveredFile]:
        """Escaneia todos os projetos e retorna lista de arquivos."""
        if not self.sessions_root.exists():
            return []

        known: dict[str, tuple[str, int, float]] = {}
        if self.db:
            with self.db.connection() as conn:
                for row in conn.execute(
                    "SELECT file_path, file_hash, file_size, file_mtime FROM sessions"
                ):
                    known[row[0]] = (row[1], row[2] or 0, row[3] or 0.0)

        files = []
        mtime_refresh: list[tuple[float, str]] = []

        for jsonl_path in sorted(self.sessions_root.rglob("*.jsonl")):
            # Ignora logs internos de workflows (não são transcripts de conversa)
            if jsonl_path.name == "journal.jsonl":
                continue

            is_subagent = "subagent" in str(jsonl_path)

            if is_subagent and not self.include_subagents:
                continue

            try:
                st = jsonl_path.stat()
            except OSError:
                continue

            file_size = st.st_size
            file_mtime = st.st_mtime
            path_str = str(jsonl_path)
            parent_sid = self._detect_parent_session(jsonl_path)
            project_dir = self._get_project_dir(jsonl_path)

            prev = known.get(path_str)
            if prev is not None and prev[2] and prev[1] == file_size and prev[2] == file_mtime:
                # Fast-path: tamanho e mtime idênticos ao banco — pula SHA-256 e scan
                files.append(DiscoveredFile(
                    path=jsonl_path,
                    file_hash=prev[0],
                    file_size=file_size,
                    file_mtime=file_mtime,
                    is_subagent=is_subagent,
                    parent_session_id=parent_sid,
                    status="unchanged",
                    project_dir=project_dir,
                ))
                continue

            if is_subagent:
                file_hash, is_noise = self._scan_subagent_file(jsonl_path)
                if is_noise:
                    continue
            else:
                file_hash = self._compute_file_hash(jsonl_path)

            if prev is None:
                status = "new"
            elif prev[0] == file_hash:
                status = "unchanged"
                mtime_refresh.append((file_mtime, path_str))
            elif file_size > prev[1]:
                status = "changed"
            else:
                status = "changed_nonmonotonic"

            files.append(DiscoveredFile(
                path=jsonl_path,
                file_hash=file_hash,
                file_size=file_size,
                file_mtime=file_mtime,
                is_subagent=is_subagent,
                parent_session_id=parent_sid,
                status=status,
                project_dir=project_dir,
            ))

        if mtime_refresh and self.db and not self.db.read_only:
            with self.db.transaction() as conn:
                conn.executemany(
                    "UPDATE sessions SET file_mtime = ? WHERE file_path = ?",
                    mtime_refresh,
                )

        return files

    def get_changed_files(self) -> list[DiscoveredFile]:
        """Retorna apenas arquivos novos ou alterados."""
        return [f for f in self.discover()
                if f.status in ("new", "changed", "changed_nonmonotonic")]

    def _compute_file_hash(self, path: Path) -> str:
        """SHA-256 do conteúdo do arquivo."""
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(8192), b""):
                h.update(block)
        return h.hexdigest()

    def _scan_subagent_file(self, path: Path) -> tuple[str, bool]:
        """Calcula hash e detecta ruído de atribuição numa única passada.

        Retorna (file_hash, is_noise). is_noise=True se qualquer entrada do
        arquivo tiver attributionSkill em _NOISE_ATTRIBUTION_SKILLS.
        """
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

    def _get_project_dir(self, path: Path) -> str:
        """Extrai o diretório de projeto relativo à raiz."""
        try:
            rel = path.relative_to(self.sessions_root)
            return str(rel.parts[0]) if rel.parts else ""
        except ValueError:
            return ""

    def _detect_parent_session(self, path: Path) -> Optional[str]:
        """Para subagents: extrai session_id do diretório pai."""
        parts = path.parts
        for i, p in enumerate(parts):
            if p == "subagents" and i > 0:
                return parts[i - 1]
        return None

    def _check_status(self, file_path: str, file_hash: str, file_size: int) -> str:
        """Verifica se o arquivo é novo, alterado ou inalterado.

        Distingue 'changed' (cresceu — elegível para append-only) de
        'changed_nonmonotonic' (encolheu ou mesmo tamanho com hash diferente —
        exige reindexação completa da sessão).
        """
        if not self.db:
            return "new"

        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT file_hash, file_size FROM sessions WHERE file_path = ?",
                [file_path],
            ).fetchone()

            if not row:
                return "new"
            if row[0] == file_hash:
                return "unchanged"
            # Hash mudou: verificar se crescimento é monotônico
            stored_size = row[1] or 0
            if file_size > stored_size:
                return "changed"
            return "changed_nonmonotonic"
