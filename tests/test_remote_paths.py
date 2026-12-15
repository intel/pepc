#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Test that the code paths for remote hosts give the same results as the code paths for the local
host.

Some modules have a separate implementation for remote hosts, which reads or writes many CPUs in
bulk. These implementations use no commands, so they can run under emulation, but only if the
process manager reports a remote host. The tests here force the remote code path with a process
manager wrapper and compare the results with the local code path.
"""

from __future__ import annotations

import typing

import pytest

from pepclibs import EPP, CPUInfo, _CPUInfoBase, _HWPPerf
from pepclibs.helperlibs.Exceptions import ErrorNotSupported
from pepclibs.msr import MSR, HWPCapabilities, HWPRequest, HWPRequestPkg
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Any, Final, TypeVar

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    _T = TypeVar("_T")

    # The (cpu, value) pairs of 'MSR_HWP_REQUEST' and 'MSR_HWP_REQUEST_PKG' on all CPUs.
    _HWPMSRValsType = tuple[list[tuple[int, int]], list[tuple[int, int]]]

    # The function that runs the tested operation. Gets the process manager view, the CPU
    # information object, and the MSR object.
    _ActionType = Callable[[ProcessManagerType, CPUInfo.CPUInfo, MSR.MSR], _T]

# The CPU numbers used for package control tests take every 3rd CPU, so that some CPUs of a
# package are controlled by 'MSR_HWP_REQUEST_PKG' and some are not.
_PKG_CPUS_STEP: Final = 3

# The EPP value in 'MSR_HWP_REQUEST_PKG' for package control tests. It differs from the per-CPU
# values, so a read of the wrong MSR gives a different result.
_PKG_EPP: Final = 33

class _RemoteView:
    """
    Wrap an emulated process manager and report a remote host. Pass all other attribute accesses
    to the wrapped process manager.
    """

    is_remote = True

    def __init__(self, pman: ProcessManagerType):
        """
        Initialize a class instance.

        Args:
            pman: The emulated process manager to wrap.
        """

        self._pman = pman

    def __getattr__(self, name: str) -> Any:
        """
        Return an attribute of the wrapped process manager.

        Args:
            name: Name of the attribute.

        Returns:
            The attribute of the wrapped process manager.
        """

        return getattr(self._pman, name)

def _get_view(pman: ProcessManagerType, remote: bool) -> ProcessManagerType:
    """
    Return a process manager that reports a remote or the local host.

    Args:
        pman: The emulated process manager.
        remote: Whether to report a remote host.

    Returns:
        'pman' itself if 'remote' is False, otherwise 'pman' wrapped in '_RemoteView'.
    """

    if not remote:
        return pman

    view = _RemoteView(pman)
    if typing.TYPE_CHECKING:
        return typing.cast("ProcessManagerType", view)
    return view

def _count_calls(monkeypatch: pytest.MonkeyPatch, cls: type, name: str) -> list[int]:
    """
    Count the calls of a method of a class.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        cls: The class of the method.
        name: Name of the method.

    Returns:
        A list that gets one element per call of the method.
    """

    calls: list[int] = []
    orig_method = getattr(cls, name)

    def _counted(*args: Any, **kwargs: Any) -> Any:
        """Count a call and call the original method."""

        calls.append(1)
        return orig_method(*args, **kwargs)

    monkeypatch.setattr(cls, name, _counted)
    return calls

def _skip_if_not_emulated(hostspec: str):
    """
    Skip the test on a real host.

    Args:
        hostspec: The host specification of the test.
    """

    if not hostspec.startswith("emulation:"):
        pytest.skip("The remote code path tests run only on emulated hosts")

def test_topology_modules(hostspec: str, username: str, monkeypatch: pytest.MonkeyPatch):
    """Test that the remote code path for CPU modules gives the same topology as the local one."""

    _skip_if_not_emulated(hostspec)

    calls = _count_calls(monkeypatch, _CPUInfoBase.CPUInfoBase, "_add_modules_remote")

    topologies = []
    for remote in (False, True):
        with _TestsCommon.get_pman(hostspec, username=username) as pman, \
             CPUInfo.CPUInfo(pman=_get_view(pman, remote)) as cpuinfo:
            topologies.append(cpuinfo.get_topology(order="CPU"))

        assert bool(calls) == remote, \
               f"The remote code path for CPU modules ran {len(calls)} times, remote={remote}"

    assert topologies[0] == topologies[1], \
           f"The remote code path for CPU modules gives a different topology on {hostspec}"

def _read_hwp_msrs(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo) -> _HWPMSRValsType:
    """
    Read 'MSR_HWP_REQUEST' and 'MSR_HWP_REQUEST_PKG' on all CPUs, bypassing the MSR cache.

    Args:
        pman: The emulated process manager.
        cpuinfo: The CPU information object.

    Returns:
        A tuple of the 'MSR_HWP_REQUEST' and the 'MSR_HWP_REQUEST_PKG' (cpu, value) pairs.
    """

    cpus = cpuinfo.get_cpus()
    with MSR.MSR(cpuinfo, pman=pman, enable_cache=False) as msr:
        hwpreq_vals = list(msr.read(HWPRequest.MSR_HWP_REQUEST, cpus))
        hwpreq_pkg_vals = list(msr.read(HWPRequestPkg.MSR_HWP_REQUEST_PKG, cpus))

    return hwpreq_vals, hwpreq_pkg_vals

def _group_by_hwpcap(pman: ProcessManagerType,
                     cpuinfo: CPUInfo.CPUInfo,
                     msr: MSR.MSR,
                     fname: str,
                     cpus: Sequence[int]) -> dict[int, list[int]]:
    """
    Group CPUs by the value of an HWP capabilities feature, such as the lowest performance level.
    CPUs of different types, for example on hybrid platforms, have different values.

    Args:
        pman: The process manager.
        cpuinfo: The CPU information object.
        msr: The MSR object.
        fname: Name of the 'HWPCapabilities' feature.
        cpus: CPU numbers to group.

    Returns:
        A dictionary mapping a feature value to the CPU numbers with that value.
    """

    groups: dict[int, list[int]] = {}
    with HWPCapabilities.HWPCapabilities(cpuinfo, pman=pman, msr=msr) as hwpcap:
        for cpu, val in hwpcap.read_feature_int(fname, cpus):
            groups.setdefault(val, []).append(cpu)

    return groups

def _enable_pkg_control(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo, msr: MSR.MSR):
    """
    Put every 3rd CPU under 'MSR_HWP_REQUEST_PKG' control. Set the EPP and the maximum
    performance level in 'MSR_HWP_REQUEST_PKG' to values that differ from the per-CPU ones and
    are valid on all CPUs.

    Args:
        pman: The emulated process manager.
        cpuinfo: The CPU information object.
        msr: The MSR object.
    """

    cpus = cpuinfo.get_cpus()
    pkg_cpus = cpus[::_PKG_CPUS_STEP]

    try:
        hwpreq = HWPRequest.HWPRequest(cpuinfo, pman=pman, msr=msr)
    except ErrorNotSupported as err:
        pytest.skip(f"HWP is not supported: {err}")

    with hwpreq:
        try:
            hwpreq.validate_feature_supported("pkg_control", cpus)
        except ErrorNotSupported as err:
            pytest.skip(f"HWP package control is not supported: {err}")

        lowest_groups = _group_by_hwpcap(pman, cpuinfo, msr, "lowest_perf", cpus)
        pkg_max_perf = max(lowest_groups)

        with HWPRequestPkg.HWPRequestPkg(cpuinfo, pman=pman, msr=msr) as hwpreq_pkg:
            hwpreq_pkg.write_feature("epp", _PKG_EPP, cpus)
            hwpreq_pkg.write_feature("max_perf", pkg_max_perf, cpus)

        hwpreq.write_feature("pkg_control", "on", pkg_cpus)
        hwpreq.write_feature("epp_valid", "off", pkg_cpus)
        hwpreq.write_feature("max_perf_valid", "off", pkg_cpus)

def _run_both_paths(hostspec: str,
                    username: str,
                    monkeypatch: pytest.MonkeyPatch,
                    cls: type,
                    remote_method: str,
                    action: _ActionType[_T],
                    pkg_control: bool) -> list[tuple[_T, _HWPMSRValsType]]:
    """
    Run an action with the local and then the remote code path, each on a fresh emulated host.

    Args:
        hostspec: The host specification of the test.
        username: The user name for logging into the host.
        monkeypatch: The pytest monkeypatch fixture.
        cls: The class with the remote code path method.
        remote_method: Name of the remote code path method, which must run only in the remote case.
        action: The function that runs the tested operation.
        pkg_control: Whether to put some CPUs under 'MSR_HWP_REQUEST_PKG' control first.

    Returns:
        A list with the local and the remote results. Each result is a tuple of the action result
        and the HWP MSR values after the action, as returned by '_read_hwp_msrs()'.
    """

    _skip_if_not_emulated(hostspec)

    calls = _count_calls(monkeypatch, cls, remote_method)

    results = []
    for remote in (False, True):
        with _TestsCommon.get_pman(hostspec, username=username) as pman, \
             CPUInfo.CPUInfo(pman=pman) as cpuinfo:
            try:
                msr = MSR.MSR(cpuinfo, pman=pman)
            except ErrorNotSupported as err:
                pytest.skip(f"MSR access is not supported: {err}")

            with msr:
                if pkg_control:
                    _enable_pkg_control(pman, cpuinfo, msr)

                try:
                    result = action(_get_view(pman, remote), cpuinfo, msr)
                except ErrorNotSupported as err:
                    pytest.skip(f"The tested feature is not supported: {err}")

            msr_vals = _read_hwp_msrs(pman, cpuinfo)
            results.append((result, msr_vals))

        assert bool(calls) == remote, \
               f"'{cls.__name__}.{remote_method}()' ran {len(calls)} times, remote={remote}"

    return results

def _epp_get(pman: ProcessManagerType,
             cpuinfo: CPUInfo.CPUInfo,
             msr: MSR.MSR) -> list[tuple[int, str | int, str]]:
    """
    Read EPP of all CPUs using the MSR mechanism.

    Args:
        pman: The process manager view.
        cpuinfo: The CPU information object.
        msr: The MSR object.

    Returns:
        The (cpu, value, mechanism name) tuples.
    """

    cpus = cpuinfo.get_cpus()
    with EPP.EPP(pman=pman, cpuinfo=cpuinfo, msr=msr) as epp:
        return list(epp.get_vals(cpus, mnames=("msr",)))

@pytest.mark.parametrize("pkg_control", (False, True))
def test_epp_get(hostspec: str,
                 username: str,
                 monkeypatch: pytest.MonkeyPatch,
                 pkg_control: bool):
    """Test that the remote code path for reading EPP from MSR gives the local results."""

    results = _run_both_paths(hostspec, username, monkeypatch, EPP.EPP, "_fetch_from_msr_remote",
                              _epp_get, pkg_control)

    assert results[0] == results[1], \
           f"The remote code path for reading EPP gives different results on {hostspec}"

    if pkg_control:
        epp_vals = results[1][0]
        for cpu, val, _ in epp_vals[::_PKG_CPUS_STEP]:
            assert val == _PKG_EPP, f"CPU {cpu} has EPP {val}, expected the package EPP {_PKG_EPP}"

def _epp_set(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo, msr: MSR.MSR):
    """
    Set EPP of every 2nd CPU using the MSR mechanism.

    Args:
        pman: The process manager view.
        cpuinfo: The CPU information object.
        msr: The MSR object.
    """

    cpus = cpuinfo.get_cpus()
    with EPP.EPP(pman=pman, cpuinfo=cpuinfo, msr=msr) as epp:
        epp.set_vals(77, cpus[::2], mnames=("msr",))

@pytest.mark.parametrize("pkg_control", (False, True))
def test_epp_set(hostspec: str,
                 username: str,
                 monkeypatch: pytest.MonkeyPatch,
                 pkg_control: bool):
    """Test that the remote code path for writing EPP to MSR changes the MSRs like the local one."""

    results = _run_both_paths(hostspec, username, monkeypatch, EPP.EPP, "_write_to_msr_remote",
                              _epp_set, pkg_control)

    assert results[0][1] == results[1][1], \
           f"The remote code path for writing EPP leaves different HWP MSR values on {hostspec}"

def _get_perf_action(fname: str) -> _ActionType[dict[str, list[tuple[int, int]]]]:
    """
    Return a function that optionally sets an HWP performance level of every 2nd CPU, then reads
    the minimum and maximum HWP performance levels of all CPUs.

    Args:
        fname: Name of the performance level to set, "min_perf" or "max_perf", or an empty string
               to only read. The minimum level is set to the lowest performance level of the CPU,
               and the maximum level to the highest one, which is valid for any current value of
               the other level.

    Returns:
        The function that runs the operation.
    """

    def _action(pman: ProcessManagerType,
                cpuinfo: CPUInfo.CPUInfo,
                msr: MSR.MSR) -> dict[str, list[tuple[int, int]]]:
        """Optionally set a performance level, then read both levels of all CPUs."""

        cpus = cpuinfo.get_cpus()
        with _HWPPerf.HWPPerf(pman=pman, cpuinfo=cpuinfo, msr=msr) as hwpperf:
            if fname == "min_perf":
                groups = _group_by_hwpcap(pman, cpuinfo, msr, "lowest_perf", cpus[::2])
                for val, group_cpus in groups.items():
                    hwpperf.set_min_perf(val, group_cpus)
            elif fname == "max_perf":
                groups = _group_by_hwpcap(pman, cpuinfo, msr, "highest_perf", cpus[::2])
                for val, group_cpus in groups.items():
                    hwpperf.set_max_perf(val, group_cpus)

            min_perf_vals = list(hwpperf.get_min_perf(cpus))
            max_perf_vals = list(hwpperf.get_max_perf(cpus))

        return {"min_perf": min_perf_vals, "max_perf": max_perf_vals}

    return _action

@pytest.mark.parametrize("pkg_control", (False, True))
def test_hwp_perf_get(hostspec: str,
                      username: str,
                      monkeypatch: pytest.MonkeyPatch,
                      pkg_control: bool):
    """Test that the remote code path for reading HWP performance gives the local results."""

    action = _get_perf_action("")
    results = _run_both_paths(hostspec, username, monkeypatch, _HWPPerf.HWPPerf,
                              "_get_perf_remote", action, pkg_control)

    assert results[0] == results[1], \
           f"The remote code path for reading HWP performance gives different results on {hostspec}"

@pytest.mark.parametrize("pkg_control", (False, True))
@pytest.mark.parametrize("fname", ("min_perf", "max_perf"))
def test_hwp_perf_set(hostspec: str,
                      username: str,
                      monkeypatch: pytest.MonkeyPatch,
                      pkg_control: bool,
                      fname: str):
    """Test that the remote code path for writing HWP performance gives the local results."""

    action = _get_perf_action(fname)
    results = _run_both_paths(hostspec, username, monkeypatch, _HWPPerf.HWPPerf,
                              "_set_perf_remote", action, pkg_control)

    assert results[0] == results[1], \
           f"The remote code path for writing HWP {fname} gives different results on {hostspec}"
