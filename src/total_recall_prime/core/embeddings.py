"""
core/embeddings.py — Provedor de Embeddings com Batching Nativo (Ollama / OpenAI)
=================================================================================

Une o instruction-awareness do Qwen3-Embedding:4B (1024d) com:
1. Batching nativo (`embed_documents` com `truncate=True`) — ~8x mais rápido que 1 por HTTP.
2. Fallback unitário com timeout curto (`embed_document_fallback`) sem desligar o provedor.
"""

import hashlib
import json
import urllib.request
from abc import ABC, abstractmethod
from typing import Optional

from .config import (
    EMBED_PROVIDER,
    EMBED_QUERY_INSTRUCTION,
    EMBED_USE_QUERY_INSTRUCTION,
    EMBEDDING_DIMENSIONS,
    OLLAMA_BASE_URL,
    OLLAMA_EMBED_MODEL,
    OLLAMA_FALLBACK_TIMEOUT,
    OLLAMA_TIMEOUT,
    OPENAI_API_KEY,
    OPENAI_EMBED_MODEL,
)


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Embeda query de busca (com instrução quando aplicável)."""

    @abstractmethod
    def embed_document(self, text: str) -> list[float]:
        """Embeda documento/chunk cru."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_document(t) for t in texts]

    def embed_document_fallback(self, text: str) -> list[float]:
        return self.embed_document(text)

    @abstractmethod
    def dimensions(self) -> int:
        pass

    @property
    def model_name(self) -> str:
        return "unknown"

    def text_hash(self, text: str) -> str:
        key = f"{self.model_name}:{self.dimensions()}:{text}"
        return hashlib.sha256(key.encode("utf-8")).hexdigest()


class OllamaEmbedProvider(EmbeddingProvider):
    """Provedor local via API HTTP `/api/embed` do Ollama com `truncate=True` e timeouts explícitos."""

    def __init__(
        self,
        model: str = OLLAMA_EMBED_MODEL,
        dims: int = EMBEDDING_DIMENSIONS,
        base_url: str = OLLAMA_BASE_URL,
        timeout: float = OLLAMA_TIMEOUT,
        fallback_timeout: float = OLLAMA_FALLBACK_TIMEOUT,
    ):
        self._model = model
        self._dims = dims
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._fallback_timeout = fallback_timeout

    def _call_api(self, inputs: list[str], timeout: float) -> list[list[float]]:
        url = f"{self._base_url}/api/embed"
        payload = json.dumps({
            "model": self._model,
            "input": inputs,
            "truncate": True,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            vectors = body.get("embeddings", [])
            return [v[: self._dims] if len(v) > self._dims else v for v in vectors]

    def embed_query(self, text: str) -> list[float]:
        if EMBED_USE_QUERY_INSTRUCTION:
            formatted = f"Instruct: {EMBED_QUERY_INSTRUCTION}\nQuery: {text}"
        else:
            formatted = text
        return self._call_api([formatted], timeout=self._timeout)[0]

    def embed_document(self, text: str) -> list[float]:
        return self._call_api([text], timeout=self._timeout)[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self._call_api(texts, timeout=self._timeout)

    def embed_document_fallback(self, text: str) -> list[float]:
        return self._call_api([text], timeout=self._fallback_timeout)[0]

    def dimensions(self) -> int:
        return self._dims

    @property
    def model_name(self) -> str:
        return self._model


class OpenAIEmbedProvider(EmbeddingProvider):
    def __init__(self):
        if not OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY não configurada.")

    def _call_openai(self, inputs: list[str]) -> list[list[float]]:
        from openai import OpenAI
        client = OpenAI(api_key=OPENAI_API_KEY)
        resp = client.embeddings.create(input=inputs, model=OPENAI_EMBED_MODEL)
        return [d.embedding for d in resp.data]

    def embed_query(self, text: str) -> list[float]:
        return self._call_openai([text])[0]

    def embed_document(self, text: str) -> list[float]:
        return self._call_openai([text])[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self._call_openai(texts)

    def dimensions(self) -> int:
        return 1536

    @property
    def model_name(self) -> str:
        return OPENAI_EMBED_MODEL


def get_embedding_provider(verify_online: bool = True) -> Optional[EmbeddingProvider]:
    """Retorna o provedor configurado, ou None se indisponível (graceful degradation na inicialização)."""
    try:
        if EMBED_PROVIDER == "ollama":
            provider = OllamaEmbedProvider()
            if verify_online:
                provider.embed_document_fallback("ok")
            return provider
        if EMBED_PROVIDER == "openai":
            return OpenAIEmbedProvider()
        return None
    except Exception:
        return None
