"""Tests for the Claude writer of `smritikosh install`."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner, Result

from smritikosh.cli import main
from smritikosh.install import START, render_instructions


def _claude(command: str, root: Path) -> Result:
    return CliRunner().invoke(main, [command, str(root), "--platform", "claude"])


def _skill(root: Path) -> Path:
    return root / ".claude" / "skills" / "smritikosh" / "SKILL.md"


def test_should_add_block_to_claude_md_and_scaffold_the_skill(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "CLAUDE.md").write_text("# Project\n\nkeep me\n")

    # Act
    result = _claude("install", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    claude_md = (tmp_path / "CLAUDE.md").read_text()
    assert "keep me" in claude_md
    assert render_instructions() in claude_md
    frontmatter, body = _skill(tmp_path).read_text().split("---\n")[1:3]
    assert "name: smritikosh" in frontmatter
    assert START in body
    assert render_instructions() in body


def test_should_leave_current_files_unchanged(tmp_path: Path) -> None:
    # Arrange
    _claude("install", tmp_path)

    # Act
    result = _claude("install", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    assert result.output.count("unchanged") == 2
    assert "git add" not in result.output


def test_should_strip_the_block_and_remove_the_skill_on_uninstall(
    tmp_path: Path,
) -> None:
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
    assert not _skill(tmp_path).parent.exists()


def test_should_keep_user_files_in_the_skill_directory(tmp_path: Path) -> None:
    # Arrange
    _claude("install", tmp_path)
    notes = _skill(tmp_path).parent / "notes.md"
    notes.write_text("mine\n")

    # Act
    _claude("uninstall", tmp_path)

    # Assert
    assert notes.exists()
    assert not _skill(tmp_path).exists()
