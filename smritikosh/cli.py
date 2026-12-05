"""smritikosh CLI: index a repo, then search via vector similarity."""

from __future__ import annotations

import asyncio
import importlib.metadata
import time
from pathlib import Path
from typing import TYPE_CHECKING

import click

from smritikosh import install
from smritikosh.adapters.embedder import (
    EmbedderUnavailableError,
    resolve_embedder,
    select_embedder,
)
from smritikosh.constants import DEFAULT_DB_PATH
from smritikosh.exploration_cli import explore

if TYPE_CHECKING:
    from collections.abc import Callable

    from smritikosh.adapters.storage.duckdb import DuckDBAdapter
    from smritikosh.adapters.vector_store.duckdb import DuckDBVectorStore
    from smritikosh.ports.embedder import Embedder
    from smritikosh.ports.storage import StorageAdapter
    from smritikosh.ports.vector_store import VectorStore


# ── Helpers ───────────────────────────────────────────────────────────────────


def _open_stores(db_path: str) -> tuple[DuckDBAdapter, DuckDBVectorStore]:
    """Open and return a *(storage, vector_store)* pair sharing one DuckDB connection.

    The caller is responsible for calling ``storage.close()`` when done;
    ``vector_store`` shares the connection so only ``storage`` needs closing.
    """
    from smritikosh.adapters.storage.duckdb import DuckDBAdapter
    from smritikosh.adapters.vector_store.duckdb import DuckDBVectorStore

    storage = DuckDBAdapter(db_path)
    vector_store = DuckDBVectorStore(db_path, con=storage.con)
    return storage, vector_store


def _build_index_with_progress(
    repo_path: str,
    embedder: Embedder,
    storage: StorageAdapter,
    vector_store: VectorStore,
    *,
    n_files: int | None = None,
    full: bool = False,
) -> None:
    """Run :func:`build_index` with a Click progress bar driven by ``on_file_indexed``.

    *n_files* is the bar length.  When omitted it is counted from *repo_path*
    with the same filters as the pipeline.  Safe to call from a worker thread
    (the bar lives on the same thread as the pipeline).
    """
    from smritikosh.indexing.pipeline import build_index, count_source_files

    if n_files is None:
        n_files = count_source_files(repo_path)

    with click.progressbar(
        length=n_files,
        show_eta=True,
        show_percent=True,
        bar_template="  %(bar)s  %(info)s",
        fill_char="█",
        empty_char="░",
    ) as bar:

        def _on_file(path: str) -> None:  # noqa: E306
            bar.update(1)

        build_index(
            repo_path,
            embedder,
            storage,
            vector_store,
            on_file_indexed=_on_file,
            full=full,
        )


async def _watch_loop(
    repo_path: str,
    embedder: Embedder,
    storage: StorageAdapter,
    vector_store: VectorStore,
) -> None:
    """Re-index whenever a file inside *repo_path* changes.

    Requires the ``smritikosh[watch]`` optional extra (``watchfiles`` package).
    ``build_index`` uses ``asyncio.run()`` internally, so it is dispatched via
    ``asyncio.to_thread`` to run in a worker thread with its own event loop.
    """
    try:
        from watchfiles import awatch  # type: ignore[import]
    except ImportError as exc:
        raise click.ClickException(
            "watchfiles is required for --watch. "
            "Install it with: pip install watchfiles"
        ) from exc

    async for changes in awatch(repo_path):
        click.echo(f"  {len(changes)} change(s) detected — re-indexing …")
        # build_index calls asyncio.run() internally; dispatch to a worker
        # thread so it can create its own loop without conflicting with ours.
        await asyncio.to_thread(
            _build_index_with_progress,
            repo_path,
            embedder,
            storage,
            vector_store,
        )
        click.echo("  Done.")


# ── CLI group ─────────────────────────────────────────────────────────────────


@click.group()
@click.version_option(
    version=importlib.metadata.version("smritikosh"),
    prog_name="smritikosh",
)
def main() -> None:
    """smritikosh -- semantic vector search over a codebase."""


main.add_command(explore)


# ── smritikosh index ──────────────────────────────────────────────────────────


