"""Per-file Python facts: definitions, imports, calls, and what each name holds.

Python declares few types, so a call's receiver is described by where its
value came from: a constructor, an annotation, a return value, a loop over a
typed collection. ``_FileWalker`` has one small method per such rule. Every
method is ``@sm.tracked`` because this runs inside the memoized pipeline.
"""

from __future__ import annotations

import builtins
from collections import defaultdict

from tree_sitter import Node, QueryCursor

from smritikosh.engine import sm
from smritikosh.indexing.graph._contract import FileGraph
from smritikosh.indexing.graph._shared import (
    Span,
    definitions,
    innermost,
    refs_query,
)
from smritikosh.indexing.graph.python._receivers import (
    annotation,
    element_type,
    expression,
    return_facts,
    unpack,
)
from smritikosh.models import Call, Capture, Import, ParsedFile, Symbol

__all__ = ["extract_file"]

_BUILTINS = frozenset(dir(builtins))

#: (enclosing symbol id, local name)
_Key = tuple[str, str]
_Match = dict[str, list[Node]]


@sm.tracked
def extract_file(parsed: ParsedFile, captures: list[Capture]) -> FileGraph:
    query = refs_query(parsed.language)
    if query is None:
        return [], [], []
    symbols, spans, nodes = definitions(parsed.path, captures)
    _describe_definitions(symbols, nodes)
    walker = _FileWalker(parsed, symbols, spans)
    matches = [match for _, match in QueryCursor(query).matches(parsed.tree.root_node)]
    # A comprehension's body precedes its `for`, so inner names come first.
    for match in matches:
        if "inner" in match:
            walker.record_inner_names(match)
    for match in matches:
        if "inner" not in match:
            walker.visit(match)
    return walker.finish()


