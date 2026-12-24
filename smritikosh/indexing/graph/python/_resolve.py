"""Match Python calls to definitions across files, without importing user code.

A call becomes a confirmed edge only when exactly one definition can be
proven. Factory alternatives become possible edges. Anything else is reported
as a call site with the reason it could not be followed.
"""

from __future__ import annotations

import sys
from collections import defaultdict

from smritikosh.indexing.graph._shared import one
from smritikosh.models import Call, CallSite, Edge, Import, Symbol

__all__ = ["resolve_calls"]


def resolve_calls(
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
    sites: list[CallSite] | None,
) -> list[Edge]:
    """Resolve once per occurrence. An optional report keeps even non-edge sites."""
    index = _Index(paths, symbols, imports)
    edges: list[Edge] = []
    for call in calls:
        products = index.products(call)
        possible = len(products or ()) > 1
        declared = _declarations(index, call, products)
        destinations = sorted(
            t for t in declared if "abstract" not in _traits(index.symbols[t])
        )
        edges.extend(
            Edge(call.scope, dst, call.path, call.line, possible)
            for dst in destinations
        )
        if sites is not None and (
            site := _site(index, call, destinations, products, abstract=bool(declared))
        ):
            sites.append(site)
    return edges


def _declarations(index: _Index, call: Call, products: set[str] | None) -> set[str]:
    """Every factory alternative when a factory is involved, else the one target.

    Abstract declarations are included; they type a result but are not edges.
    """
    if products is None:
        return set()  # Several candidates, but no static way to follow them.
    if products:
        targets = {index.method(owner, call.name) for owner in products}
    else:
        targets = {index.target(call)}
    return {t for t in targets if t}


def _site(
    index: _Index,
    call: Call,
    destinations: list[str],
    products: set[str] | None,
    *,
    abstract: bool,
) -> CallSite | None:
    """Label one occurrence. Calls into external code are not reported."""
    if destinations:
        possible = len(products or ()) > 1
        status = "possible" if possible else "resolved_internal"
        reason = "factory alternatives" if possible else "resolved symbol"
    elif abstract:
        status, reason = "unresolved_internal", "abstract declaration only"
    else:
        status = "unknown" if products is None else index.origin(call)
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
        destinations,
    )


