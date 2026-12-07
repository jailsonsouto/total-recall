"""
core/models.py — Modelos e Formatadores Unificados (3 Origens + 5 Formatos)
===========================================================================

Inclui todos os refinamentos empíricos acumulados:
- Normalização sem acento (`_strip_accents`) alinhada ao FTS5 `unicode61`.
- Barra de cobertura por termo (`█ literal · ▒ fuzzy/abrev · ░ ausente`).
- Janela de preview centralizada no match (`preview_window`), estendida por fallback.
- Formatos `context`, `pointers` (dedup por sessão), `table` e serialização `json`.
- Selos explícitos para `[CLAUDE-CODE]`, `[CODEX]` e `[ANTIGRAVITY]`.
"""

import re
import textwrap
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

_ANSI_YELLOW = "\033[43m\033[30m"
_ANSI_RESET = "\033[0m"

_ORIGIN_LABELS = {
    "claude-code": "CLAUDE-CODE",
    "codex": "CODEX",
    "antigravity": "ANTIGRAVITY",
}

_EXPANSION_TYPE_LABELS = {
    "fuzzy": "fuzzy",
    "abbreviation": "abrev",
    "split": "composta",
    "fuzzy+split": "fuzzy+composta",
}

_COVERAGE_CHARS = {
    "literal": "█",
    "fuzzy": "▒",
    "ausente": "░",
}

COVERAGE_LEGEND = "█ literal · ▒ fuzzy/abrev · ░ ausente"
_CIRCLED_DIGITS = [chr(0x2460 + i) for i in range(20)]


def _strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(c)
    )


def origin_plain(origin: str) -> str:
    return _ORIGIN_LABELS.get(origin, origin.upper())


def origin_label(origin: str) -> str:
    return f"[{origin_plain(origin)}]"


def expansion_label(exp_type: str) -> str:
    return _EXPANSION_TYPE_LABELS.get(exp_type, exp_type)


def circled_number(n: int) -> str:
    if 1 <= n <= len(_CIRCLED_DIGITS):
        return _CIRCLED_DIGITS[n - 1]
    return f"({n})"


