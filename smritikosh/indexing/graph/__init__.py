"""Call graph: per-file symbols, calls and imports, resolved once all files are in.

These entry points are language-neutral. Each supported language registers a
``LanguageGraph`` below; a language without one contributes no symbols, calls
or edges.
"""

from __future__ import annotations

from smritikosh.engine import sm
from smritikosh.indexing.graph._contract import FileGraph, LanguageGraph
from smritikosh.indexing.graph._registry import (
    for_language,
    owns,
    register,
    registered,
)
from smritikosh.indexing.graph.jvm import JvmGraph
from smritikosh.indexing.graph.python import PythonGraph
from smritikosh.models import Call, CallSite, Capture, Edge, Import, ParsedFile, Symbol

__all__ = ["LanguageGraph", "graph_file", "register", "registered", "resolve"]

register(PythonGraph())
register(JvmGraph())


@sm.tracked
def graph_file(parsed: ParsedFile, captures: list[Capture]) -> FileGraph:
    graph = for_language(parsed.language)
    if graph is None:
        return [], [], []
    return graph.extract(parsed, captures)


def resolve(
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
    *,
    sites: list[CallSite] | None = None,
) -> list[Edge]:
    """Resolve each graph against its own files only. Calls never cross graphs."""
    edges: list[Edge] = []
    for graph in registered():
        edges += graph.resolve(
            {p for p in paths if owns(graph, p)},
            [s for s in symbols if owns(graph, s.path)],
            [c for c in calls if owns(graph, c.path)],
            [i for i in imports if owns(graph, i.path)],
            sites,
        )
    return edges
