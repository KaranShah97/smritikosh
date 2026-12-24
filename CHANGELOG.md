# Changelog

Notable changes to Smritikosh. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Land your entry under `Unreleased` in the same pull request as the change. At release the
heading is renamed to the version and a fresh `Unreleased` opens above it.

## [Unreleased]

### Added

- `explore impact` now works for Java and Kotlin. A `queries/<lang>/refs.scm` and a
  per-language resolver turn their calls and imports into graph edges: calls via `this`,
  `super`, inherited methods, and on typed fields, parameters and locals scoped to each
  method or class, plus imported, same-package and wildcard types and constructor calls.
  Kotlin also resolves top-level functions across a package,
  `object` members, implicit-`this` member calls, and extension functions by name.
  Interfaces, enums and objects count as resolvable scopes. Receivers can be chains
  (`factory.make().save()`, `val repo = factory.make()`) typed by declared return types,
  fields inherited from another file resolve, and overloads are told apart by argument
  count. Kotlin builder chains through `apply`/`also`, top-level properties and
  extension functions declared inside a class resolve too, and so do method
  references (`repo::save`, `this::handle`, `::top`). A container's element is typed
  through calls such as `get()`, `first()` and `orElseThrow()` on `Optional<Card>`
  or `List<Card>`, and through `filter` or `stream()`. Fully qualified names such as
  `com.app.Visa(1)` resolve, and an anonymous object's methods no longer count as
  members of the enclosing class. A lambda's single parameter (`it`, `card ->`) is
  typed as the element of the container it iterates, or as the receiver for `let`
  and `also`. A call into an interface or abstract method links to the declaration,
  and to each implementation as a possible edge; overloads that argument count cannot
  tell apart are possible edges too. Casts (`x as Card`, `(Card) x`),
  `x ?: y`, and mocks from `mockk<Repo>()`, `spyk(repo)`, `verify(repo)` and
  `doThrow(e).when(repo)` are typed, and a top-level extension function is picked by
  its receiver type. When modules each define a class with the same qualified name,
  each caller uses the one nearest to it. Other ambiguous calls stay unresolved.
  `explore impact --call-sites` reports Java and Kotlin calls too, and
  `--include-possible` shows the possible edges.
  Re-index a Java or Kotlin repo with `--full` to pick it up.

## [1.1.0] - 2026-12-24

### Added

- `explore impact --call-sites` exports direct Python calls as JSON, with source
  positions, confirmed and possible targets, unresolved internal calls and unknown
  receivers. External calls are omitted. `unresolved` now counts internal misses
  in the caller (`--direction out`), not unrelated uses of a name across the repo.
  Add `--class-helpers` to get `class_helpers`, a mapping from method IDs to
  the methods they reach through confirmed calls within the same declaring class.
  `explore tools` lists `--call-sites` and `--include-possible`.
- Python `explore impact` follows inherited methods, `super()` and
  `super(Class, self)`, local and
  injected instances, typed returns, fluent chains, typed loop elements, shared
  module instances, and unpacked or awaited results. Run `smritikosh index`
  again on existing repositories. Use `--include-possible` to see candidate
  factory implementations; paths through them are marked `possible`.
- `smritikosh install` writes a short agent-instruction block, rendered from the same
  source as `explore tools`, so an agent knows the index exists and how to use it.
  `smritikosh uninstall` removes it. It writes `AGENTS.md`, a Cursor rule at
  `.cursor/rules/smritikosh.mdc`, and a `CLAUDE.md` block.

### Fixed

- `explore impact` no longer links a call to a same-named module-level function,
  instance or import when the name is a parameter, lambda parameter, comprehension
  variable, `with`/`except ... as` target, walrus name or tuple loop target.
- Indexing no longer descends into directories excluded by the repository's
  root `.gitignore`. A normal re-index removes previously indexed copies.

## [1.0.1] - 2026-11-18

### Fixed

- `explore chunks --range` no longer drops module or class constants, or prints them on
  the wrong lines. Grouped constants are now stored as exact slices of the file, with
  indentation and the blank lines between them, and code between two constants starts a
  new chunk. Re-index to pick it up.