class _Index:
    """What the repository defines and imports, and how its classes inherit."""

    def __init__(
        self, paths: set[str], symbols: list[Symbol], imports: list[Import]
    ) -> None:
        self.symbols = {s.id: s for s in symbols}
        self.parent: dict[str, str | None] = {s.id: s.parent for s in symbols}
        #: (path, name) -> top-level definitions; (class id, name) -> members.
        self.in_file: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.members: dict[tuple[str, str], list[str]] = defaultdict(list)
        for s in symbols:
            if s.parent is None:
                self.in_file[(s.path, s.name)].append(s.id)
            else:
                self.members[(s.parent, s.name)].append(s.id)
        self.modules = _modules(paths)
        self.roots = {name.partition(".")[0] for name in self.modules}
        self.from_imports, self.aliases = _import_tables(imports)
        self.bases = {
            s.id: [self.lookup(s.path, name) for name in _bases(s)]
            for s in symbols
            if s.kind == "class"
        }
        self.orders: dict[str, list[str] | None] = {}

    # ── Entry point ───────────────────────────────────────────────────────────

    def target(self, call: Call) -> str | None:
        """The one definition a call reaches, or None when it cannot be proven."""
        if call.receiver is None:
            return self._plain_call(call)
        if call.receiver.startswith("await ") or call.receiver.endswith("]"):
            owner = self._projected_owner(call, call.receiver)
            return self.method(owner, call.name) if owner in self.bases else None
        if "." not in call.receiver:
            module = self.module_of(call.path, call.receiver)
            if module is not None:
                return self._module_attribute(module, call.name)
        owner, after = self._receiver(call.path, call.scope, call.receiver)
        if owner not in self.bases:
            return None
        return self.method(owner, call.name, after=after)

    def _plain_call(self, call: Call) -> str | None:
        """`helper()` or `Repo()`. A module instance is an object, not a callable."""
        target = self.lookup(call.path, call.name)
        if target and self.symbols[target].kind == "instance":
            return None
        return target

    def _module_attribute(self, module: str, name: str) -> str | None:
        """`db.load()` after `import store as db`."""
        target = one(self.in_file.get((module, name), []))
        if target and self.symbols[target].kind == "instance":
            return None
        return target

    # ── Name binding: imports and modules ─────────────────────────────────────

    def lookup(self, path: str, name: str) -> str | None:
        """A top-level name defined in or imported into a file."""
        local = self.in_file.get((path, name))
        if local:
            return one(local)
        imported = self.from_imports.get((path, name))
        if imported:
            module = self.module_path(imported[0])
            if module is None:
                return None
            return one(self.in_file.get((module, imported[1]), []))
        return None

    def module_of(self, path: str, local: str) -> str | None:
        """The file a local module name refers to: `import a.b as m`."""
        if (path, local) in self.aliases:
            return self.module_path(self.aliases[(path, local)])
        imported = self.from_imports.get((path, local))
        if imported:
            return self.module_path(".".join(imported))
        return None

    def module_path(self, module: str) -> str | None:
        return one(self.modules.get(module, []))

    # ── Inheritance and super() ───────────────────────────────────────────────

    def method(self, owner: str, name: str, *, after: str | None = None) -> str | None:
        """Look up `name` in owner's MRO, starting past `after` for super()."""
        order = self._mro(owner) or [owner]
        if after is not None:
            if after not in order:
                return None
            order = order[order.index(after) + 1 :]
        for base in order:
            if base not in self.bases:
                return None
            matches = self.members.get((base, name))
            if matches:
                return one(matches)
        return None

    def _mro(self, owner: str) -> list[str] | None:
        """C3 lookup order. Unknown bases block lookup beyond them."""
        if owner in self.orders:
            return self.orders[owner]
        self.orders[owner] = None  # A cycle or inconsistent hierarchy stays unknown.
        # Each unknown base keeps its own marker: shared markers would repeat in
        # the C3 merge and fail it. Lookup still stops at the first marker.
        parents = [
            base or f"?{name}"
            for base, name in zip(
                self.bases[owner], _bases(self.symbols[owner]), strict=True
            )
        ]
        sequences = []
        for base in parents:
            order = self._mro(base) if base in self.bases else [base]
            if order is None:
                return None
            sequences.append(order.copy())
        sequences.append(parents)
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

    def _self_owner(
        self, path: str, scope: str, root: str
    ) -> tuple[str | None, str | None]:
        """`self`/`cls` hold the enclosing class.

        `super()` starts lookup after that class; `super(Named, self)` after
        Named.
        """
        owner = self.parent.get(scope)
        if root == "super()":
            return owner, owner
        if root.startswith("super("):
            after = self.lookup(path, root[6:-1])
            return (owner, after) if after else (None, None)
        return owner, None

    # ── Receivers and fluent chains ───────────────────────────────────────────

    def _receiver(
        self, path: str, scope: str, receiver: str
    ) -> tuple[str | None, str | None]:
        """The class a receiver holds, and the class a super() lookup starts after."""
        root, *steps = receiver.split(".")
        if root in ("self", "cls") or root.startswith("super("):
            owner, after = self._self_owner(path, scope, root)
        else:
            owner, steps = self._root_owner(path, root, steps)
            after = None
        return self._follow_chain(owner, steps, after)

    def _root_owner(
        self, path: str, root: str, steps: list[str]
    ) -> tuple[str | None, list[str]]:
        """A constructor call, a class, a module attribute or a module instance."""
        if root.endswith("()"):
            target = self.lookup(path, root[:-2])
            return (self._result(target, None) if target else None), steps
        module = self.module_of(path, root)
        if module is not None:
            if not steps:
                return None, steps
            first, *steps = steps
            owner = one(self.in_file.get((module, first.removesuffix("()")), []))
            if owner and first.endswith("()"):
                owner = self._result(owner, None)
        else:
            owner = self.lookup(path, root)
        if owner and self.symbols[owner].kind == "instance":
            owner = self._instance_owner(owner)
        return owner, steps

    def _follow_chain(
        self, owner: str | None, steps: list[str], after: str | None
    ) -> tuple[str | None, str | None]:
        """`a.load().prepare()` follows each method's declared result."""
        for step in steps:
            if owner not in self.bases or not step.endswith("()"):
                return None, None
            target = self.method(owner, step[:-2], after=after)
            owner = self._result(target, owner) if target else None
            after = None
        return owner, after

    def _result(self, target: str, owner: str | None) -> str | None:
        """The class a call to target produces: itself, Self, or its return type."""
        symbol = self.symbols[target]
        if symbol.kind == "class":
            return target
        if "async" in _traits(symbol):
            return None  # A coroutine until awaited.
        hint = symbol.facts.get("returns")
        if hint == "Self":
            return owner
        if isinstance(hint, str):
            # The annotation belongs to the callee, not its caller's namespace.
            return self.lookup(symbol.path, hint)
        return None

    def _instance_owner(self, target: str) -> str | None:
        """The class of a module-level singleton: `metrics = Recorder()`."""
        symbol = self.symbols[target]
        binding = symbol.facts.get("holds")
        if not binding:
            return None
        if "." in binding:
            prefix, _, name = binding.rpartition(".")
            module = self.module_of(symbol.path, prefix)
            if not module:
                return None
            return one(self.in_file.get((module, name), []))
        return self.lookup(symbol.path, binding)

    # ── Factories ─────────────────────────────────────────────────────────────

    def products(self, call: Call) -> set[str] | None:
        """Classes from explicit constructor alternatives, never all subclasses.

        Empty means no factory is involved. None means a factory offered
        several classes and a later step could not be followed for all of them.
        """
        if not call.receiver or not call.receiver.endswith("()"):
            return set()
        chained = self._chain_products(call)
        if chained is None or chained:
            return chained
        return self._factory_products(call)

    def _chain_products(self, call: Call) -> set[str] | None:
        """`choose().prepare().run()` keeps every class choose() may return."""
        receiver = call.receiver or ""
        inner_receiver, _, name = receiver.removesuffix("()").rpartition(".")
        if not inner_receiver:
            return set()
        inner = self.products(Call(call.path, call.scope, inner_receiver, name, 0))
        if inner is None:
            return None
        if len(inner) < 2:
            return set()
        results: set[str] = set()
        for owner in inner:
            method = self.method(owner, name)
            result = self._result(method, owner) if method else None
            if result not in self.bases:
                return None
            results.add(result)
        return results

    def _factory_products(self, call: Call) -> set[str]:
        """`make()` returning `A()` or `B()`, possibly through a class selector."""
        factory = self._producer(call.path, call.scope, call.receiver or "")
        if not factory or "selects" in factory.facts:
            return set()  # Handing back a class is not building an instance.
        choices = [(factory.path, name) for name in factory.facts.get("constructs", [])]
        for expr in factory.facts.get("constructs_selected", []):
            selector = self._producer(factory.path, factory.id, expr + "()")
            selected = selector.facts.get("selects") if selector else None
            if not selector or not selected or "constructs" in selector.facts:
                return set()
            choices += [(selector.path, name) for name in selected]
        owners: set[str] = set()
        for path, name in choices:
            owner = self.lookup(path, name)
            if owner not in self.bases:
                return set()
            owners.add(owner)
        return owners

    def _producer(self, path: str, scope: str, expr: str) -> Symbol | None:
        """The function an expression like `make()` or `await self.load()` calls."""
        receiver, _, name = (
            expr.removeprefix("await ").removesuffix("()").rpartition(".")
        )
        target = self.target(Call(path, scope, receiver or None, name, 0))
        if not target:
            return None
        symbol = self.symbols[target]
        asynchronous = "async" in _traits(symbol)
        return symbol if asynchronous == expr.startswith("await ") else None

    # ── Awaited results and tuple slots ───────────────────────────────────────

    def _projected_owner(self, call: Call, receiver: str) -> str | None:
        """Resolve `await make()` or one fixed slot, e.g. `await make()[0/2]`."""
        expr, _, position = receiver.partition("[")
        if not expr.endswith("()"):
            return None
        producer = self._producer(call.path, call.scope, expr)
        if not producer:
            return None
        hint = producer.facts.get("returns")
        if position:
            hint = _tuple_slot(hint, position)
        if hint == "Self":
            return self._self_result(call, expr)
        return self.lookup(producer.path, hint) if isinstance(hint, str) else None

    def _self_result(self, call: Call, expr: str) -> str | None:
        """`(await self.get()).act()` holds the receiver's class, not the declarer's."""
        receiver = expr.removeprefix("await ").removesuffix("()").rpartition(".")[0]
        if not receiver:
            return None
        return self._receiver(call.path, call.scope, receiver)[0]

    # ── Diagnostics for calls that resolved to nothing ────────────────────────

    def origin(self, call: Call) -> str:
        """Classify a miss by its binding, never by a global method-name match."""
        receiver = (call.receiver or call.name).removeprefix("await ")
        root = receiver.partition(".")[0].removesuffix("()")
        if root.startswith("super("):
            root = "super"
        path = call.path
        if root == "<local>":
            return "unknown"
        if receiver.endswith("()") and "." in receiver and root != "super":
            producer = self._producer(path, call.scope, receiver)
            if producer:
                owner = self._result(producer.id, producer.parent)
                return self._class_origin(owner) if owner in self.bases else "unknown"
        if root in ("self", "cls", "super"):
            # self.field without an inferred type is not a method on self.
            owner = self.parent.get(call.scope)
            if "." in receiver or owner not in self.bases:
                return "unknown"
            return self._class_origin(owner)
        target = self.lookup(path, root)
        if target:
            symbol = self.symbols[target]
            if symbol.kind == "instance" and (held := symbol.facts.get("holds")):
                path = symbol.path
                root = held.partition(".")[0]
                owner = self._instance_owner(target)
                if owner in self.bases:
                    return self._class_origin(owner)
            elif symbol.kind == "class":
                return self._class_origin(target) if "." not in receiver else "unknown"
            else:
                # An internal function can return an object from anywhere.
                return "unknown"
        if self._external_import(path, root):
            return "external"
        if (
            (path, root) in self.in_file
            or (path, root) in self.from_imports
            or (path, root) in self.aliases
        ):
            return "unresolved_internal"
        return "unknown"

    def _class_origin(self, owner: str) -> str:
        """An inherited library method is not evidence of a missing local edge."""
        for base in self._mro(owner) or [owner]:
            if base in self.bases:
                symbol = self.symbols[base]
                if any(self._external_import(symbol.path, b) for b in _bases(symbol)):
                    return "unknown"
        return "unresolved_internal"

    def _external_import(self, path: str, name: str) -> bool:
        """Follow import aliases and re-exports without importing user code."""
        seen = set()
        while (path, name) not in seen:
            seen.add((path, name))
            if (path, name) in self.in_file:
                return False
            module = self.aliases.get((path, name))
            if module:
                return module.partition(".")[0] not in self.roots
            imported = self.from_imports.get((path, name))
            if not imported:
                return name in sys.stdlib_module_names and name not in self.roots
            module, name = imported
            if module.partition(".")[0] not in self.roots:
                return True
            source = self.module_path(module)
            if not source:
                break
            path = source
        return False


