#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Niklas Neronin <niklas.neronin@intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test for the 'PStates' module."""

from __future__ import annotations

import contextlib
import io
import typing

import pytest

from pepclibs import EPP, CPUInfo, PStates, _CPPCSysfs, _CPUFreqSysfs
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorVerifyFailed,
)
from tests import _TestsCommon, _TestsPropsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import cast

    from tests._TestsPropsCommon import PropsTestParamsTypedDict

@pytest.fixture(name="params", scope="module", params=_TestsPropsCommon.get_enable_cache_param())
def get_params(hostspec: str,
               username: str,
               request: pytest.FixtureRequest) -> Generator[PropsTestParamsTypedDict, None, None]:
    """
    Yield a dictionary containing parameters required for the tests.

    Args:
        hostspec: The host specification/name to create a process manager for. If the hostspec
                  starts with "emulation:", it indicates an emulated environment.
        username: The username to use when connecting to a remote host.
        request: The pytest fixture request object.

    Yields:
        A dictionary with test parameters.
    """

    enable_cache = request.param

    with _TestsCommon.get_pman(hostspec, username=username) as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo, enable_cache=enable_cache) as pobj:
        params = _TestsCommon.build_params(pman)
        yield _TestsPropsCommon.extend_params(params, pobj, cpuinfo)

def _get_set_and_verify_data(params: PropsTestParamsTypedDict,
                             cpu: int) -> Generator[tuple[str, str | int], None, None]:
    """
    Yield property name and value pairs running various tests for the property and the value.

    Args:
        params: The test parameters.
        cpu: CPU to test property with.

    Yields:
        A pair containing the property name and the value to run a test with.
    """

    pobj = params["pobj"]

    # The initial value of each property is unknown, so multiple values are yielded per property.
    # This ensures that the property is modified during testing.
    with contextlib.suppress(ErrorNotSupported):
        pvinfo = pobj.get_cpu_prop("driver", cpu)
        if pvinfo["val"] == "intel_pstate":
            yield "intel_pstate_mode", "active"
            yield "intel_pstate_mode", "passive"

    yield "turbo", "on"
    yield "turbo", "off"
    yield "turbo", "on"

    yield "epp", "1"
    yield "epp", "254"

    yield "epp", "balance_performance"
    yield "epp", "performance"

    yield "epb", "0"
    yield "epb", "15"

    with contextlib.suppress(ErrorNotSupported):
        pvinfo = pobj.get_cpu_prop("governors", cpu)
        governors = pvinfo["val"]
        if typing.TYPE_CHECKING:
            governors = cast(list[str], governors)
        yield "governor", governors[0]
        yield "governor", governors[-1]

    yield "min_freq", "min"
    yield "max_freq", "min"

    yield "max_freq", "max"
    yield "min_freq", "max"

def test_pstates_set_and_verify(params: PropsTestParamsTypedDict):
    """
    Verify that 'get_prop_cpus()' returns the same values as set by 'set_prop_cpus()'.

    Args:
        params: The test parameters.
    """

    props_vals = _get_set_and_verify_data(params, 0)
    _TestsPropsCommon.set_and_verify(params, props_vals, 0)

def test_pstates_get_all_props(params: PropsTestParamsTypedDict):
    """
    Verify 'get_cpu_prop()' works for all available properties.

    Args:
        params: The test parameters.
    """

    _TestsPropsCommon.verify_get_all_props(params, 0)

def test_pstates_prop_is_supported(params: PropsTestParamsTypedDict):
    """
    Verify that the 'prop_is_supported_*()' methods agree with the 'get_*_prop()' methods.

    Args:
        params: The test parameters.
    """

    _TestsPropsCommon.verify_prop_is_supported(params, 0)

def test_pstates_set_props_mechanisms_bool(params: PropsTestParamsTypedDict):
    """
    Verify correct behavior of 'get_prop_cpus()' when using the 'mname' argument for boolean
    properties.

    Args:
        params: The test parameters.
    """

    _TestsPropsCommon.verify_set_bool_props(params, 0)

