# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'EmulProcessManager' behavior that emulates a real host."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotSupported,
    ErrorOutOfRange,
    ErrorPermissionDenied,
)
from pepclibs.msr import _SimpleMSR
from tests import _Common

if typing.TYPE_CHECKING:
    from collections.abc import Iterable

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType


def test_emul_open_readonly():
    """Test that opening a read-only emulated file for writing fails and keeps the contents."""

    path = "/sys/devices/system/cpu/cpu0/topology/die_id"

    with _Common.get_pman("emulation:cpx0", username="") as pman:
        contents = pman.read_file(path)

        for mode in ("w", "r+", "a"):
            with pytest.raises(ErrorPermissionDenied), pman.open(path, mode) as fobj:
                fobj.write("1")

            assert pman.read_file(path) == contents, \
                   f"Opening read-only file '{path}' with mode '{mode}' changed its contents"

def test_emul_lsdir_paths():
    """Test that 'lsdir()' of an emulated host yields absolute paths of the emulated host."""

    dirpath = Path("/sys/devices/system/cpu")

    with _Common.get_pman("emulation:cpx0", username="") as pman:
        entries = list(pman.lsdir(dirpath))
        assert entries, f"No entries in '{dirpath}'"

        for entry in entries:
            assert entry["path"] == dirpath / entry["name"], \
                   f"Bad path '{entry['path']}' of entry '{entry['name']}' in '{dirpath}'"

def test_emul_unknown_msr():
    """
    Test that reading and writing an MSR that the emulation data does not have fails, like on real
    hardware.
    """

    # MSR 0x1b0 is in the emulation data. MSR 0x10 is below the highest MSR address in the data,
    # and MSR 0x1000 is above it.
    known_addr = 0x1b0
    unknown_addrs = (0x10, 0x1000)

    with _Common.get_pman("emulation:cpx0", username="") as pman, \
         _SimpleMSR.SimpleMSR(pman=pman) as msr:
        regval = msr.cpu_read(known_addr, 0)
        msr.cpu_write(known_addr, regval + 1, 0)
        assert msr.cpu_read(known_addr, 0) == regval + 1, \
               f"Bad value of MSR '{known_addr:#x}' after writing '{regval + 1:#x}'"

        for addr in unknown_addrs:
            with pytest.raises(Error):
                msr.cpu_read(addr, 0)

            with pytest.raises(Error):
                msr.cpu_write(addr, 1, 0)

            # A failed write must not add the MSR.
            with pytest.raises(Error):
                msr.cpu_read(addr, 0)

def test_emul_epb_write():
    """Test that writing a bad EPB value to the emulated EPB sysfs file fails, like in Linux."""

    path = "/sys/devices/system/cpu/cpu0/power/energy_perf_bias"
    good_values = (("7", "7"), ("performance", "0"))
    bad_values = (("16", ErrorOutOfRange), ("-1", ErrorOutOfRange), ("fast", ErrorBadFormat))

    with _Common.get_pman("emulation:cpx0", username="") as pman:
        for value, expected in good_values:
            with pman.open(path, "r+") as fobj:
                fobj.write(value)

            contents = pman.read_file(path).strip()
            assert contents == expected, \
                   f"Bad contents '{contents}' of '{path}' after writing '{value}', expected " \
                   f"'{expected}'"

        for value, errtype in bad_values:
            with pytest.raises(errtype), pman.open(path, "r+") as fobj:
                fobj.write(value)

            contents = pman.read_file(path).strip()
            assert contents == "0", \
                   f"Writing bad value '{value}' to '{path}' changed its contents to '{contents}'"

def _check_sysfs_writes(pman: ProcessManagerType,
                        path: str,
                        good_values: Iterable[str],
                        bad_values: Iterable[tuple[str, type[Error]]]):
    """
    Check that writing good values to an emulated sysfs file works, and that writing bad values
    fails and does not change the file.

    Args:
        pman: The process manager object of the emulated host.
        path: Path to the emulated sysfs file.
        good_values: The values that writing must accept.
        bad_values: The values that writing must reject, with the expected exception types.
    """

    for value in good_values:
        with pman.open(path, "r+") as fobj:
            fobj.write(value)

        contents = pman.read_file(path).strip()
        assert contents == value, \
               f"Bad contents '{contents}' of '{path}' after writing '{value}'"

    for value, errtype in bad_values:
        orig_contents = pman.read_file(path)

        with pytest.raises(errtype), pman.open(path, "r+") as fobj:
            fobj.write(value)

        contents = pman.read_file(path)
        assert contents == orig_contents, \
               f"Writing bad value '{value}' to '{path}' changed its contents from " \
               f"'{orig_contents}' to '{contents}'"

def test_emul_cpufreq_write():
    """
    Test that writing a governor or an EPP value that Linux rejects to an emulated cpufreq policy
    sysfs file fails.
    """

    dirpath = "/sys/devices/system/cpu/cpufreq/policy0"
    gov_path = f"{dirpath}/scaling_governor"
    epp_path = f"{dirpath}/energy_performance_preference"

    with _Common.get_pman("emulation:cpx0", username="") as pman:
        good_govs = ("performance", "powersave")
        bad_govs = (("schedutil", ErrorNotSupported),)
        _check_sysfs_writes(pman, gov_path, good_govs, bad_govs)

        # The 'intel_pstate' driver accepts raw EPP values too.
        good_epps = ("power", "default", "0", "255")
        bad_epps = (("256", ErrorOutOfRange), ("-1", ErrorOutOfRange),
                    ("balance-power", ErrorNotSupported))
        _check_sysfs_writes(pman, epp_path, good_epps, bad_epps)

    # The 'amd-pstate-epp' driver accepts only EPP policy names.
    with _Common.get_pman("emulation:turin0", username="") as pman:
        good_amd_epps = ("performance",)
        bad_amd_epps = (("128", ErrorNotSupported), ("power", ErrorNotSupported))
        _check_sysfs_writes(pman, epp_path, good_amd_epps, bad_amd_epps)
