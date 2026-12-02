"""
core/recall_engine.py — Reranking (Role Weights + Temporal Decay + MMR) e Fusão N-Vias
=====================================================================================

Destaque de performance em `recall_cross()`:
O embedding da query (`embed_query`) é computado **uma única vez** e compartilhado entre
todos os stores consultados (`claude-code`, `codex`, `antigravity`), reduzindo em até 3×
a latência de buscas federadas `--source all`.
"""

import math
from datetime import datetime, timezone
from typing import Optional

from .config import DECAY_HALF_LIFE_DAYS, MMR_LAMBDA
from .database import Database, deserialize_vector
from .embeddings import EmbeddingProvider
from .models import RecallContext, SearchResult
from .vector_store import SQLiteVectorStore

_DECISION_MARKERS = {
    "decidimos", "decisao", "decisão", "adr", "trade-off", "tradeoff",
    "escolhemos", "optamos", "vs", "instead of", "ao invés de",
    "porque não usar", "porque nao usar", "arquitetura", "architecture",
    "schema", "migração", "migracao",
}

_ROLE_WEIGHTS = {
    "exchange": 1.0,
    "user": 1.0,
    "assistant": 1.0,
    "agent": 0.9,
    "thinking": 0.6,
    "tool_context": 0.7,
}


def recall_cross(
    query: str,
    engines: dict[str, "RecallEngine"],
    limit: int = 5,
    session_id: Optional[str] = None,
    embed_provider: Optional[EmbeddingProvider] = None,
) -> RecallContext:
    """Busca federada N-vias nos bancos isolados, computando o vetor da query uma única vez."""
    shared_vector: Optional[list[float]] = None
    provider = embed_provider
    if provider is None:
        for eng in engines.values():
            if eng.vector_store.embed is not None:
                provider = eng.vector_store.embed
                break

    if provider is not None:
        try:
            shared_vector = provider.embed_query(query)
        except Exception:
            shared_vector = None

    all_results: list[SearchResult] = []
    sessions_total = 0
    chunks_total = 0
    merged_expansions: list[dict] = []
    seen_exp_orig: set[str] = set()
    search_mode = "hybrid"

    for origin, engine in engines.items():
        ctx = engine.recall(
            query,
            limit=limit,
            session_id=session_id,
            precomputed_query_vector=shared_vector,
        )
        for r in ctx.results:
            r.origin = origin
        all_results.extend(ctx.results)
        sessions_total += ctx.sessions_searched
        chunks_total += ctx.total_chunks
        search_mode = ctx.query_info.get("search_mode", search_mode)
        for exp in ctx.query_info.get("expansions", []):
            if exp["original"] not in seen_exp_orig:
                seen_exp_orig.add(exp["original"])
                merged_expansions.append(exp)

    all_results.sort(key=lambda r: r.score, reverse=True)

    return RecallContext(
        query=query,
        results=all_results[:limit],
        sessions_searched=sessions_total,
        total_chunks=chunks_total,
        query_info={
            "search_mode": search_mode,
            "expansions": merged_expansions,
        },
    )


