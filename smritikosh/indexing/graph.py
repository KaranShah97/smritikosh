"""Call graph: per-file symbols, calls and imports, resolved once all files are in."""

from __future__ import annotations

import builtins
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from functools import cache
from importlib import resources
from typing import Any

from tree_sitter import Node, Query, QueryCursor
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
    if parsed.language in ("java", "kotlin"):
        return _graph_file_jvm(parsed, captures)
    return _graph_file_python(parsed, captures)


@sm.tracked  # its source is in the memo key; graph_file's alone would not cover it
def _graph_file_python(
    parsed: ParsedFile, captures: list[Capture]
) -> tuple[list[Symbol], list[Call], list[Import]]:
    query = _refs_query(parsed.language)
    if query is None:
        return [], [], []

    symbols, spans = _symbols(parsed.path, captures)
    calls: list[Call] = []
    imports: list[Import] = []
    for _, match in QueryCursor(query).matches(parsed.tree.root_node):
        text = {key: nodes[0].text.decode() for key, nodes in match.items()}
        if "import" in text:
            imports.append(
                Import(
                    path=parsed.path,
                    module=_absolute(text["module"], parsed.path),
                    name=text.get("name"),
                    alias=text.get("alias"),
                )
            )
            continue
        receiver = text.get("receiver")
        if receiver is None and text["name"] in _BUILTINS:
            continue
        node = match["call"][0]
        scope = _innermost(spans, node.start_byte, node.end_byte)
        if scope is None:
            continue
        calls.append(
            Call(
                path=parsed.path,
                scope=scope,
                receiver=receiver,
                name=text["name"],
                line=node.start_point[0] + 1,
            )
        )
    return symbols, calls, imports


