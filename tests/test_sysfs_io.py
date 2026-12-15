#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the '_SysfsIO' module."""

from __future__ import annotations

import io
import os
import typing
from pathlib import Path

import pytest

from pepclibs import _SysfsIO
from pepclibs.helperlibs import LocalProcessManager
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorIO,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorVerifyFailed,
)
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from typing import Final


def test_commit_failure_ends_transaction(monkeypatch: pytest.MonkeyPatch):
    """Test that a failed transaction commit ends the transaction."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        def _fail_write(path: Path, val: str, what: str, su: bool = False):
            """Fail writing a sysfs file."""

            raise ErrorIO(f"Cannot write '{val}' to '{path}': Input/output error", path=path)

        monkeypatch.setattr(sysfs_io, "_write", _fail_write)

        sysfs_io.start_transaction()
        sysfs_io.write(path, "powersave")
        with pytest.raises(ErrorIO):
            sysfs_io.commit_transaction()

        monkeypatch.undo()
        sysfs_io.start_transaction()
        sysfs_io.commit_transaction()

def test_write_verify_int_failure_values(monkeypatch: pytest.MonkeyPatch):
    """Test that a failed 'write_verify_int()' reports integer expected and actual values."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        def _write(*_args: object, **_kwargs: object):
            """Pretend writing a sysfs file succeeded."""

        def _fail_verify(path: Path, val: str, what: str, retries: int, sleep: float):
            """Fail verifying a sysfs file write, reporting the values as strings."""

            raise ErrorVerifyFailed(f"Wrote '{val}' to '{path}', but read '1000' back",
                                    expected=val, actual="1000", path=path)

        monkeypatch.setattr(sysfs_io, "_write", _write)
        monkeypatch.setattr(sysfs_io, "_verify", _fail_verify)

        with pytest.raises(ErrorVerifyFailed) as excinfo:
            sysfs_io.write_verify_int(path, "2000")

        assert excinfo.value.attrs["expected"] == 2000
        assert excinfo.value.attrs["actual"] == 1000

class _VanishedFile(io.StringIO):
    """A file object that fails reads, like a sysfs file removed after it was opened."""

    def read(self, size: int | None = -1) -> str:
        """Fail the read."""

        raise ErrorNotFound("No such file or directory")

def test_read_file_vanished(monkeypatch: pytest.MonkeyPatch):
    """Test that a sysfs file removed after opening is handled like a missing file."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        monkeypatch.setattr(pman, "open", lambda *_args, **_kwargs: _VanishedFile())

        assert sysfs_io.read(path, val_if_not_found="none") == "none"

def _get_failing_path(tmp_path: Path, kind: str) -> Path:
    """
    Return the path of a file that fails writing in the way that 'kind' names.

    Args:
        tmp_path: A temporary directory to create files in.
        kind: The kind of failure: "missing" for a file that does not exist, "readonly" for a file
              without write permissions, or "rejected" for a file that fails every write, like a
              sysfs file that rejects the value.

    Returns:
        The file path.
    """

    if kind == "missing":
        return tmp_path / "missing"

    if kind == "readonly":
        if os.geteuid() == 0:
            pytest.skip("The superuser can write a read-only file")

        path = tmp_path / "readonly"
        path.write_text("1\n", encoding="utf-8")
        path.chmod(0o444)
        return path

    if kind == "rejected":
        # Writing '/dev/full' fails with 'ENOSPC'.
        return Path("/dev/full")

    raise Error(f"BUG: Unknown failure kind '{kind}'")

_WRITE_FAILURES: Final = (("missing", ErrorNotSupported),
                          ("readonly", ErrorPermissionDenied),
                          ("rejected", ErrorIO))

@pytest.mark.parametrize("optimize", (False, True), ids=("plain", "optimized"))
@pytest.mark.parametrize("transaction", (False, True), ids=("direct", "transaction"))
@pytest.mark.parametrize(("kind", "errtype"), _WRITE_FAILURES, ids=[k for k, _ in _WRITE_FAILURES])
def test_write_failure_types(tmp_path: Path,
                             monkeypatch: pytest.MonkeyPatch,
                             optimize: bool,
                             transaction: bool,
                             kind: str,
                             errtype: type[Error]):
    """
    Test that a failed sysfs write raises the same error type with and without optimized I/O,
    for direct writes and for transactions.
    """

    path = _get_failing_path(tmp_path, kind)

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use optimized I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_optimize_io", optimize)

        with pytest.raises(errtype):
            if transaction:
                sysfs_io.start_transaction()
                sysfs_io.write(path, "0")
                sysfs_io.commit_transaction()
            else:
                sysfs_io.write_paths((path,), "0")

@pytest.mark.parametrize("optimize", (False, True), ids=("plain", "optimized"))
def test_read_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, optimize: bool):
    """Test that reading a missing sysfs file behaves the same with and without optimized I/O."""

    path = tmp_path / "missing"

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use optimized I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_optimize_io", optimize)

        with pytest.raises(ErrorNotSupported):
            list(sysfs_io.read_paths((path,)))

        result = list(sysfs_io.read_paths((path,), val_if_not_found="none"))
        assert result == [(path, "none")], f"Bad result of reading missing file '{path}': {result}"
