"""Java and Kotlin expressions and types as receiver chains.

A chain is dotted segments: a field or local such as `items`, or a call with
its argument count such as `load(1)`. `repo.load(x).items.size()` has the
receiver `repo.load(1).items`.
"""

from __future__ import annotations

import re

from tree_sitter import Node

from smritikosh.engine import sm

__all__ = [
    "COMMENTS",
    "arg_count",
    "chain",
    "declared_type",
    "segment",
    "split",
    "type_name",
]

COMMENTS = ("line_comment", "block_comment", "comment", "multiline_comment")

# Mock factories such as mockk<Repo>() return their type argument.
_MOCKS = {"mock", "mockk", "spy", "spyk"}
# Mockito's verify(mock), spy(obj) and doThrow(e).when(mock) return the mock.
_RETURNS_ARG = {"spy", "spyk", "verify"}
_STUBS = {"when", "`when`", "whenever"}


@sm.tracked
def split(chain: str) -> list[str]:
    """A chain's segments; a dot inside `<...>` belongs to a type argument."""
    return re.split(r"\.(?![^<]*>)", chain)


@sm.tracked
def segment(text: str) -> tuple[str, int | None]:
    """`load(2)` is a call to load with two arguments; `items` is a field."""
    name, paren, args = text.partition("(")
    return name, int(args[:-1]) if paren else None


@sm.tracked
def type_name(node: Node) -> str:
    """A type's dotted name without generics or constructor arguments."""
    if node.type == "type_identifier":
        return node.text.decode()
    skip = ("type_arguments", "value_arguments", "annotation")
    parts = [type_name(c) for c in node.named_children if c.type not in skip]
    return ".".join(p for p in parts if p)


@sm.tracked
def declared_type(node: Node) -> str:
    """A declared type with its last type argument, the element a container such
    as `Optional<Card>`, `List<Card>` or `Map<String, Card>` yields: `List<Card>`."""
    while node.type in ("nullable_type", "type_projection", "wildcard"):
        if not node.named_children:
            return ""  # `*` or `?`
        node = node.named_children[-1]
    name = type_name(node)
    arguments = [c for c in node.named_children if c.type == "type_arguments"]
    if not (name and arguments and arguments[0].named_children):
        return name
    element = declared_type(arguments[0].named_children[-1])
    return f"{name}<{element}>" if element else name


@sm.tracked
def arg_count(call: Node) -> int:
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
    return sum(n.type not in COMMENTS for n in nodes)


@sm.tracked
def chain(node: Node) -> str | None:
    """An expression as a receiver chain, e.g. `repo.load(1).items`, or None."""
    kind, text = node.type, node.text.decode()
    if kind in ("identifier", "simple_identifier", "type_identifier"):
        return text
    if kind in ("this", "super", "this_expression", "super_expression"):
        return text if text in ("this", "super") else None
    # `(x)`, `x!!`, `x ?: throw E()`
    if kind in ("parenthesized_expression", "postfix_expression", "elvis_expression"):
        return chain(node.named_children[0]) if node.named_children else None
    if kind == "as_expression":  # `x as Card`
        return declared_type(node.named_children[-1]) or None
    if kind == "cast_expression":  # `(Card) x`
        return declared_type(node.child_by_field_name("type")) or None
    if kind == "object_literal":  # `object : Listener { ... }`
        supers = [c for c in node.named_children if c.type == "delegation_specifier"]
        if len(supers) != 1:
            return None
        spec = supers[0].named_children[0]
        if spec.type == "constructor_invocation":
            spec = spec.named_children[0]
        return declared_type(spec) or None
    if kind == "field_access":
        head = chain(node.child_by_field_name("object"))
        field_name = node.child_by_field_name("field").text.decode()
        return head and f"{head}.{field_name}"
    if kind == "navigation_expression":
        head = chain(node.named_children[0])
        suffix = node.named_children[-1].named_children
        name = next(
            (c.text.decode() for c in suffix if c.type == "simple_identifier"), None
        )
        return head and name and f"{head}.{name}"
    if kind == "method_invocation":
        name = node.child_by_field_name("name").text.decode()
        receiver = node.child_by_field_name("object")
        head = chain(receiver) if receiver is not None else None
        if receiver is not None and not head:
            return None
        if _returns_arg(name, head) and (arg := _first_arg(node)):
            return chain(arg)
        call = f"{name}({arg_count(node)})"
        return f"{head}.{call}" if head else call
    if kind == "object_creation_expression":
        name = type_name(node.child_by_field_name("type")).rpartition(".")[2]
        return name and f"{name}({arg_count(node)})"
    if kind == "call_expression":
        callee = chain(node.named_children[0])
        if callee in _MOCKS:
            suffix = node.named_children[-1]
            types = [c for c in suffix.named_children if c.type == "type_arguments"]
            if types and types[0].named_children:
                return declared_type(types[0].named_children[0]) or None
        if callee and not callee.endswith(")"):
            head, _, name = callee.rpartition(".")
            if _returns_arg(name, head) and (arg := _first_arg(node)):
                return chain(arg)
            return f"{callee}({arg_count(node)})"
    return None


@sm.tracked
def _returns_arg(name: str, receiver: str | None) -> bool:
    last = split(receiver)[-1] if receiver else ""
    if name in _RETURNS_ARG:
        return last in ("", "Mockito")
    return name in _STUBS and re.fullmatch(r"do[A-Z]\w*\(\d+\)", last) is not None


@sm.tracked
def _first_arg(call: Node) -> Node | None:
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
    nodes = [n for n in nodes if n.type not in COMMENTS]
    if not nodes:
        return None
    if nodes[0].type == "value_argument":  # a labelled `exactly = 1` has two
        return nodes[0].named_children[0] if len(nodes[0].named_children) == 1 else None
    return nodes[0]
