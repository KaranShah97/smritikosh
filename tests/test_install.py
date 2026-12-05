"""Tests for `smritikosh install` and the instruction-block writers."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from smritikosh.cli import main
from smritikosh.exploration_cli import _tools_payload
from smritikosh.install import (
    END,
    START,
    apply_marked_block,
    remove_marked_block,
    render_instructions,
)


def test_should_render_commands_and_citation_rule() -> None:
    # Act
    block = render_instructions()

    # Assert
    assert "smritikosh explore search" in block
    assert "smritikosh explore chunks --range" in block
    assert "smritikosh explore impact" in block
    assert "PATH:START-END" in block
    assert "smritikosh.duckdb" in block


def test_should_list_every_command_from_explore_tools() -> None:
    # Arrange
    usages = [tool["usage"] for tool in _tools_payload()["tools"]]

    # Act
    block = render_instructions()

    # Assert
    assert [usage for usage in usages if usage not in block] == []


def test_should_create_file_with_marked_block(tmp_path: Path) -> None:
    # Arrange
    target = tmp_path / "AGENTS.md"

    # Act
    change = apply_marked_block(target, "hello")

    # Assert
    assert change.status == "created"
    assert target.read_text() == f"{START}\nhello\n{END}\n"


def test_should_be_a_no_op_when_block_is_current(tmp_path: Path) -> None:
    # Arrange
    target = tmp_path / "AGENTS.md"
    apply_marked_block(target, "hello")

    # Act
    change = apply_marked_block(target, "hello")

    # Assert
    assert change.status == "unchanged"


def test_should_update_only_the_block_and_keep_user_text(tmp_path: Path) -> None:
    # Arrange
    target = tmp_path / "AGENTS.md"
    target.write_text("# My notes\n\nkeep me\n")
    apply_marked_block(target, "first")

    # Act
    change = apply_marked_block(target, "second")

    # Assert
    assert change.status == "updated"
    text = target.read_text()
    assert "keep me" in text
    assert "second" in text
    assert "first" not in text


def test_should_remove_block_and_delete_empty_file(tmp_path: Path) -> None:
    # Arrange
    target = tmp_path / "AGENTS.md"
    apply_marked_block(target, "hello")

    # Act
    change = remove_marked_block(target)

    # Assert
    assert change.status == "removed"
    assert not target.exists()


def test_should_remove_block_but_keep_user_text(tmp_path: Path) -> None:
    # Arrange
    target = tmp_path / "AGENTS.md"
    target.write_text("# My notes\n\nkeep me\n")
    apply_marked_block(target, "hello")

    # Act
    remove_marked_block(target)

    # Assert
    text = target.read_text()
    assert "keep me" in text
    assert START not in text


def test_should_report_unchanged_when_removing_absent_block(tmp_path: Path) -> None:
    # Act
    change = remove_marked_block(tmp_path / "AGENTS.md")

    # Assert
    assert change.status == "unchanged"


def test_should_refuse_to_remove_when_the_end_marker_is_missing(
    tmp_path: Path,
) -> None:
    # Arrange
    target = tmp_path / "AGENTS.md"
    target.write_text(f"{START}\nold\nmy notes\n")

    # Act / Assert
    with pytest.raises(ValueError, match="marker"):
        remove_marked_block(target)
    assert "my notes" in target.read_text()


def test_should_stop_install_when_the_end_marker_is_missing(tmp_path: Path) -> None:
    # Arrange
    original = f"{START}\nold\nmy notes\n"
    (tmp_path / "AGENTS.md").write_text(original)

    # Act
    result = CliRunner().invoke(
        main, ["install", str(tmp_path), "--platform", "agents"]
    )

    # Assert
    assert result.exit_code == 1
    assert "marker" in result.output
    assert (tmp_path / "AGENTS.md").read_text() == original


def test_should_install_and_uninstall_agents_file(tmp_path: Path) -> None:
    # Arrange
    runner = CliRunner()

    # Act
    installed = runner.invoke(
        main, ["install", str(tmp_path), "--platform", "agents", "--project"]
    )
    uninstalled = runner.invoke(
        main, ["uninstall", str(tmp_path), "--platform", "agents"]
    )

    # Assert
    assert installed.exit_code == 0, installed.output
    assert "git add" in installed.output
    assert uninstalled.exit_code == 0, uninstalled.output
    assert not (tmp_path / "AGENTS.md").exists()


def test_should_note_project_scope_without_the_flag(tmp_path: Path) -> None:
    # Act
    result = CliRunner().invoke(
        main, ["install", str(tmp_path), "--platform", "agents"]
    )

    # Assert
    assert result.exit_code == 0, result.output
    assert "project-local" in result.output
