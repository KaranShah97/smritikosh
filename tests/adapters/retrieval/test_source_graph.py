"""Tests for the call-graph queries on the DuckDB source reader."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from smritikosh.adapters.retrieval.source import DuckDBSourceReader
from smritikosh.adapters.storage.duckdb import DuckDBAdapter
from smritikosh.engine import _memo
from smritikosh.indexing.pipeline import build_index
from smritikosh.models import ImpactRow
from smritikosh.ports.embedder import Embedder

FILES = {
    "app/__init__.py": "",
    "app/util.py": "def helper():\n    pass\n",
    "app/other.py": "class Box:\n    def helper(self):\n        pass\n",
    "app/service.py": (
        "from app.util import helper\n"
        "\n"
        "\n"
        "def run():\n"
        "    helper()\n"
        "    helper()\n"
        "\n"
        "\n"
        "def unknown(client):\n"
        "    client.helper()\n"
    ),
    "app/api.py": "from app.service import run\n\n\ndef handle():\n    run()\n",
    "app/loop.py": "def ping():\n    pong()\n\n\ndef pong():\n    ping()\n",
    "app/fees.py": (
        "class Other:\n"
        "    def check(self): Fee().unused()\n"
        "class Fee:\n"
        "    def compute(self): self.select(); self.amount(); Other().check()\n"
        "    def select(self): self.eligible(); self.eligible()\n"
        "    def eligible(self): self.select(); self.compute()\n"
        "    def amount(self): self.eligible()\n"
        "    def unused(self): pass\n"
        "    def uncertain(self, flag): choose(flag).check()\n"
        "    def check(self): self.unused()\n"
        "def choose(flag): return Fee() if flag else Other()\n"
    ),
    "app/jobs.py": (
        "def finish(): pass\n"
        "class First:\n    def start(self): finish()\n"
        "class Second:\n    def start(self): pass\n"
        "def choose(flag): return First() if flag else Second()\n"
        "def begin(flag): choose(flag).start()\n"
    ),
    "app/calls.py": (
        "import logging\n"
        "import decimal as money\n"
        "from third_party import send\n"
        "from app.other import Box\n"
        "log = logging.getLogger()\n"
        "def inspect(obj):\n"
        "    Box.helper(); obj.helper(); Box.missing()\n"
        "    log.info('ok'); money.Decimal(0); send()\n"
    ),
}


class _Embedder(Embedder):
    dims = 4
    model_id = "stub:4"

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]

    def encode_queries(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


JAVA_FILES = {
    "app/Repo.java": "package app;\n\nclass Repo {\n    void save() {}\n}\n",
    "app/Service.java": (
        "package app;\n"
        "\n"
        "class Service {\n"
        "    Repo repo;\n"
        "    void run() {\n"
        "        repo.save();\n"
        "    }\n"
        "}\n"
    ),
    "app/Api.java": (
        "package app;\n"
        "\n"
        "class Api {\n"
        "    Service service;\n"
        "    void handle() {\n"
        "        service.run();\n"
        "    }\n"
        "}\n"
    ),
}


KOTLIN_FILES = {
    "app/Repo.kt": "package app\n\nclass Repo {\n    fun save() {}\n}\n",
    "app/Service.kt": (
        "package app\n"
        "\n"
        "class Service(private val repo: Repo) {\n"
        "    fun run() {\n"
        "        repo.save()\n"
        "    }\n"
        "}\n"
    ),
    "app/Api.kt": (
        "package app\n"
        "\n"
        "class Api(private val service: Service) {\n"
        "    fun handle() {\n"
        "        service.run()\n"
        "    }\n"
        "}\n"
    ),
}


def _reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> Iterator[DuckDBSourceReader]:
    # build_index leaves the global memo store on the connection closed below.
    monkeypatch.setattr(_memo, "_memo_store", _memo._memo_store)
    repo: Path = tmp_path / "repo"
    for name, source in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(source)
    db_path: str = str(tmp_path / "index.duckdb")
    storage = DuckDBAdapter(db_path)
    build_index(str(repo), embedder=_Embedder(), storage=storage)
    storage.close()
    with DuckDBSourceReader(db_path) as reader:
        yield reader


@pytest.fixture()
def reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DuckDBSourceReader]:
    yield from _reader(tmp_path, monkeypatch, FILES)


@pytest.fixture()
def java_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DuckDBSourceReader]:
    yield from _reader(tmp_path, monkeypatch, JAVA_FILES)


@pytest.fixture()
def kotlin_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DuckDBSourceReader]:
    yield from _reader(tmp_path, monkeypatch, KOTLIN_FILES)


def test_finds_every_definition_with_a_bare_name(reader: DuckDBSourceReader) -> None:
    assert [s.id for s in reader.find_symbols("helper")] == [
        "app/other.py:Box.helper",
        "app/util.py:helper",
    ]


def test_finds_a_definition_by_qualified_name(reader: DuckDBSourceReader) -> None:
    assert [s.id for s in reader.find_symbols("Box.helper")] == [
        "app/other.py:Box.helper"
    ]


def test_finds_a_definition_by_id(reader: DuckDBSourceReader) -> None:
    [symbol] = reader.find_symbols("app/util.py:helper")

    assert (symbol.path, symbol.start_line, symbol.end_line) == ("app/util.py", 1, 2)


def test_finds_nothing_for_an_unknown_name(reader: DuckDBSourceReader) -> None:
    assert reader.find_symbols("missing") == []


def test_module_instances_are_not_impact_targets(reader: DuckDBSourceReader) -> None:
    assert reader.find_symbols("log") == []
    assert reader.find_symbols("app/calls.py:log") == []


def test_lists_direct_callers_with_every_call_line(
    reader: DuckDBSourceReader,
) -> None:
    assert reader.impact("app/util.py:helper") == [
        ImpactRow(1, "app/service.py:run", "app/service.py", (5, 6), 4, 6)
    ]


def test_follows_callers_to_the_requested_depth(reader: DuckDBSourceReader) -> None:
    rows = reader.impact("app/util.py:helper", depth=2)

    assert [(r.depth, r.symbol) for r in rows] == [
        (1, "app/service.py:run"),
        (2, "app/api.py:handle"),
    ]


def test_lists_callees(reader: DuckDBSourceReader) -> None:
    rows = reader.impact("app/api.py:handle", direction="out", depth=2)

    assert rows == [
        ImpactRow(1, "app/service.py:run", "app/api.py", (5,), 4, 6),
        ImpactRow(2, "app/util.py:helper", "app/service.py", (5, 6), 1, 2),
    ]


def test_stops_walking_a_cycle(reader: DuckDBSourceReader) -> None:
    rows = reader.impact("app/loop.py:ping", depth=5)

    assert [(r.depth, r.symbol) for r in rows] == [
        (1, "app/loop.py:pong"),
        (2, "app/loop.py:ping"),
    ]


def test_factory_uncertainty_propagates_in_both_directions(
    reader: DuckDBSourceReader,
) -> None:
    start = "app/jobs.py:begin"
    assert [r.symbol for r in reader.impact(start, direction="out")] == [
        "app/jobs.py:choose"
    ]
    rows = reader.impact(start, direction="out", depth=2, include_possible=True)
    assert {(r.symbol, r.depth) for r in rows if r.possible} == {
        ("app/jobs.py:First.start", 1),
        ("app/jobs.py:Second.start", 1),
        ("app/jobs.py:finish", 2),
    }
    callers = reader.impact("app/jobs.py:finish", depth=2, include_possible=True)
    assert [(r.symbol, r.possible) for r in callers] == [
        ("app/jobs.py:First.start", False),
        (start, True),
    ]


def test_caps_the_rows(reader: DuckDBSourceReader) -> None:
    assert len(reader.impact("app/util.py:helper", depth=2, limit=1)) == 1


def test_class_helpers_follow_only_confirmed_same_class_paths(
    reader: DuckDBSourceReader,
) -> None:
    fee = "app/fees.py:Fee."
    assert "class_helpers" not in reader.call_sites()
    report = reader.call_sites(class_helpers=True)
    helpers = report["class_helpers"]
    assert helpers[fee + "compute"] == [
        fee + "amount",
        fee + "eligible",
        fee + "select",
    ]
    assert any(
        site["caller"] == fee + "uncertain" and site["status"] == "possible"
        for site in report["sites"]
    )
    assert fee + "uncertain" not in helpers
    assert "app/loop.py:ping" not in helpers
    assert "app/fees.py:Other.check" not in helpers
    assert reader.call_sites(fee + "compute", class_helpers=True)["class_helpers"] == {
        fee + "compute": helpers[fee + "compute"]
    }


def test_unknown_receiver_does_not_poison_same_named_targets(
    reader: DuckDBSourceReader,
) -> None:
    assert reader.unresolved_calls("app/util.py:helper") == 0
    assert reader.unresolved_calls("app/other.py:Box.helper") == 0
    assert reader.unresolved_calls("app/calls.py:inspect") == 1
    report = reader.call_sites("app/calls.py:inspect")
    assert [
        (r["name"], r["status"], r["line"], r["column"]) for r in report["sites"]
    ] == [
        ("Box.helper", "resolved_internal", 7, 9),
        ("obj.helper", "unknown", 7, 23),
        ("Box.missing", "unresolved_internal", 7, 37),
    ]
    assert report["sites"][0]["targets"] == ["app/other.py:Box.helper"]
    assert all(r["reason"] for r in report["sites"])


def test_factory_alternatives_count_as_one_site(reader: DuckDBSourceReader) -> None:
    report = reader.call_sites()
    assert "app/jobs.py" in report["files"]
    assert report["truncated"] is False
    possible = [
        s
        for s in report["sites"]
        if s["status"] == "possible" and s["caller"] == "app/jobs.py:begin"
    ]
    assert len(possible) == 1
    assert possible[0]["targets"] == [
        "app/jobs.py:First.start",
        "app/jobs.py:Second.start",
    ]
    assert reader.unresolved_calls("app/jobs.py:begin") == 0


def test_lists_java_callers_and_callees(java_reader: DuckDBSourceReader) -> None:
    callers = java_reader.impact("app/Repo.java:Repo.save")
    callees = java_reader.impact("app/Api.java:Api.handle", direction="out", depth=2)

    assert [r.symbol for r in callers] == ["app/Service.java:Service.run"]
    assert [r.symbol for r in callees] == [
        "app/Service.java:Service.run",
        "app/Repo.java:Repo.save",
    ]


def test_lists_kotlin_callers_and_callees(kotlin_reader: DuckDBSourceReader) -> None:
    callers = kotlin_reader.impact("app/Repo.kt:Repo.save")
    callees = kotlin_reader.impact("app/Api.kt:Api.handle", direction="out", depth=2)

    assert [r.symbol for r in callers] == ["app/Service.kt:Service.run"]
    assert [r.symbol for r in callees] == [
        "app/Service.kt:Service.run",
        "app/Repo.kt:Repo.save",
    ]


def test_asks_for_a_reindex_when_the_graph_is_missing(tmp_path: Path) -> None:
    db_path: str = str(tmp_path / "old.duckdb")
    duckdb.connect(db_path).close()

    with (
        DuckDBSourceReader(db_path) as reader,
        pytest.raises(RuntimeError, match="no call graph"),
    ):
        reader.find_symbols("helper")
