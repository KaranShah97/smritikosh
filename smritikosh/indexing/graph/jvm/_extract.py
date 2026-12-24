"""Per-file Java and Kotlin facts: definitions, imports, and calls as receiver chains.

Every function here is ``@sm.tracked`` because this runs inside the memoized
pipeline.

Facts this graph writes on symbols, besides the shared ``returns`` and ``traits``:

- ``bases``: a class's supertypes as written.
- ``fields``: a class's fields as ``name:type``, the type in chain form.
- ``arity``: ``[fewest, most]`` arguments a function takes; most is None for varargs.
- ``receiver``: an extension function's receiver type.
- ``result``: the chain an expression body yields, as in ``fun make() = Repo()``.
"""

from __future__ import annotations

import re
from typing import Any

from tree_sitter import Node, QueryCursor

from smritikosh.engine import sm
from smritikosh.indexing.graph._contract import FileGraph
from smritikosh.indexing.graph._shared import definitions, innermost, refs_query
from smritikosh.indexing.graph.jvm._chains import (
    arg_count,
    chain,
    declared_type,
    type_name,
)
from smritikosh.models import Call, Capture, Import, ParsedFile

__all__ = ["extract_file"]

_CLASSES = (
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
    "object_declaration",
    "companion_object",
)
_PARAMS = ("formal_parameter", "spread_parameter", "parameter", "class_parameter")
# A reference such as `repo::save` passes no arguments of its own.
_REFERENCES = ("method_reference", "callable_reference", "navigation_expression")


@sm.tracked
def extract_file(parsed: ParsedFile, captures: list[Capture]) -> FileGraph:
    query = refs_query(parsed.language)
    if query is None:
        return [], [], []

    symbols, spans, nodes = definitions(parsed.path, captures)
    for symbol in symbols:
        symbol.facts = _facts(nodes[symbol.id], symbol.kind)
    # An anonymous object's methods belong to the code around the object, not to
    # the enclosing class, which would otherwise seem to declare them.
    anonymous = {s.id for s in symbols if _in_anonymous_object(nodes[s.id])}
    outer = [span for span in spans if span[2] not in anonymous]
    for symbol, (start, end, _) in zip(symbols, spans, strict=True):
        if symbol.id in anonymous:
            symbol.parent = innermost(outer, start, end)
    by_id = {s.id: s for s in symbols}
    for capture in captures:
        node = capture.node
        if node.type in ("enum_entry", "enum_constant"):
            enum = innermost(spans, node.start_byte, node.end_byte)
            if enum is not None:
                qualname = enum.partition(":")[2]
                by_id[enum].facts.setdefault("fields", []).append(
                    f"{capture.name}:{qualname}"
                )
    imports: list[Import] = []
    local_types: dict[tuple[str | None, str], str | None] = {}
    calls: list[Call] = []

    for _, match in QueryCursor(query).matches(parsed.tree.root_node):
        text = {key: found[0].text.decode() for key, found in match.items()}
        if "package" in text:
            imports.append(
                Import(parsed.path, module=text["package"], name=None, alias="package")
            )
            continue
        if "import" in text:
            module, name = text["module"], text.get("name")
            if name is None and "." in module:
                module, _, name = module.rpartition(".")
            imports.append(Import(parsed.path, module, name, text.get("alias")))
            continue
        node = match["var" if "var" in match else "call"][0]
        scope = innermost(spans, node.start_byte, node.end_byte)
        if "var" in text:
            if "type" in match:
                declared: str | None = declared_type(match["type"][0])
            else:
                value = chain(match["value"][0])
                declared = value and _in_lambdas(value, node)
            if not declared:
                continue
            if node.parent.type == "class_parameter" and by_id[scope].kind != "class":
                scope = by_id[scope].parent or scope  # a constructor `val` is a field
            if scope is not None and by_id[scope].kind == "class":
                by_id[scope].facts.setdefault("fields", []).append(
                    f"{text['var']}:{declared}"
                )
            else:  # with no scope, a Kotlin top-level property seen by the whole file
                key = (scope, text["var"])
                same = local_types.get(key, declared) == declared
                local_types[key] = declared if same else None
            continue
        if scope is None:
            continue
        receiver = None
        if "receiver" in match:
            receiver = chain(match["receiver"][0])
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
        name = match["name"][0]
        # The callee as written, up to the name: `repo.save`, `new Repo`, `repo::save`.
        callee = node.text[: name.end_byte - node.start_byte].decode()
        calls.append(
            Call(
                path=parsed.path,
                scope=scope,
                receiver=receiver,
                name=text["name"],
                line=name.start_point[0] + 1,
                column=name.start_point[1] + 1,
                display=re.sub(r"\s*\n\s*", "", callee),
                args=None if node.type in _REFERENCES else arg_count(node),
            )
        )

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


