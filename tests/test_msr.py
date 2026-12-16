#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test public methods of the 'MSR' module."""

from __future__ import annotations

import errno
import logging
import typing
from pathlib import Path

import pytest

from pepclibs import CPUInfo
from pepclibs.helperlibs import FSHelpers, KernelModule
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorIO,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorTimeOut,
)
from pepclibs.msr import MSR, TurboRatioLimit, TurboRatioLimit1, _SimpleMSR
from tests import _MSRCommon, _TestsCommon
from tests._MSRCommon import get_params  # pylint: disable=unused-import

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any, TypedDict

    from pepclibs.CPUInfoTypes import ScopeNameType
    from tests._MSRCommon import FeaturedMSRTestParamsTypedDict

    class _MSRTestParamsTypedDict(TypedDict, total=False):
        """
        The test parameters dictionary.

        Attributes:
            addr: MSR register address.
            bits: Bit range in the register to test (MSB, LSB).
            sname: Scope name (e.g., "package", "core").
        """

        addr: int
        bits: tuple[int, int]
        sname: ScopeNameType

def _get_msr_test_params(params: FeaturedMSRTestParamsTypedDict,
                         include_ro: bool = True,
                         include_rw: bool = True) -> Generator[_MSRTestParamsTypedDict, None, None]:
    """
    Yield MSR module test parameters.

    Args:
        params: The common test parameters dictionary.
        include_ro: If True, include read-only MSR bit ranges.
        include_rw: If True, include readable and writable MSR bit ranges.

    Yields:
        A dictionary with MSR test parameters.
    """

    for addr, features in params["finfo"].items():
        for finfo in features.values():
            if finfo.get("writable"):
                if not include_rw:
                    continue
            elif not include_ro:
                continue

            if not params["pman"].is_emulated and include_rw:
                continue

            if not finfo["bits"]:
                continue

            yield {"addr": addr, "bits": finfo["bits"], "sname": finfo["sname"]}

def _bits_to_mask(bits: tuple[int, int]) -> int:
    """
    Generate a bitmask for a given bit range.

    Args:
        bits: The bit range (MSB, LSB) to create the bitmask for.

    Returns:
        The bitmask for the specified bit range.
    """

    mask = 0
    bits_cnt = (bits[0] - bits[1]) + 1
    max_val = (1 << bits_cnt) - 1
    mask |= max_val << bits[1]
    return mask

def test_msr_read_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'read()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params):
            for cpu, _ in msr.read(tp["addr"], params["testcpus"], iosname=tp["sname"]):
                assert cpu in params["testcpus"]

            allcpus = params["cpuinfo"].get_cpus()
            read_cpus = []
            for cpu, _ in msr.read(tp["addr"], allcpus, iosname=tp["sname"]):
                read_cpus.append(cpu)
            assert read_cpus == params["cpus"]

def test_msr_write_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'write()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params, include_ro=False):
            val = msr.read_cpu(tp["addr"], params["testcpus"][0], iosname=tp["sname"])
            mask = _bits_to_mask(tp["bits"])
            newval = mask ^ val
            msr.write(tp["addr"], newval, params["testcpus"], iosname=tp["sname"])

            for cpu, val in msr.read(tp["addr"], params["testcpus"], iosname=tp["sname"]):
                assert cpu in params["testcpus"]
                assert val == newval

            allcpus = params["cpuinfo"].get_cpus()
            msr.write(tp["addr"], val, allcpus, iosname=tp["sname"])
            for cpu, newval in msr.read(tp["addr"], allcpus, iosname=tp["sname"]):
                assert cpu in params["cpus"]
                assert val == newval

