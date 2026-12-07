"""Testes de regressão da OpenSpec `2026-12-07-cross-diversity-highlight-labels`.

Cobre os requisitos verificáveis de `specs/retrieval-quality.md`:
- REQ-DIV-01: teto de 2 vagas por sessão `(origin, session_id)` em `recall_cross(..., limit=8)`.
- REQ-DIV-02: representação inter-origem garantida para origens com `score >= 0.45 * top_score`.
- REQ-MD-01: `highlight_text(mode="markdown")` não quebra spans de código inline.
- REQ-MD-02: `highlight_text(mode="markdown")` não corrompe URLs em links Markdown.
- REQ-LBL-01: `AntigravityAdapter` deriva o nome do projeto e nunca nomes de arquivo (`HANDOFF.md`, `SKILL.md`).
- REQ-LBL-02: caminhos internos de skills/configs não sobrepõem o workspace real do projeto.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from total_recall_prime.core.models import RecallContext, SearchResult, highlight_text
from total_recall_prime.core.recall_engine import _select_diverse_cross_results, recall_cross
from total_recall_prime.harnesses.antigravity import (
    AntigravityAdapter,
    _project_label_from_path,
)


def _make_result(origin: str, sid: str, score: float, idx: int) -> SearchResult:
    return SearchResult(
        content=f"chunk {idx} from {origin}/{sid}",
        session_id=sid,
        role="exchange",
        timestamp=datetime(2026, 12, 7, tzinfo=timezone.utc),
        distance=1.0 - score,
        score=score,
        session_title=f"{origin} — {sid}",
        project_label=sid,
        sources=["vector", "fts5"],
        chunk_id=idx,
        origin=origin,
    )


class _StubEngine:
    """Engine fake para testar `recall_cross` isoladamente."""

    class _VS:
        embed = None

    vector_store = _VS()

    def __init__(self, results: list[SearchResult], sessions: int = 10, chunks: int = 100):
        self._results = results
        self._sessions = sessions
        self._chunks = chunks

    def recall(self, query, limit=5, session_id=None, precomputed_query_vector=None):
        return RecallContext(
            query=query,
            results=list(self._results[:limit]),
            sessions_searched=self._sessions,
            total_chunks=self._chunks,
            query_info={"search_mode": "hybrid", "expansions": []},
        )


def test_req_div_01_and_02_cross_diversity_and_origin_representation():
    # Codex monopolizaria 6 vagas com a sessão codex-s1; Antigravity tem 2 sessões;
    # Claude Code tem 2 hits bons (>= 0.45 * 0.95 = 0.4275) mas abaixo do Graph Boost.
    codex_hits = [
        _make_result("codex", "codex-s1", 0.95, 1),
        _make_result("codex", "codex-s1", 0.94, 2),
        _make_result("codex", "codex-s1", 0.93, 3),
        _make_result("codex", "codex-s1", 0.92, 4),
        _make_result("codex", "codex-s1", 0.91, 5),
        _make_result("codex", "codex-s2", 0.78, 6),
    ]
    ag_hits = [
        _make_result("antigravity", "ag-s1", 0.90, 7),
        _make_result("antigravity", "ag-s1", 0.89, 8),
        _make_result("antigravity", "ag-s2", 0.80, 9),
    ]
    claude_hits = [
        _make_result("claude-code", "cc-s1", 0.62, 10),
        _make_result("claude-code", "cc-s2", 0.58, 11),
    ]

    ctx = recall_cross(
        query="qwen3-embedding:4b",
        engines={
            "claude-code": _StubEngine(claude_hits),
            "codex": _StubEngine(codex_hits),
            "antigravity": _StubEngine(ag_hits),
        },
        limit=8,
    )

    assert len(ctx.results) == 8
    origins = {r.origin for r in ctx.results}
    # REQ-DIV-02: todas as 3 origens relevantes representadas
    assert origins == {"claude-code", "codex", "antigravity"}

    # REQ-DIV-01: nenhuma sessão ocupa mais que 2 vagas
    counts: dict[tuple[str, str], int] = {}
    for r in ctx.results:
        key = (r.origin, r.session_id)
        counts[key] = counts.get(key, 0) + 1
    assert max(counts.values()) <= 2
    assert counts[("codex", "codex-s1")] == 2
    # Ordenação final preservada por score decrescente
    scores = [r.score for r in ctx.results]
    assert scores == sorted(scores, reverse=True)


def test_cross_diversity_ignores_weak_origin_below_threshold():
    codex_hits = [_make_result("codex", "codex-s1", 1.0, 1), _make_result("codex", "codex-s2", 0.9, 2)]
    ag_hits = [_make_result("antigravity", "ag-s1", 0.85, 3), _make_result("antigravity", "ag-s2", 0.8, 4)]
    weak_claude = [_make_result("claude-code", "cc-weak", 0.20, 5)]  # < 0.45 * 1.0

    selected = _select_diverse_cross_results(
        by_origin={"codex": codex_hits, "antigravity": ag_hits, "claude-code": weak_claude},
        all_results=sorted(codex_hits + ag_hits + weak_claude, key=lambda r: r.score, reverse=True),
        limit=4,
    )
    assert len(selected) == 4
    assert all(r.origin != "claude-code" for r in selected)


def test_req_md_01_highlight_markdown_preserves_inline_code():
    text = "Use `qwen3-embedding:4b` aqui e também qwen3-embedding:4b fora."
    out = highlight_text(text, ["qwen3-embedding:4b"], mode="markdown")
    assert out == "Use **`qwen3-embedding:4b`** aqui e também **`qwen3-embedding:4b`** fora."
    assert "`**`" not in out


def test_req_md_01_highlight_markdown_partial_match_in_inline_code():
    text = "Pasta `nuxeo-2027` e comando `nuxeoctl` com `python3`."
    out = highlight_text(text, ["nuxeo"], mode="markdown")
    assert out == "Pasta **`nuxeo-2027`** e comando **`nuxeoctl`** com `python3`."
    assert "`**`" not in out


def test_req_md_02_highlight_markdown_preserves_urls_and_existing_bold_code():
    text = (
        "Veja ([4b](https://ollama.com/library/qwen3-embedding:4b)) "
        "e já destacado **`qwen3-embedding:4b`**."
    )
    out = highlight_text(text, ["qwen3-embedding:4b"], mode="markdown")
    assert "https://ollama.com/library/qwen3-embedding:4b" in out
    assert "****" not in out
    assert "`**`" not in out


def test_req_lbl_01_project_label_from_path_posix_and_windows():
    assert _project_label_from_path(
        "/Users/criacao/Desktop/Projetos-IA/nuxeo-2027/packages/adobe-cc-connector/HANDOFF.md"
    ) == "nuxeo-2027"
    assert _project_label_from_path(
        "/Users/criacao/Desktop/Projetos-IA/total-recall/docs/GUIA-USUARIO.md"
    ) == "total-recall"
    assert _project_label_from_path(
        r"C:\Users\dev\Projetos-IA\meu-app\src\main.py"
    ) == "meu-app"
    assert _project_label_from_path(
        "/Users/criacao/.gemini/config/skills/recall/SKILL.md"
    ) == "recall"


def test_req_lbl_01_and_02_antigravity_adapter_prefers_project_over_skill_md(tmp_path: Path):
    session_dir = tmp_path / "e9e61812-46ad-4cff-b9a9-1418657ef79f" / ".system_generated" / "logs"
    session_dir.mkdir(parents=True)
    transcript = session_dir / "transcript.jsonl"
    entries = [
        {
            "type": "USER_INPUT",
            "created_at": "2026-12-07T10:00:00Z",
            "content": "<USER_REQUEST>Vamos continuar a extensão Adobe para o Nuxeo</USER_REQUEST>",
        },
        {
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-07T10:00:05Z",
            "content": "Lendo a skill recall e o handoff do projeto.",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": "/Users/criacao/.gemini/config/skills/recall/SKILL.md"}},
                {"name": "read_file", "args": {"TargetFile": "/Users/criacao/Desktop/Projetos-IA/nuxeo-2027/packages/adobe-cc-connector/HANDOFF.md"}},
            ],
        },
    ]
    transcript.write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")

    adapter = AntigravityAdapter(session_roots=[tmp_path])
    s_info, chunks = adapter.parse_session(transcript)
    assert s_info.project_label == "nuxeo-2027"
    assert s_info.title == "Antigravity — nuxeo-2027"
    assert len(chunks) >= 1
