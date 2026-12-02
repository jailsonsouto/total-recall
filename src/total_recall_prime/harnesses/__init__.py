"""Registro central dos 3 HarnessAdapters."""

from .antigravity import AntigravityAdapter
from .base import DiscoveredItem, HarnessAdapter
from .claude_code import ClaudeCodeAdapter
from .codex import CodexAdapter


def get_adapter(harness: str) -> HarnessAdapter:
    if harness == "claude-code":
        return ClaudeCodeAdapter()
    if harness == "codex":
        return CodexAdapter()
    if harness == "antigravity":
        return AntigravityAdapter()
    raise ValueError(f"Harness desconhecido: {harness!r}")


__all__ = [
    "HarnessAdapter",
    "DiscoveredItem",
    "ClaudeCodeAdapter",
    "CodexAdapter",
    "AntigravityAdapter",
    "get_adapter",
]
