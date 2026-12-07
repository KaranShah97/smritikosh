"""Tests for the Claude writer of `smritikosh install`."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner, Result

from smritikosh.cli import main
from smritikosh.install import START, render_instructions


def _claude(command: str, root: Path) -> Result:
    return CliRunner().invoke(main, [command, str(root), "--platform", "claude"])


def test_should_add_block_to_claude_md(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "CLAUDE.md").write_text("# Project\n\nkeep me\n")

    # Act
    result = _claude("install", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    claude_md = (tmp_path / "CLAUDE.md").read_text()
    assert "keep me" in claude_md
    assert render_instructions() in claude_md


def test_should_leave_current_files_unchanged(tmp_path: Path) -> None:
    # Arrange
    _claude("install", tmp_path)

    # Act
    result = _claude("install", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    assert result.output.count("unchanged") == 1
    assert "git add" not in result.output


def test_should_strip_the_block_on_uninstall(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "CLAUDE.md").write_text("# Project\n\nkeep me\n")
    _claude("install", tmp_path)

    # Act
    result = _claude("uninstall", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    claude_md = (tmp_path / "CLAUDE.md").read_text()
    assert "keep me" in claude_md
    assert START not in claude_md
