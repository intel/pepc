# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test that errors from per-CPU sysfs files carry the CPU number and keep their type."""

from __future__ import annotations

import io
import typing
from pathlib import Path

import pytest

from pepclibs import CPUInfo, _CPUFreqSysfs, _LinuxPMQoS
from pepclibs.helperlibs.Exceptions import ErrorPermissionDenied, ErrorVerifyFailed
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from typing import IO

def test_permission_error_cpu(monkeypatch: pytest.MonkeyPatch):
    """Test that a permission error from a per-CPU cpufreq sysfs file has the CPU number."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy3/scaling_governor")

    with _TestsCommon.get_pman("emulation:emr0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         _CPUFreqSysfs.CPUFreqSysfs(pman=pman, cpuinfo=cpuinfo) as cpufreq:
        orig_open = pman.open

        def _open(fpath: str | Path, mode: str, su: bool = False) -> IO[str]:
            """Fail opening the governor sysfs file of CPU 3."""

            if Path(fpath) == path:
                raise ErrorPermissionDenied(f"Cannot open '{fpath}': Permission denied")
            return orig_open(fpath, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(ErrorPermissionDenied) as excinfo:
            list(cpufreq.get_governor([3]))

        assert excinfo.value.attrs.get("cpu") == 3
        assert excinfo.value.attrs.get("path") == path

class _DiscardFile(io.StringIO):
    """A file object that drops writes, like a sysfs file the kernel does not change."""

    def write(self, s: str) -> int:
        """Drop the written data."""

        return len(s)

def test_verify_error_cpu(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a failed write verification of a per-CPU PM QoS sysfs file has the CPU number and
    keeps the written and the read back values.
    """

    path = Path("/sys/devices/system/cpu/cpu2/power/pm_qos_resume_latency_us")

    with _TestsCommon.get_pman("emulation:emr0") as pman, \
         _LinuxPMQoS.LinuxPMQoS(pman=pman) as pmqos:
        orig_open = pman.open

        def _open(fpath: str | Path, mode: str, su: bool = False) -> IO[str]:
            """Drop writes to the PM QoS sysfs file of CPU 2."""

            if Path(fpath) == path and mode != "r":
                return _DiscardFile()
            return orig_open(fpath, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(ErrorVerifyFailed) as excinfo:
            pmqos.set_latency_limit(0.0001, [2])

        attrs = excinfo.value.attrs
        assert (attrs.get("cpu"), attrs.get("path")) == (2, path)
        assert (attrs.get("expected"), attrs.get("actual")) == (100, 0)