def test_msr_write_bad(params: FeaturedMSRTestParamsTypedDict) -> None:
    """
    Test the 'write()' method with invalid values (readonly MSRs).

    Args:
        params: The test parameters dictionary.
    """

    # Following test will expect failure when writing to readonly MSR. On emulated host, such writes
    # don't fail.
    if params["pman"].is_emulated:
        pytest.skip("Writes to read-only MSRs do not fail on emulated hosts")

    turbo_addrs = (TurboRatioLimit.MSR_TURBO_RATIO_LIMIT, TurboRatioLimit1.MSR_TURBO_RATIO_LIMIT1)

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params, include_rw=False):
            # Writes to Turbo MSRs go through, even though they are R/O, skip them.
            if tp["addr"] in turbo_addrs:
                continue

            val = msr.read_cpu(tp["addr"], params["testcpus"][0], iosname=tp["sname"])
            mask = _bits_to_mask(tp["bits"])
            with pytest.raises(Error):
                msr.write(tp["addr"], mask ^ val, params["testcpus"], iosname=tp["sname"])

def test_msr_read_cpu_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'read_cpu()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params):
            for cpu in params["testcpus"]:
                msr.read_cpu(tp["addr"], cpu, iosname=tp["sname"])

def test_msr_write_cpu_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'write_cpu()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params, include_ro=False):
            mask = _bits_to_mask(tp["bits"])
            for cpu in params["testcpus"]:
                val = msr.read_cpu(tp["addr"], cpu, iosname=tp["sname"])
                newval = mask ^ val
                msr.write_cpu(tp["addr"], newval, cpu, iosname=tp["sname"])
                assert newval == msr.read_cpu(tp["addr"], cpu, iosname=tp["sname"])

def test_msr_read_bits_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'read_bits()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params, include_ro=False):
            for cpu, _ in msr.read_bits(tp["addr"], tp["bits"], params["testcpus"],
                                        iosname=tp["sname"]):
                assert cpu in params["testcpus"]

        for tp in _get_msr_test_params(params, include_ro=False):
            allcpus = params["cpuinfo"].get_cpus()
            read_cpus = []
            for cpu, _ in msr.read_bits(tp["addr"], tp["bits"], allcpus, iosname=tp["sname"]):
                read_cpus.append(cpu)
            assert read_cpus == params["cpus"]

            # No need to test 'read_bits()' with default 'cpus' argument multiple times.
            break

def test_msr_read_bits_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'read_bits()' method with invalid bit ranges.

    Args:
        params: The test parameters dictionary.
    """

    cpu = params["testcpus"][0]

    for tp in _get_msr_test_params(params):
        for msr in _MSRCommon.get_msr_objs(params):
            bad_bits = (msr.regbits + 1, 0)
            with pytest.raises(Error):
                for cpu1, _ in msr.read_bits(tp["addr"], bad_bits, [cpu], iosname=tp["sname"]):
                    assert cpu == cpu1
        break

def test_msr_write_bits_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'write_bits()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params, include_ro=False):
            mask = _bits_to_mask(tp["bits"])

            for cpu, val in msr.read(tp["addr"], params["testcpus"], iosname=tp["sname"]):
                newval = msr.get_bits(val ^ mask, tp["bits"])
                msr.write_bits(tp["addr"], tp["bits"], newval, [cpu], iosname=tp["sname"])

                for _, bval in msr.read_bits(tp["addr"], tp["bits"], [cpu], iosname=tp["sname"]):
                    assert newval == bval

            val = msr.read_cpu(tp["addr"], params["testcpus"][0], iosname=tp["sname"])
            newval = msr.get_bits(val ^ mask, tp["bits"])
            allcpus = params["cpuinfo"].get_cpus()
            msr.write_bits(tp["addr"], tp["bits"], newval, allcpus, iosname=tp["sname"])
            for _, val in msr.read_bits(tp["addr"], tp["bits"], allcpus, iosname=tp["sname"]):
                assert val == newval

def test_msr_write_bits_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'write_bits()' method with invalid bit ranges and values.

    Args:
        params: The test parameters dictionary.
    """

    cpu = params["testcpus"][0]

    for tp in _get_msr_test_params(params):
        for msr in _MSRCommon.get_msr_objs(params):
            for _, val in msr.read(tp["addr"], [cpu], iosname=tp["sname"]):
                break
            else:
                continue

            bits_cnt = (tp["bits"][0] - tp["bits"][1]) + 1
            bad_val = 1 << bits_cnt
            with pytest.raises(Error):
                msr.write_bits(tp["addr"], tp["bits"], bad_val, [cpu], iosname=tp["sname"])

            bad_bits = (msr.regbits + 1, 0)
            with pytest.raises(Error):
                msr.write_bits(tp["addr"], bad_bits, val, [cpu], iosname=tp["sname"])

            # Repeating this negative test for every CPU is an overkill.
            break
        break

