"""Small, static descriptions of Python receivers. Never evaluate user code."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from tree_sitter import Node

from smritikosh.engine import sm


@sm.tracked
def expression(node: Node | None) -> str | None:
    """Keep calls distinct from names, stripping arguments: x.f(42).g()."""
    parts: list[str] = []
    awaited = False
    while node:
        if node.type == "identifier":
            parts.append(node.text.decode())
            return ("await " if awaited else "") + "".join(reversed(parts))
        if node.type == "attribute":
            name = node.child_by_field_name("attribute")
            if not name:
                return None
            parts.append("." + name.text.decode())
            node = node.child_by_field_name("object")
        elif node.type == "call":
            call = _call_suffix(node)
            if call is None:
                return None
            parts.append(call)
            node = node.child_by_field_name("function")
        elif node.type == "await" and not parts and node.named_child_count:
            awaited = True
            node = node.named_children[-1]
        elif node.type == "parenthesized_expression" and node.named_child_count:
            node = node.named_child(0)
        else:
            return None
    return None


@sm.tracked
def _call_suffix(call: Node) -> str | None:
    """`()` for any call, `(Named)` for `super(Named, self)`.

    Other explicit super() arguments have no static starting class, so the
    expression is not described at all.
    """
    function = call.child_by_field_name("function")
    arguments = call.child_by_field_name("arguments")
    args = (
        [n for n in arguments.named_children if n.type != "comment"]
        if arguments
        else []
    )
    if not (function and function.text == b"super" and args):
        return "()"
    if (
        len(args) != 2
        or args[0].type != "identifier"
        or args[1].text not in (b"self", b"cls")
    ):
        return None
    return f"({args[0].text.decode()})"


@sm.tracked
def unpack(targets: Node, rhs: Node | None) -> Iterator[tuple[str, str | None]]:
    """Preserve position and expected arity until cross-file return lookup."""
    names = [n for n in targets.named_children if n.type != "comment"]
    while rhs and rhs.type == "parenthesized_expression" and rhs.named_child_count:
        rhs = rhs.named_child(0)
    values: list[str | None] = []
    if rhs and all(n.type == "identifier" for n in names):
        if rhs.type in ("tuple", "expression_list", "list"):
            values = [
                expression(n) if n.type == "call" else None
                for n in rhs.named_children
                if n.type != "comment"
            ]
        elif (source := expression(rhs)) and source.endswith("()"):
            values = [f"{source}[{i}/{len(names)}]" for i in range(len(names))]
    for i, name in enumerate(names):
        if name.type == "identifier":
            yield name.text.decode(), values[i] if len(values) == len(names) else None


def _tuple_hint(node: Node | None) -> list[str] | None:
    """Keep slot boundaries even when a type is nested or unknown ("?")."""
    if not node or not node.named_child_count:
        return None
    generic = node.named_child(0)
    if generic.type == "generic_type" and generic.named_child_count == 2:
        parts = generic.named_child(1).named_children
    elif generic.type == "subscript":
        parts = generic.children_by_field_name("subscript")
    else:
        return None
    if generic.named_child(0).text not in (b"tuple", b"Tuple", b"typing.Tuple"):
        return None
    if any(n.text == b"..." for n in parts):
        return None
    return [annotation(n) or "?" for n in parts if n.type != "comment"]


@sm.tracked
def returns(function: Node) -> Iterator[Node]:
    """Find explicit returns, excluding nested definitions and closures."""
    body = function.child_by_field_name("body")
    if not body:
        return
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type == "return_statement":
            yield node
        elif node.type in ("block", "case_clause") or node.type.endswith(
            ("_statement", "_clause")
        ):
            stack.extend(reversed(node.named_children))


def _alternatives(value: Node) -> Iterator[Node]:
    if value.type == "parenthesized_expression" and value.named_child_count:
        yield from _alternatives(value.named_child(0))
    elif value.type == "conditional_expression":
        yield from _alternatives(value.named_children[0])
        yield from _alternatives(value.named_children[-1])
    elif value.type != "none":
        yield value


@sm.tracked
def return_facts(function: Node) -> dict[str, Any]:
    """`returns`, `async`, and the classes a function builds or hands back.

    `return A()` constructs A; `return A` selects the class A itself.
    """
    result = function.child_by_field_name("return_type")
    hint: str | list[str] | None = annotation(result) or _tuple_hint(result)
    values = [
        expression(value)
        for node in returns(function)
        if node.named_child_count
        for value in _alternatives(node.named_child(0))
    ]
    if values and all(v == "self" for v in values):
        hint = hint or "Self"
        values = []
    facts: dict[str, Any] = {}
    if hint:
        facts["returns"] = hint
    if function.child_count and function.child(0).type == "async":
        facts["traits"] = ["async"]
    if not all(v and v.removesuffix("()").isidentifier() for v in values):
        return facts
    constructs = sorted({v[:-2] for v in values if v and v.endswith("()")})
    selects = sorted({v for v in values if v and not v.endswith("()")})
    if constructs:
        facts["constructs"] = constructs
    if selects:
        facts["selects"] = selects
    return facts


def _unwrap(text: str) -> str:
    while text:
        text = text.strip("\"'").removeprefix("typing.")
        outer, _, inner = text.partition("[")
        if outer in ("Final", "Optional") and inner.endswith("]"):
            text = inner[:-1]
        elif text.endswith("|None"):
            text = text[:-5]
        elif text.startswith("None|"):
            text = text[5:]
        elif outer == "Union" and inner.endswith("]"):
            text = inner[:-1].removesuffix(",None").removeprefix("None,")
        else:
            break
    return text


@sm.tracked
def annotation(node: Node | None) -> str | None:
    """Unwrap type hints with a single non-null receiver, never containers."""
    if node is None:
        return None
    text = _unwrap("".join(node.text.decode().split()))
    return text if text.isidentifier() else None


@sm.tracked
def element_type(node: Node | None) -> str | None:
    """Only infer an item type for homogeneous iterables, not mapping values."""
    if node is None:
        return None
    text = _unwrap("".join(node.text.decode().split()))
    outer, _, inner = text.partition("[")
    if not inner.endswith("]"):
        return None
    if outer in ("tuple", "Tuple") and inner.endswith(",...]"):
        item = _unwrap(inner[:-5])
    elif outer in {
        "list",
        "List",
        "set",
        "Set",
        "frozenset",
        "FrozenSet",
        "Iterable",
        "Sequence",
        "Iterator",
        "Collection",
    }:
        item = _unwrap(inner[:-1])
    else:
        return None
    if item.isidentifier():
        return item
    return None
