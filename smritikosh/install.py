"""Write agent-instruction blocks for Claude, Cursor and AGENTS.md.

The block is rendered from the same source as ``explore tools`` so the two
cannot drift. Each platform writer owns its target files; the ``agents`` writer
below is the reference the others follow.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from smritikosh.constants import DEFAULT_DB_PATH
from smritikosh.exploration_cli import _tools_payload

START = "<!-- smritikosh:start -->"
END = "<!-- smritikosh:end -->"


@dataclass(frozen=True)
class Change:
    path: Path
    status: str  # created | updated | unchanged | removed


def render_instructions() -> str:
    """Build the instruction block from the exploration workflow and commands."""
    payload = _tools_payload()
    lines = [
        "## Smritikosh",
        "",
        f"When `{DEFAULT_DB_PATH}` exists in this workspace, explore the code with "
        "Smritikosh before grepping or reading whole files.",
        "",
        "Workflow:",
    ]
    for step in payload["workflow"]:
        lines.append(f"{step['step']}. {step['action']} — {step['instruction']}")
    lines += ["", "Commands:"]
    seen: set[str] = set()
    for tool in payload["tools"]:
        if tool["name"] in seen:
            continue
        seen.add(tool["name"])
        lines.append(f"- `{tool['usage']}`")
    lines += [
        "",
        "Cite every claim with a PATH:START-END returned by chunks. Plain grep or "
        "file reads are fine when no index exists or for non-code files.",
    ]
    return "\n".join(lines)


def _region(block: str) -> str:
    return f"{START}\n{block.strip()}\n{END}"


def apply_marked_block(path: Path, block: str) -> Change:
    """Insert or update the block between markers, leaving the rest of the file
    untouched. Creates the file when missing; a no-op when already current."""
    region = _region(block)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(region + "\n")
        return Change(path, "created")
    text = path.read_text()
    start = text.find(START)
    end = text.find(END)
    if start == -1 or end == -1:
        path.write_text(text.rstrip("\n") + "\n\n" + region + "\n")
        return Change(path, "updated")
    if text[start : end + len(END)] == region:
        return Change(path, "unchanged")
    path.write_text(text[:start] + region + text[end + len(END) :])
    return Change(path, "updated")


def remove_marked_block(path: Path) -> Change:
    """Strip the marked block; delete the file when nothing else remains."""
    if not path.exists():
        return Change(path, "unchanged")
    text = path.read_text()
    start = text.find(START)
    end = text.find(END)
    if start == -1 or end == -1:
        return Change(path, "unchanged")
    remaining = (text[:start] + text[end + len(END) :]).strip()
    if not remaining:
        path.unlink()
    else:
        path.write_text(remaining + "\n")
    return Change(path, "removed")


class PlatformWriter(Protocol):
    name: str  # "agents" | "cursor" | "claude"

    def write(self, root: Path, block: str) -> list[Change]: ...
    def remove(self, root: Path) -> list[Change]: ...


WRITERS: dict[str, PlatformWriter] = {}


def register(writer: PlatformWriter) -> None:
    WRITERS[writer.name] = writer


class _AgentsWriter:
    name = "agents"

    def write(self, root: Path, block: str) -> list[Change]:
        return [apply_marked_block(root / "AGENTS.md", block)]

    def remove(self, root: Path) -> list[Change]:
        return [remove_marked_block(root / "AGENTS.md")]


register(_AgentsWriter())