def age_label(ts: Optional[datetime]) -> str:
    if not ts:
        return "?"
    now = datetime.now(timezone.utc)
    t = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    seconds = max(0.0, (now - t).total_seconds())
    days = int(seconds // 86400)
    if days == 0:
        hours = int(seconds // 3600)
        return f"ha {hours}h" if hours > 0 else "agora"
    if days < 30:
        return f"ha {days}d"
    return f"ha {days // 30}m"


def term_coverage(content: str, query_terms: list[str], expansions: list[dict]) -> list[str]:
    content_folded = _strip_accents(content.lower())
    exp_map = {e["original"]: e.get("expanded", []) for e in expansions}
    levels = []
    for term in query_terms:
        if _strip_accents(term) in content_folded:
            levels.append("literal")
            continue
        variants = exp_map.get(term, [])
        if any(_strip_accents(v.lower()) in content_folded for v in variants if v):
            levels.append("fuzzy")
        else:
            levels.append("ausente")
    return levels


def render_coverage_bar(levels: list[str], total_width: int = 10) -> str:
    if not levels:
        return "—"
    seg_width = max(1, total_width // len(levels))
    segments = [_COVERAGE_CHARS.get(level, "░") * seg_width for level in levels]
    return "[" + "|".join(segments) + "]"


def relative_percent(score: float, top_score: float) -> int:
    if top_score <= 0:
        return 0
    return round(min(1.0, score / top_score) * 100)


_MD_PROTECTED_RE = re.compile(
    r"```[\s\S]*?```"
    r"|\*\*`[^`\n]+`\*\*"
    r"|https?://[^\s)\]>\"'`]+"
    r"|`[^`\n]+`"
)


def highlight_text(text: str, terms: list[str], mode: str = "ansi") -> str:
    if not terms or not text:
        return text
    escaped = [re.escape(t) for t in terms if t]
    if not escaped:
        return text
    pattern = re.compile(f"({'|'.join(escaped)})", re.IGNORECASE)
    if mode == "ansi":
        return pattern.sub(lambda m: f"{_ANSI_YELLOW}{m.group()}{_ANSI_RESET}", text)
    if mode == "markdown":
        out: list[str] = []
        last_end = 0
        for seg in _MD_PROTECTED_RE.finditer(text):
            start, end = seg.span()
            if start > last_end:
                plain = text[last_end:start]
                out.append(pattern.sub(lambda m: f"**`{m.group()}`**", plain))
            token = seg.group(0)
            if token.startswith("```") or token.startswith("**`") or token.startswith(("http://", "https://")):
                out.append(token)
            elif token.startswith("`") and token.endswith("`"):
                inner = token[1:-1]
                if pattern.search(inner):
                    out.append(f"**{token}**")
                else:
                    out.append(token)
            else:
                out.append(token)
            last_end = end
        if last_end < len(text):
            plain = text[last_end:]
            out.append(pattern.sub(lambda m: f"**`{m.group()}`**", plain))
        return "".join(out)
    return text


def extract_query_terms(query: str) -> list[str]:
    terms = []
    for word in query.lower().split():
        clean = word.strip(".,!?;:")
        if clean and len(clean) >= 2:
            terms.append(clean)
    return terms


def _find_first_term_pos(content: str, terms: list[str]) -> Optional[int]:
    escaped = [re.escape(t) for t in terms if t]
    if not escaped:
        return None
    pattern = re.compile(f"({'|'.join(escaped)})", re.IGNORECASE)
    match = pattern.search(content)
    return match.start() if match else None


def _find_term_positions(content: str, terms: list[str]) -> list[int]:
    positions = []
    for term in terms:
        if term:
            pos = _find_first_term_pos(content, [term])
            if pos is not None:
                positions.append(pos)
    return positions


def preview_window(
    content: str,
    priority_terms: list[str],
    fallback_terms: list[str],
    width: int = 300,
    max_width: Optional[int] = None,
) -> str:
    if max_width is None:
        max_width = width * 2
    if len(content) <= width:
        return content.replace("\n", " ")

    priority_positions = _find_term_positions(content, priority_terms)
    if priority_positions:
        merged = priority_positions + _find_term_positions(content, fallback_terms)
        first_pos, last_pos = min(merged), max(merged)
        span = last_pos - first_pos
        if span > 0 and span <= (max_width - width):
            center = (first_pos + last_pos) // 2
            target_width = min(max_width, span + width)
        else:
            center = min(priority_positions)
            target_width = width
    else:
        positions = _find_term_positions(content, fallback_terms)
        if not positions:
            return content[:width].replace("\n", " ") + "..."
        first_pos, last_pos = min(positions), max(positions)
        span = last_pos - first_pos
        if span > 0 and span <= (max_width - width):
            center = (first_pos + last_pos) // 2
            target_width = min(max_width, span + width)
        else:
            center = first_pos
            target_width = width

    half = target_width // 2
    start = max(0, center - half)
    end = min(len(content), start + target_width)
    start = max(0, end - target_width)

    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(content) else ""
    window = content[start:end].replace("\n", " ")
    return f"{prefix}{window}{suffix}"


@dataclass
class SessionInfo:
    session_id: str
    harness: str
    project_path: str
    project_label: str
    title: str
    started_at: Optional[datetime]
    ended_at: Optional[datetime]
    user_messages: int
    asst_messages: int
    file_path: str
    file_size: int = 0
    is_subagent: bool = False
    parent_session_id: Optional[str] = None


@dataclass
class Chunk:
    id: Optional[int]
    session_id: str
    role: str
    content: str
    timestamp: Optional[datetime]
    chunk_index: int
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    has_embedding: bool = True
    metadata: dict = field(default_factory=dict)


@dataclass
class SearchResult:
    content: str
    session_id: str
    role: str
    timestamp: Optional[datetime]
    distance: float
    score: float = 0.0
    metadata: dict = field(default_factory=dict)
    session_title: str = ""
    project_label: str = ""
    sources: list[str] = field(default_factory=list)
    chunk_id: Optional[int] = None
    origin: str = "claude-code"

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "origin": self.origin,
            "session_id": self.session_id,
            "session_title": self.session_title,
            "project_label": self.project_label,
            "role": self.role,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "score": round(self.score, 4),
            "sources": self.sources,
            "content": self.content,
            "metadata": self.metadata,
        }


@dataclass
class RecallContext:
    query: str
    results: list[SearchResult]
    sessions_searched: int
    total_chunks: int
    query_info: dict = field(default_factory=dict)

    def collect_highlight_terms(self) -> list[str]:
        terms = set()
        for word in self.query.lower().split():
            clean = word.strip(".,!?;:")
            if clean and len(clean) >= 2:
                terms.add(clean)
        for exp in self.query_info.get("expansions", []):
            for expanded in exp.get("expanded", []):
                terms.add(expanded.lower())
        return sorted(terms, key=len, reverse=True)

    def format_for_context(self) -> str:
        if not self.results:
            return (
                f"Nenhum resultado encontrado para: \"{self.query}\"\n"
                f"({self.sessions_searched} sessões indexadas, "
                f"{self.total_chunks} chunks no banco)"
            )

        lines = [
            f"## Resultados para: \"{self.query}\"",
            f"*{len(self.results)} resultados de {self.sessions_searched} sessões indexadas*\n",
        ]
        expansions = self.query_info.get("expansions", [])
        if expansions:
            exp_parts = [
                f"{expansion_label(e['type'])}: {e['original']} → {', '.join(e['expanded'][:3])}"
                for e in expansions
            ]
            lines.append(f"*Expansões: {'; '.join(exp_parts)}*\n")

        highlight_terms = self.collect_highlight_terms()
        for i, r in enumerate(self.results, 1):
            ts = r.timestamp.strftime("%d/%m/%Y %H:%M") if r.timestamp else "?"
            sources_str = " + ".join(s.upper() for s in r.sources) if r.sources else "?"
            lines.append(f"### {i}. {origin_label(r.origin)} {r.project_label} — {r.session_title}")
            lines.append(f"*Sessão `{r.session_id[:8]}` | {ts} | score: {r.score:.3f} | {sources_str}*")
            lines.append(f"\n{highlight_text(r.content, highlight_terms, mode='markdown')}\n")
            lines.append("---\n")
        return "\n".join(lines)

    def format_pointers(self, max_full_sessions: int = 4) -> str:
        if not self.results:
            return self.format_for_context()

        quoted_sessions: set[tuple[str, str]] = set()
        full: list[tuple[int, SearchResult]] = []
        rest: list[tuple[int, SearchResult]] = []
        for idx, r in enumerate(self.results, 1):
            key = (r.origin, r.session_id)
            if key not in quoted_sessions and len(quoted_sessions) < max_full_sessions:
                quoted_sessions.add(key)
                full.append((idx, r))
            else:
                rest.append((idx, r))

        lines = [
            f"## Resultados para: \"{self.query}\"",
            f"*{len(self.results)} resultados de {self.sessions_searched} sessões indexadas — "
            f"melhor hit de {len(full)} sessão(ões) citado na íntegra, restante como ponteiros*\n",
        ]
        highlight_terms = self.collect_highlight_terms()
        query_terms = extract_query_terms(self.query)

        for i, r in full:
            ts = r.timestamp.strftime("%d/%m/%Y %H:%M") if r.timestamp else "?"
            sources_str = " + ".join(s.upper() for s in r.sources) if r.sources else "?"
            lines.append(f"### [{i}] {origin_label(r.origin)} {r.project_label} — {r.session_title}")
            lines.append(f"*Sessão `{r.session_id[:8]}` | {ts} | score: {r.score:.3f} | {sources_str}*")
            lines.append(f"\n{highlight_text(r.content, highlight_terms, mode='markdown')}\n")
            lines.append("---\n")

        if rest:
            lines.append("### Ponteiros (drill-down sob demanda)")
            for i, r in rest:
                ts = r.timestamp.strftime("%d/%m/%Y") if r.timestamp else "?"
                preview = preview_window(r.content, query_terms, highlight_terms, width=120)
                repeat = " (sessão já citada)" if (r.origin, r.session_id) in quoted_sessions else ""
                lines.append(
                    f"- [{i}] {origin_label(r.origin)} `{r.session_id[:8]}`{repeat} | {ts} | {r.score:.2f} | "
                    f"{r.project_label} — {preview}"
                )
        return "\n".join(lines)

    def format_table(self, use_color: bool = False) -> str:
        if not self.results:
            return f"Nenhum resultado para: \"{self.query}\""

        query_terms = extract_query_terms(self.query)
        expansions = self.query_info.get("expansions", [])
        highlight_terms = self.collect_highlight_terms()
        top_score = self.results[0].score if self.results else 0.0

        out: list[str] = []
        if query_terms:
            legend = " ".join(f"{circled_number(i)}{t}" for i, t in enumerate(query_terms, 1))
            out.append(f"Termos: {legend}     {COVERAGE_LEGEND}\n")
        else:
            out.append(
                "Termos: nenhum termo específico o suficiente pra medir "
                "cobertura — resultados ordenados só por relevância\n"
            )

        rows = []
        for i, r in enumerate(self.results, 1):
            levels = term_coverage(r.content, query_terms, expansions)
            bar = render_coverage_bar(levels)
            pct = relative_percent(r.score, top_score)
            fonte = " + ".join(s.upper() for s in r.sources) if r.sources else "?"
            origem = origin_plain(r.origin)
            sessao = f"{r.project_label} · {r.session_id[:8]}" if r.project_label else r.session_id[:8]
            idade = age_label(r.timestamp).replace("ha ", "")
            rows.append({
                "idx": str(i),
                "relevancia": f"{bar} {pct}%",
                "fonte": fonte,
                "origem": origem,
                "sessao": sessao,
                "idade": idade,
                "result": r,
            })

        headers = {
            "idx": "#",
            "relevancia": "Relevância",
            "fonte": "Fonte",
            "origem": "Origem",
            "sessao": "Sessão",
            "idade": "Idade",
        }
        cols = ["idx", "relevancia", "fonte", "origem", "sessao", "idade"]
        widths = {c: max(len(headers[c]), max((len(row[c]) for row in rows), default=0)) for c in cols}

        def _fmt_row(values: dict) -> str:
            return "  ".join(values[c].ljust(widths[c]) for c in cols)

        out.append(_fmt_row(headers))
        out.append(_fmt_row({c: "─" * widths[c] for c in cols}))

        for row in rows:
            out.append(_fmt_row(row))
            r = row["result"]
            preview = preview_window(r.content, query_terms, highlight_terms, width=280)
            if use_color and highlight_terms:
                preview = highlight_text(preview, highlight_terms, mode="ansi")
            for line in textwrap.wrap(preview, width=78) or [""]:
                out.append(f"    ┃ {line}")
            out.append("")

        return "\n".join(out)
