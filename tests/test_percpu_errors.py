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

from pepclibs import EPB, EPP, CPUInfo, _CPUFreqSysfs, _LinuxPMQoS
from pepclibs.helperlibs.Exceptions import ErrorPermissionDenied, ErrorVerifyFailed
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from typing import IO, Callable, Final

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

def _read_cpufreq_governor(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo, cpus: list[int]):
    """Read the CPU frequency governor of CPUs in 'cpus'."""

    with _CPUFreqSysfs.CPUFreqSysfs(pman=pman, cpuinfo=cpuinfo) as cpufreq:
        list(cpufreq.get_governor(cpus))

def _read_epb(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo, cpus: list[int]):
    """Read EPB of CPUs in 'cpus' from sysfs."""

    with EPB.EPB(pman=pman, cpuinfo=cpuinfo) as epb:
        list(epb.get_vals(cpus, mnames=("sysfs",)))

def _read_epp(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo, cpus: list[int]):
    """Read EPP of CPUs in 'cpus' from sysfs."""

    with EPP.EPP(pman=pman, cpuinfo=cpuinfo) as epp:
        list(epp.get_vals(cpus, mnames=("sysfs",)))

_READERS: Final = (
    (_read_cpufreq_governor, "/sys/devices/system/cpu/cpufreq/policy3/scaling_governor"),
    (_read_epb, "/sys/devices/system/cpu/cpu3/power/energy_perf_bias"),
    (_read_epp, "/sys/devices/system/cpu/cpufreq/policy3/energy_performance_preference"),
)

@pytest.mark.parametrize(("reader", "path_str"), _READERS, ids=("cpufreq", "epb", "epp"))
def test_permission_error_cpu(reader: Callable[[ProcessManagerType, CPUInfo.CPUInfo, list[int]],
                                               None],
                              path_str: str,
                              monkeypatch: pytest.MonkeyPatch):
    """
    Test that a permission error from a per-CPU sysfs file has the number of the CPU the file
    belongs to, when reading several CPUs.
    """

    path = Path(path_str)

    with _TestsCommon.get_pman("emulation:emr0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo:
        orig_open = pman.open

        def _open(fpath: str | Path, mode: str, su: bool = False) -> IO[str]:
            """Fail opening the sysfs file of CPU 3."""

            if Path(fpath) == path:
                raise ErrorPermissionDenied(f"Cannot open '{fpath}': Permission denied")
            return orig_open(fpath, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(ErrorPermissionDenied) as excinfo:
            reader(pman, cpuinfo, [1, 3, 5])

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