@main.command()
@click.argument("repo_path", type=click.Path(exists=True, file_okay=False))
@click.option(
    "--db-path",
    default=DEFAULT_DB_PATH,
    show_default=True,
    type=click.Path(),
    help="DuckDB database file.",
)
@click.option(
    "--watch",
    "-L",
    is_flag=True,
    help="Stay alive and re-index on file changes (requires watchfiles).",
)
@click.option(
    "--full",
    is_flag=True,
    help="Force a full rebuild (clears the indexes and incremental caches).",
)
def index(
    repo_path: str,
    db_path: str,
    watch: bool,
    full: bool,
) -> None:
    """Build or incrementally update the vector index for REPO_PATH."""
    from smritikosh.indexing.pipeline import count_source_files

    try:
        emb = select_embedder()
    except EmbedderUnavailableError as exc:
        raise click.ClickException(str(exc)) from exc

    storage, vector_store = _open_stores(db_path)
    try:
        if full:
            click.echo("Clearing indexes and incremental caches — full rebuild forced.")

        n_files = count_source_files(repo_path)
        click.echo(f"Indexing {repo_path!r} — {n_files} source file(s) …")
        click.echo(f"Embedding: {emb.display_name}")

        t0 = time.perf_counter()
        _build_index_with_progress(
            repo_path,
            emb,
            storage,
            vector_store,
            n_files=n_files,
            full=full,
        )
        elapsed = time.perf_counter() - t0
        click.echo(f"Done in {elapsed:.1f}s.")

        if watch:
            click.echo(f"Watching {repo_path!r} for changes (Ctrl-C to stop) …")
            try:
                asyncio.run(_watch_loop(repo_path, emb, storage, vector_store))
            except KeyboardInterrupt:
                click.echo("\nWatch stopped.")
    finally:
        storage.close()


# ── smritikosh search ─────────────────────────────────────────────────────────


@main.command()
@click.argument("query")
@click.option(
    "--top-k",
    default=10,
    show_default=True,
    help="Number of results to return.",
)
@click.option(
    "--db-path",
    default=DEFAULT_DB_PATH,
    show_default=True,
    type=click.Path(),
    help="DuckDB database file.",
)
def search(
    query: str,
    top_k: int,
    db_path: str,
) -> None:
    """Run a semantic search QUERY against the built vector index."""
    from smritikosh.indexing.vector_index import VectorIndex

    storage, vector_store = _open_stores(db_path)
    results = []  # populated inside try; display happens after storage is closed
    t0 = time.perf_counter()
    try:
        stored_dims = vector_store.get_stored_dims()
        identity = vector_store.get_stored_identity()
        if stored_dims is None:
            raise click.ClickException(
                f"No index found at {db_path!r}. "
                "Run `smritikosh index <repo_path>` first."
            )
        if identity is None:
            raise click.ClickException(
                "This index predates embedding metadata. Rebuild it once with "
                "`smritikosh index <repo_path>`."
            )
        try:
            emb = resolve_embedder(identity)
        except EmbedderUnavailableError as exc:
            raise click.ClickException(str(exc)) from exc
        idx = VectorIndex(vector_store, storage, emb)
        results = asyncio.run(idx.search(query, top_k))
    finally:
        storage.close()

    elapsed_ms = (time.perf_counter() - t0) * 1000

    if not results:
        click.echo(f"No results found.  ({elapsed_ms:.0f} ms)")
        return

    click.echo(f"Found {len(results)} result(s) in {elapsed_ms:.0f} ms:\n")
    for r in results:
        line_range = f"{r.start_line}-{r.end_line}"
        kind_str = f"  [{r.chunk_kind}]" if r.chunk_kind else ""
        click.echo(f"{r.path}:{line_range}  score={r.score:.3f}{kind_str}")
        for line in (r.snippet or "").splitlines():
            click.echo(f"    {line}")
        click.echo()


# ── smritikosh install / uninstall ──────────────────────────────────────────────


_PLATFORMS = sorted(install.WRITERS)


def _run(
    platforms: tuple[str, ...],
    step: Callable[[install.PlatformWriter], list[install.Change]],
) -> list[install.Change]:
    try:
        changes = [
            change
            for name in (platforms or _PLATFORMS)
            for change in step(install.WRITERS[name])
        ]
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    for change in changes:
        click.echo(f"{change.status}  {change.path}")
    return changes


@main.command("install")
@click.argument("repo_path", default=".", type=click.Path(exists=True, file_okay=False))
@click.option(
    "--platform",
    "platforms",
    multiple=True,
    type=click.Choice(_PLATFORMS),
    help="Platform to write for; defaults to all.",
)
@click.option(
    "--project",
    is_flag=True,
    help="Write into the current repository (the default today).",
)
def install_agents(repo_path: str, platforms: tuple[str, ...], project: bool) -> None:
    """Write agent instructions for exploring the index in REPO_PATH."""
    root = Path(repo_path)
    block = install.render_instructions()
    changes = _run(platforms, lambda writer: writer.write(root, block))
    written = [str(c.path) for c in changes if c.status in ("created", "updated")]
    if written:
        click.echo("git add " + " ".join(written))
    if not project:
        click.echo(
            "Files are project-local; machine-global install is not yet supported."
        )


@main.command("uninstall")
@click.argument("repo_path", default=".", type=click.Path(exists=True, file_okay=False))
@click.option(
    "--platform",
    "platforms",
    multiple=True,
    type=click.Choice(_PLATFORMS),
    help="Platform to remove; defaults to all.",
)
def uninstall_agents(repo_path: str, platforms: tuple[str, ...]) -> None:
    """Remove agent instructions written by install from REPO_PATH."""
    root = Path(repo_path)
    _run(platforms, lambda writer: writer.remove(root))


if __name__ == "__main__":
    main()
