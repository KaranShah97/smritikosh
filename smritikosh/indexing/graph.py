"""Call graph: per-file symbols, calls and imports, resolved once all files are in."""

from __future__ import annotations

import builtins
from collections import defaultdict
from collections.abc import Iterable
from functools import cache
from importlib import resources

from tree_sitter import Query, QueryCursor
from tree_sitter_language_pack import get_language

from smritikosh.engine import sm
from smritikosh.indexing.strategies.ast import CAPTURE_PRIORITY as _PRIORITY
from smritikosh.models import Call, Capture, Edge, Import, ParsedFile, Symbol

_KINDS = {
    "definition.function": "function",
    "definition.class": "class",
    "definition.method": "method",
    "definition.class_init": "method",
    "definition.interface": "class",
    "definition.enum": "class",
}
_BUILTINS = frozenset(dir(builtins))


@cache
def _refs_query(language: str) -> Query | None:
    ref = resources.files("smritikosh.queries") / language / "refs.scm"
    if not ref.is_file():
        return None
    return Query(get_language(language), ref.read_text(encoding="utf-8"))


@sm.tracked
def graph_file(
    parsed: ParsedFile, captures: list[Capture]
) -> tuple[list[Symbol], list[Call], list[Import]]:
    query = _refs_query(parsed.language)
    if query is None:
        return [], [], []

    symbols, spans = _symbols(parsed.path, captures)
    imports: list[Import] = []
    var_types: dict[str, str | None] = {}
    pending: list[Call] = []
    for _, match in QueryCursor(query).matches(parsed.tree.root_node):
        text = {key: nodes[0].text.decode() for key, nodes in match.items()}
        if "package" in text:
            imports.append(
                Import(parsed.path, module=text["package"], name=None, alias="package")
            )
            continue
        if "import" in text:
            module, name = text["module"], text.get("name")
            # Kotlin imports are one flat dotted path (com.lib.Repo); split the
            # last segment off as the imported name to match Java's module/name shape.
            if name is None and "." in module:
                module, _, name = module.rpartition(".")
            imports.append(
                Import(
                    path=parsed.path,
                    module=_absolute(module, parsed.path),
                    name=name,
                    alias=text.get("alias"),
                )
            )
            continue
        if "var" in text:
            name, declared = text["var"], text["type"]
            # A name declared with two different types is ambiguous; drop it (None).
            seen = var_types.get(name, declared)
            var_types[name] = declared if seen == declared else None
            continue
        receiver = text.get("receiver")
        is_python_builtin = parsed.language == "python" and text["name"] in _BUILTINS
        if receiver is None and is_python_builtin:
            continue
        node = match["call"][0]
        scope = _innermost(spans, node.start_byte, node.end_byte)
        if scope is None:
            continue
        pending.append(
            Call(
                path=parsed.path,
                scope=scope,
                receiver=receiver,
                name=text["name"],
                line=node.start_point[0] + 1,
            )
        )
    calls: list[Call] = []
    for call in pending:
        retyped = _retype(call, var_types)
        if retyped is not None:
            calls.append(retyped)
    return symbols, calls, imports


def _retype(call: Call, var_types: dict[str, str | None]) -> Call | None:
    """Rewrite a receiver that is a declared variable to its type, so the JVM
    resolver treats `repo.save()` as `Repo.save()`. Ambiguous variables drop."""
    if call.receiver not in var_types:
        return call
    declared = var_types[call.receiver]
    if declared is None:
        return None
    return Call(call.path, call.scope, declared, call.name, call.line)


def _symbols(
    path: str, captures: list[Capture]
) -> tuple[list[Symbol], list[tuple[int, int, str]]]:
    defs = sorted(
        _one_kind_per_node(c for c in captures if c.capture_name in _KINDS),
        key=lambda c: c.node.start_byte,
    )
    classes: list[tuple[int, int, str]] = []
    spans: list[tuple[int, int, str]] = []
    qualnames: dict[str, str] = {}
    symbols: list[Symbol] = []
    for capture in defs:
        node = capture.node
        kind = _KINDS[capture.capture_name]
        parent = _innermost(classes, node.start_byte, node.end_byte)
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
    return symbols, spans