def test_msr_read_cpu_bits_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'read_cpu_bits()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params):
            for cpu in params["testcpus"]:
                msr.read_cpu_bits(tp["addr"], tp["bits"], cpu, iosname=tp["sname"])

def test_msr_read_cpu_bits_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'read_cpu_bits()' method with invalid bit ranges.

    Args:
        params: The test parameters dictionary.
    """

    cpu = params["testcpus"][0]

    for tp in _get_msr_test_params(params):
        for msr in _MSRCommon.get_msr_objs(params):
            bad_bits = (msr.regbits + 1, 0)
            with pytest.raises(Error):
                msr.read_cpu_bits(tp["addr"], bad_bits, cpu, iosname=tp["sname"])

            # Repeating this negative test for every CPU is an overkill.
            break
        break

def test_msr_write_cpu_bits_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'write_cpu_bits()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for msr in _MSRCommon.get_msr_objs(params):
        for tp in _get_msr_test_params(params, include_ro=False):
            mask = _bits_to_mask(tp["bits"])
            for cpu in params["testcpus"]:
                val = msr.read_cpu(tp["addr"], cpu, iosname=tp["sname"])
                newval = msr.get_bits(val ^ mask, tp["bits"])
                msr.write_cpu_bits(tp["addr"], tp["bits"], newval, cpu, iosname=tp["sname"])

                val = msr.read_cpu_bits(tp["addr"], tp["bits"], cpu, iosname=tp["sname"])
                assert val == newval

def test_msr_write_cpu_bits_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test the 'write_cpu_bits()' method with invalid bit ranges and values.

    Args:
        params: The test parameters dictionary.
    """

    cpu = params["testcpus"][0]

    for tp in _get_msr_test_params(params):
        for msr in _MSRCommon.get_msr_objs(params):
            val = msr.read_cpu_bits(tp["addr"], tp["bits"], cpu, iosname=tp["sname"])

            bits_cnt = (tp["bits"][0] - tp["bits"][1]) + 1
            bad_val = 1 << bits_cnt
            with pytest.raises(Error):
                msr.write_cpu_bits(tp["addr"], tp["bits"], bad_val, cpu, iosname=tp["sname"])

            bad_bits = (msr.regbits + 1, 0)
            with pytest.raises(Error):
                msr.write_cpu_bits(tp["addr"], bad_bits, val, cpu, iosname=tp["sname"])

            # Repeating this negative test for every CPU is an overkill.
            break
        break

@pytest.mark.parametrize("unload_fails", (False, True))
def test_msr_driver_unloaded_on_failure(monkeypatch: pytest.MonkeyPatch, unload_fails: bool):
    """
    Test that 'SimpleMSR()' unloads the 'msr' driver it loaded when the MSR device node does not
    appear, and reports a failure to unload it.
    """

    with _TestsCommon.get_pman("emulation:spr1") as pman:
        dev_path = _SimpleMSR.SimpleMSR.format_msr_device_path(0)
        calls = _TestsCommon.fake_driver_without_path(monkeypatch, pman, dev_path,
                                                      unload_fails=unload_fails)

        with pytest.raises(ErrorNotSupported) as excinfo:
            _SimpleMSR.SimpleMSR(pman=pman)

        assert calls == ["load", "unload"], \
               f"Expected the 'msr' driver to be loaded and unloaded, got calls {calls}"

        errmsg = str(excinfo.value)
        if unload_fails:
            assert "Also failed to unload the 'msr' driver" in errmsg, \
                   f"The error message does not mention the unload failure:\n{errmsg}"

