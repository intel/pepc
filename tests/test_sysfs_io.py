#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the '_SysfsIO' module."""

from __future__ import annotations

from pathlib import Path

import pytest

from pepclibs import _SysfsIO
from pepclibs.helperlibs.Exceptions import ErrorPath, ErrorVerifyFailedPath
from tests import _TestsCommon


def test_commit_failure_ends_transaction(monkeypatch: pytest.MonkeyPatch):
    """Test that a failed transaction commit ends the transaction."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        def _fail_write(path: Path, val: str, what: str, su: bool = False):
            """Fail writing a sysfs file."""

            raise ErrorPath(f"Cannot write '{val}' to '{path}': Input/output error", path=path)

        monkeypatch.setattr(sysfs_io, "_write", _fail_write)

        sysfs_io.start_transaction()
        sysfs_io.write(path, "powersave")
        with pytest.raises(ErrorPath):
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

            raise ErrorVerifyFailedPath(f"Wrote '{val}' to '{path}', but read '1000' back",
                                        expected=val, actual="1000", path=path)

        monkeypatch.setattr(sysfs_io, "_write", _write)
        monkeypatch.setattr(sysfs_io, "_verify", _fail_verify)

        with pytest.raises(ErrorVerifyFailedPath) as excinfo:
            sysfs_io.write_verify_int(path, "2000")

        assert excinfo.value.attrs["expected"] == 2000
        assert excinfo.value.attrs["actual"] == 1000
