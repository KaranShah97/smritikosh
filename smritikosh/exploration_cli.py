"""CLI commands for read-only, agent-driven index exploration."""

from __future__ import annotations

import json
from dataclasses import asdict

import click
import toons

from smritikosh.adapters.embedder import EmbedderUnavailableError, resolve_embedder
from smritikosh.adapters.retrieval.duckdb import (
    DuckDBBm25Store,
    DuckDBDenseRetriever,
    DuckDBLexicalRetriever,
)
from smritikosh.adapters.retrieval.source import DuckDBSourceReader
from smritikosh.constants import DEFAULT_DB_PATH
from smritikosh.exploration import (
    IndexedChunk,
    OutlineEntry,
    ReadOnlyExplorer,
    SourceLine,
)
from smritikosh.models import HybridSearchOptions, ImpactRow, SearchLocation, Symbol
from smritikosh.ports.embedder import Embedder
from smritikosh.retrieval.service import HybridSearchService

__all__ = ["explore"]

MAX_QUERIES = 8
MAX_QUERY_CHARS = 500
MAX_IMPACT_ROWS = 200


def _echo_toon(value: object) -> None:
    """Emit TOON — a declared schema for roughly half of JSON's tokens."""
    click.echo(toons.dumps(value))


def _echo_chunks(chunks: list[IndexedChunk]) -> None:
    if not chunks:
        click.echo("No chunks found.")
        return
    for chunk in chunks:
        kind: str = f"  [{chunk.chunk_kind}]" if chunk.chunk_kind else ""
        click.echo(f"{chunk.path}:{chunk.start_line}-{chunk.end_line}{kind}")
        for line in chunk.text.splitlines():
            click.echo(f"    {line}")
        click.echo()


def _echo_outline(entries: list[OutlineEntry], *, path: str) -> None:
    if not entries:
        click.echo("Nothing indexed for that path.")
        return
    click.echo(f"{path}  ({len(entries)} entries)")
    width: int = max(len(f"{e.start_line}-{e.end_line}") for e in entries)
    for entry in entries:
        span: str = f"{entry.start_line}-{entry.end_line}"
        kind: str = entry.chunk_kind or "chunk"
        name: str = entry.symbol or "-"
        click.echo(f"{span:<{width}}  {kind}  {name}")


def _echo_source_lines(lines: list[SourceLine], *, path: str) -> None:
    if not lines:
        click.echo("No source lines found.")
        return
    click.echo(f"{path}:{lines[0].line_number}-{lines[-1].line_number}")
    width: int = len(str(lines[-1].line_number))
    for line in lines:
        click.echo(f"{line.line_number:>{width}}  {line.text}")


def _search_payload(
    locations: list[SearchLocation],
    *,
    queries: tuple[str, ...],
) -> dict[str, object]:
    """Render located definitions as two compact TOON tables.

    Facets are labelled by query id rather than repeated in full: every row
    would otherwise carry the whole query text it matched.
    """
    labels: dict[str, str] = {
        query: f"Q{index}" for index, query in enumerate(queries, start=1)
    }
    return {
        "queries": [{"id": labels[query], "query": query} for query in labels],
        "search_results": [
            {
                "path": location.path,
                "start_line": location.start_line,
                "end_line": location.end_line,
                "symbol": location.symbol or "",
                "facets": "|".join(labels[facet] for facet in location.facets),
            }
            for location in locations
        ],
    }


def _echo_search_prose(
    locations: list[SearchLocation],
    *,
    queries: tuple[str, ...],
) -> None:
    labels: dict[str, str] = {
        query: f"Q{index}" for index, query in enumerate(queries, start=1)
    }
    for query, label in labels.items():
        click.echo(f"{label}  {query}")
    click.echo()
    if not locations:
        click.echo("No results found.")
        return
    for location in locations:
        symbol: str = f"  {location.symbol}" if location.symbol else ""
        facets: str = "|".join(labels[facet] for facet in location.facets)
        click.echo(
            f"{location.path}:{location.start_line}-{location.end_line}"
            f"{symbol}  {facets}"
        )


def _echo_matches(name: str, matches: list[Symbol], *, prose: bool) -> None:
    if not prose:
        _echo_toon(
            {
                "matches": [
                    {
                        "symbol": symbol.id,
                        "start_line": symbol.start_line,
                        "end_line": symbol.end_line,
                    }
                    for symbol in matches
                ]
            }
        )
        return
    click.echo(f"{name} matches more than one symbol; pass one of these ids:")
    for symbol in matches:
        click.echo(f"  {symbol.id}  {symbol.start_line}-{symbol.end_line}")


