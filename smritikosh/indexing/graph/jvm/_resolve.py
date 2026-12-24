"""Resolve Java and Kotlin receiver chains to definitions across the repo."""

from __future__ import annotations

import os
from collections import defaultdict
from itertools import pairwise

from smritikosh.indexing.graph._shared import one
from smritikosh.indexing.graph.jvm._chains import segment, split
from smritikosh.models import Call, CallSite, Edge, Import, Symbol

__all__ = ["resolve_calls"]

# Kotlin's apply/also and a data class's generated copy() return their receiver.
_SAME_TYPE = {"also", "apply", "copy"}
# _eval's value for a container from outside the repo, such as Optional<Card>:
# a prefix and then its element's class id. A map's element is its value type,
# but a lambda iterating the map gets an entry instead.
_ITEMS, _VALUES = "[]", "{}"
# Kotlin calls whose lambda gets the receiver itself as `it`.
_PASSES_RECEIVER = {"also", "let", "takeIf", "takeUnless", "use"}
# Calls on such a container that return its element; `body` is a property.
_ELEMENT = set(
    "first firstOrNull last lastOrNull single singleOrNull find get getOrNull"
    " getValue getBody orElse orElseGet orElseThrow".split()
)
# Calls that return a container of the same elements.
_SAME_ITEMS = set(
    "also apply asSequence distinct filter filterNot filterNotNull findAny"
    " findFirst reversed sorted sortedBy sortedByDescending stream toList"
    " toMutableList toSet".split()
)


def resolve_calls(
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
    sites: list[CallSite] | None,
) -> list[Edge]:
    if not calls:
        return []
    index = _Index(symbols, imports)
    edges: list[Edge] = []
    for call in calls:
        targets = index.target(call)
        tied = len(targets) > 1
        found: list[Edge] = []
        for target in targets:
            found.append(Edge(call.scope, target, call.path, call.line, tied))
            found += [
                Edge(call.scope, impl, call.path, call.line, possible=True)
                for impl in index.implementations(target, call.path)
            ]
        edges += found
        if sites is not None and (site := _site(index, call, targets, found)):
            sites.append(site)
    return edges


def _site(
    index: _Index, call: Call, targets: list[str], edges: list[Edge]
) -> CallSite | None:
    """Label one occurrence. Calls into library code are not reported."""
    if len(targets) > 1:
        status, reason = "possible", "overloads tied on argument count"
    elif targets:
        status = "resolved_internal"
        reason = "resolved symbol" if len(edges) == 1 else "implementations possible"
    else:
        status = index.origin(call)
        if status == "external":
            return None
        reason = (
            "no unique internal target"
            if status == "unresolved_internal"
            else "receiver or origin unknown"
        )
    return CallSite(
        call.scope,
        call.line,
        call.column,
        call.display or call.name,
        status,
        reason,
        [e.dst for e in edges],
    )


def _in_tests(path: str) -> bool:
    """Under a test source set such as src/test or src/integrationTest."""
    pairs = pairwise(path.split("/"))
    return any(a == "src" and "test" in b.lower() for a, b in pairs)


def _module(path: str) -> str:
    """The build module a file is in: its path up to `src/`."""
    parts = path.split("/")
    return "/".join(parts[: parts.index("src")]) if "src" in parts else ""


def _abstract(symbol: Symbol) -> bool:
    return "abstract" in symbol.facts.get("traits", [])


def _arity(symbol: Symbol) -> tuple[int, int | None]:
    fewest, most = symbol.facts.get("arity", (0, None))
    return fewest, most


def _takes(symbol: Symbol, args: int) -> bool:
    fewest, most = _arity(symbol)
    return fewest <= args and (most is None or args <= most)