class _FileWalker:
    """Visits refs.scm matches in source order, tracking what each name holds."""

    @sm.tracked
    def __init__(
        self, parsed: ParsedFile, symbols: list[Symbol], spans: list[Span]
    ) -> None:
        self.parsed = parsed
        self.symbols = symbols
        self.spans = spans
        self.owners = {s.id: s.parent for s in symbols if s.kind == "method"}
        #: Where a local's value becomes visible, and the class it holds if known.
        self.locals: dict[_Key, tuple[int, str | None]] = {}
        #: Element class of a local typed collection, e.g. `rows: list[Repo]`.
        self.elements: dict[_Key, str] = {}
        #: Where a loop variable's body ends.
        self.loop_ends: dict[_Key, int] = {}
        #: Every value assigned to `self.<field>`, per (class id, field).
        self.fields: dict[_Key, set[str | None]] = defaultdict(set)
        #: The single top-level assignment of a module name, or None if unstable.
        self.module_globals: dict[str, Node | None] = {}
        #: Byte ranges of the lambdas and comprehensions that bind a name.
        self.inner_names: dict[_Key, list[tuple[int, int]]] = defaultdict(list)
        self.calls: list[Call] = []
        self.imports: list[Import] = []

    @sm.tracked
    def visit(self, match: _Match) -> None:
        if "unpack" in match:
            self._on_unpack(match)
        elif "loop" in match:
            self._on_loop(match)
        elif "untyped" in match:
            self._on_untyped_names(match)
        elif "binding" in match:
            self._on_binding(match)
        elif "import" in match:
            self._on_import(match)
        else:
            self._on_call(match)

    @sm.tracked
    def finish(self) -> FileGraph:
        self._apply_self_fields()
        self._apply_factory_selectors()
        self.symbols.extend(
            _module_instances(self.parsed.path, self.module_globals, self.symbols)
        )
        return self.symbols, self.calls, self.imports

    # ── Imports and calls ─────────────────────────────────────────────────────

    @sm.tracked
    def _on_import(self, match: _Match) -> None:
        text = _texts(match)
        self.imports.append(
            Import(
                path=self.parsed.path,
                module=_absolute(text["module"], self.parsed.path),
                name=text.get("name"),
                alias=text.get("alias"),
            )
        )

    @sm.tracked
    def _on_call(self, match: _Match) -> None:
        text = _texts(match)
        receiver = text.get("receiver")
        if "result" in match:
            receiver = expression(match["result"][0])
            if not receiver:
                return
        if receiver is None and text["name"] in _BUILTINS:
            return
        node = match["call"][0]
        scope = self._scope(node)
        if scope is None:
            return
        name = text["name"]
        if receiver:
            receiver = self._bind_receiver(scope, receiver, node)
        else:
            receiver, name = self._callable_local(scope, name, node)
        self.calls.append(
            Call(
                path=self.parsed.path,
                scope=scope,
                receiver=receiver,
                name=name,
                line=match["name"][0].start_point[0] + 1,
                column=match["name"][0].start_point[1] + 1,
                display=expression(node.child_by_field_name("function"))
                or text["name"],
            )
        )

    @sm.tracked
    def _bind_receiver(self, scope: str, receiver: str, node: Node) -> str:
        """Replace a local receiver with what it held at this point in the code.

        Resolves the object in `await client.load()` before a later assignment
        can shadow client. The producer's return type is resolved across files.
        """
        prefix = "await " if receiver.startswith("await ") else ""
        root, dot, rest = receiver.removeprefix(prefix).partition(".")
        name = root.partition("(")[0].partition("[")[0]
        if self._hidden_by_inner_name(scope, name, node):
            return f"<local>.{receiver}"
        key = (scope, name)
        if key not in self.locals:
            return receiver
        if name != root:
            # Calling a local's value is never the same-named module function.
            return f"<local>.{receiver}"
        end, value = self.locals[key]
        inside = key not in self.loop_ends or node.end_byte <= self.loop_ends[key]
        if inside and end <= node.start_byte and value:
            return prefix + value + dot + rest
        # A local of unknown type still shadows a same-named global.
        return f"<local>.{receiver}"

    @sm.tracked
    def _callable_local(
        self, scope: str, name: str, node: Node
    ) -> tuple[str | None, str]:
        """`handler = make(); handler()` calls the product's `__call__`.

        Any other local, such as a parameter, hides a same-named function.
        """
        if self._hidden_by_inner_name(scope, name, node):
            return "<local>", name
        if (scope, name) not in self.locals:
            return None, name
        end, value = self.locals[scope, name]
        if end <= node.start_byte and value and value.endswith("()"):
            return value, "__call__"
        return "<local>", name

    # ── Assignments ───────────────────────────────────────────────────────────

    @sm.tracked
    def _on_binding(self, match: _Match) -> None:
        node = match["binding"][0]
        scope = self._scope(node)
        if scope is None:
            self._record_module_global(match, node)
            return
        value = self._assigned_value(scope, node)
        if "local" in match:
            self._bind_local(scope, match["local"][0].text.decode(), node, value)
        elif owner := self.owners.get(scope):
            self.fields[owner, match["field"][0].text.decode()].add(value)

    @sm.tracked
    def _assigned_value(self, scope: str, node: Node) -> str | None:
        """A constructor call, an annotation, or another local: `b = a`."""
        value = _assigned_type(node)
        if value and value.endswith("()"):
            bound = self._bind_receiver(scope, value, node)
            return None if bound.startswith("<local>") else bound
        rhs = node.child_by_field_name("right")
        if value is None and rhs and rhs.type == "identifier":
            return self.locals.get((scope, rhs.text.decode()), (0, None))[1]
        return value

    @sm.tracked
    def _bind_local(self, scope: str, name: str, node: Node, value: str | None) -> None:
        """Branches or reassignments that disagree leave a local untyped."""
        if name in ("self", "cls"):
            return
        key = (scope, name)
        self._end_loop_variable(key, node)
        self._bind_elements(key, node)
        if key in self.locals and self.locals[key][1] != value:
            value = None
        self.locals[key] = (node.end_byte, value)

    @sm.tracked
    def _bind_elements(self, key: _Key, node: Node) -> None:
        """`rows: list[Repo]`. Conflicting element types leave the items unknown."""
        item = element_type(node.child_by_field_name("type"))
        if key in self.locals and self.elements.get(key) != item:
            item = None
        if item:
            self.elements[key] = item
        else:
            self.elements.pop(key, None)

    @sm.tracked
    def _record_module_global(self, match: _Match, node: Node) -> None:
        """A conditional or repeated module-level write is not a stable singleton."""
        if "local" not in match or node.type != "assignment":
            return
        name = match["local"][0].text.decode()
        top_level = node.parent == self.parsed.tree.root_node
        self.module_globals[name] = (
            node if top_level and name not in self.module_globals else None
        )

    # ── Names whose type is never known ───────────────────────────────────────

    @sm.tracked
    def record_inner_names(self, match: _Match) -> None:
        """Lambda parameters and comprehension variables belong to that expression.

        Inside it they hide a same-named local, module instance, function or
        import. Outside it they do not exist.
        """
        node = match["inner"][0]
        scope = self._scope(node)
        if scope is None:
            return
        for name in match["local"]:
            self.inner_names[scope, name.text.decode()].append(
                (node.start_byte, node.end_byte)
            )

    @sm.tracked
    def _hidden_by_inner_name(self, scope: str, name: str, node: Node) -> bool:
        return any(
            start <= node.start_byte and node.end_byte <= end
            for start, end in self.inner_names.get((scope, name), ())
        )

    @sm.tracked
    def _on_untyped_names(self, match: _Match) -> None:
        """`as` targets, walrus names and tuple loop targets are untyped locals."""
        node = match["untyped"][0]
        scope = self._scope(node)
        if scope is None:
            return
        for name in match["local"]:
            key = (scope, name.text.decode())
            self.elements.pop(key, None)
            self.loop_ends.pop(key, None)
            self.locals[key] = (node.start_byte, None)

    # ── Unpacking and loops ───────────────────────────────────────────────────

    @sm.tracked
    def _on_unpack(self, match: _Match) -> None:
        """`repo, cache = await build()` keeps each position for later lookup."""
        node = match["unpack"][0]
        scope = self._scope(node)
        if not scope:
            return
        rhs = node.child_by_field_name("right")
        for name, value in unpack(match["targets"][0], rhs):
            if value:
                value = self._bind_receiver(scope, value, node)
            key = (scope, name)
            self.elements.pop(key, None)
            self.loop_ends.pop(key, None)
            if key in self.locals and self.locals[key][1] != value:
                value = None
            self.locals[key] = (node.end_byte, value)

    @sm.tracked
    def _on_loop(self, match: _Match) -> None:
        """`for row in rows` gives row the element type of rows, inside the loop."""
        body = match["loop"][0]
        scope = self._scope(body)
        if not scope:
            return
        iterable = match["iterable"][0].text.decode()
        key = (scope, match["item"][0].text.decode())
        self.locals[key] = (body.start_byte, self.elements.get((scope, iterable)))
        self.loop_ends[key] = body.end_byte
        self.elements.pop(key, None)

    @sm.tracked
    def _end_loop_variable(self, key: _Key, node: Node) -> None:
        """A loop variable reassigned after its loop starts over untyped."""
        if key in self.loop_ends and node.start_byte >= self.loop_ends[key]:
            del self.loop_ends[key]
            del self.locals[key]

    # ── Applied once the whole file is read ───────────────────────────────────

    @sm.tracked
    def _apply_self_fields(self) -> None:
        """`self.repo.save()` uses the class assigned to self.repo anywhere.

        Methods can precede __init__, so fields apply after the whole file is
        read, and only when every assignment agrees. Lookup still has to
        prove the class exists.
        """
        for call in self.calls:
            if not call.receiver or not call.receiver.startswith("self."):
                continue
            owner = self.owners.get(call.scope)
            field, dot, rest = call.receiver.removeprefix("self.").partition(".")
            candidates = self.fields.get((owner, field)) if owner else None
            if candidates and len(candidates) == 1 and None not in candidates:
                call.receiver = next(iter(candidates)) + dot + rest

    @sm.tracked
    def _apply_factory_selectors(self) -> None:
        """`cls_to_use = Factory.select(...); return cls_to_use(...)`.

        A factory can instantiate a class chosen by a separate selector.
        """
        for symbol in self.symbols:
            constructs = []
            for name in symbol.facts.get("constructs", []):
                _, binding = self.locals.get((symbol.id, name), (0, None))
                if binding and binding.endswith("()"):
                    symbol.facts.setdefault("constructs_selected", []).append(
                        binding[:-2]
                    )
                else:
                    constructs.append(name)
            if constructs:
                symbol.facts["constructs"] = constructs
            else:
                symbol.facts.pop("constructs", None)

    @sm.tracked
    def _scope(self, node: Node) -> str | None:
        return innermost(self.spans, node.start_byte, node.end_byte)