def _impact_payload(
    target: Symbol,
    rows: list[ImpactRow],
    *,
    direction: str,
    depth: int,
    unresolved: int | None,
    truncated: bool,
) -> dict[str, object]:
    show_possible = any(row.possible for row in rows)
    payload: dict[str, object] = {
        "target": {
            "symbol": target.id,
            "start_line": target.start_line,
            "end_line": target.end_line,
            "direction": direction,
            "depth": depth,
        },
        "impact": [
            {
                "depth": row.depth,
                "symbol": row.symbol,
                "call_path": row.call_path,
                "call_lines": "|".join(str(line) for line in row.call_lines),
                "start_line": row.start_line,
                "end_line": row.end_line,
                **({"possible": row.possible} if show_possible else {}),
            }
            for row in rows
        ],
    }
    if unresolved is not None:
        payload["unresolved"] = unresolved
    payload["truncated"] = truncated
    return payload


def _echo_impact_prose(
    target: Symbol,
    rows: list[ImpactRow],
    *,
    direction: str,
    depth: int,
    unresolved: int | None,
    truncated: bool,
) -> None:
    label: str = "callers" if direction == "in" else "callees"
    click.echo(
        f"{target.id}  {target.start_line}-{target.end_line}  ({label}, depth {depth})"
    )
    if not rows:
        click.echo(f"No {label} found.")
    for row in rows:
        lines: str = ",".join(str(line) for line in row.call_lines)
        qualifier = " (possible)" if row.possible else ""
        click.echo(
            f"  {row.depth}  {row.call_path}:{lines}  "
            f"{row.symbol}  {row.start_line}-{row.end_line}{qualifier}"
        )
    if truncated:
        click.echo(f"Showing the first {MAX_IMPACT_ROWS} rows.")
    if unresolved:
        click.echo(
            f"{unresolved} internal calls in {target.name} could not be resolved."
        )


def _tools_payload() -> dict[str, object]:
    """Describe the exploration workflow in compact, machine-readable rows."""
    return {
        "workflow": [
            {
                "step": 1,
                "action": "search",
                "instruction": "Pass 4-8 focused facets of one question.",
            },
            {
                "step": 2,
                "action": "chunks",
                "instruction": "Read selected search_result paths and line ranges.",
            },
            {
                "step": 3,
                "action": "answer",
                "instruction": "Cite the returned PATH:START-END evidence.",
            },
        ],
        "tools": [
            {
                "name": "search",
                "purpose": "Find relevant definitions and direct references.",
                "usage": (
                    "smritikosh explore search QUERY... "
                    "--max-results 12 [--db-path PATH]"
                ),
                "returns": "TOON rows: path,start_line,end_line,symbol,facets",
            },
            {
                "name": "chunks",
                "purpose": "Read several exact source ranges in one process.",
                "usage": (
                    "smritikosh explore chunks "
                    "--range PATH START END [--range PATH START END ...] "
                    "[--db-path PATH]"
                ),
                "returns": "Numbered source lines grouped by PATH:START-END",
            },
            {
                "name": "chunks",
                "purpose": "List indexed definitions in one file.",
                "usage": ("smritikosh explore chunks PATH [--db-path PATH]"),
                "returns": "TOON outline rows with symbols and line ranges",
            },
            {
                "name": "impact",
                "purpose": "List callers or callees of a definition.",
                "usage": (
                    "smritikosh explore impact NAME [--direction in|out] "
                    "[--depth N] [--include-possible] [--db-path PATH]"
                ),
                "returns": (
                    "TOON rows: depth,symbol,call_path,call_lines,start_line,"
                    "end_line[,possible]"
                ),
            },
            {
                "name": "impact",
                "purpose": "Export direct calls with resolution status as JSON.",
                "usage": (
                    "smritikosh explore impact [NAME] --call-sites "
                    "[--class-helpers] [--db-path PATH]"
                ),
                "returns": (
                    "JSON: files,symbols,sites[caller,line,column,name,status,"
                    "reason,targets],truncated[,class_helpers]"
                ),
            },
        ],
        "search_standards": [
            {
                "parameter": "QUERY count",
                "start_with": "4",
                "guidance": "Use one distinct facet per query; never repeat synonyms.",
            },
            {
                "parameter": "QUERY facets",
                "start_with": "flow|state|failure|tests",
                "guidance": (
                    "Include exact domain nouns, events, or symbols when known."
                ),
            },
            {
                "parameter": "--max-results",
                "start_with": "12",
                "guidance": (
                    "Raise to 18, then 24 only when evidence categories are missing."
                ),
            },
            {
                "parameter": "--db-path",
                "start_with": "the provided index path",
                "guidance": "Set it explicitly when more than one index may exist.",
            },
        ],
        "agent_guidance": [
            "Follow search -> chunks -> answer.",
            "Treat search results as candidates; verify material claims with chunks.",
            "Batch independent reads with repeated --range and avoid overlaps.",
            "Read relevant implementation and test bodies.",
            (
                "Target at most 12 Smritikosh CLI calls after tools; exceed only "
                "to close material evidence gaps."
            ),
            (
                "Trace relevant ownership, flow, conditions, and failure paths; "
                "separate verified findings, assumptions, and unknowns."
            ),
            (
                "Cite every material claim with a chunks-returned "
                "portfolio-relative PATH:START-END."
            ),
            (
                "Answer concisely with findings, flow, failure conditions, tests, "
                "and unverified items."
            ),
        ],
        "rules": [
            {
                "rule": (
                    "Use --range PATH START END; do not also pass positional PATH, "
                    "--start-line, --end-line, or --full."
                )
            },
            {"rule": "Search returns locations only; use chunks to read source."},
            {"rule": "TOON is the default; --toon is accepted for compatibility."},
        ],
    }


