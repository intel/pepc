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

from pepclibs.helperlibs import EmulProcessManager, LocalProcessManager, Trivial
from pepclibs.helperlibs.emul import _CPUOnlineEmulPath, _EmulFObj, _EmulPath
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotSupported,
    ErrorOutOfRange,
    ErrorPermissionDenied,
)
from pepclibs.msr import _SimpleMSR
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import IO

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType


def test_emul_open_readonly():
    """Test that opening a read-only emulated file for writing fails and keeps the contents."""

    path = "/sys/devices/system/cpu/cpu0/topology/die_id"

    with _TestsCommon.get_pman("emulation:cpx0", username="") as pman:
        contents = pman.read_file(path)

        for mode in ("w", "r+", "a"):
            with pytest.raises(ErrorPermissionDenied), pman.open(path, mode) as fobj:
                fobj.write("1")

            assert pman.read_file(path) == contents, \
                   f"Opening read-only file '{path}' with mode '{mode}' changed its contents"

def test_emul_file_io_error(tmp_path: Path):
    """Test that emulated file I/O errors are 'Error' exceptions, like on the local host."""

    local_path = tmp_path / "file"
    local_path.write_text("1", encoding="utf-8")

    with _TestsCommon.get_pman("emulation:cpx0", username="") as emul_pman, \
         LocalProcessManager.LocalProcessManager() as local_pman:
        pmans_and_paths = ((emul_pman, "/sys/devices/system/cpu/cpu0/topology/die_id"),
                           (local_pman, str(local_path)))
        for pman, path in pmans_and_paths:
            with pman.open(path, "r") as fobj, pytest.raises(Error) as excinfo:
                fobj.write("1")
            assert path in str(excinfo.value), \
                   f"No path '{path}' in the error message:\n{excinfo.value}"

def test_emul_open_failure_closes(tmp_path: Path):
    """Test that a failed 'open()' of an emulated file closes the backing file."""

    backing_fobjs: list[IO] = []

    class _FailingEmulPath(_EmulPath.EmulPath):
        """An emulated file that fails to create the file object."""

        def _create_fobj(self, backing_fobj: IO, mode: str, hostmsg: str) -> _EmulFObj.EmulFObj:
            """Save the backing file object and fail."""

            backing_fobjs.append(backing_fobj)
            raise Error("Test failure")

    emul_path = _FailingEmulPath(Path("/test"), tmp_path)
    with pytest.raises(Error, match="Test failure"):
        emul_path.open("r", "")

    assert backing_fobjs, "The backing file was not opened"
    assert backing_fobjs[0].closed, "A failed 'open()' left the backing file open"

def test_emul_lsdir_paths():
    """Test that 'lsdir()' of an emulated host yields absolute paths of the emulated host."""

    dirpath = Path("/sys/devices/system/cpu")

    with _TestsCommon.get_pman("emulation:cpx0", username="") as pman:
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

    with _TestsCommon.get_pman("emulation:cpx0", username="") as pman, \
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

    with _TestsCommon.get_pman("emulation:cpx0", username="") as pman:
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

    with _TestsCommon.get_pman("emulation:cpx0", username="") as pman:
        good_govs = ("performance", "powersave")
        bad_govs = (("schedutil", ErrorNotSupported),)
        _check_sysfs_writes(pman, gov_path, good_govs, bad_govs)

        # The 'intel_pstate' driver accepts raw EPP values too.
        good_epps = ("power", "default", "0", "255")
        bad_epps = (("256", ErrorOutOfRange), ("-1", ErrorOutOfRange),
                    ("balance-power", ErrorNotSupported))
        _check_sysfs_writes(pman, epp_path, good_epps, bad_epps)

    # The 'amd-pstate-epp' driver accepts only EPP policy names.
    with _TestsCommon.get_pman("emulation:turin0", username="") as pman:
        good_amd_epps = ("performance",)
        bad_amd_epps = (("128", ErrorNotSupported), ("power", ErrorNotSupported))
        _check_sysfs_writes(pman, epp_path, good_amd_epps, bad_amd_epps)

def test_emul_cpu_online_files(tmp_path: Path):
    """
    Test that the emulated '/proc/cpuinfo' and '/sys/devices/system/cpu/online' files include only
    the online CPUs, for all read methods.
    """

    # CPUs 0 and 3 have no "online" file, so they cannot go offline and are online.
    cpudir = tmp_path / "sys" / "devices" / "system" / "cpu"
    online_data = {"cpu1": "1", "cpu2": "0", "cpu10": "1"}
    for name in ("cpu0", "cpu1", "cpu2", "cpu3", "cpu10", "cpufreq"):
        (cpudir / name).mkdir(parents=True)
        if name in online_data:
            (cpudir / name / "online").write_text(online_data[name] + "\n", encoding="utf-8")

    blocks = {cpu: f"processor\t: {cpu}\nmodel name\t: Test CPU" for cpu in (0, 1, 2, 3, 10)}
    cpuinfo_data = "\n\n".join(blocks.values()) + "\n"
    cpuinfo = _CPUOnlineEmulPath.CPUOnlineEmulPath(Path("/proc/cpuinfo"), tmp_path,
                                                   readonly=True, data=cpuinfo_data)
    online = _CPUOnlineEmulPath.CPUOnlineEmulPath(Path("/sys/devices/system/cpu/online"),
                                                  tmp_path, readonly=True, data="0-3,10\n")

    expected = "\n\n".join(blocks[cpu] for cpu in (0, 1, 3, 10))
    with cpuinfo.open("r", "") as fobj:
        contents = fobj.read()
    assert contents == expected, f"Bad '/proc/cpuinfo' contents:\n{contents}"
    with cpuinfo.open("r", "") as fobj:
        contents = "".join(fobj)
    assert contents == expected, f"Bad '/proc/cpuinfo' contents when iterating:\n{contents}"

    with online.open("r", "") as fobj:
        contents = fobj.readline()
    cpus = Trivial.parse_int_list(contents)
    assert cpus == [0, 1, 3, 10], f"Bad global CPU online file contents '{contents}'"

def test_emul_duplicate_inlinefile_path(tmp_path: Path):
    """Test that loading a dataset that lists a sysfs path twice in the inline files fails."""

    path = "/sys/devices/system/cpu/cpu0/topology/die_id"

    (tmp_path / "config.yml").write_text("sysfs:\n  dirname: sys\n  inlinefiles: inline.txt\n",
                                         encoding="utf-8")
    (tmp_path / "sys").mkdir()
    (tmp_path / "sys" / "inline.txt").write_text(f"ro|{path}|0\nro|{path}|1\n", encoding="utf-8")

    with EmulProcessManager.EmulProcessManager() as pman, \
         pytest.raises(Error, match="Duplicate path"):
        pman.init_emul_data(tmp_path)
