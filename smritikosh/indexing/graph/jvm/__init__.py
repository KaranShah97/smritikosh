"""Java and Kotlin call graph, resolved together so calls cross between them.

``_extract`` records per file each call's receiver as a chain of fields and
calls, such as ``repo.load(1).items``. ``_resolve`` evaluates those chains
against declared types across files. ``_chains`` reads expressions and types
into that notation.
"""

from __future__ import annotations

from smritikosh.indexing.graph._contract import FileGraph, LanguageGraph
from smritikosh.indexing.graph.jvm._extract import extract_file
from smritikosh.indexing.graph.jvm._resolve import resolve_calls
from smritikosh.models import Call, CallSite, Capture, Edge, Import, ParsedFile, Symbol

__all__ = ["JvmGraph"]


class JvmGraph(LanguageGraph):
    languages = ("java", "kotlin")
    extensions = (".java", ".kt", ".kts")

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
        return resolve_calls(symbols, calls, imports, sites)