def _echo_tools_prose() -> None:
    """Print the exploration workflow for a human reader."""
    click.echo("1. Search with 4-8 focused facets of one question:")
    click.echo(
        "   smritikosh explore search QUERY... --max-results 12 [--db-path PATH]"
    )
    click.echo("2. Read selected ranges (repeat --range to batch reads):")
    click.echo(
        "   smritikosh explore chunks --range PATH START END "
        "[--range PATH START END ...] [--db-path PATH]"
    )
    click.echo("3. Cite the returned PATH:START-END evidence.")
    click.echo()
    click.echo("List the callers (in) or callees (out) of a definition:")
    click.echo(
        "   smritikosh explore impact NAME [--direction in|out] [--depth N] "
        "[--include-possible] [--db-path PATH]"
    )
    click.echo("Export direct calls with their resolution status as JSON:")
    click.echo(
        "   smritikosh explore impact [NAME] --call-sites [--class-helpers] "
        "[--db-path PATH]"
    )
    click.echo()
    click.echo("Agent guidance:")
    for instruction in _tools_payload()["agent_guidance"]:
        click.echo(f"- {instruction}")
    click.echo()
    click.echo("Do not combine --range with positional PATH, line options, or --full.")
    click.echo("TOON is the default output format.")


@click.group()
def explore() -> None:
    """Explore an existing index through read-only agent-friendly commands."""


@explore.command("tools")
@click.option(
    "--prose",
    is_flag=True,
    help="Print prose for a human instead of the default TOON rows.",
)
@click.option(
    "--toon",
    is_flag=True,
    hidden=True,
)
def list_tools(prose: bool, toon: bool) -> None:  # noqa: ARG001
    """List commands, exact syntax, workflow, and composition rules."""
    if prose:
        _echo_tools_prose()
        return
    _echo_toon(_tools_payload())