@sm.tracked
def _facts(node: Node, kind: str) -> dict[str, Any]:
    """A class's supertypes; a function's return type, arity, extension receiver,
    and whether it is abstract."""
    if kind == "class":
        bases = _bases(node)
        return {"bases": bases} if bases else {}
    returns = node.child_by_field_name("type")
    receiver = body = None
    after_params = False
    for child in node.children:
        if child.type == "receiver_type":
            receiver = type_name(child)
        elif child.type == "function_value_parameters":
            after_params = True
        elif after_params and child.type in ("user_type", "nullable_type"):
            returns = child
        elif child.type == "function_body":
            body = child
    facts: dict[str, Any] = {"arity": list(_arity(node))}
    if returns and (declared := declared_type(returns)):
        facts["returns"] = declared
    elif body and body.children[0].type == "=" and body.named_children:
        if result := chain(body.named_children[0]):  # `fun make() = Repo()`
            facts["result"] = result
    if receiver:
        facts["receiver"] = receiver
    if (
        node.type in ("method_declaration", "function_declaration")
        and body is None
        and node.child_by_field_name("body") is None
    ):
        facts["traits"] = ["abstract"]
    return facts


@sm.tracked
def _bases(definition: Node) -> list[str]:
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
    return [name for name in map(type_name, types) if name]


@sm.tracked
def _arity(node: Node) -> tuple[int, int | None]:
    """The fewest and most arguments a function takes; most is None for varargs."""
    params = next(
        (
            c
            for c in node.children
            if c.type in ("formal_parameters", "function_value_parameters")
        ),
        node,  # a Kotlin primary constructor holds its parameters directly
    )
    declared = [c for c in params.named_children if c.type in _PARAMS]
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


@sm.tracked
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
        if parent.type in _CLASSES:
            return False
        parent = parent.parent
    return False


@sm.tracked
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


@sm.tracked
def _descendants(node: Node, kind: str) -> list[Node]:
    if node.type == kind:
        return [node]
    return [d for child in node.named_children for d in _descendants(child, kind)]


@sm.tracked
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
    head = chain(receiver) if receiver is not None and name is not None else None
    return head and f"{head}.{name.text.decode()}{{}}"


@sm.tracked
def _in_lambdas(receiver: str, node: Node) -> str | None:
    """`receiver` with a leading lambda parameter replaced by what the lambda
    receives, out through any enclosing lambdas; None when such a parameter
    cannot be typed."""
    parent = node.parent
    while parent is not None:
        if parent.type in ("lambda_literal", "lambda_expression"):
            params = _lambda_params(parent)
            head, dot, rest = receiver.partition(".")
            if head in params:
                subject = _lambda_subject(parent) if len(params) == 1 else None
                if subject is None:
                    return None
                receiver = subject + dot + rest
        parent = parent.parent
    return receiver


@sm.tracked
def _with_locals(
    receiver: str,
    scope: str | None,
    local_types: dict[tuple[str | None, str], str | None],
    parents: dict[str, str | None],
    depth: int = 0,
) -> str | None:
    """`receiver` with a leading local variable replaced by its declared type or
    initializer; None when that local is declared two ways."""
    head, dot, rest = receiver.partition(".")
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
            return receiver
        current = parents.get(current)