def test_freq_msr_vs_sysfs(params: PropsTestParamsTypedDict):
    """
    Verify that the frequency values read using the 'msr' and 'sysfs' mechanisms are consistent.

    Args:
        params: The test parameters.
    """

    pobj = params["pobj"]
    cpuinfo = params["cpuinfo"]

    # Verify the minimum frequency values.
    with contextlib.suppress(ErrorNotSupported):
        for cpu in cpuinfo.get_cpus():
            min_freq_sysfs = pobj.get_cpu_prop("min_freq_limit", cpu, mnames=("sysfs",))["val"]
            min_freq_msr = pobj.get_cpu_prop("min_freq_limit", cpu, mnames=("msr",))["val"]

            if typing.TYPE_CHECKING:
                min_freq_sysfs = cast(int, min_freq_sysfs)
                min_freq_msr = cast(int, min_freq_msr)

            if cpuinfo.is_hybrid():
                assert min_freq_sysfs == min_freq_msr, \
                       f"'min_freq_limit' mismatch for sysfs ({min_freq_sysfs}) and MSR " \
                       f"({min_freq_msr}) mechanisms on CPU {cpu}"
            else:
                assert min_freq_sysfs >= min_freq_msr, \
                       f"'min_freq_limit' mismatch for sysfs ({min_freq_sysfs}) and MSR " \
                       f"({min_freq_msr}) mechanisms on CPU {cpu}"

    # Verify the maximum frequency values.
    with contextlib.suppress(ErrorNotSupported):
        for cpu in cpuinfo.get_cpus():
            driver = pobj.get_cpu_prop("driver", cpu)["val"]
            if driver == "acpi-cpufreq":
                # In case of the 'acpi-cpufreq' driver, the 'max_freq_limit' property is the TAR
                # value (at least on Intel platforms), which is the base frequency + a small value.
                # It is not the max. turbo frequency, so skip the check.
                continue

            max_freq_sysfs = pobj.get_cpu_prop("max_freq_limit", cpu, mnames=("sysfs",))["val"]
            if typing.TYPE_CHECKING:
                max_freq_sysfs = cast(int, max_freq_sysfs)

            turbo = pobj.get_cpu_prop("turbo", cpu)["val"]

            if turbo == "on":
                max_freq_msr = pobj.get_cpu_prop("max_freq_limit", cpu, mnames=("msr",))["val"]
                if max_freq_msr is None:
                    continue

                assert max_freq_sysfs == max_freq_msr, \
                       f"'max_freq_limit' mismatch for sysfs ({max_freq_sysfs}) and MSR " \
                       f"({max_freq_msr}) mechanisms on CPU {cpu}"
            else:
                assert turbo == "off", f"Unexpected turbo value: {turbo}"

                base_freq = pobj.get_cpu_prop("base_freq", cpu)["val"]
                if base_freq is None:
                    continue

                if typing.TYPE_CHECKING:
                    base_freq = cast(int, base_freq)

                assert max_freq_sysfs == base_freq, \
                       f"'max_freq_limit' ({max_freq_sysfs}) and 'base_freq' ({base_freq}) " \
                       f"mismatch on CPU {cpu}"

    # Verify the base frequency.
    with contextlib.suppress(ErrorNotSupported):
        for cpu in cpuinfo.get_cpus():
            base_freq_sysfs = pobj.get_cpu_prop("base_freq", cpu, mnames=("sysfs",))["val"]
            base_freq_msr = pobj.get_cpu_prop("base_freq", cpu, mnames=("msr",))["val"]

            if typing.TYPE_CHECKING:
                base_freq_sysfs = cast(int, base_freq_sysfs)
                base_freq_msr = cast(int, base_freq_msr)

            assert base_freq_sysfs == base_freq_msr, \
                   f"'base_freq' ({base_freq_sysfs}) and 'base_freq' ({base_freq_msr}) mismatch " \
                   f"on CPU {cpu}"

