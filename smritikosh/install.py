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
    lines += [f"- `{tool['usage']}`" for tool in payload["tools"]]
    lines += [
        "",
        "Plain grep or file reads are fine when no index exists or for non-code files.",
    ]
    return "\n".join(lines)


def _region(block: str) -> str:
    return f"{START}\n{block.strip()}\n{END}"


def _markers(path: Path, text: str) -> tuple[int, int]:
    start, end = text.find(START), text.find(END)
    if (start == -1) != (end == -1) or end < start:
        raise ValueError(f"{path} has an unmatched smritikosh marker; fix it by hand.")
    return start, end


def apply_marked_block(path: Path, block: str) -> Change:
    """Insert or update the block between markers, leaving the rest of the file
    untouched. Creates the file when missing; a no-op when already current."""
    region = _region(block)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(region + "\n")
        return Change(path, "created")
    text = path.read_text()
    start, end = _markers(path, text)
    if start == -1:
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
    start, end = _markers(path, text)
    if start == -1:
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


def _write_file(path: Path, text: str) -> Change:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return Change(path, "created")
    if path.read_text() == text:
        return Change(path, "unchanged")
    path.write_text(text)
    return Change(path, "updated")


def _remove_file(path: Path) -> Change:
    if not path.exists():
        return Change(path, "unchanged")
    path.unlink()
    return Change(path, "removed")


class _CursorWriter:
    name = "cursor"
    rule = Path(".cursor/rules/smritikosh.mdc")

    def write(self, root: Path, block: str) -> list[Change]:
        text = (
            "---\n"
            "description: Explore this repository with the Smritikosh index\n"
            "alwaysApply: true\n"
            "---\n\n"
            f"{_region(block)}\n"
        )
        return [_write_file(root / self.rule, text)]

    def remove(self, root: Path) -> list[Change]:
        return [_remove_file(root / self.rule)]


register(_CursorWriter())


class _ClaudeWriter:
    name = "claude"
    skill = Path(".claude/skills/smritikosh/SKILL.md")

    def write(self, root: Path, block: str) -> list[Change]:
        text = (
            "---\n"
            "name: smritikosh\n"
            "description: Explore this repository with the Smritikosh index. "
            f"Use when {DEFAULT_DB_PATH} exists in the workspace.\n"
            "---\n\n"
            f"{_region(block)}\n"
        )
        return [
            apply_marked_block(root / "CLAUDE.md", block),
            _write_file(root / self.skill, text),
        ]

    def remove(self, root: Path) -> list[Change]:
        skill = root / self.skill
        changes = [remove_marked_block(root / "CLAUDE.md"), _remove_file(skill)]
        if skill.parent.is_dir() and not any(skill.parent.iterdir()):
            skill.parent.rmdir()
        return changes


register(_ClaudeWriter())