- `explore chunks --range` now returns Markdown and TOML lines instead of "No source
  lines found", and methods keep the indentation of their first line. A chunk whose text
  differs from the file — a Markdown heading breadcrumb, a JSON key path — now also
  stores the file's own lines, which reads use; search still uses the retrieval text.
  Markdown and TOML chunks no longer claim the line after their last.
- `explore chunks --range` now returns Markdown heading lines: a section's range starts
  on its heading instead of the first line of its body.
- DuckDB is capped below 2: re-indexing failed on it with `ResourceInUseException`, and
  an index it writes cannot be opened by 1.x. The failure is fixed as well.
- Indexing no longer hangs when the last chunks reach the embedding queue while a batch
  is being embedded.

## [1.0.0] - 2026-11-17

### Added

- `explore impact NAME` lists the callers or callees of a Python definition, with
  the lines each call is made on. `--depth` follows them further. Indexes built before
  1.0.0 have no call edges; re-index to use it.

## [0.4.0] - 2026-10-17

### Added

- `--version` on the CLI, printing the installed smritikosh version.

- Warm embedding server on Apple silicon. The first `explore search` starts a per-user
  background process that keeps CodeRankEmbed loaded between CLI invocations, so later
  searches skip the multi-second model load (~1s instead of ~16s). It talks to searches
  over a user-private Unix socket, embeds queries only (never opens an index), exits
  after 30 idle minutes, and any failure falls back to in-process embedding. Controls:
  `SMRITIKOSH_EMBED_SERVER=0|1` and `SMRITIKOSH_EMBED_IDLE_MINUTES`. Off by default in CI.

### Changed

- The MPS embedder now loads cache-first (`local_files_only=True`), retrying online only
  on a genuine cache miss. A warm local load no longer pays the hub's network freshness
  checks (~13.5s → ~5s through a corporate proxy).

## [0.3.0] - 2026-10-07

### Added

- Automatic Apple GPU acceleration for CodeRankEmbed. Indexing selects the best runtime
  available on the machine, stores its vector-space identity, and search restores the
  compatible runtime without exposing backend choices in the CLI.

- `CODE_QUERY_INSTRUCTION` in `constants`, the required CodeRankEmbed query instruction.
  Both embedder adapters now read it from there rather than keeping their own copy, which
  could drift — a changed instruction silently invalidates every cached embedding.

### Changed

- Apple-silicon installations include the PyTorch runtime through platform-marked
  dependencies. Other platforms skip those packages and keep the portable ONNX runtime.

- Vectors and lexical postings are written in one batch per file through Arrow rather
  than a row at a time. Binding a 768-float vector as a Python list made DuckDB convert
  it element by element at ~40 us each, so storing one vector cost ~30 ms and the write
  dominated indexing: on a 140-file repository, 36.9 s of a 49.1 s run. Per-element cost
  held flat from 96 to 768 dims, so the work is per element rather than per statement and
  batching the SQL alone changed nothing — the fix is to hand DuckDB an Arrow buffer it
  can ingest as-is. The same treatment applies to BM25 postings, which went in through
  `executemany` at ~470 us per row. That repository now indexes in ~3.1 s, and the stored
  bytes are unchanged, so search results do not move.

- `VectorStore` gains `upsert_many`, defaulting to one `upsert` per item so existing
  adapters keep working. `process_chunk` now returns its vector instead of storing it,
  leaving `process_file` to write a whole file's worth at once.

### Fixed

- Changing between equal-width embedding vector spaces now clears stale vectors and
  incremental caches before rebuilding. Search and exploration reject legacy or
  incompatible index metadata instead of silently comparing unrelated vectors.

- `upsert_many` takes the vector width from the stored column rather than from the first
  item in the batch, and rejects a batch that is not uniformly that wide. Binding one
  vector per statement made DuckDB's `FLOAT[dims]` cast the guard; Arrow cuts the batch
  into fixed-width rows first, so `np.fromiter` dropped the overflow past `count` and one
  over-long vector shifted every vector after it into the wrong slots, stored as
  well-formed rows the cast had no reason to reject.