@sm.tracked
def _describe_definitions(symbols: list[Symbol], nodes: dict[str, Node]) -> None:
    """Record base classes, and what each function returns, for cross-file lookup."""
    for symbol in symbols:
        # The extractor includes decorators in the captured source range.
        node = nodes[symbol.id]
        definition = node.child_by_field_name("definition") or node
        if symbol.kind == "class":
            if bases := _class_bases(definition):
                symbol.facts["bases"] = bases
            continue
        symbol.facts = return_facts(definition)
        if symbol.kind == "method" and _is_abstract(node, definition):
            symbol.facts.setdefault("traits", []).append("abstract")


@sm.tracked
def _is_abstract(node: Node, definition: Node) -> bool:
    """`@abstractmethod`, or a body that only raises NotImplementedError."""
    for decorator in node.children:
        if decorator.type == "decorator" and decorator.named_child_count:
            name = decorator.named_child(0).text.decode().partition("(")[0]
            if name.rpartition(".")[2] == "abstractmethod":
                return True
    body = definition.child_by_field_name("body")
    statements = [n for n in body.named_children if n.type != "comment"] if body else []
    if statements and _is_docstring(statements[0]):
        statements = statements[1:]
    if len(statements) != 1 or statements[0].type != "raise_statement":
        return False
    raised = statements[0].named_child(0) if statements[0].named_child_count else None
    if raised is not None and raised.type == "call":
        raised = raised.child_by_field_name("function")
    return raised is not None and raised.text == b"NotImplementedError"