def _one_kind_per_node(captures: Iterable[Capture]) -> list[Capture]:
    """Keep one capture per node when a language tags it twice (an enum is both
    a class and an enum); the highest-priority capture wins, matching chunking."""
    best: dict[tuple[int, int], Capture] = {}
    for capture in captures:
        node = capture.node
        key = (node.start_byte, node.end_byte)
        current = best.get(key)
        if current is None or _PRIORITY.get(capture.capture_name, 0) > _PRIORITY.get(
            current.capture_name, 0
        ):
            best[key] = capture
    return list(best.values())


def _innermost(spans: list[tuple[int, int, str]], start: int, end: int) -> str | None:
    inside = [span for span in spans if span[0] <= start and end <= span[1]]
    return inside[-1][2] if inside else None


def _absolute(module: str, path: str) -> str:
    dots = len(module) - len(module.lstrip("."))
    if not dots:
        return module
    package = path.split("/")[:-1]
    package = package[: len(package) - dots + 1]
    rest = module[dots:]
    return ".".join([*package, rest] if rest else package)


def resolve(
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
) -> list[Edge]:
    return _resolve_python(
        *_subset((".py",), paths, symbols, calls, imports)
    ) + _resolve_jvm(*_subset((".java", ".kt", ".kts"), paths, symbols, calls, imports))


def _subset(
    exts: tuple[str, ...],
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
) -> tuple[set[str], list[Symbol], list[Call], list[Import]]:
    return (
        {p for p in paths if p.endswith(exts)},
        [s for s in symbols if s.path.endswith(exts)],
        [c for c in calls if c.path.endswith(exts)],
        [i for i in imports if i.path.endswith(exts)],
    )


def _resolve_python(
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
) -> list[Edge]:
    index = _Index(paths, symbols, imports)
    edges: list[Edge] = []
    for call in calls:
        target = index.target(call)
        if target is not None:
            edges.append(Edge(call.scope, target, call.path, call.line))
    return edges


def _one(ids: list[str]) -> str | None:
    return ids[0] if len(ids) == 1 else None


class _Index:
    def __init__(
        self, paths: set[str], symbols: list[Symbol], imports: list[Import]
    ) -> None:
        self.kind: dict[str, str] = {}
        self.parent: dict[str, str | None] = {}
        self.in_file: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.members: dict[tuple[str, str], list[str]] = defaultdict(list)
        for s in symbols:
            self.kind[s.id] = s.kind
            self.parent[s.id] = s.parent
            if s.parent is None:
                self.in_file[(s.path, s.name)].append(s.id)
            else:
                self.members[(s.parent, s.name)].append(s.id)

        self.modules: dict[str, list[str]] = defaultdict(list)
        for path in paths:
            if path.endswith(".py"):
                for name in _module_names(path, paths):
                    self.modules[name].append(path)

        self.from_imports: dict[tuple[str, str], tuple[str, str]] = {}
        self.aliases: dict[tuple[str, str], str] = {}
        for i in imports:
            if i.name is None:
                local = i.alias or i.module.split(".")[0]
                self.aliases[(i.path, local)] = i.module if i.alias else local
            else:
                self.from_imports[(i.path, i.alias or i.name)] = (i.module, i.name)

    def target(self, call: Call) -> str | None:
        if call.receiver in ("self", "cls"):
            owner = self.parent.get(call.scope)
            return _one(self.members.get((owner, call.name), [])) if owner else None
        if call.receiver is None:
            return self.lookup(call.path, call.name)
        module = self.module_of(call.path, call.receiver)
        if module is not None:
            return _one(self.in_file.get((module, call.name), []))
        owner = self.lookup(call.path, call.receiver)
        if owner is not None and self.kind[owner] == "class":
            return _one(self.members.get((owner, call.name), []))
        return None

    def lookup(self, path: str, name: str) -> str | None:
        local = self.in_file.get((path, name))
        if local:
            return _one(local)
        imported = self.from_imports.get((path, name))
        if imported:
            module = self.module_path(imported[0])
            if module is None:
                return None
            return _one(self.in_file.get((module, imported[1]), []))
        return None

    def module_of(self, path: str, local: str) -> str | None:
        if (path, local) in self.aliases:
            return self.module_path(self.aliases[(path, local)])
        imported = self.from_imports.get((path, local))
        if imported:
            return self.module_path(".".join(imported))
        return None

    def module_path(self, module: str) -> str | None:
        return _one(self.modules.get(module, []))


