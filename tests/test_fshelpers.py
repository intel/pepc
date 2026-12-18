# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'FSHelpers' module. The tests use a fake '/proc/mounts' and do not need a host."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import FSHelpers, LocalProcessManager

if typing.TYPE_CHECKING:
    from typing import IO, Any

class _FakeMountsProcessManager(LocalProcessManager.LocalProcessManager):
    """A local process manager that opens a fake file instead of '/proc/mounts'."""

    def __init__(self, mounts_path: Path):
        """
        Initialize a class instance.

        Args:
            mounts_path: Path to the file to open instead of '/proc/mounts'.
        """

        super().__init__()

        self._mounts_path = mounts_path

    def open(self, path: str | Path, mode: str, su: bool = False) -> IO[str]:
        """Open the fake file if 'path' is '/proc/mounts', otherwise open 'path'."""

        if Path(path) == Path("/proc/mounts"):
            path = self._mounts_path
        return super().open(path, mode, su=su)

def test_get_mount_points(tmp_path: Path):
    """Test that 'get_mount_points()' decodes the octal escapes Linux uses in '/proc/mounts'."""

    mounts_path = tmp_path / "mounts"
    # An escaped backslash followed by digits, as in "\134040", is a backslash and "040".
    lines = ("/dev/sda1 / ext4 rw,relatime 0 0\n",
             "/dev/my\\040disk /mnt/my\\040disk\\011tab\\134 ext4 rw,a\\054b 0 0\n",
             "my\\012dev /mnt/a\\134040b fuse.my\\040fs ro 0 0\n")
    mounts_path.write_text("".join(lines))

    expected = [{"device": "/dev/sda1", "mntpoint": "/", "fstype": "ext4",
                 "options": ["rw", "relatime"]},
                {"device": "/dev/my disk", "mntpoint": "/mnt/my disk\ttab\\", "fstype": "ext4",
                 "options": ["rw", "a,b"]},
                {"device": "my\ndev", "mntpoint": "/mnt/a\\040b", "fstype": "fuse.my fs",
                 "options": ["ro"]}]

    with _FakeMountsProcessManager(mounts_path) as pman:
        mntinfos = list(FSHelpers.get_mount_points(pman=pman))

    assert mntinfos == expected, f"Bad mount points:\nexpected {expected}\ngot {mntinfos}"

@pytest.mark.parametrize("use_su", (False, True))
def test_mount_debugfs_su(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, use_su: bool):
    """
    Test that 'mount_debugfs()' runs 'mount' with the 'su' argument value.

    Args:
        tmp_path: A temporary directory for the fake '/proc/mounts' and the mount point.
        monkeypatch: The pytest monkeypatch fixture.
        use_su: The 'su' argument value to test.
    """

    mounts_path = tmp_path / "mounts"
    mounts_path.write_text("/dev/sda1 / ext4 rw,relatime 0 0\n")
    mnt = tmp_path / "debug"
    mnt.mkdir()

    cmds: list[tuple[str, bool]] = []

    def _run_verify(cmd: str, su: bool = False, **_: Any) -> tuple[str, str]:
        """
        Record 'cmd' and 'su' instead of running 'cmd'.

        Args:
            cmd: The command to record.
            su: The 'su' argument value to record.

        Returns:
            Empty standard output and standard error.
        """

        cmds.append((cmd, su))
        return "", ""

    with _FakeMountsProcessManager(mounts_path) as pman:
        monkeypatch.setattr(pman, "run_verify", _run_verify)
        mount_point, mounted = FSHelpers.mount_debugfs(mnt, pman=pman, su=use_su)

    assert (mount_point, mounted) == (mnt, True)
    assert cmds == [(f"mount -t debugfs none {mnt}", use_su)]
