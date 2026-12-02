"""
platform/paths.py — Utilitários multiplataforma (macOS, Linux, Windows 11)
==========================================================================

Resolve diferenças reais entre sistemas operacionais:
1. Stdout/Stderr UTF-8 no Windows 11 (evita UnicodeEncodeError com ░▒█ e emojis em cp1252).
2. SQLite Read-Only URI RFC 3986 (file:///C:/Users/... no Windows vs file:///Users/... no POSIX).
3. Detecção de caminhos absolutos cross-OS (POSIX /..., Windows C:\\... ou C:/..., UNC \\\\...).
4. Extração agnóstica de project_label (slugs do Claude Code em Win/Mac/Linux e paths C:\\ ou /).
"""

import os
import platform
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional

_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[/\\]")


def current_os() -> str:
    """Retorna 'macos', 'windows' ou 'linux'."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "macos"
    if sys_name == "windows":
        return "windows"
    return "linux"


def configure_utf8_stdio() -> None:
    """Garante UTF-8 em stdout/stderr (crítico no Windows 11 onde o default é cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                encoding = getattr(stream, "encoding", "") or ""
                if encoding.lower().replace("-", "") != "utf8":
                    reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def sqlite_ro_uri(db_path: Path) -> str:
    """Constrói URI RFC 3986 válida para sqlite3.connect(..., uri=True) em modo read-only.

    No Windows, `f"file:{db_path}?mode=ro"` gera `file:C:\\Users\\...` (inválido com espaços
    ou barras invertidas). `Path.resolve().as_uri()` gera `file:///C:/Users/...` no Windows
    e `file:///Users/...` em macOS/Linux.
    """
    return f"{db_path.resolve().as_uri()}?mode=ro"


def sqlite_ro_uri_for_pure_path(raw_path: str, is_windows: bool = False) -> str:
    """Auxiliar puro (testável em qualquer SO) para validar geração de URI SQLite read-only."""
    if is_windows or _WIN_DRIVE_RE.match(raw_path):
        wp = PureWindowsPath(raw_path)
        return f"{wp.as_uri()}?mode=ro"
    pp = PurePosixPath(raw_path)
    return f"{pp.as_uri()}?mode=ro"


def is_absolute_any_os(raw: str) -> bool:
    """Retorna True se `raw` for caminho absoluto POSIX (/...), Windows (C:\\... / C:/...) ou UNC."""
    if not raw or not isinstance(raw, str):
        return False
    clean = raw.strip().strip('"').strip("'")
    if clean.startswith("/") or clean.startswith("\\\\"):
        return True
    return bool(_WIN_DRIVE_RE.match(clean))


def basename_any_os(raw: str) -> str:
    """Extrai o último segmento de um caminho Windows ou POSIX independentemente do SO atual."""
    if not raw:
        return ""
    clean = raw.strip().strip('"').strip("'").rstrip("/\\")
    if not clean:
        return ""
    parts = [p for p in re.split(r"[/\\]+", clean) if p and not re.fullmatch(r"[A-Za-z]:", p)]
    return parts[-1] if parts else ""


def derive_claude_project_label(project_dir: str) -> str:
    """Converte slug de pasta do Claude Code em label legível em macOS, Linux e Windows.

    Exemplos:
      macOS:   '-Users-criacao-Desktop-Projetos-IA-total-recall' -> 'IA/total-recall' (ou últimos 2)
      Linux:   '-home-user-workspace-meu-app'                    -> 'meu/app'
      Windows: 'C--Users-criacao-Desktop-total-recall'           -> 'total/recall'
    """
    if not project_dir:
        return "unknown"
    raw_parts = [p for p in project_dir.split("-") if p]
    # Remove prefixo de letra de drive do Windows (ex.: 'C' em 'C--Users-...')
    if raw_parts and len(raw_parts[0]) == 1 and raw_parts[0].isalpha():
        raw_parts = raw_parts[1:]
    parts = [p for p in raw_parts if p not in ("Users", "home")]
    if len(parts) >= 2:
        return "/".join(parts[-2:])
    if len(parts) == 1:
        return parts[0][:30]
    return project_dir[:30]


def pythonw_executable(python_exe: Optional[Path] = None) -> Path:
    """No Windows, prefere pythonw.exe para tarefas agendadas em background (sem janela preta)."""
    exe = Path(python_exe or sys.executable)
    if exe.name.lower() == "python.exe":
        candidate = exe.with_name("pythonw.exe")
        if candidate.exists():
            return candidate
    return exe


def default_backup_destination(home: Optional[Path] = None, os_name: Optional[str] = None) -> Path:
    """Resolve pasta padrão de backup respeitando convenções de macOS, Windows 11 e Linux."""
    home = home or Path.home()
    os_name = os_name or current_os()

    if os_name == "macos":
        desktop = home / "Desktop"
        if desktop.is_dir():
            return desktop
    elif os_name == "windows":
        for drive in ("G:\\Meu Drive", "G:\\My Drive"):
            p = Path(drive)
            if p.exists():
                return p
        onedrive = os.getenv("OneDrive")
        if onedrive and Path(onedrive).is_dir():
            return Path(onedrive) / "Backups"
        desktop = home / "Desktop"
        if desktop.is_dir():
            return desktop

    return home / "backups"