def test_hwp_perf_vs_freq(params: PropsTestParamsTypedDict):
    """
    Verify that the 'intel_pstate' driver translates CPU frequency values to HWP performance levels
    correctly. Setting min/max frequency should result in min/max perf = frequency / bus_clock.

    Args:
        params: The test parameters.
    """

    pobj = params["pobj"]
    cpuinfo = params["cpuinfo"]

    # Skip on emulated hosts.
    if params["pman"].is_emulated:
        pytest.skip("This test is not supported on emulated hosts")

    # Skip when caching is enabled. Setting frequency via sysfs causes the kernel driver to update
    # the MSR, which makes our MSR cache stale.
    if params["pobj"]._enable_cache: # pylint: disable=protected-access
        pytest.skip("This test is not compatible with MSR caching")

    # Skip if the platform is hybrid.
    if cpuinfo.is_hybrid():
        pytest.skip("Hybrid platforms are not supported by this test")

    cpu = 0

    # Skip if HWP is not enabled.
    try:
        pvinfo = pobj.get_cpu_prop("hwp", cpu)
        if not pvinfo["val"]:
            pytest.skip("HWP is not enabled")
    except ErrorNotSupported:
        pytest.skip("HWP is not supported")

    # Skip if the driver is not 'intel_pstate'.
    pvinfo = pobj.get_cpu_prop("driver", cpu)
    if pvinfo["val"] != "intel_pstate":
        pytest.skip("The CPU frequency driver is not 'intel_pstate'")

    # Get bus clock (100 MHz is the typical value).
    bus_clock = pobj.get_cpu_prop_int("bus_clock", cpu)["val"]

    # Test with minimum frequency. Lower min first, then lower max.
    pobj.set_prop_cpus("min_freq", "min", (cpu,))
    pobj.set_prop_cpus("max_freq", "min", (cpu,))

    min_freq = pobj.get_cpu_prop_int("min_freq_limit", cpu)["val"]
    expected_perf = min_freq // bus_clock

    hwp_min_perf = pobj.get_cpu_prop_int("hwp_min_perf", cpu)["val"]
    hwp_max_perf = pobj.get_cpu_prop_int("hwp_max_perf", cpu)["val"]

    assert hwp_min_perf == expected_perf, \
           f"'hwp_min_perf' ({hwp_min_perf}) != min_freq / bus_clock ({expected_perf}) on CPU {cpu}"

    assert hwp_max_perf == expected_perf, \
           f"'hwp_max_perf' ({hwp_max_perf}) != min_freq / bus_clock ({expected_perf}) on CPU {cpu}"

    # Test with maximum frequency. Raise max first, then raise min.
    pobj.set_prop_cpus("max_freq", "max", (cpu,))
    pobj.set_prop_cpus("min_freq", "max", (cpu,))

    max_freq = pobj.get_cpu_prop_int("max_freq_limit", cpu)["val"]
    expected_perf = max_freq // bus_clock

    hwp_min_perf = pobj.get_cpu_prop_int("hwp_min_perf", cpu)["val"]
    hwp_max_perf = pobj.get_cpu_prop_int("hwp_max_perf", cpu)["val"]

    assert hwp_min_perf == expected_perf, \
           f"'hwp_min_perf' ({hwp_min_perf}) != max_freq / bus_clock ({expected_perf}) on CPU {cpu}"

    assert hwp_max_perf == expected_perf, \
           f"'hwp_max_perf' ({hwp_max_perf}) != max_freq / bus_clock ({expected_perf}) on CPU {cpu}"

def test_turbo_toggle_cache():
    """
    Test that toggling turbo drops the cached min. and max. CPU frequencies of all CPUs, because
    the kernel adjusts them to the new max. frequency limit.
    """

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         _CPUFreqSysfs.CPUFreqSysfs(pman=pman, cpuinfo=cpuinfo) as cpufreq:
        cpus = [0, 1]

        # Read the frequencies to cache them.
        list(cpufreq.get_min_freq(cpus))
        list(cpufreq.get_max_freq(cpus))

        # Change the sysfs files of CPU 1 behind the cache, the way the kernel does it when turbo
        # is toggled.
        new_freqs = {"min": 1000000, "max": 2000000}
        for ftype, freq in new_freqs.items():
            path = f"/sys/devices/system/cpu/cpufreq/policy1/scaling_{ftype}_freq"
            with pman.open(path, "w") as fobj:
                fobj.write(f"{freq}\n")

        # Toggle turbo for CPU 0 only. Turbo is global, so CPU 1 is affected as well.
        cpufreq.set_turbo(False, [0])

        min_freq = dict(cpufreq.get_min_freq(cpus))[1]
        max_freq = dict(cpufreq.get_max_freq(cpus))[1]
        assert min_freq == new_freqs["min"] * 1000, \
               f"CPU 1 min. frequency after turbo toggle is {min_freq} Hz, expected " \
               f"{new_freqs['min'] * 1000} Hz"
        assert max_freq == new_freqs["max"] * 1000, \
               f"CPU 1 max. frequency after turbo toggle is {max_freq} Hz, expected " \
               f"{new_freqs['max'] * 1000} Hz"

