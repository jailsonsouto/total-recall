"""Testes para fast-path (file_size, file_mtime) e filtro de journal.jsonl."""

import json
import os
from total_recall.database import Database
from total_recall.session_discovery import SessionDiscovery


def test_discovery_ignores_journal_but_keeps_workflow_agents(tmp_path):
    wf = tmp_path / "proj" / "sess-1" / "subagents" / "workflows" / "wf_abc"
    wf.mkdir(parents=True)

    (wf / "journal.jsonl").write_text('{"type":"launched"}\n', encoding="utf-8")
    (wf / "agent-123.jsonl").write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "oi"}}) + "\n",
        encoding="utf-8",
    )

    disc = SessionDiscovery(sessions_root=tmp_path, db=None, include_subagents=True)
    files = disc.discover()
    names = [f.path.name for f in files]
    assert "journal.jsonl" not in names
    assert "agent-123.jsonl" in names


def test_discovery_fast_path_skips_sha256_when_size_and_mtime_match(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    sess = proj / "abc12345.jsonl"
    sess.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "ola"}}) + "\n",
        encoding="utf-8",
    )
    st = sess.stat()

    db = Database(db_path=tmp_path / "test.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, project_path, file_path, file_hash, file_size, file_mtime) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ["abc12345", "proj", str(sess), "dummyhash", st.st_size, st.st_mtime],
        )

    disc = SessionDiscovery(sessions_root=tmp_path, db=db, include_subagents=True)

    def _boom(_path):
        raise AssertionError("SHA-256 nao deveria ser chamado no fast-path")

    monkeypatch.setattr(disc, "_compute_file_hash", _boom)

    files = disc.discover()
    assert len(files) == 1
    assert files[0].status == "unchanged"
    assert files[0].file_hash == "dummyhash"
