"""Tests for the Cursor writer of `smritikosh install`."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner, Result

from smritikosh.cli import main
from smritikosh.install import START, render_instructions


def _cursor(command: str, root: Path) -> Result:
    return CliRunner().invoke(main, [command, str(root), "--platform", "cursor"])


def _rule(root: Path) -> Path:
    return root / ".cursor" / "rules" / "smritikosh.mdc"


def test_should_write_an_always_applied_rule(tmp_path: Path) -> None:
    # Act
    result = _cursor("install", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    frontmatter, body = _rule(tmp_path).read_text().split("---\n")[1:3]
    assert "alwaysApply: true" in frontmatter
    assert START in body
    assert render_instructions() in body


def test_should_leave_a_current_rule_unchanged(tmp_path: Path) -> None:
    # Arrange
    _cursor("install", tmp_path)

    # Act
    result = _cursor("install", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    assert "unchanged" in result.output
    assert "git add" not in result.output


def test_should_rewrite_a_stale_rule(tmp_path: Path) -> None:
    # Arrange
    _cursor("install", tmp_path)
    _rule(tmp_path).write_text("old wording\n")

    # Act
    result = _cursor("install", tmp_path)

    # Assert
    assert "updated" in result.output
    assert render_instructions() in _rule(tmp_path).read_text()


def test_should_delete_the_rule_on_uninstall(tmp_path: Path) -> None:
    # Arrange
    _cursor("install", tmp_path)

    # Act
    result = _cursor("uninstall", tmp_path)

    # Assert
    assert result.exit_code == 0, result.output
    assert "removed" in result.output
    assert not _rule(tmp_path).exists()