class _Index:
    def __init__(self, symbols: list[Symbol], imports: list[Import]) -> None:
        self.symbols = {s.id: s for s in symbols}
        self.names = {s.name for s in symbols}
        self.parent: dict[str, str | None] = {}
        self.in_file: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.members: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.package: dict[str, str] = {}
        # By (path, name in the file): each module and the name there. Kotlin can
        # import one name from several packages, as extensions on different types.
        self.imports: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        self.wildcards: dict[str, list[str]] = defaultdict(list)
        # Kotlin top-level functions by (package, name); they span files.
        self.pkg_funcs: dict[tuple[str, str], list[str]] = defaultdict(list)

        for i in imports:
            if i.alias == "package":
                self.package[i.path] = i.module
            elif i.name == "*":
                self.wildcards[i.path].append(i.module)
            elif i.name is not None:
                self.imports[(i.path, i.alias or i.name)].append((i.module, i.name))
        self.packages = set(self.package.values())

        # Classes by qualified name; separate modules can each define one.
        self.type_ids: dict[str, list[str]] = defaultdict(list)
        for s in symbols:
            self.parent[s.id] = s.parent
            if s.parent is None:
                self.in_file[(s.path, s.name)].append(s.id)
                if s.kind == "class":
                    self.type_ids[f"{self.package.get(s.path, '')}.{s.name}"].append(
                        s.id
                    )
                elif s.kind == "function" and s.path.endswith((".kt", ".kts")):
                    self.pkg_funcs[(self.package.get(s.path, ""), s.name)].append(s.id)
            else:
                self.members[(s.parent, s.name)].append(s.id)

        # An unknown supertype keeps a `?Name` marker so lookup stops there.
        self.bases = {
            s.id: [
                self._supertype(s.path, name) or f"?{name}"
                for name in s.facts.get("bases", [])
            ]
            for s in symbols
            if s.kind == "class"
        }
        # An extension function's receiver type is the implicit `this` in its body.
        # Companion members sit on the class, so an extension on one does too.
        self.extends = {
            s.id: receiver
            for s in symbols
            if "receiver" in s.facts
            if (
                receiver := self._supertype(
                    s.path, s.facts["receiver"].removesuffix(".Companion")
                )
            )
        }
        # A field's type or initializer by (class, name); None if declared two ways.
        self.fields: dict[tuple[str, str], str | None] = {}
        for s in symbols:
            for entry in s.facts.get("fields", []):
                name, _, declared = entry.partition(":")
                same = self.fields.get((s.id, name), declared) == declared
                self.fields[(s.id, name)] = declared if same else None
        self.orders: dict[str, list[str] | None] = {}
        self.subtypes: dict[str, list[str]] = defaultdict(list)
        for cls in self.bases:
            seen: set[str] = set()
            stack = list(self.bases[cls])
            while stack:
                base = stack.pop()
                if base in self.bases and base not in seen:
                    seen.add(base)
                    self.subtypes[base].append(cls)
                    stack += self.bases[base]

    def implementations(self, target: str, path: str) -> list[str]:
        """The concrete methods in subclasses that an abstract `target` may run
        when called from `path`; main code never runs a class from its tests.
        Overrides cannot redeclare defaults, so only the most arguments must match."""
        method = self.symbols[target]
        if not _abstract(method):
            return []
        in_tests = _in_tests(path)
        return [
            m
            for sub in self.subtypes.get(method.parent or "", [])
            for m in self.members.get((sub, method.name), [])
            if not _abstract(self.symbols[m])
            and _arity(self.symbols[m])[1] == _arity(method)[1]
            and (in_tests or not _in_tests(self.symbols[m].path))
        ]

    def origin(self, call: Call) -> str:
        """Why `call` has no target: "unresolved_internal" when the repo declares
        the name where the call looks, "external" when only library code can
        provide it, else "unknown"."""
        if call.name not in self.names:
            return "external"  # nothing in the repo is called that
        owners = self._owners(call.scope)
        if call.receiver is None:
            around = [p for p in self._enclosing(call.scope) if p not in self.bases]
            if (
                any((p, call.name) in self.members for p in around)
                or any(self._declares(o, call.name) for o in owners)
                or (call.path, call.name) in self.in_file
                or (
                    call.path.endswith((".kt", ".kts"))
                    and self._package_func(call.path, call.name, None)
                )
            ):
                return "unresolved_internal"
            return "external" if self._library(call.path, call.name) else "unknown"
        if call.receiver == "super":
            if not owners:
                return "unknown"
            order = (self._mro(owners[0]) or [owners[0]])[1:]
            declared = any((c, call.name) in self.members for c in order)
            return "unresolved_internal" if declared else "external"
        owner = self._eval(call.path, call.scope, call.receiver)
        if owner is None:
            library = self._library_value(call.path, call.scope, call.receiver)
            return "external" if library else "unknown"
        if owner.startswith((_ITEMS, _VALUES)):
            return "external"  # a library container such as List<Card>
        # Otherwise from Object or Any, a library supertype, or a library extension.
        return "unresolved_internal" if self._declares(owner, call.name) else "external"

    def _enclosing(self, scope: str) -> list[str]:
        found: list[str] = []
        current = self.parent.get(scope)
        while current is not None:
            found.append(current)
            current = self.parent.get(current)
        return found

    def _declares(self, owner: str, name: str) -> bool:
        """Whether `owner` or a repo class it inherits from declares `name`."""
        return any((cls, name) in self.members for cls in self._mro(owner) or [owner])

    def _library_value(self, path: str, scope: str, chain: str, depth: int = 0) -> bool:
        """Whether `chain` is a library type, or a field declared as one, so calls
        on it reach only library code. A call's result could be anything."""
        parts = split(chain)
        name, args = segment(parts[0])
        if len(parts) > 1 or args is not None or depth > 8:
            return False
        for owner in self._owners(scope):
            for cls in self._mro(owner) or [owner]:
                if declared := self.fields.get((cls, name)):
                    path = self.symbols[cls].path
                    return self._library_value(path, cls, declared, depth + 1)
        return self._library(path, name.partition("<")[0])

    def _library(self, path: str, name: str) -> bool:
        """Whether `path` imports `name` from outside the repo."""
        module, name = self._imported(path, name)
        return (
            module is not None
            and module not in self.type_ids
            and f"{module}.{name}" not in self.type_ids
            and module not in self.packages
        )

    def _imported(self, path: str, name: str) -> tuple[str | None, str]:
        """The module `path` imports `name` from, and its name there, which
        differs under an alias: `import app.Repo as Storage`."""
        found = self.imports.get((path, name))
        return found[0] if found else (None, name)

    def _named(self, name: str, path: str) -> str | None:
        """The class with qualified `name`; when several modules define one, the
        one sharing the most directories with `path`, then one under `src/`, then
        the first by path."""
        parts = path.split("/")
        return min(
            self.type_ids.get(name, []),
            key=lambda i: (
                -len(os.path.commonprefix([self.symbols[i].path.split("/"), parts])),
                "src" not in self.symbols[i].path.split("/"),
                self.symbols[i].path,
            ),
            default=None,
        )

    def _supertype(self, path: str, name: str) -> str | None:
        """A type as written: `Repo`, `com.app.Repo`, or `Result.Status`."""
        if "." not in name:
            return self._type(path, name)
        if found := self._named(name, path):
            return found
        outer, *inner = name.split(".")
        cls = self._type(path, outer)
        for part in inner:
            cls = cls and self._nested(cls, part)
        return cls

    def _mro(self, owner: str) -> list[str] | None:
        """C3 lookup order, or None on a cycle or an inconsistent hierarchy."""
        if owner in self.orders:
            return self.orders[owner]
        self.orders[owner] = None
        parents = self.bases.get(owner, [])
        sequences: list[list[str]] = []
        for base in parents:
            order = self._mro(base) if base in self.bases else [base]
            if order is None:
                return None
            sequences.append(order.copy())
        sequences.append(list(parents))
        result = [owner]
        while any(sequences):
            tails = {item for seq in sequences for item in seq[1:]}
            head = next(
                (seq[0] for seq in sequences if seq and seq[0] not in tails), None
            )
            if head is None:
                return None
            result.append(head)
            for seq in sequences:
                if seq and seq[0] == head:
                    seq.pop(0)
        self.orders[owner] = result
        return result

    def _members(self, owner: str, name: str, *, skip_owner: bool = False) -> list[str]:
        """Members called `name` in the first class along `owner`'s lookup order
        that declares any; lookup stops at an unknown supertype."""
        order = self._mro(owner) or [owner]
        for base in order[1:] if skip_owner else order:
            if base not in self.bases:
                return []
            if matches := self.members.get((base, name)):
                return matches
        return []

    def _method(
        self, owner: str, name: str, args: int | None, *, skip_owner: bool = False
    ) -> list[str]:
        return self._pick(self._members(owner, name, skip_owner=skip_owner), args)

    def _pick(self, ids: list[str], args: int | None) -> list[str]:
        """The candidates left after narrowing overloads by argument count:
        one is the target, several are overloads `args` cannot tell apart."""
        if len(ids) > 1 and args is not None:
            ids = [i for i in ids if _takes(self.symbols[i], args)]
        return ids

    def target(self, call: Call) -> list[str]:
        """What `call` runs: one definition, overloads it may run, or nothing."""
        owners = self._owners(call.scope)
        if call.receiver is None:
            return self._implicit(call.path, call.scope, owners, call.name, call.args)
        if call.receiver == "super":
            if not owners:
                return []
            return self._method(owners[0], call.name, call.args, skip_owner=True)
        owner = self._eval(call.path, call.scope, call.receiver)
        if owner is None:  # perhaps a constructor named in full: `com.app.Visa(1)`
            cls = self._named(f"{call.receiver}.{call.name}", call.path)
            return [self._construct(cls, call.args)] if cls else []
        return self._call_on(owner, call.path, call.scope, call.name, call.args)

    def _owners(self, scope: str) -> list[str]:
        """The implicit receivers of code in `scope`, innermost first."""
        owners: list[str] = []
        current: str | None = scope
        while current is not None:
            if current in self.extends:
                owners.append(self.extends[current])
            if current in self.bases:
                owners.append(current)
            current = self.parent.get(current)
        return owners

    def _implicit(
        self, path: str, scope: str, owners: list[str], name: str, args: int | None
    ) -> list[str]:
        """A call with no receiver: a function declared around `scope` (such as
        another method of the same anonymous object), a member in scope, a
        top-level function, or a constructor. Ties among top-level or same-file
        functions fall through to the next kind."""
        around = self.parent.get(scope)
        while around is not None and around not in self.bases:
            if candidates := self.members.get((around, name)):
                return self._pick(candidates, args)
            around = self.parent.get(around)
        for owner in owners:
            if candidates := self._members(owner, name):
                return self._pick(candidates, args)
        if path.endswith((".kt", ".kts")):
            top_level = self._package_func(path, name, args)
            if len(top_level) == 1:
                return top_level
        local = self._pick(self.in_file.get((path, name), []), args)
        if len(local) == 1:
            return local
        constructed = self._type(path, name)
        if constructed is not None:
            return [self._construct(constructed, args)]
        prefix, member = self._imported(path, name)
        if prefix is not None and (cls := self._named(prefix, path)):
            return self._pick(self.members.get((cls, member), []), args)
        return []

    def _construct(self, cls: str, args: int | None) -> str:
        """The constructor of `cls` that `args` arguments pick, else the class."""
        constructors = self.members.get((cls, self.symbols[cls].name), [])
        return one(self._pick(constructors, args)) or cls

    def _qualified(
        self, path: str, segments: list[str]
    ) -> tuple[str | None, list[str]]:
        """A class named in full at the start of a chain, as in
        `com.app.Visa.make(0)` or `com.app.Visa(1)`, and the segments after it."""
        for n in range(len(segments), 1, -1):
            name = segment(segments[n - 1])[0]
            cls = self._named(".".join([*segments[: n - 1], name]), path)
            if cls is not None:
                return cls, segments[n:]
        return None, segments

    def _call_on(
        self, owner: str, path: str, scope: str, name: str, args: int | None
    ) -> list[str]:
        """A method of `owner`, else a Kotlin extension function on it declared in
        a class around `scope`, else one in reach of `path`."""
        hit = self._method(owner, name, args)
        if not hit and path.endswith((".kt", ".kts")):
            order = self._mro(owner) or [owner]
            for cls in self._owners(scope):
                members = self.members.get((cls, name), [])
                if ids := [i for i in members if self.extends.get(i) in order]:
                    return self._pick(ids, args)
            return self._package_func(path, name, args, order) or hit
        return hit

    def _eval(self, path: str, scope: str, chain: str, depth: int = 0) -> str | None:
        """The class a receiver chain evaluates to in `scope`, a container of one
        (see _ITEMS), or None."""
        if depth > 8:
            return None
        head, *rest = split(chain)
        name, args = segment(head)
        owners = self._owners(scope)
        owner: str | None
        if head in ("this", "super"):
            owner = owners[0] if owners else None
        elif args is not None:
            hit = one(self._implicit(path, scope, owners, name, args))
            if hit is None and name in _SAME_TYPE:
                owner = owners[0] if owners else None
            else:
                owner = self._returns(hit, depth)
        else:
            base, _, element = name.partition("<")
            owner = (
                self._field(owners, name, depth)
                or self._inner(owners, base)
                or self._type(path, base)
            )
            if owner is None and element:  # e.g. Optional<Card>
                item = self._eval(path, scope, element[:-1], depth + 1)
                prefix = _VALUES if base.endswith("Map") else _ITEMS
                owner = item and prefix + item
        if owner is None and rest:
            owner, rest = self._qualified(path, [head, *rest])
        for part in rest:
            if owner is None:
                return None
            if part.endswith("{}"):  # a lambda's parameter, as in `cards.forEach{}`
                if part[:-2] not in _PASSES_RECEIVER:
                    is_items = owner.startswith(_ITEMS)
                    owner = owner.removeprefix(_ITEMS) if is_items else None
                continue
            name, args = segment(part)
            if owner.startswith((_ITEMS, _VALUES)):
                if name in _ELEMENT if args is not None else name == "body":
                    owner = owner[len(_ITEMS) :]
                elif name not in _SAME_ITEMS:
                    owner = None
            elif args is None:
                owner = self._field([owner], name, depth) or self._nested(owner, name)
            elif hit := one(self._call_on(owner, path, scope, name, args)):
                owner = self._returns(hit, depth)
            elif name not in _SAME_TYPE:
                owner = None
        return owner

    def _field(self, owners: list[str], name: str, depth: int) -> str | None:
        """The class of field `name` on the nearest owner declaring or inheriting it."""
        for owner in owners:
            for cls in self._mro(owner) or [owner]:
                if cls not in self.bases:
                    break
                if (cls, name) in self.fields:
                    declared = self.fields[(cls, name)]
                    if declared is None:
                        return None
                    return self._eval(self.symbols[cls].path, cls, declared, depth + 1)
        return None

    def _inner(self, owners: list[str], name: str) -> str | None:
        """A class nested in one of `owners`, as `Builder` inside `Config`."""
        return next((c for o in owners if (c := self._nested(o, name))), None)

    def _nested(self, owner: str, name: str) -> str | None:
        nested = self.members.get((owner, name), [])
        return next((i for i in nested if self.symbols[i].kind == "class"), None)

    def _returns(self, target: str | None, depth: int) -> str | None:
        """The class a call to `target` yields: the class it constructs, or its
        return type."""
        symbol = self.symbols.get(target) if target else None
        if symbol is None:
            return None
        if symbol.kind == "class":
            return symbol.id
        if symbol.parent and symbol.name == self.symbols[symbol.parent].name:
            return symbol.parent
        returns = symbol.facts.get("returns") or symbol.facts.get("result")
        if returns:
            return self._eval(symbol.path, symbol.id, returns, depth + 1)
        return None

    def _package_func(
        self, path: str, name: str, args: int | None, receiver: list[str] | None = None
    ) -> list[str]:
        """A Kotlin top-level function: imported by name, else same package or `.*`.
        With a receiver, only an extension: one on its types in any of those, else
        one on a type outside the code base."""
        imported = self.imports.get((path, name), [])
        groups = [[m for i in imported for m in self.pkg_funcs.get(i, [])]]
        if receiver or not imported:
            packages = [self.package.get(path, ""), *self.wildcards.get(path, [])]
            groups += [self.pkg_funcs.get((p, name), []) for p in packages]
        if receiver:
            on = [[m for m in g if self.extends.get(m) in receiver] for g in groups]
            groups = on + [self._outside(g, receiver) for g in groups]
        module = _module(path)
        for matches in groups:
            if matches:
                here = [m for m in matches if _module(self.symbols[m].path) == module]
                return self._pick(here or matches, args)
        return []

    def _outside(self, ids: list[str], receiver: list[str]) -> list[str]:
        """The extensions in `ids` on types outside the code base, or when all of
        `receiver`'s types are known, only those on `Any`."""
        known = receiver[0] in self.bases and all(b[0] != "?" for b in receiver)
        return [
            m
            for m in ids
            if m not in self.extends
            and (r := self.symbols[m].facts.get("receiver"))
            and (not known or r == "Any")
        ]

    def _type(self, path: str, name: str) -> str | None:
        """The symbol id of the type `name` refers to from `path`, or None."""
        imported, name = self._imported(path, name)
        if imported is not None:
            if found := self._named(f"{imported}.{name}", path):
                return found
            outer = self._named(imported, path)  # `import app.Contract.Event`
            return self._nested(outer, name) if outer else None
        for pkg in [self.package.get(path, ""), *self.wildcards.get(path, [])]:
            if found := self._named(f"{pkg}.{name}", path):
                return found
        local = self.in_file.get((path, name))
        return local[0] if local and len(local) == 1 else None
