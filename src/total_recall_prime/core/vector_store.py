"""
core/vector_store.py — Motor Híbrido Unificado (Vector + FTS5 V03 + Fuzzy + Split + Graph Lite)
==============================================================================================

Une todas as correções verificadas em produção:
- Fix `6a0f101`: `score = rank / (1.0 + rank)` (onde `rank = abs(bm25_rank)`), eliminando inversão FTS5.
- Dedup estrito por `chunk_id` em `hybrid_search`.
- Expansão de abreviações PT-BR + Fuzzy (`rapidfuzz`) + Split de palavra composta (`ducklake` -> `duck lake`).
- Ponderação adaptativa V03 (`70/30` semântico vs `25/75` técnico/acrônimos).
- Graph Lite boost (`entities` / `chunk_entities`).
- `embed_batch_with_cache` + `precomputed_query_vector` (evita re-embedar a query em buscas federadas).
"""

import json
import re
import struct
import time
from datetime import datetime, timezone
from typing import Optional

from .config import (
    ADAPTIVE_TEXT_WEIGHT_SPECIFIC,
    ADAPTIVE_VECTOR_WEIGHT_SPECIFIC,
    FUZZY_MAX_EXPANSIONS,
    FUZZY_MIN_TOKEN_LENGTH,
    FUZZY_THRESHOLD,
    MIN_VECTOR_ONLY_SCORE,
    OLLAMA_EMBED_BATCH_SIZE,
    TEXT_WEIGHT,
    VECTOR_WEIGHT,
)
from .database import Database, serialize_vector
from .embeddings import EmbeddingProvider
from .models import SearchResult

_NOT_COMPUTED = object()

_PT_ABBREVIATIONS: dict[str, list[str]] = {
    "vc": ["você"], "vcs": ["vocês"], "cê": ["você"], "cmg": ["comigo"],
    "nao": ["não"], "ñ": ["não"],
    "pq": ["porque", "por que"], "qdo": ["quando"], "qnd": ["quando"],
    "qto": ["quanto"], "tbm": ["também"], "tb": ["também"], "tmb": ["também"],
    "msm": ["mesmo"], "mt": ["muito"], "mto": ["muito"], "muinto": ["muito"],
    "hj": ["hoje"], "dps": ["depois"], "agr": ["agora"], "amanha": ["amanhã"],
    "obg": ["obrigado", "obrigada"], "pfv": ["por favor"], "pfvr": ["por favor"],
    "vlw": ["valeu"], "flw": ["falou"], "blz": ["beleza"], "ctz": ["certeza"],
    "clr": ["claro"], "kd": ["cadê", "onde"], "td": ["tudo"], "nda": ["nada"],
    "repo": ["repositório", "repository"],
    "deps": ["dependências", "dependencies"],
    "env": ["ambiente", "environment"],
    "db": ["banco de dados", "database"],
    "msg": ["mensagem", "message"],
    "msgs": ["mensagens", "messages"],
}

_SEMANTIC_STOP_WORDS = frozenset({
    "como", "por", "que", "porque", "quando", "onde", "qual", "quais",
    "quem", "se", "mas", "nem", "pois", "logo", "então",
    "de", "da", "do", "em", "para", "com", "sem", "sobre", "entre",
    "no", "na", "nos", "nas", "ao", "aos", "às", "pelo", "pela",
    "um", "uma", "uns", "umas", "o", "a", "os", "as",
    "foi", "usar", "usamos", "decidimos", "escolhemos", "queremos",
    "temos", "fazer", "faz", "está", "estamos", "não", "nao",
    "how", "why", "when", "what", "where", "who", "which",
    "the", "is", "are", "was", "we", "did", "not",
    "with", "for", "about", "from", "to", "in", "on", "at",
})

_CAPS_PREFIX = re.compile(r"^[A-Z]{2,}")


