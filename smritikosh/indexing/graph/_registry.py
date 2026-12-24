"""The languages with call-graph support, keyed by the router's language name."""

from __future__ import annotations

from smritikosh.indexing.graph._contract import LanguageGraph

__all__ = ["for_language", "owns", "register", "registered"]

_GRAPHS: dict[str, LanguageGraph] = {}


def register(graph: LanguageGraph) -> None:
    """Add or replace the graph for each of ``graph.languages``."""
    for language in graph.languages:
        _GRAPHS[language] = graph


def for_language(language: str) -> LanguageGraph | None:
    return _GRAPHS.get(language)


def registered() -> list[LanguageGraph]:
    """Each graph once, even when it serves several languages."""
    return list(dict.fromkeys(_GRAPHS.values()))


def owns(graph: LanguageGraph, path: str) -> bool:
    """Stored rows carry only a path, so resolution routes them by extension."""
    return path.lower().endswith(graph.extensions)
