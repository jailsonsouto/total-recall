"""Testes do Core Engine: integridade FTS/VEC, fix 6a0f101 BM25, compound split e recall_cross."""

import sqlite3
import pytest

from total_recall_prime.core.database import Database
from total_recall_prime.core.embeddings import EmbeddingProvider
from total_recall_prime.core.models import term_coverage
from total_recall_prime.core.recall_engine import RecallEngine, recall_cross
from total_recall_prime.core.vector_store import SQLiteVectorStore


class CountingFakeEmbedder(EmbeddingProvider):
    def __init__(self):
        self.query_calls = 0

    def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        return [0.25] * 1024

    def embed_document(self, text: str) -> list[float]:
        return [0.25] * 1024

    def dimensions(self) -> int:
        return 1024

    @property
    def model_name(self) -> str:
        return "fake-1024"


def test_read_only_database_blocks_writes_at_sqlite_level(tmp_path):
    db_file = tmp_path / "ro.db"
    Database(db_file, read_only=False)

    ro_db = Database(db_file, read_only=True)
    with pytest.raises(RuntimeError):
        with ro_db.transaction():
            pass

    with ro_db.connection() as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO sessions (session_id, file_path) VALUES ('x', '/tmp/x')"
            )


def test_delete_trigger_keeps_fts_and_vec_synchronized(tmp_path):
    db = Database(tmp_path / "sync.db")
    emb = CountingFakeEmbedder()
    vs = SQLiteVectorStore(db, emb, origin="claude-code")

    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, harness, file_path) VALUES ('s1', 'claude-code', '/tmp/s1.jsonl')"
        )
    cid = vs.add(
        session_id="s1",
        role="exchange",
        content="Decidimos adotar `sqlite-vec` com FastAPI e ADR-001",
        timestamp="2026-12-02T10:00:00+00:00",
        chunk_index=0,
        line_start=1,
        line_end=2,
        has_embedding=True,
        embed_model="fake-1024",
        metadata={"entities": ["sqlite-vec", "FastAPI", "ADR-001"]},
    )

    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM chunk_entities").fetchone()[0] == 3

    vs.delete_session("s1")

    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM chunk_entities").fetchone()[0] == 0


def test_fts5_bm25_score_is_monotonic_not_inverted_and_compound_split(tmp_path):
    db = Database(tmp_path / "bm25.db")
    vs = SQLiteVectorStore(db, None, origin="codex")

    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, harness, file_path) VALUES ('s1', 'codex', '/tmp/s1.jsonl')"
        )
    # Chunk forte (repete delta lake varias vezes) vs chunk fraco (1 mencao num texto maior)
    vs.add(
        "s1", "exchange",
        "delta lake delta lake delta lake arquitetura delta lake",
        "2026-12-02T10:00:00+00:00", 0, None, None, False, "", {},
    )
    vs.add(
        "s1", "exchange",
        "texto longo generico sobre varias coisas diferentes de programacao e no fim menciona delta apenas uma vez aqui e lake longe",
        "2026-12-02T10:01:00+00:00", 1, None, None, False, "", {},
    )

    # Busca com palavra colada "deltalake" (testa compound split + ordem de score BM25!)
    results, qinfo = vs.keyword_search("deltalake", n_results=5)
    assert len(results) == 2
    assert any(e["type"] in ("split", "fuzzy+split") for e in qinfo["expansions"])
    # Fix 6a0f101: o match mais denso DEVE ter score MAIOR que o match fraco
    assert results[0].score > results[1].score
    assert "delta lake delta lake" in results[0].content


def test_recall_cross_embeds_query_only_once_across_three_stores(tmp_path):
    emb = CountingFakeEmbedder()
    engines = {}
    for h in ("claude-code", "codex", "antigravity"):
        db = Database(tmp_path / f"{h}.db")
        vs = SQLiteVectorStore(db, emb, origin=h)
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO sessions (session_id, harness, title, project_label, file_path) "
                "VALUES (?, ?, ?, ?, ?)",
                [f"sid-{h}", h, f"Titulo {h}", h, f"/tmp/{h}.jsonl"],
            )
        vs.add(
            f"sid-{h}", "exchange",
            f"Discussao importante sobre arquitetura unificada no {h} próximo passo",
            "2026-12-02T12:00:00+00:00", 0, None, None, True, "fake-1024", {},
        )
        engines[h] = RecallEngine(db, vs)

    ctx = recall_cross("arquitetura unificada proximo", engines, limit=5, embed_provider=emb)
    # 3 stores consultados, mas embed_query chamado EXATAMENTE 1 vez!
    assert emb.query_calls == 1
    assert len(ctx.results) == 3
    assert {r.origin for r in ctx.results} == {"claude-code", "codex", "antigravity"}

    # Testa term_coverage ignorando acento ("proximo" bate com "próximo" literal)
    cov = term_coverage(ctx.results[0].content, ["arquitetura", "proximo"], [])
    assert cov == ["literal", "literal"]
    table_out = ctx.format_table()
    assert "CLAUDE-CODE" in table_out and "CODEX" in table_out and "ANTIGRAVITY" in table_out