@explore.command("search")
@click.argument("queries", nargs=-1, required=True)
@click.option(
    "--max-results",
    "--max_results",
    default=24,
    show_default=True,
    type=click.IntRange(min=1, max=24, clamp=True),
)
@click.option(
    "--db-path",
    "--db_path",
    default=DEFAULT_DB_PATH,
    show_default=True,
    type=click.Path(exists=True, dir_okay=False),
)
@click.option(
    "--prose",
    is_flag=True,
    help="Print prose for a human instead of the default TOON rows.",
)
@click.option(
    # Accepted and ignored: TOON is the default now, but these names are
    # written into agent prompts that predate it, and failing those with
    # "no such option" costs a whole turn to rediscover an unchanged command.
    "--toon",
    "--json-output",
    "--json_output",
    is_flag=True,
    hidden=True,
)
def hybrid_search(
    queries: tuple[str, ...],
    max_results: int,
    db_path: str,
    prose: bool,
    toon: bool,  # noqa: ARG001
) -> None:
    """Search one question's facets; pass 4-8 focused QUERY values.

    Dense and BM25 candidates are fused with Reciprocal Rank Fusion, reserved
    for facet coverage, selected for diversity, and expanded to complete
    definitions plus their direct references. Only locations are returned:
    read the ones worth reading with `explore chunks --range PATH START END`.
    """
    # Repeated facets would retrieve the same candidates twice and label one
    # row with the same id twice, so they collapse before any work is done.
    queries = tuple(
        dict.fromkeys(
            query.strip()[:MAX_QUERY_CHARS] for query in queries if query.strip()
        )
    )[:MAX_QUERIES]
    if not queries:
        raise click.UsageError("Provide at least one non-empty QUERY")
    reader = DuckDBSourceReader(db_path)
    try:
        identity = reader.embedding_identity()
        if identity is None:
            raise click.ClickException(
                "This index predates embedding metadata. Rebuild it once with "
                "`smritikosh index <repo_path>`."
            )
        try:
            embedder: Embedder = resolve_embedder(identity)
        except EmbedderUnavailableError as exc:
            raise click.ClickException(str(exc)) from exc
        lexical_store = DuckDBBm25Store(db_path, read_only=True)
        try:
            service = HybridSearchService(
                (
                    DuckDBDenseRetriever(reader, embedder),
                    DuckDBLexicalRetriever(lexical_store, reader),
                ),
                reader,
            )
            try:
                locations: list[SearchLocation] = service.search(
                    queries,
                    options=HybridSearchOptions(max_results=max_results),
                )
            except RuntimeError as exc:
                raise click.ClickException(str(exc)) from exc
        finally:
            lexical_store.close()
    finally:
        reader.close()
    if prose:
        _echo_search_prose(locations, queries=queries)
        return
    _echo_toon(_search_payload(locations, queries=queries))


@explore.command("chunks")
@click.argument("path", required=False)
@click.option("--start-line", "--start_line", type=click.IntRange(min=1))
@click.option("--end-line", "--end_line", type=click.IntRange(min=1))
@click.option(
    "--range",
    "ranges",
    nargs=3,
    multiple=True,
    type=(str, click.IntRange(min=1), click.IntRange(min=1)),
    help="Read PATH START END; repeat to retrieve several ranges in one process.",
)
@click.option(
    "--full",
    is_flag=True,
    help="Print every stored chunk in full instead of an outline.",
)
@click.option(
    "--db-path",
    "--db_path",
    default=DEFAULT_DB_PATH,
    show_default=True,
    type=click.Path(exists=True, dir_okay=False),
)
@click.option(
    "--prose",
    is_flag=True,
    help="Print prose for a human instead of the default TOON rows.",
)
@click.option(
    # Accepted and ignored: TOON is the default now, but these names are
    # written into agent prompts that predate it, and failing those with
    # "no such option" costs a whole turn to rediscover an unchanged command.
    "--toon",
    "--json-output",
    "--json_output",
    is_flag=True,
    hidden=True,
)
def get_chunks(
    path: str | None,
    start_line: int | None,
    end_line: int | None,
    ranges: tuple[tuple[str, int, int], ...],
    full: bool,
    db_path: str,
    prose: bool,
    toon: bool,  # noqa: ARG001
) -> None:
    """Retrieve indexed code from an exact PATH.

    With a line range, the requested source is rebuilt once and printed with
    line numbers. Without one, the path's definitions are listed as an
    outline; pass --full to print every stored chunk instead.

    Source lines always print as numbered text. TOON must quote any value
    holding a colon, and code is full of them, so a table of lines costs
    more than the numbered text it would replace and reads worse.
    """
    if ranges:
        if path is not None or start_line is not None or end_line is not None or full:
            raise click.UsageError(
                "--range cannot be combined with PATH, line options, or --full"
            )
        with ReadOnlyExplorer(db_path) as explorer:
            for index, (range_path, range_start, range_end) in enumerate(ranges):
                if range_start > range_end:
                    raise click.BadParameter(
                        "START cannot be greater than END",
                        param_hint="--range",
                    )
                lines: list[SourceLine] = explorer.get_source_lines(
                    range_path,
                    start_line=range_start,
                    end_line=range_end,
                )
                if index:
                    click.echo()
                _echo_source_lines(lines, path=range_path)
        return
    if path is None:
        raise click.UsageError("Provide PATH or at least one --range PATH START END")
    ranged: bool = start_line is not None or end_line is not None
    try:
        with ReadOnlyExplorer(db_path) as explorer:
            if ranged:
                lines: list[SourceLine] = explorer.get_source_lines(
                    path,
                    start_line=start_line,
                    end_line=end_line,
                )
            elif full:
                chunks: list[IndexedChunk] = explorer.get_chunks(path)
            else:
                entries: list[OutlineEntry] = explorer.get_outline(path)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if ranged:
        _echo_source_lines(lines, path=path)
        return
    if full:
        if not prose:
            _echo_toon([asdict(chunk) for chunk in chunks])
            return
        _echo_chunks(chunks)
        return
    if not prose:
        _echo_toon([asdict(entry) for entry in entries])
        return
    _echo_outline(entries, path=path)