def parse_iso_timestamp(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        clean = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _normalize_technical(text: str) -> str:
    return re.sub(r"[-_]", " ", text).strip()


class SQLiteVectorStore:
    """Busca híbrida sobre o Schema Canônico V2."""

    def __init__(
        self,
        db: Database,
        embed_provider: Optional[EmbeddingProvider] = None,
        origin: str = "claude-code",
    ):
        self.db = db
        self.embed = embed_provider
        self.origin = origin
        self._vocab_cache: Optional[tuple[float, dict[str, int]]] = None
        self._entity_id_cache: dict[str, int] = {}

    def _get_cached_embedding(self, conn, text: str) -> Optional[list[float]]:
        if not self.embed:
            return None
        text_hash = self.embed.text_hash(text)
        row = conn.execute(
            "SELECT embedding FROM embedding_cache WHERE text_hash = ?",
            [text_hash],
        ).fetchone()
        if row and row[0]:
            n = len(row[0]) // 4
            return list(struct.unpack(f"{n}f", row[0]))
        return None

    def _cache_embedding(self, conn, text: str, vector: list[float]) -> None:
        if not self.embed or not vector or not any(vector):
            return
        text_hash = self.embed.text_hash(text)
        conn.execute(
            "INSERT OR REPLACE INTO embedding_cache (text_hash, embedding, model) VALUES (?, ?, ?)",
            [text_hash, serialize_vector(vector), self.embed.model_name],
        )

    def embed_batch_with_cache(
        self,
        texts: list[str],
        batch_size: int = OLLAMA_EMBED_BATCH_SIZE,
    ) -> list[Optional[list[float]]]:
        """Calcula embeddings FORA de transações longas, salvando cache por lote."""
        if not self.embed or not texts:
            return [None] * len(texts)

        results: list[Optional[list[float]]] = [None] * len(texts)
        miss_indices: list[int] = []
        miss_texts: list[str] = []

        with self.db.connection() as conn:
            for i, text in enumerate(texts):
                cached = self._get_cached_embedding(conn, text)
                if cached is not None:
                    results[i] = cached
                else:
                    miss_indices.append(i)
                    miss_texts.append(text)

        for start in range(0, len(miss_texts), batch_size):
            batch_texts = miss_texts[start : start + batch_size]
            batch_idx = miss_indices[start : start + batch_size]
            try:
                vectors = self.embed.embed_documents(batch_texts)
            except Exception:
                vectors = []
                for text in batch_texts:
                    try:
                        vectors.append(self.embed.embed_document_fallback(text))
                    except Exception:
                        vectors.append(None)

            if not self.db.read_only:
                with self.db.transaction() as conn:
                    for idx, vec, text in zip(batch_idx, vectors, batch_texts):
                        if vec is not None and any(vec):
                            self._cache_embedding(conn, text, vec)
                            results[idx] = vec
                        else:
                            results[idx] = None
            else:
                for idx, vec in zip(batch_idx, vectors):
                    results[idx] = vec if (vec and any(vec)) else None

        return results

    def _index_entities(self, conn, chunk_id: int, entities: list[str]) -> None:
        names = list(dict.fromkeys(e.strip() for e in entities if e and len(e.strip()) >= 2))
        if not names:
            return

        unresolved = [n for n in names if n not in self._entity_id_cache]
        if unresolved:
            conn.executemany(
                "INSERT OR IGNORE INTO entities (name, type) VALUES (?, 'tech')",
                [(n,) for n in unresolved],
            )
            placeholders = ",".join("?" for _ in unresolved)
            for r in conn.execute(
                f"SELECT id, name FROM entities WHERE name IN ({placeholders})",
                unresolved,
            ).fetchall():
                self._entity_id_cache[r["name"]] = r["id"]

        links = [(chunk_id, self._entity_id_cache[n]) for n in names if n in self._entity_id_cache]
        if links:
            conn.executemany(
                "INSERT OR IGNORE INTO chunk_entities (chunk_id, entity_id) VALUES (?, ?)",
                links,
            )

    def add(
        self,
        session_id: str,
        role: str,
        content: str,
        timestamp: Optional[str],
        chunk_index: int,
        line_start: Optional[int],
        line_end: Optional[int],
        has_embedding: bool,
        embed_model: str,
        metadata: Optional[dict],
        _conn=None,
        precomputed_vector=_NOT_COMPUTED,
    ) -> int:
        def _do_add(conn) -> int:
            vector = None
            if has_embedding and self.embed:
                if precomputed_vector is not _NOT_COMPUTED:
                    vector = precomputed_vector
                else:
                    cached = self._get_cached_embedding(conn, content)
                    if cached is not None:
                        vector = cached
                    else:
                        try:
                            vector = self.embed.embed_document(content)
                            self._cache_embedding(conn, content, vector)
                        except Exception:
                            vector = None

            actual_has_emb = bool(vector and any(vector))
            meta_dict = metadata or {}

            cur = conn.execute(
                """INSERT INTO chunks
                   (session_id, role, content, timestamp, chunk_index,
                    line_start, line_end, has_embedding, embed_model, metadata)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    session_id,
                    role,
                    content,
                    timestamp,
                    chunk_index,
                    line_start,
                    line_end,
                    1 if actual_has_emb else 0,
                    embed_model or "",
                    json.dumps(meta_dict, ensure_ascii=False),
                ],
            )
            rowid = cur.lastrowid

            if actual_has_emb and vector is not None:
                conn.execute(
                    "INSERT INTO chunks_vec (rowid, embedding) VALUES (?, ?)",
                    [rowid, serialize_vector(vector)],
                )

            conn.execute(
                "INSERT INTO chunks_fts (rowid, content, session_id, role) VALUES (?, ?, ?, ?)",
                [rowid, content, session_id, role],
            )

            entities = meta_dict.get("entities")
            if isinstance(entities, list) and entities:
                self._index_entities(conn, rowid, entities)

            return rowid

        if _conn is not None:
            return _do_add(_conn)
        with self.db.transaction() as conn:
            return _do_add(conn)

    def delete_session(self, session_id: str) -> None:
        """Deleta sessão; o trigger `trg_chunks_after_delete` limpa chunks_fts e chunks_vec."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM chunks WHERE session_id = ?", [session_id])
            conn.execute("DELETE FROM sessions WHERE session_id = ?", [session_id])

    def search_vector(
        self,
        query: str,
        n_results: int = 5,
        session_id: Optional[str] = None,
        precomputed_query_vector: Optional[list[float]] = None,
    ) -> list[SearchResult]:
        query_vector = precomputed_query_vector
        if query_vector is None:
            if not self.embed:
                return []
            try:
                query_vector = self.embed.embed_query(query)
            except Exception:
                return []

        with self.db.connection() as conn:
            fetch_limit = n_results * 3
            try:
                vec_rows = conn.execute(
                    "SELECT rowid, distance FROM chunks_vec WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
                    [serialize_vector(query_vector), fetch_limit],
                ).fetchall()
            except Exception:
                return []

            results: list[SearchResult] = []
            for row in vec_rows:
                rowid, distance = row[0], row[1]
                meta = conn.execute(
                    """SELECT c.content, c.session_id, c.role, c.timestamp, c.metadata,
                              s.title, s.project_label
                       FROM chunks c JOIN sessions s ON c.session_id = s.session_id
                       WHERE c.id = ?""",
                    [rowid],
                ).fetchone()
                if not meta:
                    continue
                if session_id and meta["session_id"] != session_id:
                    continue

                results.append(SearchResult(
                    content=meta["content"],
                    session_id=meta["session_id"],
                    role=meta["role"],
                    timestamp=parse_iso_timestamp(meta["timestamp"]),
                    distance=distance,
                    score=1.0 / (1.0 + distance),
                    metadata=json.loads(meta["metadata"]) if meta["metadata"] else {},
                    session_title=meta["title"] or "",
                    project_label=meta["project_label"] or "",
                    chunk_id=rowid,
                    origin=self.origin,
                ))
                if len(results) >= n_results:
                    break
            return results

    def _get_fts_vocabulary(self, conn) -> dict[str, int]:
        now = time.time()
        if self._vocab_cache is not None and now - self._vocab_cache[0] < 60:
            return self._vocab_cache[1]

        vocab: dict[str, int] = {}
        try:
            if not self.db.read_only:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_vocab USING fts5vocab('chunks_fts', 'row')"
                )
            has_vocab = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunks_fts_vocab'"
            ).fetchone()
            if has_vocab:
                rows = conn.execute(
                    "SELECT term, doc FROM chunks_fts_vocab WHERE LENGTH(term) >= ?",
                    [FUZZY_MIN_TOKEN_LENGTH],
                ).fetchall()
                vocab = {r[0]: r[1] for r in rows}
        except Exception:
            vocab = {}

        self._vocab_cache = (now, vocab)
        return vocab

    def _classify_query_weights(self, query: str, conn) -> tuple[float, float, str]:
        raw_tokens = [w.strip(".,!?;:") for w in query.split()]
        if any(t.lower() in _SEMANTIC_STOP_WORDS for t in raw_tokens):
            return VECTOR_WEIGHT, TEXT_WEIGHT, "hybrid"

        def _is_meaningful(t: str) -> bool:
            tl = t.lower()
            if tl in _SEMANTIC_STOP_WORDS:
                return False
            if len(t) >= FUZZY_MIN_TOKEN_LENGTH:
                return True
            return t == t.upper() and t.isalpha() and len(t) >= 2

        meaningful = [t for t in raw_tokens if _is_meaningful(t)]
        if not meaningful:
            return VECTOR_WEIGHT, TEXT_WEIGHT, "hybrid"
        if len(meaningful) <= 2:
            return ADAPTIVE_VECTOR_WEIGHT_SPECIFIC, ADAPTIVE_TEXT_WEIGHT_SPECIFIC, "fts5_dominant"

        vocab = self._get_fts_vocabulary(conn)
        specific = sum(
            1 for t in meaningful
            if (t == t.upper() and not t.isdigit() and len(t) >= 2)
            or _CAPS_PREFIX.match(t)
            or vocab.get(t.lower(), 0) <= 10
        )
        if specific == len(meaningful):
            return ADAPTIVE_VECTOR_WEIGHT_SPECIFIC, ADAPTIVE_TEXT_WEIGHT_SPECIFIC, "fts5_dominant"
        return VECTOR_WEIGHT, TEXT_WEIGHT, "hybrid"

    def _fuzzy_find_variants(self, token: str, conn) -> list[str]:
        try:
            from rapidfuzz import fuzz, process
        except ImportError:
            return []

        vocab = self._get_fts_vocabulary(conn)
        if not vocab:
            return []

        matches = process.extract(
            token,
            list(vocab.keys()),
            scorer=fuzz.ratio,
            limit=FUZZY_MAX_EXPANSIONS * 3,
            score_cutoff=FUZZY_THRESHOLD * 100,
        )
        candidates = [(m[0], m[1], vocab.get(m[0], 0)) for m in matches if m[0] != token]
        candidates.sort(key=lambda x: (-x[1], -x[2]))
        return [c[0] for c in candidates[:FUZZY_MAX_EXPANSIONS]]

    def _find_compound_split(self, token: str, conn) -> Optional[str]:
        vocab = self._get_fts_vocabulary(conn)
        if not vocab or len(token) < 6:
            return None

        best = None
        best_score = 0
        for i in range(3, len(token) - 2):
            left, right = token[:i], token[i:]
            lc = vocab.get(left, 0)
            rc = vocab.get(right, 0)
            if lc > 0 and rc > 0:
                sc = min(lc, rc)
                if sc > best_score:
                    best_score = sc
                    best = (left, right)
        return f"{best[0]} {best[1]}" if best else None

    def _build_fts_query(self, query: str, conn) -> tuple[str, list[dict]]:
        words = query.lower().split()
        parts: list[str] = []
        any_expansion = False
        expansions: list[dict] = []

        for word in words:
            clean = word.strip(".,!?;:")
            if not clean or len(clean) < 2:
                continue

            if clean in _PT_ABBREVIATIONS:
                variants = [clean] + _PT_ABBREVIATIONS[clean]
                group = " OR ".join(f'"{v}"' for v in variants)
                parts.append(f"({group})")
                any_expansion = True
                expansions.append({
                    "original": clean,
                    "expanded": _PT_ABBREVIATIONS[clean],
                    "type": "abbreviation",
                })
                continue

            if len(clean) >= FUZZY_MIN_TOKEN_LENGTH:
                vocab = self._get_fts_vocabulary(conn)
                if vocab.get(clean, 0) <= 10:
                    fuzzy_variants = self._fuzzy_find_variants(clean, conn)
                    compound_split = self._find_compound_split(clean, conn)
                    if fuzzy_variants or compound_split:
                        all_forms = [f'"{clean}"'] + [f'"{v}"' for v in fuzzy_variants]
                        if compound_split:
                            all_forms.append(f'"{compound_split}"')
                        parts.append(f"({' OR '.join(all_forms)})")
                        any_expansion = True
                        exp_type = "fuzzy"
                        expanded_list = ([compound_split] if compound_split else []) + list(fuzzy_variants)
                        if compound_split:
                            exp_type = "fuzzy+split" if fuzzy_variants else "split"
                        expansions.append({
                            "original": clean,
                            "expanded": expanded_list,
                            "type": exp_type,
                        })
                        continue

            parts.append(f'"{clean}"')

        if any_expansion or len(parts) > 1:
            return " OR ".join(parts), expansions
        if parts:
            return parts[0], expansions
        escaped = query.replace('"', '""')
        return f'"{escaped}"', expansions

    def keyword_search(
        self,
        query: str,
        n_results: int = 5,
        session_id: Optional[str] = None,
    ) -> tuple[list[SearchResult], dict]:
        norm_query = _normalize_technical(query)
        with self.db.connection() as conn:
            safe_query, expansions = self._build_fts_query(norm_query, conn)
            query_info = {
                "normalized_query": norm_query,
                "fts_query": safe_query,
                "expansions": expansions,
            }
            try:
                fts_rows = conn.execute(
                    "SELECT rowid, rank FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY rank LIMIT ?",
                    [safe_query, n_results * 3],
                ).fetchall()
            except Exception:
                return [], query_info

            results: list[SearchResult] = []
            for row in fts_rows:
                rowid, rank = row[0], abs(row[1])
                meta = conn.execute(
                    """SELECT c.content, c.session_id, c.role, c.timestamp, c.metadata,
                              s.title, s.project_label
                       FROM chunks c JOIN sessions s ON c.session_id = s.session_id
                       WHERE c.id = ?""",
                    [rowid],
                ).fetchone()
                if not meta:
                    continue
                if session_id and meta["session_id"] != session_id:
                    continue

                # Fix 6a0f101: rank = abs(bm25_rank) cresce com a força do match -> rank / (1 + rank)
                results.append(SearchResult(
                    content=meta["content"],
                    session_id=meta["session_id"],
                    role=meta["role"],
                    timestamp=parse_iso_timestamp(meta["timestamp"]),
                    distance=rank,
                    score=rank / (1.0 + rank),
                    metadata=json.loads(meta["metadata"]) if meta["metadata"] else {},
                    session_title=meta["title"] or "",
                    project_label=meta["project_label"] or "",
                    chunk_id=rowid,
                    origin=self.origin,
                ))
                if len(results) >= n_results:
                    break
            return results, query_info

    def _apply_graph_boost(self, scored: dict[int, dict], query: str, conn) -> None:
        tokens = [w.strip(".,!?;:").lower() for w in query.split() if len(w.strip(".,!?;:")) >= 2]
        if not tokens or not scored:
            return
        try:
            placeholders = ",".join("?" for _ in tokens)
            ent_rows = conn.execute(
                f"SELECT id FROM entities WHERE LOWER(name) IN ({placeholders})",
                tokens,
            ).fetchall()
            if not ent_rows:
                return
            ent_ids = [r[0] for r in ent_rows]
            ent_ph = ",".join("?" for _ in ent_ids)
            chunk_ph = ",".join("?" for _ in scored)
            matches = conn.execute(
                f"""SELECT chunk_id, COUNT(DISTINCT entity_id) as cnt
                    FROM chunk_entities
                    WHERE entity_id IN ({ent_ph}) AND chunk_id IN ({chunk_ph})
                    GROUP BY chunk_id""",
                ent_ids + list(scored.keys()),
            ).fetchall()
            for r in matches:
                cid, cnt = r[0], r[1]
                if cid in scored:
                    scored[cid]["score"] *= (1.0 + min(0.15, 0.05 * cnt))
                    scored[cid]["sources"].append("graph")
        except Exception:
            pass

    def hybrid_search(
        self,
        query: str,
        n_results: int = 5,
        session_id: Optional[str] = None,
        precomputed_query_vector: Optional[list[float]] = None,
    ) -> tuple[list[SearchResult], dict]:
        with self.db.connection() as conn:
            vector_weight, text_weight, search_mode = self._classify_query_weights(query, conn)

        vector_results = self.search_vector(
            query,
            n_results * 2,
            session_id=session_id,
            precomputed_query_vector=precomputed_query_vector,
        )
        keyword_results, query_info = self.keyword_search(query, n_results * 2, session_id=session_id)
        query_info["search_mode"] = search_mode

        scored: dict[int, dict] = {}
        for r in vector_results:
            if r.chunk_id is not None:
                scored[r.chunk_id] = {
                    "result": r,
                    "score": vector_weight * r.score,
                    "sources": ["vector"],
                }

        for r in keyword_results:
            if r.chunk_id is None:
                continue
            if r.chunk_id in scored:
                scored[r.chunk_id]["score"] += text_weight * r.score
                scored[r.chunk_id]["sources"].append("fts5")
            else:
                scored[r.chunk_id] = {
                    "result": r,
                    "score": text_weight * r.score,
                    "sources": ["fts5"],
                }

        with self.db.connection() as conn:
            self._apply_graph_boost(scored, query, conn)

        ranked = sorted(scored.values(), key=lambda x: x["score"], reverse=True)
        ranked = [
            item for item in ranked
            if not (item["sources"] == ["vector"] and item["score"] < MIN_VECTOR_ONLY_SCORE)
        ]

        results: list[SearchResult] = []
        for item in ranked[:n_results]:
            r = item["result"]
            r.score = item["score"]
            r.sources = list(dict.fromkeys(item["sources"]))
            results.append(r)

        return results, query_info
