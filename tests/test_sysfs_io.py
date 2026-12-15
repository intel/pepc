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
from pathlib import Path

import pytest

from pepclibs import _SysfsIO
from pepclibs.helperlibs import LocalProcessManager
from pepclibs.helperlibs.Exceptions import (
    ErrorIO,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorVerifyFailed,
)
from tests import _TestsCommon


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

def test_optimized_write_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that writing a missing sysfs file with optimized I/O raises 'ErrorNotSupported', like
    writing it without optimized I/O.
    """

    path = tmp_path / "energy_perf_bias"

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use optimized I/O. Force it to run the optimized code on the local host.
        monkeypatch.setattr(sysfs_io, "_optimize_io", True)

        with pytest.raises(ErrorNotSupported):
            sysfs_io.write_paths((path,), "0")

        sysfs_io.start_transaction()
        sysfs_io.write(path, "0")
        with pytest.raises(ErrorNotSupported):
            sysfs_io.commit_transaction()
