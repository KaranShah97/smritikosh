"""What a language must provide to take part in the call graph."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from smritikosh.models import Call, CallSite, Capture, Edge, Import, ParsedFile, Symbol

__all__ = ["FileGraph", "LanguageGraph"]

FileGraph = tuple[list[Symbol], list[Call], list[Import]]


class LanguageGraph(ABC):
    """One language's rules for finding calls and matching them to definitions.

    ``extract`` runs per file inside the memoized indexing pipeline, so every
    function it relies on must be ``@sm.tracked``; otherwise editing it would
    not invalidate files indexed before the edit. ``resolve`` runs over all of
    the language's stored files on every index run and needs no tracking.

    ``Call.receiver`` and ``Symbol.facts`` use a notation that belongs to the
    language: ``extract`` writes them and only the same ``resolve`` reads them.
    A language may add any key to ``facts``. These keys mean the same in every
    language, so code outside a graph may rely on them:

    - ``traits``: flags such as ``"abstract"`` (a declaration that is never
      the code that runs) or ``"async"``.
    - ``returns``: the declared result type; a list for several values.
    - ``constructs``: the concrete types a factory builds.
    - ``holds``: the type of a module-level instance.
    """

    #: The router's language names for the files this graph extracts. A graph
    #: resolves all of them together, so calls can cross between them.
    languages: ClassVar[tuple[str, ...]]
    #: Stored paths this graph resolves. Must match the router's extensions.
    extensions: ClassVar[tuple[str, ...]]

    @abstractmethod
    def extract(self, parsed: ParsedFile, captures: list[Capture]) -> FileGraph:
        """Return the definitions, calls and imports of one file."""

    @abstractmethod
    def resolve(
        self,
        paths: set[str],
        symbols: list[Symbol],
        calls: list[Call],
        imports: list[Import],
        sites: list[CallSite] | None,
    ) -> list[Edge]:
        """Match this language's calls to definitions in its own files.

        When ``sites`` is given, append one entry per reported call occurrence.
        """
