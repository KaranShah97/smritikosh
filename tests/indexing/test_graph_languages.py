"""Tests for routing files and stored rows to each language's call graph."""

import pytest

from smritikosh.indexing.graph import _registry, graph_file, registered, resolve
from smritikosh.indexing.graph._contract import LanguageGraph
from smritikosh.indexing.pipeline._router import _build_router
from smritikosh.models import Call, Edge, ParsedFile, Symbol

_FAKE_SYMBOL = Symbol("x.fk:helper", "helper", "function", "x.fk", 1, 1, None)


class _FakeGraph(LanguageGraph):
    language = "fake"
    extensions = (".fk",)

    def __init__(self) -> None:
        self.seen: tuple | None = None

    def extract(self, parsed, captures):
        return [_FAKE_SYMBOL], [], []

    def resolve(self, paths, symbols, calls, imports, sites):
        self.seen = (paths, symbols, calls, imports)
        return [Edge("x.fk:run", "x.fk:helper", "x.fk", 2)]


@pytest.fixture()
def fake(monkeypatch: pytest.MonkeyPatch) -> _FakeGraph:
    graph = _FakeGraph()
    monkeypatch.setitem(_registry._GRAPHS, graph.language, graph)
    return graph


def test_should_extract_with_the_registered_language(fake: _FakeGraph) -> None:
    parsed = ParsedFile(path="x.fk", language="fake", content="", tree=None)

    assert graph_file(parsed, []) == ([_FAKE_SYMBOL], [], [])


def test_should_resolve_each_language_against_its_own_rows(fake: _FakeGraph) -> None:
    python = [
        Symbol("a.py:helper", "helper", "function", "a.py", 1, 1, None),
        Symbol("a.py:run", "run", "function", "a.py", 2, 2, None),
    ]
    calls = [
        Call("a.py", "a.py:run", None, "helper", 2),
        Call("x.fk", "x.fk:run", None, "helper", 2),
    ]

    edges = resolve({"a.py", "x.fk"}, [*python, _FAKE_SYMBOL], calls, [])

    assert fake.seen == ({"x.fk"}, [_FAKE_SYMBOL], [calls[1]], [])
    assert {(e.src, e.dst) for e in edges} == {
        ("a.py:run", "a.py:helper"),
        ("x.fk:run", "x.fk:helper"),
    }


def test_every_graph_language_matches_the_file_router() -> None:
    router = _build_router()

    for graph in registered():
        for extension in graph.extensions:
            route = router.route(f"file{extension}")
            assert route is not None and route.language == graph.language