def _symbols(
    path: str,
    captures: list[Capture],
    details: Callable[[Node, str], dict[str, Any]] | None = None,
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
                **(details(node, kind) if details else {}),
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


def _jvm_bases(definition: Node) -> list[str]:
    """Supertypes as written: `extends app.Base<T> implements I`, `: Base(), I`."""
    types: list[Node] = []
    for child in definition.named_children:
        if child.type == "superclass":
            types.extend(child.named_children)
        elif child.type in ("super_interfaces", "extends_interfaces"):
            for type_list in child.named_children:
                types.extend(type_list.named_children)
        elif child.type == "delegation_specifier":
            types.append(child)
    return [name for name in map(_jvm_type_name, types) if name]


def _jvm_type_name(node: Node) -> str:
    """A type's dotted name without generics or constructor arguments."""
    if node.type == "type_identifier":
        return node.text.decode()
    skip = ("type_arguments", "value_arguments", "annotation")
    parts = [_jvm_type_name(c) for c in node.named_children if c.type not in skip]
    return ".".join(p for p in parts if p)


_JVM_CLASSES = (
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
    "object_declaration",
    "companion_object",
)


def _in_anonymous_object(node: Node) -> bool:
    """Whether the nearest class around `node` is an anonymous object, such as
    Kotlin's `object : Runnable {}` or Java's `new Runnable() {}`."""
    parent = node.parent
    while parent is not None:
        if parent.type == "object_literal" or (
            parent.type == "class_body"
            and parent.parent is not None
            and parent.parent.type == "object_creation_expression"
        ):
            return True
        if parent.type in _JVM_CLASSES:
            return False
        parent = parent.parent
    return False


def _lambda_params(lambda_node: Node) -> list[str]:
    """A lambda's untyped parameter names; Kotlin's implicit one is `it`."""
    if lambda_node.type == "lambda_literal":
        params = [
            c for c in lambda_node.named_children if c.type == "lambda_parameters"
        ]
        if not params:
            return ["it"]
        return [n.text.decode() for n in _descendants(params[0], "simple_identifier")]
    params = lambda_node.child_by_field_name("parameters")
    if params is None or params.type == "formal_parameters":  # typed: a declaration
        return []
    return [n.text.decode() for n in _descendants(params, "identifier")]


def _descendants(node: Node, kind: str) -> list[Node]:
    if node.type == kind:
        return [node]
    return [d for child in node.named_children for d in _descendants(child, kind)]


def _lambda_subject(lambda_node: Node) -> str | None:
    """What a lambda's parameter receives, as a chain ending in the call it is
    passed to: `cards.forEach{}` for the lambda in `cards.forEach { ... }`."""
    call = lambda_node.parent
    while call is not None and call.type in (
        "annotated_lambda",
        "value_argument",
        "value_arguments",
        "call_suffix",
        "argument_list",
    ):
        call = call.parent
    if call is None:
        return None
    if call.type == "method_invocation":
        receiver, name = (
            call.child_by_field_name("object"),
            call.child_by_field_name("name"),
        )
    elif call.type == "call_expression" and call.named_children[0].type == (
        "navigation_expression"
    ):
        callee = call.named_children[0]
        receiver, suffix = callee.named_children[0], callee.named_children[-1]
        name = next(
            (c for c in suffix.named_children if c.type == "simple_identifier"), None
        )
    else:
        return None
    head = _jvm_chain(receiver) if receiver is not None and name is not None else None
    return head and f"{head}.{name.text.decode()}{{}}"


def _in_lambdas(chain: str, node: Node) -> str | None:
    """`chain` with a leading lambda parameter replaced by what the lambda receives,
    out through any enclosing lambdas; None when such a parameter cannot be typed."""
    parent = node.parent
    while parent is not None:
        if parent.type in ("lambda_literal", "lambda_expression"):
            params = _lambda_params(parent)
            head, dot, rest = chain.partition(".")
            if head in params:
                subject = _lambda_subject(parent) if len(params) == 1 else None
                if subject is None:
                    return None
                chain = subject + dot + rest
        parent = parent.parent
    return chain


def _jvm_type(node: Node) -> str:
    """A declared type with its last type argument, the element a container such
    as `Optional<Card>`, `List<Card>` or `Map<String, Card>` yields: `List<Card>`."""
    while node.type in ("nullable_type", "type_projection", "wildcard"):
        if not node.named_children:
            return ""  # `*` or `?`
        node = node.named_children[-1]
    name = _jvm_type_name(node)
    arguments = [c for c in node.named_children if c.type == "type_arguments"]
    if not (name and arguments and arguments[0].named_children):
        return name
    element = _jvm_type(arguments[0].named_children[-1])
    return f"{name}<{element}>" if element else name


_JVM_PARAMS = ("formal_parameter", "spread_parameter", "parameter", "class_parameter")
# A reference such as `repo::save` passes no arguments of its own.
_JVM_REFERENCES = ("method_reference", "callable_reference", "navigation_expression")
_JVM_COMMENTS = ("line_comment", "block_comment", "comment", "multiline_comment")


def _jvm_details(node: Node, kind: str) -> dict[str, Any]:
    """A class's supertypes; a function's return type, arity and extension receiver."""
    if kind == "class":
        return {"bases": _jvm_bases(node)}
    returns = node.child_by_field_name("type")
    receiver = body = None
    after_params = False
    for child in node.children:
        if child.type == "receiver_type":
            receiver = _jvm_type_name(child)
        elif child.type == "function_value_parameters":
            after_params = True
        elif after_params and child.type in ("user_type", "nullable_type"):
            returns = child
        elif child.type == "function_body":
            body = child
    return_type = _jvm_type(returns) if returns else None
    if (
        not return_type
        and body
        and body.children[0].type == "="
        and body.named_children
    ):
        return_type = _jvm_chain(body.named_children[0])  # `fun make() = Repo()`
    fewest, most = _jvm_arity(node)
    return {
        "bases": [receiver] if receiver else [],
        "return_type": return_type or None,
        "min_args": fewest,
        "max_args": most,
        "abstract": node.type in ("method_declaration", "function_declaration")
        and body is None
        and node.child_by_field_name("body") is None,
    }


def _jvm_arity(node: Node) -> tuple[int, int | None]:
    """The fewest and most arguments a function takes; most is None for varargs."""
    params = next(
        (
            c
            for c in node.children
            if c.type in ("formal_parameters", "function_value_parameters")
        ),
        node,  # a Kotlin primary constructor holds its parameters directly
    )
    declared = [c for c in params.named_children if c.type in _JVM_PARAMS]
    defaults = sum(c.type == "=" for c in params.children) + sum(
        any(t.type == "=" for t in c.children) for c in declared
    )
    varargs = any(
        c.type == "spread_parameter"
        or (c.type == "parameter_modifiers" and "vararg" in c.text.decode())
        for c in params.named_children
    )
    fewest = max(len(declared) - defaults - varargs, 0)
    return fewest, None if varargs else len(declared)


def _jvm_args(call: Node) -> int:
    """How many arguments a call passes; a trailing Kotlin lambda counts as one."""
    if call.type in ("method_invocation", "object_creation_expression"):
        arguments = call.child_by_field_name("arguments")
        nodes = arguments.named_children if arguments else []
    else:
        suffix = call.named_children[-1]
        nodes = [c for c in suffix.named_children if c.type == "annotated_lambda"]
        for values in suffix.named_children:
            if values.type == "value_arguments":
                nodes += values.named_children
    return sum(n.type not in _JVM_COMMENTS for n in nodes)


def _jvm_chain(node: Node) -> str | None:
    """An expression as a receiver chain, e.g. `repo.load(1).items`, or None."""
    kind, text = node.type, node.text.decode()
    if kind in ("identifier", "simple_identifier", "type_identifier"):
        return text
    if kind in ("this", "super", "this_expression", "super_expression"):
        return text if text in ("this", "super") else None
    # `(x)`, `x!!`, `x ?: throw E()`
    if kind in ("parenthesized_expression", "postfix_expression", "elvis_expression"):
        return _jvm_chain(node.named_children[0]) if node.named_children else None
    if kind == "as_expression":  # `x as Card`
        return _jvm_type(node.named_children[-1]) or None
    if kind == "cast_expression":  # `(Card) x`
        return _jvm_type(node.child_by_field_name("type")) or None
    if kind == "field_access":
        head = _jvm_chain(node.child_by_field_name("object"))
        field_name = node.child_by_field_name("field").text.decode()
        return head and f"{head}.{field_name}"
    if kind == "navigation_expression":
        head = _jvm_chain(node.named_children[0])
        suffix = node.named_children[-1].named_children
        name = next(
            (c.text.decode() for c in suffix if c.type == "simple_identifier"), None
        )
        return head and name and f"{head}.{name}"
    if kind == "method_invocation":
        name = node.child_by_field_name("name").text.decode()
        receiver = node.child_by_field_name("object")
        head = _jvm_chain(receiver) if receiver is not None else None
        if receiver is not None and not head:
            return None
        if _returns_arg(name, head) and (arg := _jvm_first_arg(node)):
            return _jvm_chain(arg)
        call = f"{name}({_jvm_args(node)})"
        return f"{head}.{call}" if head else call
    if kind == "object_creation_expression":
        name = _jvm_type_name(node.child_by_field_name("type")).rpartition(".")[2]
        return name and f"{name}({_jvm_args(node)})"
    if kind == "call_expression":
        callee = _jvm_chain(node.named_children[0])
        if callee in _MOCKS:
            suffix = node.named_children[-1]
            types = [c for c in suffix.named_children if c.type == "type_arguments"]
            if types and types[0].named_children:
                return _jvm_type(types[0].named_children[0]) or None
        if callee and not callee.endswith(")"):
            head, _, name = callee.rpartition(".")
            if _returns_arg(name, head) and (arg := _jvm_first_arg(node)):
                return _jvm_chain(arg)
            return f"{callee}({_jvm_args(node)})"
    return None


def _returns_arg(name: str, receiver: str | None) -> bool:
    last = _split(receiver)[-1] if receiver else ""
    if name in _RETURNS_ARG:
        return last in ("", "Mockito")
    return name in _STUBS and re.fullmatch(r"do[A-Z]\w*\(\d+\)", last) is not None


def _jvm_first_arg(call: Node) -> Node | None:
    if call.type == "method_invocation":
        arguments = call.child_by_field_name("arguments")
        nodes = arguments.named_children if arguments else []
    else:
        values = [
            c
            for c in call.named_children[-1].named_children
            if c.type == "value_arguments"
        ]
        nodes = values[0].named_children if values else []
    nodes = [n for n in nodes if n.type not in _JVM_COMMENTS]
    if not nodes:
        return None
    if nodes[0].type == "value_argument":  # a labelled `exactly = 1` has two
        return nodes[0].named_children[0] if len(nodes[0].named_children) == 1 else None
    return nodes[0]


def _segment(segment: str) -> tuple[str, int | None]:
    """`load(2)` is a call to load with two arguments; `items` is a field."""
    name, paren, args = segment.partition("(")
    return name, int(args[:-1]) if paren else None


# Kotlin's apply/also and a data class's generated copy() return their receiver.
_SAME_TYPE = {"also", "apply", "copy"}
# Mock factories such as mockk<Repo>() return their type argument.
_MOCKS = {"mock", "mockk", "spy", "spyk"}
# Mockito's verify(mock), spy(obj) and doThrow(e).when(mock) return the mock.
_RETURNS_ARG = {"spy", "spyk", "verify"}
_STUBS = {"when", "`when`", "whenever"}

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


def _split(chain: str) -> list[str]:
    """A chain's segments; a dot inside `<...>` belongs to a type argument."""
    return re.split(r"\.(?![^<]*>)", chain)


def _with_locals(
    chain: str,
    scope: str | None,
    local_types: dict[tuple[str, str], str | None],
    parents: dict[str, str | None],
    depth: int = 0,
) -> str | None:
    """`chain` with a leading local variable replaced by its declared type or
    initializer; None when that local is declared two ways."""
    head, dot, rest = chain.partition(".")
    current = scope
    while True:  # out to None, the file's top level
        if (current, head) in local_types:
            declared = local_types[(current, head)]
            if declared is None or depth > 3:
                return None
            # In `val repo = repo.copy()` the initializer's `repo` is the outer one.
            outer = parents.get(current) if declared.split(".")[0] == head else current
            declared = _with_locals(declared, outer, local_types, parents, depth + 1)
            return declared and declared + dot + rest
        if current is None:
            return chain
        current = parents.get(current)


@sm.tracked  # see _graph_file_python
def _graph_file_jvm(
    parsed: ParsedFile, captures: list[Capture]
) -> tuple[list[Symbol], list[Call], list[Import]]:
    query = _refs_query(parsed.language)
    if query is None:
        return [], [], []

    symbols, spans = _symbols(parsed.path, captures, _jvm_details)
    # An anonymous object's methods belong to the code around the object, not to
    # the enclosing class, which would otherwise seem to declare them.
    root = parsed.tree.root_node
    anonymous = {
        span[2]
        for span in spans
        if _in_anonymous_object(root.descendant_for_byte_range(span[0], span[1]))
    }
    outer = [span for span in spans if span[2] not in anonymous]
    for symbol, (start, end, _) in zip(symbols, spans, strict=True):
        if symbol.id in anonymous:
            symbol.parent = _innermost(outer, start, end)
    by_id = {s.id: s for s in symbols}
    imports: list[Import] = []
    local_types: dict[tuple[str, str], str | None] = {}
    calls: list[Call] = []

    for _, match in QueryCursor(query).matches(parsed.tree.root_node):
        text = {key: nodes[0].text.decode() for key, nodes in match.items()}
        if "package" in text:
            imports.append(
                Import(parsed.path, module=text["package"], name=None, alias="package")
            )
            continue
        if "import" in text:
            module, name = text["module"], text.get("name")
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
        node = match["var" if "var" in match else "call"][0]
        scope = _innermost(spans, node.start_byte, node.end_byte)
        if "var" in text:
            if "type" in match:
                declared: str | None = _jvm_type(match["type"][0])
            else:
                value = _jvm_chain(match["value"][0])
                declared = value and _in_lambdas(value, node)
            if not declared:
                continue
            if node.parent.type == "class_parameter" and by_id[scope].kind != "class":
                scope = by_id[scope].parent or scope  # a constructor `val` is a field
            if scope is not None and by_id[scope].kind == "class":
                by_id[scope].fields.append(f"{text['var']}:{declared}")
            else:  # with no scope, a Kotlin top-level property seen by the whole file
                key = (scope, text["var"])
                same = local_types.get(key, declared) == declared
                local_types[key] = declared if same else None
            continue
        if scope is None:
            continue
        receiver = None
        if "receiver" in match:
            receiver = _jvm_chain(match["receiver"][0])
            if receiver is None:
                continue
            # There `this` and `super` mean the object, whose supertypes are unknown.
            if receiver.partition(".")[0] in ("this", "super") and (
                _in_anonymous_object(node)
            ):
                continue
            receiver = _in_lambdas(receiver, node)
            if receiver is None:
                continue
        line = match["name"][0].start_point[0] + 1
        args = None if node.type in _JVM_REFERENCES else _jvm_args(node)
        calls.append(Call(parsed.path, scope, receiver, text["name"], line, args))

    parents = {s.id: s.parent for s in symbols}
    typed: list[Call] = []
    for call in calls:
        if call.receiver is not None:
            call.receiver = _with_locals(
                call.receiver, call.scope, local_types, parents
            )
            if call.receiver is None:
                continue
        typed.append(call)
    return symbols, typed, imports


def _takes(symbol: Symbol, args: int) -> bool:
    return symbol.min_args <= args and (
        symbol.max_args is None or args <= symbol.max_args
    )


def _resolve_jvm(
    paths: set[str],
    symbols: list[Symbol],
    calls: list[Call],
    imports: list[Import],
) -> list[Edge]:
    if not calls:
        return []
    index = _JvmIndex(symbols, imports)
    edges: list[Edge] = []
    for call in calls:
        target = index.target(call)
        if target is None:
            continue
        edges.append(Edge(call.scope, target, call.path, call.line))
        if impl := index.implementation(target):
            edges.append(Edge(call.scope, impl, call.path, call.line))
    return edges


class _JvmIndex:
    def __init__(self, symbols: list[Symbol], imports: list[Import]) -> None:
        self.symbols = {s.id: s for s in symbols}
        self.parent: dict[str, str | None] = {}
        self.in_file: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.members: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.package: dict[str, str] = {}
        self.imports: dict[tuple[str, str], str] = {}
        self.wildcards: dict[str, list[str]] = defaultdict(list)
        # Kotlin top-level functions by (package, name); they span files.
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

        # An unknown supertype keeps a `?Name` marker so lookup stops there.
        self.bases = {
            s.id: [self._supertype(s.path, name) or f"?{name}" for name in s.bases]
            for s in symbols
            if s.kind == "class"
        }
        # An extension function's receiver type is the implicit `this` in its body.
        self.extends = {
            s.id: receiver
            for s in symbols
            if s.kind != "class" and s.bases
            if (receiver := self._supertype(s.path, s.bases[0]))
        }
        # A field's type or initializer by (class, name); None if declared two ways.
        self.fields: dict[tuple[str, str], str | None] = {}
        for s in symbols:
            for entry in s.fields:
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

    def implementation(self, target: str) -> str | None:
        method = self.symbols[target]
        if not method.abstract:
            return None
        found = [
            m
            for sub in self.subtypes.get(method.parent or "", [])
            for m in self.members.get((sub, method.name), [])
            if not self.symbols[m].abstract
            and self.symbols[m].max_args == method.max_args
        ]
        return _one(found)

    def _supertype(self, path: str, name: str) -> str | None:
        if "." in name:
            return self.type_id.get(name)
        return self._type(path, name)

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
    ) -> str | None:
        return self._pick(self._members(owner, name, skip_owner=skip_owner), args)

    def _pick(self, ids: list[str], args: int | None) -> str | None:
        """The one candidate; overloads are narrowed by argument count first."""
        if len(ids) > 1 and args is not None:
            ids = [i for i in ids if _takes(self.symbols[i], args)]
        return _one(ids)

    def target(self, call: Call) -> str | None:
        owners = self._owners(call.scope)
        if call.receiver is None:
            return self._implicit(call.path, call.scope, owners, call.name, call.args)
        if call.receiver == "super":
            if not owners:
                return None
            return self._method(owners[0], call.name, call.args, skip_owner=True)
        owner = self._eval(call.path, call.scope, call.receiver)
        if owner is None:  # perhaps a constructor named in full: `com.app.Visa(1)`
            cls = self.type_id.get(f"{call.receiver}.{call.name}")
            return self._construct(cls, call.args) if cls else None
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
    ) -> str | None:
        """A call with no receiver: a function declared around `scope` (such as
        another method of the same anonymous object), a member in scope, a
        top-level function, or a constructor."""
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
            if top_level is not None:
                return top_level
        local = self._pick(self.in_file.get((path, name), []), args)
        if local is not None:
            return local
        constructed = self._type(path, name)
        if constructed is not None:
            return self._construct(constructed, args)
        prefix = self.imports.get((path, name))
        if prefix is not None and prefix in self.type_id:
            return self._pick(self.members.get((self.type_id[prefix], name), []), args)
        return None

    def _construct(self, cls: str, args: int | None) -> str:
        """The constructor of `cls` that `args` arguments pick, else the class."""
        constructors = self.members.get((cls, self.symbols[cls].name), [])
        return self._pick(constructors, args) or cls

    def _qualified(self, segments: list[str]) -> tuple[str | None, list[str]]:
        """A class named in full at the start of a chain, as in
        `com.app.Visa.make(0)` or `com.app.Visa(1)`, and the segments after it."""
        for n in range(len(segments), 1, -1):
            name = _segment(segments[n - 1])[0]
            cls = self.type_id.get(".".join([*segments[: n - 1], name]))
            if cls is not None:
                return cls, segments[n:]
        return None, segments

    def _call_on(
        self, owner: str, path: str, scope: str, name: str, args: int | None
    ) -> str | None:
        """A method of `owner`, else a Kotlin extension function on it declared in
        a class around `scope`, else one in reach of `path`."""
        hit = self._method(owner, name, args)
        if hit is None and path.endswith((".kt", ".kts")):
            order = self._mro(owner) or [owner]
            for cls in self._owners(scope):
                members = self.members.get((cls, name), [])
                if ids := [i for i in members if self.extends.get(i) in order]:
                    return self._pick(ids, args)
            return self._package_func(path, name, args, order)
        return hit

    def _eval(self, path: str, scope: str, chain: str, depth: int = 0) -> str | None:
        """The class a receiver chain evaluates to in `scope`, a container of one
        (see _ITEMS), or None."""
        if depth > 8:
            return None
        head, *rest = _split(chain)
        name, args = _segment(head)
        owners = self._owners(scope)
        owner: str | None
        if head in ("this", "super"):
            owner = owners[0] if owners else None
        elif args is not None:
            hit = self._implicit(path, scope, owners, name, args)
            if hit is None and name in _SAME_TYPE:
                owner = owners[0] if owners else None
            else:
                owner = self._returns(hit, depth)
        else:
            base, _, element = name.partition("<")
            owner = self._field(owners, name, depth) or self._type(path, base)
            if owner is None and element:  # e.g. Optional<Card>
                item = self._eval(path, scope, element[:-1], depth + 1)
                prefix = _VALUES if base.endswith("Map") else _ITEMS
                owner = item and prefix + item
        if owner is None and rest:
            owner, rest = self._qualified([head, *rest])
        for segment in rest:
            if owner is None:
                return None
            if segment.endswith("{}"):  # a lambda's parameter, as in `cards.forEach{}`
                if segment[:-2] not in _PASSES_RECEIVER:
                    is_items = owner.startswith(_ITEMS)
                    owner = owner.removeprefix(_ITEMS) if is_items else None
                continue
            name, args = _segment(segment)
            if owner.startswith((_ITEMS, _VALUES)):
                if name in _ELEMENT if args is not None else name == "body":
                    owner = owner[len(_ITEMS) :]
                elif name not in _SAME_ITEMS:
                    owner = None
            elif args is None:
                owner = self._field([owner], name, depth) or self._nested(owner, name)
            elif hit := self._call_on(owner, path, scope, name, args):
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

    def _nested(self, owner: str, name: str) -> str | None:
        nested = self.members.get((owner, name), [])
        return next((i for i in nested if self.symbols[i].kind == "class"), None)

    def _returns(self, target: str | None, depth: int) -> str | None:
        """The class a call to `target` yields: the class it constructs, or its
        declared return type."""
        symbol = self.symbols.get(target) if target else None
        if symbol is None:
            return None
        if symbol.kind == "class":
            return symbol.id
        if symbol.parent and symbol.name == self.symbols[symbol.parent].name:
            return symbol.parent
        if symbol.return_type:
            return self._eval(symbol.path, symbol.id, symbol.return_type, depth + 1)
        return None

    def _package_func(
        self, path: str, name: str, args: int | None, receiver: list[str] | None = None
    ) -> str | None:
        """A Kotlin top-level function: imported by name, else same package or `.*`.
        With a receiver, extensions on its types come first."""
        imported = self.imports.get((path, name))
        packages = (
            [imported]
            if imported
            else [self.package.get(path, ""), *self.wildcards.get(path, [])]
        )
        for package in packages:
            if matches := self.pkg_funcs.get((package, name)):
                if receiver:
                    on = [m for m in matches if self.extends.get(m) in receiver]
                    matches = on or matches
                return self._pick(matches, args)
        return None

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
