"""Shared helpers for call-graph tests: build per-file graphs and resolve edges."""

from __future__ import annotations

from textwrap import dedent

from tree_sitter import Parser
from tree_sitter_language_pack import get_language

from smritikosh.indexing.extractor import extract_file
from smritikosh.indexing.graph import graph_file, resolve
from smritikosh.models import CallSite, ParsedFile

_LANGUAGE_BY_EXT = {
    ".py": "python",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".ts": "typescript",
}


def _language_for(path: str) -> str:
    for ext, language in _LANGUAGE_BY_EXT.items():
        if path.endswith(ext):
            return language
    raise ValueError(f"no language for {path}")


def graph_one(path: str, source: str, language: str | None = None):
    source = dedent(source)
    language = language or _language_for(path)
    tree = Parser(get_language(language)).parse(source.encode())
    parsed = ParsedFile(path=path, language=language, content=source, tree=tree)
    return graph_file(parsed, extract_file(parsed, has_tags_scm=True))


def graph_edges(
    files: dict[str, str], *, possible: bool = False
) -> set[tuple[str, str]]:
    """Confirmed edges, or with `possible` only the possible ones."""
    edges = resolve(set(files), *_graph_all(files))
    return {(e.src, e.dst) for e in edges if e.possible == possible}


def graph_sites(files: dict[str, str]) -> list[CallSite]:
    """The call-site report, in source order."""
    sites: list[CallSite] = []
    resolve(set(files), *_graph_all(files), sites=sites)
    return sorted(sites, key=lambda s: (s.caller, s.line, s.column))


def _graph_all(files: dict[str, str]):
    symbols, calls, imports = [], [], []
    for path, source in files.items():
        s, c, i = graph_one(path, source)
        symbols += s
        calls += c
        imports += i
    return symbols, calls, imports