def _module_names(path: str, paths: set[str]) -> set[str]:
    parts = path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    dirs = path.split("/")[:-1]
    root = len(dirs)
    while root and "/".join(dirs[:root]) + "/__init__.py" in paths:
        root -= 1
    return {".".join(parts), ".".join(parts[root:])} - {""}


def _resolve_jvm(
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
) -> list[Edge]:
    index = _JvmIndex(symbols, imports)
    edges: list[Edge] = []
    for call in calls:
        target = index.target(call)
        if target is not None:
            edges.append(Edge(call.scope, target, call.path, call.line))
    return edges


class _JvmIndex:
    def __init__(self, symbols: list[Symbol], imports: list[Import]) -> None:
        self.parent: dict[str, str | None] = {}
        self.in_file: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.members: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.package: dict[str, str] = {}
        self.imports: dict[tuple[str, str], str] = {}
        self.wildcards: dict[str, list[str]] = defaultdict(list)
        # Kotlin top-level and extension functions, resolvable across a package.
        self.pkg_funcs: dict[tuple[str, str], list[str]] = defaultdict(list)

        for i in imports:
            if i.alias == "package":
                self.package[i.path] = i.module
            elif i.name == "*":
                self.wildcards[i.path].append(i.module)
            elif i.name is not None:
                self.imports[(i.path, i.name)] = i.module

        self.type_id: dict[str, str] = {}
        for s in symbols:
            self.parent[s.id] = s.parent
            if s.parent is None:
                self.in_file[(s.path, s.name)].append(s.id)
                if s.kind == "class":
                    self.type_id[f"{self.package.get(s.path, '')}.{s.name}"] = s.id
                elif s.kind == "function" and s.path.endswith((".kt", ".kts")):
                    self.pkg_funcs[(self.package.get(s.path, ""), s.name)].append(s.id)
            else:
                self.members[(s.parent, s.name)].append(s.id)

    def target(self, call: Call) -> str | None:
        kotlin = call.path.endswith((".kt", ".kts"))
        if call.receiver == "this":
            owner = self.parent.get(call.scope)
            return _one(self.members.get((owner, call.name), [])) if owner else None
        if call.receiver is not None:
            owner = self._type(call.path, call.receiver)
            if owner is None:
                return None
            hit = _one(self.members.get((owner, call.name), []))
            # A known type with no such member, in Kotlin, may be an extension call.
            if hit is None and kotlin:
                return self._package_func(call.path, call.name)
            return hit
        owner = self.parent.get(call.scope)
        same_class = _one(self.members.get((owner, call.name), [])) if owner else None
        if same_class is not None:
            return same_class
        if kotlin:
            top_level = self._package_func(call.path, call.name)
            if top_level is not None:
                return top_level
        local = _one(self.in_file.get((call.path, call.name), []))
        if local is not None:
            return local
        constructed = self._type(call.path, call.name)
        if constructed is not None:
            return _one(self.members.get((constructed, call.name), [])) or constructed
        prefix = self.imports.get((call.path, call.name))
        if prefix is not None and prefix in self.type_id:
            return _one(self.members.get((self.type_id[prefix], call.name), []))
        return None

    def _package_func(self, path: str, name: str) -> str | None:
        return _one(self.pkg_funcs.get((self.package.get(path, ""), name), []))

    def _type(self, path: str, name: str) -> str | None:
        """The symbol id of the type `name` refers to from `path`, or None."""
        imported = self.imports.get((path, name))
        if imported is not None:
            return self.type_id.get(f"{imported}.{name}")
        same_package = f"{self.package.get(path, '')}.{name}"
        if same_package in self.type_id:
            return self.type_id[same_package]
        for pkg in self.wildcards.get(path, []):
            if f"{pkg}.{name}" in self.type_id:
                return self.type_id[f"{pkg}.{name}"]
        local = self.in_file.get((path, name))
        return local[0] if local and len(local) == 1 else None