def test_msr_driver_not_loaded_on_superuser_check_failure(monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'SimpleMSR()' does not leave the 'msr' driver loaded when checking for superuser
    access fails, for example because the SSH connection dropped.
    """

    def _wait_for_a_file(*_args: Any, **_kwargs: Any):
        """Report that the MSR device node appeared."""

    def _is_superuser() -> bool:
        """Fail as if the SSH connection timed out."""

        raise ErrorTimeOut("Timed out checking for superuser access")

    with _TestsCommon.get_pman("emulation:spr1") as pman:
        dev_path = _SimpleMSR.SimpleMSR.format_msr_device_path(0)
        calls = _TestsCommon.fake_driver_without_path(monkeypatch, pman, dev_path)
        monkeypatch.setattr(FSHelpers, "wait_for_a_file", _wait_for_a_file)

        # The sudo check is skipped on emulated hosts.
        monkeypatch.setattr(pman, "is_emulated", False)
        monkeypatch.setattr(pman, "is_superuser", _is_superuser)

        with pytest.raises(ErrorTimeOut):
            _SimpleMSR.SimpleMSR(pman=pman)

        assert calls.count("load") == calls.count("unload"), \
               f"The 'msr' driver was left loaded, driver calls {calls}"

def test_msr_no_device_node(monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'SimpleMSR()' mentions containers when the 'msr' driver is loaded, but the MSR device
    node does not exist, as in a container without the '/dev/cpu' directory of the host.
    """

    def _is_loaded(*_args: Any, **_kwargs: Any) -> bool:
        """Report that the driver is loaded."""

        return True

    with _TestsCommon.get_pman("emulation:spr1") as pman:
        dev_path = _SimpleMSR.SimpleMSR.format_msr_device_path(0)
        calls = _TestsCommon.fake_driver_without_path(monkeypatch, pman, dev_path)
        monkeypatch.setattr(KernelModule.KernelModule, "is_loaded", _is_loaded)

        with pytest.raises(ErrorNotSupported) as excinfo:
            _SimpleMSR.SimpleMSR(pman=pman)

        assert not calls, f"Expected no 'msr' driver loads or unloads, got calls {calls}"

        errmsg = str(excinfo.value)
        assert "In a container" in errmsg, "The error message does not mention containers:\n" \
                                           f"{errmsg}"

@pytest.mark.parametrize("mode", ("local", "remote", "sudo"))
@pytest.mark.parametrize("write", (False, True))
@pytest.mark.parametrize("superuser", (False, True))
def test_msr_eperm_hint(monkeypatch: pytest.MonkeyPatch, superuser: bool, write: bool, mode: str):
    """
    Test that a permission error on an MSR device file mentions the 'CAP_SYS_RAWIO' capability when
    MSR I/O runs with superuser privileges, and mentions kernel restrictions for writes. Cover
    local MSR I/O, the MSR I/O script on a remote host, and the MSR I/O script run via 'sudo'.
    """

    regaddr = 0x774
    cpu = 0
    path = _SimpleMSR.SimpleMSR.format_msr_device_path(cpu)
    stdout = f"ERROR: Permission: CPU: {cpu}: Path: {path}: Error: [Errno 1] Operation not " \
             f"permitted: '{path}'\n"

    def _is_superuser() -> bool:
        """Report the superuser status of the test case."""

        return superuser

    def _get_python_path() -> Path:
        """Return a Python interpreter path."""

        return Path("/usr/bin/python3")

    def _run_verify(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
        """Report a permission error from the MSR I/O script."""

        return stdout, ""

    def _open(*_args: Any, **_kwargs: Any):
        """Fail opening the MSR device file as the kernel does without 'CAP_SYS_RAWIO'."""

        raise PermissionError(errno.EPERM, "Operation not permitted", str(path))

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SimpleMSR.SimpleMSR(pman=pman) as msr:
        # Make MSR I/O take the code path of a real host.
        monkeypatch.setattr(pman, "is_emulated", False)
        monkeypatch.setattr(pman, "is_remote", mode == "remote")
        monkeypatch.setattr(pman, "is_superuser", _is_superuser)
        monkeypatch.setattr(pman, "get_python_path", _get_python_path)
        monkeypatch.setattr(pman, "run_verify", _run_verify)
        monkeypatch.setattr(_SimpleMSR, "open", _open, raising=False)
        monkeypatch.setattr(msr, "_use_sudo", mode == "sudo")

        if write:
            with pytest.raises(ErrorPermissionDenied) as excinfo:
                msr.cpu_write(regaddr, 0, cpu)
        else:
            with pytest.raises(ErrorPermissionDenied) as excinfo:
                msr.cpu_read(regaddr, cpu)

    as_su = superuser or mode == "sudo"
    errmsg = str(excinfo.value)
    assert ("CAP_SYS_RAWIO" in errmsg) == as_su, \
           f"Bad 'CAP_SYS_RAWIO' hint for superuser={superuser}, mode={mode}:\n{errmsg}"
    assert ("lockdown" in errmsg) == (as_su and write), \
           f"Bad kernel restrictions hint for superuser={superuser}, write={write}, " \
           f"mode={mode}:\n{errmsg}"

def test_msr_emulation_write_no_warnings(caplog: pytest.LogCaptureFixture):
    """Test that writing an MSR outside a transaction on an emulated host logs no warnings."""

    regaddr = 0x774
    cpus = [0, 1]

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         MSR.MSR(cpuinfo, pman=pman, enable_cache=False) as msr:
        orig_val = msr.read_cpu(regaddr, cpus[0])

        caplog.clear()
        with caplog.at_level(logging.WARNING):
            msr.write(regaddr, orig_val ^ 1, cpus)

        warnings: list[str] = []
        for record in caplog.records:
            if record.levelno >= logging.WARNING:
                warnings.append(record.getMessage())

        assert not warnings, f"Writing MSR {regaddr:#x} logged warnings:\n{warnings}"

        for cpu, val in msr.read(regaddr, cpus):
            assert val == orig_val ^ 1, f"Read {val:#x} from MSR {regaddr:#x} on CPU {cpu}, " \
                                        f"expected {orig_val ^ 1:#x}"

def test_msr_transaction_flush_failure(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a failed MSR transaction commit drops the buffered values from the cache and ends the
    transaction.
    """

    regaddr = 0x774
    cpu = 0

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         MSR.MSR(cpuinfo, pman=pman) as msr:
        orig_val = msr.read_cpu(regaddr, cpu)

        def _fail_write():
            """Fail writing the transaction buffer."""

            path = _SimpleMSR.SimpleMSR.format_msr_device_path(cpu)
            raise ErrorIO("Input/output error", cpu=cpu, path=path)

        monkeypatch.setattr(msr, "_transaction_write_emulation", _fail_write)

        msr.start_transaction()
        msr.write_cpu(regaddr, orig_val ^ 1, cpu)
        with pytest.raises(ErrorIO):
            msr.commit_transaction()

        val = msr.read_cpu(regaddr, cpu)
        assert val == orig_val, f"Read {val:#x} after the failed write, expected {orig_val:#x}"

        # A new transaction must start, and it must not write the values of the failed one.
        monkeypatch.undo()
        msr.start_transaction()
        msr.commit_transaction()

        with MSR.MSR(cpuinfo, pman=pman, enable_cache=False) as nocache_msr:
            val = nocache_msr.read_cpu(regaddr, cpu)
        assert val == orig_val, f"MSR {regaddr:#x} is {val:#x} after an empty transaction, " \
                                f"expected {orig_val:#x}"