def test_cur_freq():
    """
    Test that the current CPU frequency is read from 'scaling_cur_freq', and that the value is
    read again on every call instead of coming from the cache.
    """

    path = "/sys/devices/system/cpu/cpufreq/policy1/scaling_cur_freq"

    with _TestsCommon.get_pman("emulation:snr0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         _CPUFreqSysfs.CPUFreqSysfs(pman=pman, cpuinfo=cpuinfo) as cpufreq:
        assert dict(cpufreq.get_cur_freq([1])) == {1: 2200000000}

        # Change the sysfs file behind the cache, the way the kernel does it all the time.
        with pman.open(path, "w") as fobj:
            fobj.write("1200000\n")

        assert dict(cpufreq.get_cur_freq([1])) == {1: 1200000000}

def test_frequencies_use_limits():
    """
    Test that the 'frequencies' property covers the range from the min. to the max. CPU frequency
    limit, regardless of the current min. and max. CPU frequency settings.
    """

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        cpus = [0]
        min_limit = pobj.get_cpu_prop("min_freq_limit", 0)["val"]
        max_limit = pobj.get_cpu_prop("max_freq_limit", 0)["val"]
        bclk = pobj.get_cpu_prop("bus_clock", 0)["val"]
        assert isinstance(min_limit, int) and isinstance(max_limit, int) \
               and isinstance(bclk, int), "Unexpected non-integer frequency limit or bus clock"

        # Narrow the current min. and max. frequencies to the middle of the range.
        mid_freq = min_limit + (max_limit - min_limit) // bclk // 2 * bclk
        pobj.set_prop_cpus("max_freq", mid_freq + bclk, cpus)
        pobj.set_prop_cpus("min_freq", mid_freq - bclk, cpus)

        freqs = pobj.get_cpu_prop("frequencies", 0)["val"]
        assert isinstance(freqs, list) and freqs, f"Unexpected 'frequencies' value: {freqs}"

        first, last = freqs[0], freqs[-1]
        assert isinstance(first, int) and isinstance(last, int), \
               f"Unexpected non-integer frequencies: {freqs}"
        assert first == min_limit, \
               f"The first frequency is {first} Hz, expected the min. limit {min_limit} Hz"
        assert max_limit - bclk < last <= max_limit, \
               f"The last frequency is {last} Hz, expected close to the max. limit {max_limit} Hz"

def test_sysfs_props_without_msr():
    """
    Test that sysfs P-state properties work on a host without MSR access. The 'genoa0' dataset
    has no MSR data.
    """

    with _TestsCommon.get_pman("emulation:genoa0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        assert not pman.exists("/dev/cpu/0/msr"), "The 'genoa0' dataset unexpectedly has MSR data"

        for pname in ("driver", "governor", "min_freq", "max_freq", "frequencies"):
            pvinfo = pobj.get_cpu_prop(pname, 0)
            assert pvinfo["val"] is not None, f"Property '{pname}' is not supported without MSR"

def test_epp_policy_cpu0_unreadable(monkeypatch: pytest.MonkeyPatch):
    """
    Test that setting an EPP policy name does not depend on CPU 0. Reading the EPP policies of an
    inactive cpufreq policy, such as the one of an offline CPU 0, fails.
    """

    policy0_path = "/sys/devices/system/cpu/cpufreq/policy0/" \
                   "energy_performance_available_preferences"

    with _TestsCommon.get_pman("emulation:emr0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         EPP.EPP(pman=pman, cpuinfo=cpuinfo) as epp:
        orig_open = pman.open

        def _open(path: str | Path, mode: str, su: bool = False):
            """Fail to open the EPP policies file of CPU 0."""

            if str(path) == policy0_path:
                raise Error(f"Cannot read '{path}': Device or resource busy")
            return orig_open(path, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(ErrorNotSupported):
            epp.set_vals("power", [0], mnames=("sysfs",))

        assert epp.set_vals("power", [1], mnames=("sysfs",)) == "sysfs"
        for cpu, val, _ in epp.get_vals([1], mnames=("sysfs",)):
            assert (cpu, val) == (1, "power"), f"Unexpected EPP of CPU {cpu}: {val}"

class _BusyFObj(io.StringIO):
    """
    A file object that fails writes, like an EPP sysfs file that the kernel keeps fixed. Like a
    buffered local file, fail when the written data is flushed on close.
    """

    def close(self):
        """Fail flushing the written data."""

        super().close()
        raise Error("Device or resource busy")

def test_epp_performance_governor_hint(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a failed EPP write with the 'performance' governor of the 'intel_pstate' driver in
    active mode reports a hint about the governor.
    """

    epp_path = "/sys/devices/system/cpu/cpufreq/policy0/energy_performance_preference"

    with _TestsCommon.get_pman("emulation:emr0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        pobj.set_prop_cpus("governor", "performance", [0])

        orig_open = pman.open

        def _open(path: str | Path, mode: str, su: bool = False):
            """Fail writing the EPP sysfs file of CPU 0."""

            if str(path) == epp_path and mode != "r":
                return _BusyFObj()
            return orig_open(path, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(Error) as excinfo:
            pobj.set_prop_cpus("epp", "power", [0], mnames=("sysfs",))

        assert "does not allow for changing it" in str(excinfo.value)
        assert excinfo.value.attrs.get("cpu") == 0

class _DiscardFObj(io.StringIO):
    """A file object that drops writes, like a sysfs file the kernel does not change."""

    def write(self, s: str) -> int:
        """Drop the written data."""

        return len(s)

def test_max_freq_mismatch_turbo_hint(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a max. CPU frequency that does not read back as written, with turbo disabled,
    reports a hint about the base frequency.
    """

    path = "/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq"

    with _TestsCommon.get_pman("emulation:emr0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        pobj.set_prop_cpus("turbo", "off", cpuinfo.get_cpus())

        orig_open = pman.open

        def _open(fpath: str | Path, mode: str, su: bool = False):
            """Drop writes to the max. CPU frequency sysfs file of CPU 0."""

            if str(fpath) == path and mode != "r":
                return _DiscardFObj()
            return orig_open(fpath, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(ErrorVerifyFailed) as excinfo:
            pobj.set_prop_cpus("max_freq", 3000000000, [0], mnames=("sysfs",))

        assert "turbo is disabled" in str(excinfo.value)
        assert excinfo.value.args == (str(excinfo.value),)
        attrs = excinfo.value.attrs
        assert (attrs.get("expected"), attrs.get("actual")) == (3000000000, 3900000000)

class _FailingFObj(io.StringIO):
    """A file object that fails reads, like an ACPI CPPC sysfs file the kernel cannot read."""

    def read(self, size: int | None = -1) -> str:
        """Fail the read."""

        raise Error("Input/output error")

def test_cppc_read_errors(monkeypatch: pytest.MonkeyPatch):
    """
    Test that ACPI CPPC sysfs read errors are reported as "not supported", but permission errors
    are not hidden.
    """

    base = "/sys/devices/system/cpu/cpu%d/acpi_cppc/nominal_perf"

    with _TestsCommon.get_pman("emulation:adl0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         _CPPCSysfs.CPPCSysfs(pman=pman, cpuinfo=cpuinfo) as cppc:
        orig_open = pman.open

        def _open(path: str | Path, mode: str, su: bool = False):
            """Fail reading CPU 0 with an I/O error and CPU 1 with a permission error."""

            if str(path) == base % 0:
                return _FailingFObj()
            if str(path) == base % 1:
                raise ErrorPermissionDenied(f"Cannot open '{path}': Permission denied")
            return orig_open(path, mode, su=su)

        monkeypatch.setattr(pman, "open", _open)

        with pytest.raises(ErrorNotSupported) as excinfo:
            list(cppc.get_nominal_perf([0]))
        assert str(excinfo.value.attrs.get("path")) == base % 0
        with pytest.raises(ErrorPermissionDenied):
            list(cppc.get_nominal_perf([1]))
