"""Testes dos 3 HarnessAdapters (Claude Code, Codex e Antigravity) com paths cross-OS."""

import json
from total_recall_prime.core.database import Database
from total_recall_prime.core.indexer import Indexer
from total_recall_prime.core.vector_store import SQLiteVectorStore
from total_recall_prime.harnesses.antigravity import AntigravityAdapter
from total_recall_prime.harnesses.claude_code import ClaudeCodeAdapter
from total_recall_prime.harnesses.codex import CodexAdapter


def test_claude_adapter_ignores_journal_and_indexes_append_only(tmp_path):
    proj = tmp_path / "C--Users-criacao-Desktop-meu-app"
    wf = proj / "sess-main-1" / "subagents" / "workflows" / "wf_1"
    wf.mkdir(parents=True)

    # Deve ser ignorado
    (wf / "journal.jsonl").write_text('{"type":"launched"}\n', encoding="utf-8")

    # Sessao principal
    main_jsonl = proj / "sess-main-1.jsonl"
    main_jsonl.write_text(
        "\n".join([
            json.dumps({"type": "system", "sessionId": "sess-main-1", "timestamp": "2026-12-02T10:00:00Z"}),
            json.dumps({"type": "user", "uuid": "u1", "timestamp": "2026-12-02T10:00:01Z", "message": {"role": "user", "content": "Como configurar WAL?"}}),
            json.dumps({"type": "assistant", "uuid": "a1", "parentUuid": "u1", "timestamp": "2026-12-02T10:00:02Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "Use PRAGMA journal_mode=WAL."}]}}),
        ]) + "\n",
        encoding="utf-8",
    )

    db = Database(tmp_path / "claude.db")
    vs = SQLiteVectorStore(db, None, origin="claude-code")
    adapter = ClaudeCodeAdapter(sessions_root=tmp_path)
    idx = Indexer(db, vs, None, adapter)

    r1 = idx.index()
    assert r1["files_scanned"] == 1
    assert r1["chunks_created"] == 1

    # Segunda rodada inalterada -> fast-path (0 indexados)
    r2 = idx.index()
    assert r2["files_indexed"] == 0

    # Crescimento append-only: adiciona 2o exchange sem perder o 1o!
    with open(main_jsonl, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "user", "uuid": "u2", "timestamp": "2026-12-02T10:05:00Z", "message": {"role": "user", "content": "E busy_timeout?"}}) + "\n")
        f.write(json.dumps({"type": "assistant", "uuid": "a2", "parentUuid": "u2", "timestamp": "2026-12-02T10:05:05Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "Configure 60000ms."}]}}) + "\n")

    r3 = idx.index()
    assert r3["files_indexed"] == 1
    assert r3["chunks_created"] == 1
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 2
        lbl = conn.execute("SELECT project_label FROM sessions").fetchone()[0]
        assert lbl == "meu/app"


def test_codex_adapter_handles_windows_cwd_and_turn_aborted(tmp_path):
    day = tmp_path / "2026" / "12" / "02"
    day.mkdir(parents=True)
    rollout = day / "rollout-2026-12-02T10-00-00-11111111-2222-3333-4444-555555555555.jsonl"
    rollout.write_text(
        "\n".join([
            json.dumps({"type": "session_meta", "payload": {"id": "11111111-2222-3333-4444-555555555555", "cwd": r"C:\Users\criacao\Desktop\vozes-da-comunidade", "timestamp": "2026-12-02T10:00:00Z"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "task_started", "timestamp": "2026-12-02T10:00:01Z"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "Analise o pipeline ASTE"}}),
            json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Decidimos usar `sqlite-vec` no pipeline."}]}}),
            json.dumps({"type": "event_msg", "payload": {"type": "turn_aborted", "timestamp": "2026-12-02T10:00:10Z"}}),
        ]) + "\n",
        encoding="utf-8",
    )

    adapter = CodexAdapter(sessions_root=tmp_path)
    s_info, chunks = adapter.parse_session(rollout)
    assert s_info.project_label == "vozes-da-comunidade"
    assert len(chunks) == 1
    assert "sqlite-vec" in chunks[0].content


def test_antigravity_adapter_multiroot_dedup_and_windows_tool_path(tmp_path):
    b_new = tmp_path / "antigravity" / "brain"
    b_old = tmp_path / "antigravity-ide" / "brain"

    for root, sid, msg in [
        (b_new, "uuid-shared", "Versao nova no brain atual"),
        (b_old, "uuid-shared", "Versao velha no brain legado"),
        (b_old, "uuid-legacy", "Sessao legada exclusiva"),
    ]:
        d = root / sid / ".system_generated" / "logs"
        d.mkdir(parents=True)
        (d / "transcript.jsonl").write_text(
            "\n".join([
                json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-02T10:00:00Z", "content": f"<USER_REQUEST>{msg}</USER_REQUEST>"}),
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-02T10:00:05Z",
                    "content": "Resposta limpa",
                    "tool_calls": [{"name": "read_file", "args": {"Path": r"C:\Users\criacao\Projetos\total-recall-prime"}}],
                }),
                json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": "DUMP GIGANTE QUE DEVE SER IGNORADO"}),
            ]) + "\n",
            encoding="utf-8",
        )

    adapter = AntigravityAdapter(session_roots=[b_new, b_old])
    items = adapter.discover()
    assert len(items) == 2

    shared_item = next(i for i in items if "uuid-shared" in str(i.path))
    s_info, chunks = adapter.parse_session(shared_item.path, shared_item)
    assert s_info.project_label == "total-recall-prime"
    assert len(chunks) == 1
    assert "Versao nova no brain atual" in chunks[0].content
    assert "DUMP GIGANTE" not in chunks[0].content
