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
from pepclibs.helperlibs.Exceptions import ErrorPath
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
