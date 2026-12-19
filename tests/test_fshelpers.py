# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'FSHelpers' module. The tests do not need a host."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import FSHelpers, LocalProcessManager
from pepclibs.helperlibs.Exceptions import Error, ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from typing import IO, Any, Final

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

def _get_fake_mount_setup(tmp_path: Path) -> tuple[Path, Path]:
    """
    Create a fake '/proc/mounts' without debugfs and a mount point directory.

    Args:
        tmp_path: A temporary directory for the fake '/proc/mounts' and the mount point.

    Returns:
        The fake '/proc/mounts' path and the mount point path.
    """

    mounts_path = tmp_path / "mounts"
    mounts_path.write_text("/dev/sda1 / ext4 rw,relatime 0 0\n")
    mnt = tmp_path / "debug"
    mnt.mkdir()
    return mounts_path, mnt

@pytest.mark.parametrize("use_su", (False, True))
def test_mount_debugfs_su(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, use_su: bool):
    """
    Test that 'mount_debugfs()' runs 'mount' in the C locale and with the 'su' argument value.

    Args:
        tmp_path: A temporary directory for the fake '/proc/mounts' and the mount point.
        monkeypatch: The pytest monkeypatch fixture.
        use_su: The 'su' argument value to test.
    """

    mounts_path, mnt = _get_fake_mount_setup(tmp_path)
    cmds: list[tuple[str, dict[str, str] | None, bool]] = []

    def _run(cmd: str,
             env: dict[str, str] | None = None,
             su: bool = False,
             **_: Any) -> tuple[str, str, int]:
        """
        Record 'cmd', 'env', and 'su' instead of running 'cmd'.

        Args:
            cmd: The command to record.
            env: The 'env' argument value to record.
            su: The 'su' argument value to record.

        Returns:
            Empty standard output and standard error, and exit code 0.
        """

        cmds.append((cmd, env, su))
        return "", "", 0

    with _FakeMountsProcessManager(mounts_path) as pman:
        monkeypatch.setattr(pman, "run", _run)
        mount_point, mounted = FSHelpers.mount_debugfs(mnt, pman=pman, su=use_su)

    assert (mount_point, mounted) == (mnt, True)
    assert cmds == [(f"mount -t debugfs none {mnt}", {"LC_ALL": "C"}, use_su)]

_MOUNT_ERRORS: Final = (("mount: /sys/kernel/debug: must be superuser to use mount.\n",
                         ErrorPermissionDenied),
                        ("mount: /sys/kernel/debug: permission denied.\n", ErrorPermissionDenied),
                        ("mount: /sys/kernel/debug: unknown filesystem type 'debugfs'.\n", Error))

@pytest.mark.parametrize(("stderr", "exc_type"), _MOUNT_ERRORS)
def test_mount_debugfs_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str,
                              exc_type: type[Error]):
    """
    Test that 'mount_debugfs()' raises 'ErrorPermissionDenied' when 'mount' is refused, and 'Error'
    for other failures.

    Args:
        tmp_path: A temporary directory for the fake '/proc/mounts' and the mount point.
        monkeypatch: The pytest monkeypatch fixture.
        stderr: The standard error of the failing 'mount' command.
        exc_type: The expected exception type.
    """

    mounts_path, mnt = _get_fake_mount_setup(tmp_path)

    with _FakeMountsProcessManager(mounts_path) as pman:
        monkeypatch.setattr(pman, "run", lambda *_, **__: ("", stderr, 32))
        with pytest.raises(exc_type) as excinfo:
            FSHelpers.mount_debugfs(mnt, pman=pman)

    if exc_type is Error:
        assert not isinstance(excinfo.value, ErrorPermissionDenied)
    assert stderr.strip() in str(excinfo.value)

def test_realpath(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'realpath()' resolves symlinks and relative paths, and does not fail on a symlink
    loop.

    Args:
        tmp_path: A temporary directory for the test files and symlinks.
        monkeypatch: The pytest monkeypatch fixture.
    """

    tmpdir = tmp_path.resolve()
    target = tmpdir / "target"
    target.write_text("data")
    link = tmpdir / "link"
    link.symlink_to(target)

    assert FSHelpers.realpath(link) == target
    assert FSHelpers.realpath(str(link)) == target

    monkeypatch.chdir(tmpdir)
    assert FSHelpers.realpath("target") == target

    loop1 = tmpdir / "loop1"
    loop2 = tmpdir / "loop2"
    loop1.symlink_to(loop2)
    loop2.symlink_to(loop1)

    assert FSHelpers.realpath(loop1) in (loop1, loop2)
