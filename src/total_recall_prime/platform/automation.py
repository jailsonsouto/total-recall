"""
platform/automation.py — Geração e gestão de automação multiplataforma
======================================================================

Suporta:
- Hooks nativos JSON para Claude Code (`SessionStart` + `PreCompact`) e Antigravity (`SessionStart` + `Stop`)
  usando `"{python_exe}" -m total_recall_prime index --harness ...` (zero dependência de PATH).
- Agendador nativo em background para Codex (ou todos os harnesses):
  * macOS:      LaunchAgent (`~/Library/LaunchAgents/com.totalrecall.prime.plist`)
  * Linux:      systemd --user (`~/.config/systemd/user/total-recall-prime.{service,timer}`)
  * Windows 11: Task Scheduler XML (`pythonw.exe -m total_recall_prime index --harness all`, sem janela)
"""

import json
import sys
from pathlib import Path
from typing import Optional

from .paths import current_os, pythonw_executable


def build_hook_command(harness: str, python_exe: Optional[Path] = None) -> str:
    """Comando universal cross-OS para hooks JSON (Claude Code / Antigravity)."""
    exe = Path(python_exe or sys.executable)
    # Usa barras normais ou escape seguro entre aspas duplas (funciona em sh, zsh, cmd e PowerShell)
    exe_str = str(exe).replace("\\", "/")
    return f'"{exe_str}" -m total_recall_prime index --harness {harness}'


def render_claude_hooks_snippet(python_exe: Optional[Path] = None) -> dict:
    cmd = build_hook_command("claude-code", python_exe)
    return {
        "hooks": {
            "SessionStart": [{"matcher": "", "hooks": [{"type": "command", "command": cmd}]}],
            "PreCompact": [{"matcher": "", "hooks": [{"type": "command", "command": cmd}]}],
        }
    }


def render_antigravity_hooks_json(python_exe: Optional[Path] = None) -> dict:
    cmd = build_hook_command("antigravity", python_exe)
    return {
        "total-recall-prime-sync": {
            "SessionStart": [{"type": "command", "command": cmd, "timeout": 60}],
            "Stop": [{"type": "command", "command": cmd, "timeout": 60}],
        }
    }


def render_macos_launchd_plist(
    home: Optional[Path] = None,
    python_exe: Optional[Path] = None,
    log_path: Optional[Path] = None,
) -> str:
    home = home or Path.home()
    exe = str(Path(python_exe or sys.executable))
    log = str(log_path or (home / ".total-recall-prime" / "launchd-indexer.log"))
    codex_dir = home / ".codex"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.totalrecall.prime.indexer</string>
    <key>ProgramArguments</key>
    <array>
        <string>{exe}</string>
        <string>-m</string>
        <string>total_recall_prime</string>
        <string>index</string>
        <string>--harness</string>
        <string>codex</string>
    </array>
    <key>WatchPaths</key>
    <array>
        <string>{codex_dir / 'session_index.jsonl'}</string>
        <string>{codex_dir / 'history.jsonl'}</string>
        <string>{codex_dir / 'sessions'}</string>
    </array>
    <key>ThrottleInterval</key>
    <integer>15</integer>
    <key>StartInterval</key>
    <integer>300</integer>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>{log}</string>
    <key>StandardErrorPath</key>
    <string>{log}</string>
</dict>
</plist>
"""


def render_linux_systemd_units(python_exe: Optional[Path] = None) -> tuple[str, str]:
    exe = str(Path(python_exe or sys.executable))
    service = f"""[Unit]
Description=Total Recall Prime Incremental Indexer (Codex)

[Service]
Type=oneshot
ExecStart="{exe}" -m total_recall_prime index --harness codex
"""
    timer = """[Unit]
Description=Run Total Recall Prime Indexer every 5 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
"""
    return service, timer


def render_windows_task_xml(python_exe: Optional[Path] = None) -> str:
    """Gera XML do Windows Task Scheduler usando pythonw.exe (zero janela preta piscando)."""
    exe = str(pythonw_executable(python_exe))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT5M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{exe}</Command>
      <Arguments>-m total_recall_prime index --harness codex</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def automation_plan(os_name: Optional[str] = None, python_exe: Optional[Path] = None, home: Optional[Path] = None) -> dict:
    """Retorna o plano descritivo de automação para o SO informado (sem tocar arquivos do sistema)."""
    os_name = os_name or current_os()
    home = home or Path.home()
    plan = {
        "os": os_name,
        "claude_code_hooks": render_claude_hooks_snippet(python_exe),
        "antigravity_hooks": render_antigravity_hooks_json(python_exe),
    }
    if os_name == "macos":
        plan["codex_scheduler"] = {
            "backend": "launchd",
            "target_path": str(home / "Library/LaunchAgents/com.totalrecall.prime.indexer.plist"),
            "content": render_macos_launchd_plist(home=home, python_exe=python_exe),
        }
    elif os_name == "windows":
        plan["codex_scheduler"] = {
            "backend": "windows-task-scheduler",
            "task_name": "TotalRecallPrimeCodexIndexer",
            "install_cmd": 'schtasks /Create /TN "TotalRecallPrimeCodexIndexer" /XML "%USERPROFILE%\\.total-recall-prime\\codex-task.xml" /F',
            "content": render_windows_task_xml(python_exe=python_exe),
        }
    else:
        svc, tmr = render_linux_systemd_units(python_exe=python_exe)
        plan["codex_scheduler"] = {
            "backend": "systemd-user",
            "service_path": str(home / ".config/systemd/user/total-recall-prime.service"),
            "timer_path": str(home / ".config/systemd/user/total-recall-prime.timer"),
            "service_content": svc,
            "timer_content": tmr,
        }
    return plan