@explore.command("impact")
@click.argument("name", required=False)
@click.option(
    "--call-sites",
    is_flag=True,
    help="Export direct calls as JSON, including labelled candidates and misses. "
    "Omit NAME for all symbols. External calls are ignored.",
)
@click.option(
    "--class-helpers",
    is_flag=True,
    help="With --call-sites, list methods reachable through confirmed calls "
    "within each method's own class.",
)
@click.option(
    "--include-possible",
    is_flag=True,
    help="Include and label paths through possible targets: factory choices, "
    "implementations of an abstract method, and overloads argument count cannot "
    "tell apart.",
)
@click.option(
    "--direction",
    type=click.Choice(["in", "out"]),
    default="in",
    show_default=True,
    help="in lists callers, out lists callees.",
)
@click.option(
    "--depth",
    default=1,
    show_default=True,
    type=click.IntRange(min=1, max=5, clamp=True),
)
@click.option(
    "--db-path",
    "--db_path",
    default=DEFAULT_DB_PATH,
    show_default=True,
    type=click.Path(exists=True, dir_okay=False),
)
@click.option(
    "--prose",
    is_flag=True,
    help="Print prose for a human instead of the default TOON rows.",
)
def impact(
    name: str | None,
    direction: str,
    depth: int,
    db_path: str,
    prose: bool,
    include_possible: bool,
    call_sites: bool,
    class_helpers: bool,
) -> None:
    """List the callers or callees of a definition.

    NAME is a symbol id (path:Class.method), a qualified name (Class.method),
    or a bare name. When several definitions match, they are listed instead.
    """
    if class_helpers and not call_sites:
        raise click.UsageError("--class-helpers requires --call-sites.")
    if not name and not call_sites:
        raise click.UsageError("Pass NAME or --call-sites.")
    if call_sites and (prose or depth != 1):
        raise click.UsageError("--call-sites requires depth 1 and JSON output.")
    try:
        with DuckDBSourceReader(db_path) as reader:
            if name is None:
                report = reader.call_sites(class_helpers=class_helpers)
                click.echo(json.dumps(report, separators=(",", ":")))
                return
            matches: list[Symbol] = reader.find_symbols(name)
            if not matches:
                raise click.ClickException(f"No symbol named {name}.")
            if len(matches) > 1:
                if call_sites:
                    raise click.ClickException(
                        f"Ambiguous symbol: {name}. Pass its id."
                    )
                _echo_matches(name, matches, prose=prose)
                return
            target: Symbol = matches[0]
            if call_sites:
                report = reader.call_sites(target.id, class_helpers=class_helpers)
                click.echo(json.dumps(report, separators=(",", ":")))
                return
            rows: list[ImpactRow] = reader.impact(
                target.id,
                direction=direction,
                depth=depth,
                limit=MAX_IMPACT_ROWS + 1,
                include_possible=include_possible,
            )
            unresolved: int | None = (
                reader.unresolved_calls(target.id) if direction == "out" else None
            )
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc
    truncated: bool = len(rows) > MAX_IMPACT_ROWS
    rows = rows[:MAX_IMPACT_ROWS]
    if prose:
        _echo_impact_prose(
            target,
            rows,
            direction=direction,
            depth=depth,
            unresolved=unresolved,
            truncated=truncated,
        )
        return
    _echo_toon(
        _impact_payload(
            target,
            rows,
            direction=direction,
            depth=depth,
            unresolved=unresolved,
            truncated=truncated,
        )
    )
