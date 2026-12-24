"""Language-neutral helpers for building call-graph facts from tree-sitter output."""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from importlib import resources

from tree_sitter import Node, Query
from tree_sitter_language_pack import get_language

from smritikosh.engine import sm
from smritikosh.indexing.strategies.ast import CAPTURE_PRIORITY
from smritikosh.models import Capture, Symbol

__all__ = ["Span", "definitions", "innermost", "one", "refs_query"]

#: (start byte, end byte, symbol id) of one definition.
Span = tuple[int, int, str]

_KINDS = {
    "definition.function": "function",
    "definition.class": "class",
    "definition.method": "method",
    "definition.class_init": "method",
    "definition.interface": "class",
    "definition.enum": "class",
}


@cache
def refs_query(language: str) -> Query | None:
    """Load queries/<language>/refs.scm, which finds calls and imports."""
    ref = resources.files("smritikosh.queries") / language / "refs.scm"
    if not ref.is_file():
        return None
    return Query(get_language(language), ref.read_text(encoding="utf-8"))


@sm.tracked
def definitions(
    path: str, captures: list[Capture]
) -> tuple[list[Symbol], list[Span], dict[str, Node]]:
    """Symbols from tags.scm captures, qualified by their enclosing classes.

    Also returns each definition's span, for finding a call's enclosing scope,
    and its node, so a language can read details such as base classes.
    """
    defs = sorted(
        _one_kind_per_node(c for c in captures if c.capture_name in _KINDS),
        key=lambda c: c.node.start_byte,
    )
    classes: list[Span] = []
    spans: list[Span] = []
    qualnames: dict[str, str] = {}
    symbols: list[Symbol] = []
    nodes: dict[str, Node] = {}
    for capture in defs:
        node = capture.node
        kind = _KINDS[capture.capture_name]
        parent = innermost(classes, node.start_byte, node.end_byte)
        qualname = f"{qualnames[parent]}.{capture.name}" if parent else capture.name
        symbol_id = f"{path}:{qualname}"
        if symbol_id in qualnames:
            symbol_id = f"{symbol_id}@{node.start_point[0] + 1}"
        qualnames[symbol_id] = qualname
        span = (node.start_byte, node.end_byte, symbol_id)
        spans.append(span)
        if kind == "class":
            classes.append(span)
        symbols.append(
            Symbol(
                id=symbol_id,
                name=capture.name,
                kind=kind,
                path=path,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                parent=parent,
            )
        )
        nodes[symbol_id] = node
    return symbols, spans, nodes


@sm.tracked
def _one_kind_per_node(captures: Iterable[Capture]) -> list[Capture]:
    """Keep one capture per node when a language tags it twice (an enum is both
    a class and an enum); the highest-priority capture wins, matching chunking."""
    best: dict[tuple[int, int], Capture] = {}
    for capture in captures:
        key = (capture.node.start_byte, capture.node.end_byte)
        current = best.get(key)
        if current is None or CAPTURE_PRIORITY.get(
            capture.capture_name, 0
        ) > CAPTURE_PRIORITY.get(current.capture_name, 0):
            best[key] = capture
    return list(best.values())


@sm.tracked
def innermost(spans: list[Span], start: int, end: int) -> str | None:
    """The id of the deepest definition containing the byte range, if any."""
    inside = [span for span in spans if span[0] <= start and end <= span[1]]
    return inside[-1][2] if inside else None


def one(ids: list[str]) -> str | None:
    """The only match, or None when there are none or several."""
    return ids[0] if len(ids) == 1 else None