class RecallEngine:
    """Motor inteligente com decay temporal (exceção arquitetural) e MMR semântico."""

    def __init__(self, db: Database, vector_store: SQLiteVectorStore):
        self.db = db
        self.vector_store = vector_store

    def recall(
        self,
        query: str,
        limit: int = 5,
        session_id: Optional[str] = None,
        precomputed_query_vector: Optional[list[float]] = None,
    ) -> RecallContext:
        resolved_sid = self._resolve_session_id(session_id) if session_id else None

        with self.db.connection() as conn:
            sessions_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            chunks_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

        candidates, query_info = self.vector_store.hybrid_search(
            query,
            n_results=limit * 3,
            session_id=resolved_sid,
            precomputed_query_vector=precomputed_query_vector,
        )

        if not candidates:
            return RecallContext(
                query=query,
                results=[],
                sessions_searched=sessions_count,
                total_chunks=chunks_count,
                query_info=query_info,
            )

        now = datetime.now(timezone.utc)
        for r in candidates:
            r.score *= _ROLE_WEIGHTS.get(r.role, 1.0)
            is_arch = self._detect_architectural(r.content)
            r.score = self._temporal_decay(r.score, r.timestamp, now, is_arch)

        results = self._mmr_rerank(candidates, limit)
        return RecallContext(
            query=query,
            results=results,
            sessions_searched=sessions_count,
            total_chunks=chunks_count,
            query_info=query_info,
        )

    def _resolve_session_id(self, prefix: str) -> str:
        if len(prefix) >= 36:
            return prefix
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT session_id FROM sessions WHERE session_id LIKE ?",
                [prefix + "%"],
            ).fetchone()
            if row:
                return row[0]
        return prefix

    @staticmethod
    def _detect_architectural(content: str) -> bool:
        lower = content.lower()
        return any(m in lower for m in _DECISION_MARKERS)

    @staticmethod
    def _temporal_decay(
        base_score: float,
        timestamp: Optional[datetime],
        now: datetime,
        is_architectural: bool = False,
    ) -> float:
        if is_architectural or not timestamp:
            return base_score
        ts = timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)
        age_days = (now - ts).total_seconds() / 86400.0
        if age_days <= 0:
            return base_score
        return base_score * math.pow(2.0, -age_days / DECAY_HALF_LIFE_DAYS)

    def _mmr_rerank(self, candidates: list[SearchResult], limit: int) -> list[SearchResult]:
        if len(candidates) <= limit:
            return sorted(candidates, key=lambda r: r.score, reverse=True)

        embeddings: dict[int, list[float]] = {}
        chunk_ids = [r.chunk_id for r in candidates if r.chunk_id is not None]
        if chunk_ids:
            with self.db.connection() as conn:
                placeholders = ",".join("?" for _ in chunk_ids)
                for row in conn.execute(
                    f"SELECT rowid, embedding FROM chunks_vec WHERE rowid IN ({placeholders})",
                    chunk_ids,
                ).fetchall():
                    if row[1]:
                        embeddings[row[0]] = deserialize_vector(row[1])

        tokens_list = [set(r.content.lower().split()) for r in candidates]
        selected: list[int] = []
        remaining = list(range(len(candidates)))

        for _ in range(limit):
            best_idx = -1
            best_mmr = -float("inf")
            for idx in remaining:
                relevance = candidates[idx].score
                max_sim = 0.0
                for sel_idx in selected:
                    sim = self._similarity(
                        candidates[idx], candidates[sel_idx],
                        embeddings, tokens_list, idx, sel_idx,
                    )
                    if candidates[idx].session_id == candidates[sel_idx].session_id:
                        sim = min(1.0, sim + 0.25)
                    if sim > max_sim:
                        max_sim = sim
                mmr = MMR_LAMBDA * relevance - (1.0 - MMR_LAMBDA) * max_sim
                if mmr > best_mmr:
                    best_mmr = mmr
                    best_idx = idx
            if best_idx >= 0:
                selected.append(best_idx)
                remaining.remove(best_idx)

        return [candidates[i] for i in selected]

    @classmethod
    def _similarity(cls, a: SearchResult, b: SearchResult, embeddings: dict, tokens_list: list, ia: int, ib: int) -> float:
        va = embeddings.get(a.chunk_id) if a.chunk_id else None
        vb = embeddings.get(b.chunk_id) if b.chunk_id else None
        if va and vb:
            return cls._cosine(va, vb)
        sa, sb = tokens_list[ia], tokens_list[ib]
        if not sa or not sb:
            return 0.0
        inter = len(sa & sb)
        uni = len(sa | sb)
        return inter / uni if uni else 0.0

    @staticmethod
    def _cosine(va: list[float], vb: list[float]) -> float:
        dot = sum(x * y for x, y in zip(va, vb))
        na = math.sqrt(sum(x * x for x in va))
        nb = math.sqrt(sum(y * y for y in vb))
        return dot / (na * nb) if (na and nb) else 0.0