@sm.tracked
def _is_docstring(statement: Node) -> bool:
    """Grammar versions differ on wrapping a bare string in expression_statement."""
    if statement.type == "expression_statement" and statement.named_child_count:
        statement = statement.named_child(0)
    return statement.type == "string"


@sm.tracked
def _class_bases(definition: Node) -> list[str]:
    arguments = definition.child_by_field_name("superclasses")
    if not arguments:
        return []
    return [
        base.text.decode()
        for base in arguments.named_children
        if base.type not in ("keyword_argument", "comment")
    ]


@sm.tracked
def _module_instances(
    path: str, assignments: dict[str, Node | None], symbols: list[Symbol]
) -> list[Symbol]:
    """Persist bindings in their own module so unchanged importers can re-resolve."""
    defined = {s.name for s in symbols if s.parent is None}
    instances = []
    for name, node in assignments.items():
        if node is None or name in defined:
            continue
        if not node.child_by_field_name("right"):
            continue
        value = annotation(node.child_by_field_name("type")) or _assigned_type(node)
        if not value or not all(
            part.isidentifier() for part in value.removesuffix("()").split(".")
        ):
            continue
        instances.append(
            Symbol(
                id=f"{path}:{name}",
                name=name,
                kind="instance",
                path=path,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                parent=None,
                facts={"holds": value.removesuffix("()")},
            )
        )
    return instances


@sm.tracked
def _assigned_type(assignment: Node) -> str | None:
    """Recognize constructors, type-annotated assignments and parameters."""
    value = assignment.child_by_field_name("right")
    while (
        value and value.type == "parenthesized_expression" and value.named_child_count
    ):
        value = value.named_child(0)
    if value and value.type in ("call", "await"):
        return expression(value)
    return annotation(assignment.child_by_field_name("type"))


@sm.tracked
def _texts(match: _Match) -> dict[str, str]:
    return {
        key: nodes[0].text.decode()
        for key, nodes in match.items()
        if key not in ("call", "result")
    }


@sm.tracked
def _absolute(module: str, path: str) -> str:
    """Turn a relative import like `..pkg` into a dotted module path."""
    dots = len(module) - len(module.lstrip("."))
    if not dots:
        return module
    package = path.split("/")[:-1]
    package = package[: len(package) - dots + 1]
    rest = module[dots:]
    return ".".join([*package, rest] if rest else package)
