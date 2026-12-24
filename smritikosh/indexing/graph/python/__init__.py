"""Python call graph: static inference for a dynamically typed language.

``_extract`` records, per file, what each name may hold. ``_resolve`` then
matches calls to definitions across files. ``_receivers`` reads Python
expressions and type hints for both.
"""

from __future__ import annotations

from smritikosh.indexing.graph._contract import FileGraph, LanguageGraph
from smritikosh.indexing.graph.python._extract import extract_file
from smritikosh.indexing.graph.python._resolve import resolve_calls
from smritikosh.models import Call, CallSite, Capture, Edge, Import, ParsedFile, Symbol

__all__ = ["PythonGraph"]


class PythonGraph(LanguageGraph):
    languages = ("python",)
    extensions = (".py",)

    def extract(self, parsed: ParsedFile, captures: list[Capture]) -> FileGraph:
        return extract_file(parsed, captures)

    def resolve(
        self,
        paths: set[str],
        symbols: list[Symbol],
        calls: list[Call],
        imports: list[Import],
        sites: list[CallSite] | None,
    ) -> list[Edge]:
        return resolve_calls(paths, symbols, calls, imports, sites)