def _bases(symbol: Symbol) -> list[str]:
    """Parent class names as written, resolved against the defining file."""
    return symbol.facts.get("bases", [])


def _traits(symbol: Symbol) -> list[str]:
    return symbol.facts.get("traits", [])


def _tuple_slot(hint: object, position: str) -> str | None:
    """Slot `i` of a `[A, B]` result for a `[i/n]` position, if the sizes agree."""
    if not isinstance(hint, list):
        return None
    index, _, size = position.removesuffix("]").partition("/")
    if size != str(len(hint)) or not index.isdigit() or int(index) >= len(hint):
        return None
    return hint[int(index)]


def _import_tables(
    imports: list[Import],
) -> tuple[dict[tuple[str, str], tuple[str, str]], dict[tuple[str, str], str]]:
    """`from m import n as a` and `import m as a`, keyed by (path, local name)."""
    from_imports: dict[tuple[str, str], tuple[str, str]] = {}
    aliases: dict[tuple[str, str], str] = {}
    for i in imports:
        if i.name is None:
            local = i.alias or i.module.split(".")[0]
            aliases[(i.path, local)] = i.module if i.alias else local
        else:
            from_imports[(i.path, i.alias or i.name)] = (i.module, i.name)
    return from_imports, aliases


def _modules(paths: set[str]) -> dict[str, list[str]]:
    modules: dict[str, list[str]] = defaultdict(list)
    for path in paths:
        for name in _module_names(path, paths):
            modules[name].append(path)
    return modules


def _module_names(path: str, paths: set[str]) -> set[str]:
    """Dotted names a file is importable as, from the repo root or its package root."""
    parts = path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    dirs = path.split("/")[:-1]
    root = len(dirs)
    while root and "/".join(dirs[:root]) + "/__init__.py" in paths:
        root -= 1
    return {".".join(parts), ".".join(parts[root:])} - {""}
