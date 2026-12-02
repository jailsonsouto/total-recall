"""
core/config.py — Configuração central do Total Recall Prime (Isolado)
=====================================================================

Diretório próprio `~/.total-recall-prime/` (100% isolado dos 3 bancos atuais).
Cada harness tem seu banco isolado em `~/.total-recall-prime/stores/<harness>.db`.
"""

import os
from pathlib import Path

HARNESSES = ("claude-code", "codex", "antigravity")

DATA_DIR = Path(
    os.getenv("TOTAL_RECALL_PRIME_DATA", str(Path.home() / ".total-recall-prime"))
)
STORES_DIR = DATA_DIR / "stores"
CLIPS_PATH = DATA_DIR / "clips"
EXPORTS_PATH = DATA_DIR / "exports"

# Caminhos legados (usados EXCLUSIVAMENTE em modo read-only pelo comando import-legacy)
LEGACY_DB_PATHS: dict[str, Path] = {
    "claude-code": Path.home() / ".total-recall" / "total-recall.db",
    "codex": Path.home() / ".total-recall-codex" / "total-recall-codex.db",
    "antigravity": Path.home() / ".total-recall-antigravity" / "total-recall-antigravity.db",
}


def store_db_path(harness: str, data_dir: Path | None = None) -> Path:
    if harness not in HARNESSES:
        raise ValueError(f"Harness inválido: {harness!r}. Use um de {HARNESSES}.")
    base = (data_dir / "stores") if data_dir else STORES_DIR
    return base / f"{harness}.db"


# ── Embedding (Invariante BRAINIAC_DIGEST: qwen3-embedding:4b, 1024d) ──
EMBED_PROVIDER = os.getenv("TOTAL_RECALL_PRIME_EMBED_PROVIDER", "ollama")
OLLAMA_BASE_URL = os.getenv("TOTAL_RECALL_PRIME_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_EMBED_MODEL = os.getenv("TOTAL_RECALL_PRIME_OLLAMA_MODEL", "qwen3-embedding:4b")
EMBEDDING_DIMENSIONS = int(os.getenv("TOTAL_RECALL_PRIME_EMBEDDING_DIMENSIONS", "1024"))
OLLAMA_TIMEOUT = float(os.getenv("TOTAL_RECALL_PRIME_OLLAMA_TIMEOUT", "60"))
OLLAMA_FALLBACK_TIMEOUT = float(os.getenv("TOTAL_RECALL_PRIME_OLLAMA_FALLBACK_TIMEOUT", "15"))
OLLAMA_EMBED_BATCH_SIZE = int(os.getenv("TOTAL_RECALL_PRIME_OLLAMA_BATCH_SIZE", "16"))
EMBED_USE_QUERY_INSTRUCTION = os.getenv("TOTAL_RECALL_PRIME_EMBED_USE_QUERY_INSTRUCTION", "true").lower() == "true"

EMBED_QUERY_INSTRUCTION = (
    "Given a search query in Portuguese or English, retrieve relevant "
    "conversation passages, architectural decisions, or code diagnostics that match the user's intent."
)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_EMBED_MODEL = os.getenv("TOTAL_RECALL_PRIME_OPENAI_MODEL", "text-embedding-3-small")

# ── Busca Híbrida V03 + Fuzzy + MMR + Decay ───────────────────────
VECTOR_WEIGHT = 0.7
TEXT_WEIGHT = 0.3
ADAPTIVE_VECTOR_WEIGHT_SPECIFIC = 0.25
ADAPTIVE_TEXT_WEIGHT_SPECIFIC = 0.75
MIN_VECTOR_ONLY_SCORE = float(os.getenv("TOTAL_RECALL_PRIME_MIN_SCORE", "0.35"))

FUZZY_THRESHOLD = float(os.getenv("TOTAL_RECALL_PRIME_FUZZY_THRESHOLD", "0.70"))
FUZZY_MAX_EXPANSIONS = int(os.getenv("TOTAL_RECALL_PRIME_FUZZY_MAX_EXPANSIONS", "5"))
FUZZY_MIN_TOKEN_LENGTH = int(os.getenv("TOTAL_RECALL_PRIME_FUZZY_MIN_TOKEN_LENGTH", "4"))

DECAY_HALF_LIFE_DAYS = 30
MMR_LAMBDA = 0.7

# ── Chunking ──────────────────────────────────────────────────────
MAX_CHUNK_CHARS = 1500
CHUNK_OVERLAP_CHARS = 200
INDEX_SUBAGENTS = os.getenv("TOTAL_RECALL_PRIME_INDEX_SUBAGENTS", "true").lower() != "false"
