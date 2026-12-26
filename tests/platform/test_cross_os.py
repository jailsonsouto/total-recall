"""Testes parametrizados multiplataforma (Windows 11, Linux, macOS)."""

import io
from pathlib import Path

import pytest

from total_recall_prime.platform.automation import automation_plan, render_windows_task_xml
from total_recall_prime.platform.paths import (
    basename_any_os,
    derive_claude_project_label,
    is_absolute_any_os,
    sqlite_ro_uri_for_pure_path,
)


def test_sqlite_ro_uri_windows_and_posix():
    win_uri = sqlite_ro_uri_for_pure_path(r"C:\Users\Nome Sobrenome\.total-recall\db.sqlite", is_windows=True)
    assert win_uri == "file:///C:/Users/Nome%20Sobrenome/.total-recall/db.sqlite?mode=ro"

    posix_uri = sqlite_ro_uri_for_pure_path("/Users/usuario/.total-recall/db.sqlite", is_windows=False)
    assert posix_uri == "file:///Users/usuario/.total-recall/db.sqlite?mode=ro"


@pytest.mark.parametrize(
    "raw,expected",
    [
        (r"C:\Users\usuario\Desktop\total-recall", True),
        ("D:/Projetos/total-recall", True),
        (r"\\NAS\Backups\db.zip", True),
        ("/Users/usuario/Desktop/total-recall", True),
        ("/home/dev/app", True),
        ("relative/path/file.py", False),
        ("", False),
    ],
)
def test_is_absolute_any_os(raw, expected):
    assert is_absolute_any_os(raw) is expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        (r"C:\Users\usuario\Desktop\total-recall-prime\\", "total-recall-prime"),
        ("D:/Workspaces/vozes-da-comunidade", "vozes-da-comunidade"),
        ("/Users/usuario/Desktop/Projetos-IA/total-recall", "total-recall"),
        ("/home/ubuntu/meu-repo/", "meu-repo"),
    ],
)
def test_basename_any_os(raw, expected):
    assert basename_any_os(raw) == expected


@pytest.mark.parametrize(
    "slug,expected",
    [
        ("-Users-usuario-Desktop-Projetos-IA-AGENTES-CLAUDE", "AGENTES/CLAUDE"),
        ("-home-ubuntu-work-total-recall", "total/recall"),
        ("C--Users-usuario-Desktop-total-recall", "total/recall"),
    ],
)
def test_derive_claude_project_label_all_os(slug, expected):
    assert derive_claude_project_label(slug) == expected


def test_automation_plan_for_all_three_operating_systems(tmp_path):
    fake_py = tmp_path / "Scripts" / "python.exe"
    fake_pyw = tmp_path / "Scripts" / "pythonw.exe"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text("", encoding="utf-8")
    fake_pyw.write_text("", encoding="utf-8")

    win_plan = automation_plan(os_name="windows", python_exe=fake_py, home=tmp_path)
    assert win_plan["codex_scheduler"]["backend"] == "windows-task-scheduler"
    # No Windows 11 deve usar pythonw.exe para nao piscar janela preta
    assert "pythonw.exe" in win_plan["codex_scheduler"]["content"]
    assert "<Hidden>true</Hidden>" in win_plan["codex_scheduler"]["content"]

    mac_plan = automation_plan(os_name="macos", python_exe=fake_py, home=tmp_path)
    assert mac_plan["codex_scheduler"]["backend"] == "launchd"
    assert "<key>WatchPaths</key>" in mac_plan["codex_scheduler"]["content"]

    lin_plan = automation_plan(os_name="linux", python_exe=fake_py, home=tmp_path)
    assert lin_plan["codex_scheduler"]["backend"] == "systemd-user"
    assert "OnUnitActiveSec=5min" in lin_plan["codex_scheduler"]["timer_content"]