- Arrow handoffs are serialised on a reentrant lock, spanning the lexical store's
  transaction rather than only the inserts inside it. `register`/`unregister` mutate
  catalog state owned by the connection: two threads doing it at once deadlock inside
  DuckDB, and doing it during another thread's open transaction invalidates the pending
  result. Parameter binding tolerated both. This does not make a shared connection
  thread-safe — readers take no lock — so use one connection per thread; separate
  connections to the same file are unaffected.

## [0.2.0] - 2026-09-21

### Added

- `python -m smritikosh` as a second way to reach the CLI, for installs where the console
  script's directory is not on `PATH` — `pip install --user` on macOS does not put it
  there, and PEP 668 pushes people toward exactly that flag.
- A `SourceReader` port, with the read-only explorer behind it as `DuckDBSourceReader`, so
  code that only reads an index depends on the contract instead of on DuckDB.
  `smritikosh.exploration` still exports `ReadOnlyExplorer`, now an alias of the adapter.
- `CODE_OF_CONDUCT.md`, `SECURITY.md`, issue and pull request templates, and a contributor
  guide covering environment setup, the architecture boundary, and what CI enforces.
- `explore chunks --range PATH START END`, repeatable, so several ranges are read in one
  process instead of one process per range.

### Changed

- **Breaking for adapter authors.** `StorageAdapter` gains `clear_nodes` and
  `clear_caches`, and `VectorStore` gains `clear`. A third-party adapter that does not
  implement them will no longer instantiate. `VectorStore.delete_many` is new as well but
  defaults to looping over `delete`, so it needs nothing from existing implementations.
- **Breaking.** `smritikosh explore` is now three subcommands — `search`, `chunks`, and
  `tools` — and `info`, `paths`, and `text` are gone. One subcommand per reader method
  pushed the choice of how to explore onto the agent and cost a round trip per decision;
  `tools` states the workflow and its limits so an agent can start without a prompt that
  describes them.
- **Breaking.** `explore search` fuses dense and BM25 candidates for a question's facets
  and returns locations without any source, leaving the agent to read only the ranges it
  judges worth reading through `explore chunks --range`. `--top-k`, `--include-path`,
  `--exclude-path`, and `--full` are gone from `search`; `--max-results` bounds the page
  instead, at up to 24.
- Markdown is split at heading boundaries and sized against the embedding model's own
  tokenizer instead of a character estimate. A nested section used to be stored twice,
  once inside its parent heading's chunk and again as its own, and a chunk that looked
  small enough in characters could still overrun the model's window, which encodes the
  prefix and drops the rest. Each chunk now carries its heading breadcrumb, so a passage
  read from the middle of a document still says which section it came from. Boundaries
  change for every Markdown file, so run `smritikosh index --full` once to rebuild them.

### Fixed

- `smritikosh index --watch` now shows the same progress bar as the first index run.
  Re-index used to print “re-indexing …” and “Done.” with no bar, because the watch
  loop called `build_index` without `on_file_indexed`.
- Chunk ids now fold in the file path and line span. They were `sha256(text)[:16]`, so
  identical source in two files shared one id, and the second chunk silently replaced the
  first and vanished from search results. Every stored id changes, so the first
  `smritikosh index` after upgrading re-embeds the whole repository; it happens
  automatically and `--full` is not needed.
- `smritikosh index --full` now empties the indexes before rebuilding. It cleared the memo
  cache and the file hashes but left the previous run's nodes and vectors in place, so a
  rebuild layered new rows over stale ones instead of starting clean.
- Deleting a source file now removes its vectors too. The nodes and the file hash were
  removed, but the rows keyed by the chunk ids that had just been dropped were left
  behind. An index built before this fix may still be carrying them; one
  `smritikosh index --full` clears them out.
- Separate chunks of one Markdown section no longer collapse into a single result. Every
  chunk of a section carries that section's heading as its symbol, and deduplication keyed
  on the symbol, so a long section returned only its first chunk however many matched.

[Unreleased]: https://github.com/smritikosh/smritikosh/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/smritikosh/smritikosh/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/smritikosh/smritikosh/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/smritikosh/smritikosh/compare/v0.4.0...v1.0.0
[0.4.0]: https://github.com/smritikosh/smritikosh/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/smritikosh/smritikosh/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/smritikosh/smritikosh/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/smritikosh/smritikosh/releases/tag/v0.1.0
