#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test for the 'CPUOnline' module."""

from __future__ import annotations

import contextlib
import typing
from pathlib import Path

import pytest

from pepclibs import CPUInfo, CPUOnline
from pepclibs.helperlibs.Exceptions import Error, ErrorNoSpace, ErrorNotSupported
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any, cast

    from tests._TestsCommon import CommonTestParamsTypedDict

    class _TestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary.

        Attributes:
            cpuonline: A 'CPUOnline.CPUOnline' object.
            cpuinfo: A 'CPUInfo.CPUInfo' object.
        """

        cpuonline: CPUOnline.CPUOnline
        cpuinfo: CPUInfo.CPUInfo

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Yield a dictionary containing parameters required 'CPUInfo' tests.

    Args:
        hostspec: The host specification/name to create a process manager for. If the hostspec
                  starts with "emulation:", it indicates an emulated environment.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary with test parameters.
    """

    with _TestsCommon.get_pman(hostspec, username=username) as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CPUOnline.CPUOnline(pman=pman, cpuinfo=cpuinfo) as cpuonline:
        params = _TestsCommon.build_params(pman)

        if typing.TYPE_CHECKING:
            params = cast(_TestParamsTypedDict, params)

        params["cpuonline"] = cpuonline
        params["cpuinfo"] = cpuinfo

        yield params

def test_cpuonline_good(params: _TestParamsTypedDict):
    """
    Test the 'CPUOnline' class methods with valid input parameters.

    Args:
        params: The test parameters.
    """

    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]

    # Online all CPUs.
    off_cpus = cpuinfo.get_offline_cpus()
    onl.online(cpus=off_cpus)

    cpus = cpuinfo.get_cpus()
    try:
        offline_cpus = set()

        # Offline every 2nd CPU.
        for cpu in cpus:
            if cpu % 2 == 0:
                with contextlib.suppress(ErrorNotSupported):
                    onl.offline(cpus=(cpu,))
                    offline_cpus.add(cpu)

        # Offline every 3rd CPU.
        for cpu in cpus:
            if cpu % 3 == 0:
                with contextlib.suppress(ErrorNotSupported):
                    onl.offline(cpus=(cpu,))
                    offline_cpus.add(cpu)

        # Verify online/offline status.
        for cpu in cpus:
            if cpu in offline_cpus:
                assert not onl.is_online(cpu)
            else:
                assert onl.is_online(cpu)
    finally:
        with contextlib.suppress(Error):
            # Online everything and verify.
            for cpu in cpus:
                onl.online(cpus=(cpu,))

def test_cpuonline_bad(params: _TestParamsTypedDict):
    """
    Test the 'CPUOnline' class methods with invalid input values.

    Args:
        params: The test parameters.
    """

    onl = params["cpuonline"]
    bad_cpus = [-1, "one", True, 99999]

    for cpu in bad_cpus:
        with pytest.raises(Error):
            onl.online(cpus=[cpu]) # type: ignore

    with pytest.raises(Error):
        onl.offline(cpus=[0], skip_unsupported=False)

    for cpu in bad_cpus:
        with pytest.raises(Error):
            onl.offline(cpus=[cpu]) # type: ignore

    for cpu in bad_cpus:
        with pytest.raises(Error):
            onl.is_online(cpu) # type: ignore

def test_cpuonline_no_space(params: _TestParamsTypedDict, monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'offline()' reports the kernel refusing to offline a CPU with 'ENOSPC', and the CPUs
    that went offline before the failure.

    Args:
        params: The test parameters.
        monkeypatch: The pytest monkeypatch fixture.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]

    if not pman.is_emulated:
        pytest.skip("The test fakes a sysfs write failure, which needs an emulated host")

    cpus = [cpu for cpu in cpuinfo.get_cpus() if cpu != 0][:3]
    if len(cpus) < 3:
        pytest.skip("The test needs at least 3 online CPUs other than CPU 0")

    fail_path = Path(f"/sys/devices/system/cpu/cpu{cpus[2]}/online")
    sysfs_io = onl._sysfs_io # pylint: disable=protected-access
    write = sysfs_io._write # pylint: disable=protected-access

    def _write_no_space(path: Path, *args: Any, **kwargs: Any):
        """
        Fail writing the 'online' sysfs file of the last CPU like the kernel does, write others.

        Args:
            path: The path of the file to write.
            *args: The other positional arguments of '_write()'.
            **kwargs: The keyword arguments of '_write()'.
        """

        if path == fail_path:
            raise ErrorNoSpace(f"Failed to write '{path}': No space left on device", path=path)
        write(path, *args, **kwargs)

    monkeypatch.setattr(sysfs_io, "_write", _write_no_space)

    try:
        with pytest.raises(ErrorNoSpace) as excinfo:
            onl.offline(cpus=cpus)

        errmsg = str(excinfo.value)
        assert errmsg.startswith(f"The kernel refused to offline CPU{cpus[2]}"), errmsg
        assert f"(CPUs {cpuinfo.cpus_to_str(cpus[:2])} are offline now)" in errmsg, errmsg

        assert set(cpus[:2]) <= set(cpuinfo.get_offline_cpus())
        assert not onl.is_online(cpus[0])
        assert not onl.is_online(cpus[1])
        assert onl.is_online(cpus[2])
    finally:
        monkeypatch.undo()
        onl.online(cpus=cpus[:2])
