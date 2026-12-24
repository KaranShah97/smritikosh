"""Local filesystem source -- walks a repo directory and honours .gitignore."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pathspec

from smritikosh.ports.file_source import FileSource

__all__ = ["LocalFileSource"]

GITIGNORE_NAME: Final = ".gitignore"


class LocalFileSource(FileSource):
    """Reads files from a directory tree on disk."""

    def __init__(self, root: str) -> None:
        self._root = Path(root)
        self._spec, self._dir_spec = _load_gitignore(self._root)

    def iter_paths(self) -> Iterator[str]:
        paths = []
        for directory, dirs, files in os.walk(self._root, topdown=True):
            relative = Path(directory).relative_to(self._root)
            if self._dir_spec:
                # Mutating dirs stops os.walk before it opens an ignored tree.
                dirs[:] = [
                    name
                    for name in dirs
                    if not self._dir_spec.match_file((relative / name).as_posix())
                ]
            paths.extend(
                relative / name for name in files if (Path(directory) / name).is_file()
            )
        # Preserve the original sorted Path order, including across directories.
        yield from (path.as_posix() for path in sorted(paths))

    def read_text(self, path: str) -> str:
        return (self._root / path).read_text(errors="replace")

    def is_ignored(self, path: str) -> bool:
        return self._spec is not None and self._spec.match_file(path)


def _load_gitignore(
    root: Path,
) -> tuple[pathspec.GitIgnoreSpec | None, pathspec.GitIgnoreSpec | None]:
    """Compile the root rules for file and directory entries, respectively."""
    gitignore = root / GITIGNORE_NAME
    if not gitignore.is_file():
        return None, None
    lines = gitignore.read_text(errors="replace").splitlines()
    # Match the directory name itself, not "name/": `output/**` ignores
    # its contents, not `output`. Since these candidates are all directories,
    # a directory-only rule like `cache/` can match the bare name `cache`.
    dirs = (
        line.rstrip().removesuffix("/") if line.rstrip().endswith("/") else line
        for line in lines
    )
    return pathspec.GitIgnoreSpec.from_lines(lines), pathspec.GitIgnoreSpec.from_lines(
        dirs
    )
