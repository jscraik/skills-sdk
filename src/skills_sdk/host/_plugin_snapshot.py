"""Private copies and short-lived source evidence for managed plugin readers."""

from __future__ import annotations

import os
import stat
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from skills_sdk.models.plugin import PluginCapturedFile
from skills_sdk.validation.plugin_capture import _capture_plugin_descriptor
from skills_sdk.validation.skill_package import _open_directory_tree


class SourceChanged(ValueError):
    """A checked copy or its live source changed before the reader finished."""


@dataclass(frozen=True, slots=True)
class PluginInventory:
    """Retain only the file records, directory permissions and open root identity."""

    files: tuple[PluginCapturedFile, ...]
    directories: tuple[tuple[str, int], ...]
    directory_id: tuple[int, int]
    root_mode: int

    def entries(self) -> dict[str, PluginCapturedFile | int]:
        entries: dict[str, PluginCapturedFile | int] = dict(self.directories)
        entries.update((item.path, item) for item in self.files)
        return entries


def _capture(root: Path, *, checkout: bool) -> tuple[PluginInventory, dict[str, bytes]]:
    if ".." in root.parts:
        raise ValueError("unsafe plugin path")
    descriptor = _open_directory_tree(root)
    modes: dict[str, int] = {}
    try:
        files, data, dirs = _capture_plugin_descriptor(descriptor, exclude_root_git=checkout, directory_modes=modes)
        info = os.fstat(descriptor)
        directories = tuple((name, modes[name]) for name in dirs)
        return PluginInventory(files, directories, (info.st_dev, info.st_ino), stat.S_IMODE(info.st_mode)), data
    finally:
        os.close(descriptor)


def inventory(root: Path, *, checkout: bool = False) -> PluginInventory:
    """Recheck the live tree without creating a copy or retaining its contents."""
    return _capture(root, checkout=checkout)[0]


@dataclass(frozen=True, slots=True)
class PluginSnapshot:
    root: Path
    source: PluginInventory
    data: dict[str, bytes]

    def restore(self) -> PluginInventory:
        """Keep the private root private, regardless of the public package modes."""
        modes = []
        for directory, _ in self.source.directories:
            target = self.root / directory
            target.mkdir()
            modes.append((directory, stat.S_IMODE(target.stat().st_mode)))
        for item in self.source.files:
            target = self.root / item.path
            with target.open("xb") as output:
                output.write(self.data[item.path])
            target.chmod(item.permission_mode)

        info = self.root.stat()
        return PluginInventory(self.source.files, tuple(modes), (info.st_dev, info.st_ino), stat.S_IMODE(info.st_mode))

    def verify_copy(self, expected: PluginInventory) -> None:
        observed, data = _capture(self.root, checkout=False)
        if observed != expected or data != self.data:
            raise SourceChanged("private plugin copy changed")


@contextmanager
def plugin_snapshot(
    root: Path, *, checkout: bool = False, expected_files: tuple[PluginCapturedFile, ...] | None = None
) -> Generator[PluginSnapshot]:
    """Use a bounded private copy for one reader. Only inspection may omit root Git metadata."""
    source, data = _capture(root, checkout=checkout)
    if expected_files is not None and source.files != expected_files:
        raise ValueError("plugin snapshot binding mismatch")
    with TemporaryDirectory() as directory:
        copy = PluginSnapshot(Path(directory).resolve(strict=True), source, data)
        private = copy.restore()
        yield copy
        copy.verify_copy(private)
    if inventory(root, checkout=checkout) != source:
        raise SourceChanged("plugin source changed")
