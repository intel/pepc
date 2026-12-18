#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test 'pepc cpu-hotplug' command-line options."""

from __future__ import annotations

import contextlib
import typing

import pytest

from pepclibs import CPUInfo, CPUOnline
from pepclibs.helperlibs.Exceptions import Error, ErrorNoSpace
from tests import _TestsCommon, _TestsPropsCommonCmdl

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import cast

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from tests._TestsCommon import CommonTestParamsTypedDict

    class _TestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary.

        Attributes:
            cpuonline: A 'CPUOnline.CPUOnline' object.
            cpuinfo: A 'CPUInfo.CPUInfo' object.
            cpus: All CPU numbers in the system.
            packages: All package numbers in the system.
            cores: A mapping of package numbers to lists of core numbers in the package.
            modules: All module numbers in the system.
            dies: A mapping of package numbers to lists of compute die numbers in the package.
        """

        cpuonline: CPUOnline.CPUOnline
        cpuinfo: CPUInfo.CPUInfo
        cpus: list[int]
        packages: list[int]
        cores: dict[int, list[int]]
        modules: list[int]
        dies: dict[int, list[int]]

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Generate a dictionary with testing parameters.

    Establish a connection to the host described by 'hostspec' and build a dictionary of parameters
    required for testing.

    Args:
        hostspec: Host specification used to establish the connection.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary containing test parameters.
    """

    with _TestsCommon.get_pman(hostspec, username=username) as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CPUOnline.CPUOnline(pman=pman, cpuinfo=cpuinfo) as cpuonline:
        params = _TestsCommon.build_params(pman)

        if typing.TYPE_CHECKING:
            params = cast(_TestParamsTypedDict, params)

        params["cpuonline"] = cpuonline
        params["cpuinfo"] = cpuinfo

        # Online all CPUs before capturing the topology, so test parameters reflect the complete
        # CPU set regardless of the initial system state.
        cpuonline.online(cpus="all")

        params["cpus"] = cpuinfo.get_cpus()
        params["packages"] = cpuinfo.get_packages()
        params["cores"] = {}
        for pkg in params["packages"]:
            params["cores"][pkg] = cpuinfo.get_package_cores(package=pkg)
        params["modules"] = cpuinfo.get_modules()
        params["dies"] = cpuinfo.get_compute_dies()

        yield params

def _online_all_cpus(pman: ProcessManagerType):
    """
    Online all CPUs in the system.

    Args:
        pman: The process manager for the target system.
    """

    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug online --cpus all", pman)

def _offline_cpus(options: str, pman: ProcessManagerType):
    """
    Run the 'pepc cpu-hotplug offline' command, and skip the test if the kernel refuses to offline a
    CPU.

    Args:
        options: The command options, for example '--packages 1'.
        pman: The process manager for the target system.

    Notes:
        - The kernel refuses to offline a CPU when the online CPUs do not have enough free IRQ
          vectors to take over its interrupts, for example on a system with many network queues.
          Neither the topology nor the kernel version tells when this happens.
    """

    try:
        _TestsPropsCommonCmdl.run_pepc(f"cpu-hotplug offline {options}", pman, re_raise=True)
    except ErrorNoSpace as err:
        pytest.skip(f"The kernel refused to offline a CPU{pman.hostmsg}:\n{err.indent(2)}")

def test_cpuhotplug_info(params: _TestParamsTypedDict):
    """
    Run and verify the 'pepc cpu-hotplug info' command.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

def _test_cpuhotplug_offline_packages(params: _TestParamsTypedDict):
    """
    Test CPU offline functionality with package-based targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]
    all_cpus = params["cpus"]

    # Offline and online each package one at a time. CPU 0 cannot be offlined, so it is silently
    # skipped when package 0 is targeted.
    for pkg in params["packages"]:
        pkg_cpus = cpuinfo.package_to_cpus(pkg)
        _offline_cpus(f"--packages {pkg}", pman)

        # Make sure the 'info' subcommand works with a mixed online/offline state.
        _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

        offline_set = set(pkg_cpus) - {0}
        online_set = set(all_cpus) - offline_set
        for cpu in offline_set:
            assert not onl.is_online(cpu)
        for cpu in online_set:
            assert onl.is_online(cpu)

        cpus_str = ",".join(str(cpu) for cpu in pkg_cpus)
        _TestsPropsCommonCmdl.run_pepc(f"cpu-hotplug online --cpus {cpus_str}", pman)

def test_cpuhotplug_offline_packages(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline --packages' command.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug_offline_packages(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def _test_cpuhotplug_offline_dies(params: _TestParamsTypedDict):
    """
    Test CPU offline functionality with die-based targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]
    all_cpus = params["cpus"]
    dies = params["dies"]

    if not any(len(pkg_dies) > 1 for pkg_dies in dies.values()):
        pytest.skip("No package has more than one die, cannot test die-based offline targeting")

    # For each package, offline every other die using a comma-separated list.
    offline_cpus: list[int] = []
    for pkg, pkg_dies in dies.items():
        if len(pkg_dies) < 2:
            continue
        dies_to_offline = pkg_dies[::2]
        dies_str = ",".join(str(d) for d in dies_to_offline)
        _offline_cpus(f"--packages {pkg} --dies {dies_str}", pman)
        offline_cpus += cpuinfo.dies_to_cpus(dies=dies_to_offline, packages=(pkg,))

    # Make sure the 'info' subcommand works with a mixed online/offline state.
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

    # Build the expected offline CPU set. CPU 0 cannot be offlined.
    offline_set = set(offline_cpus) - {0}

    for cpu in all_cpus:
        if cpu in offline_set:
            assert not onl.is_online(cpu)
        else:
            assert onl.is_online(cpu)

def test_cpuhotplug_offline_dies(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline' command with die-based targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug_offline_dies(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def _test_cpuhotplug_offline_modules(params: _TestParamsTypedDict):
    """
    Test CPU offline functionality with module-based targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]
    all_cpus = params["cpus"]
    modules = params["modules"]

    if len(modules) < 2:
        pytest.skip("Less than 2 modules, cannot test module-based offline targeting")

    # Offline every other module using a comma-separated list.
    modules_to_offline = modules[::2]
    modules_str = ",".join(str(m) for m in modules_to_offline)
    _offline_cpus(f"--modules {modules_str}", pman)

    # Make sure the 'info' subcommand works with a mixed online/offline state.
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

    # Build the expected offline CPU set. CPU 0 cannot be offlined.
    offline_set = set(cpuinfo.modules_to_cpus(modules=modules_to_offline)) - {0}

    for cpu in all_cpus:
        if cpu in offline_set:
            assert not onl.is_online(cpu)
        else:
            assert onl.is_online(cpu)

def test_cpuhotplug_offline_modules(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline' command with module-based targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug_offline_modules(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def _test_cpuhotplug(params: _TestParamsTypedDict):
    """
    Test CPU online/offline functionality.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]

    # Offline every 2nd core.
    for pkg, cores in params["cores"].items():
        for core in cores:
            if core % 2 == 0:
                _offline_cpus(f"--packages {pkg} --cores {core}", pman)

    # Offline odd cores divisible by 3 (even ones are already offline).
    for pkg, cores in params["cores"].items():
        cores_to_offline = []
        for core in cores:
            if core % 2 != 0 and core % 3 == 0:
                cores_to_offline.append(core)

        if not cores_to_offline:
            continue

        cores_str = ",".join(str(core) for core in cores_to_offline)
        _offline_cpus(f"--packages {pkg} --cores {cores_str}", pman)

    # Make sure the 'info' subcommand works.
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

    # Online every 2nd core.
    cpus_to_online = []
    for pkg, cores in params["cores"].items():
        for core in cores:
            if core % 2 == 0:
                cpus_to_online += cpuinfo.cores_to_cpus(cores=(core,), packages=(pkg,))

    cpus_str = ",".join(str(cpu) for cpu in cpus_to_online)
    _TestsPropsCommonCmdl.run_pepc(f"cpu-hotplug online --cpus {cpus_str}", pman)

    # Verify that the expected cores are offline, other cores are online.
    offline_cpus: list[int] = []
    online_cpus: list[int] = []
    for pkg, cores in params["cores"].items():
        for core in cores:
            cpus = cpuinfo.cores_to_cpus(cores=(core,), packages=(pkg,))
            if core % 2 != 0 and core % 3 == 0:
                offline_cpus += cpus
            else:
                online_cpus += cpus

    for cpu in offline_cpus:
        assert not onl.is_online(cpu)
    for cpu in online_cpus:
        assert onl.is_online(cpu)

    # Online every CPU.
    _online_all_cpus(pman)

def test_cpuhotplug(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug online' and 'pepc cpu-hotplug offline' commands.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def _test_cpuhotplug_offline_core_siblings(params: _TestParamsTypedDict):
    """
    Test CPU offline functionality with core sibling index targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]
    all_cpus = params["cpus"]

    # Determine CPUs with core sibling index 1 (typically hyperthreads). Must be called while all
    # CPUs are online to ensure the complete sibling index map is available.
    cpus_to_offline = cpuinfo.select_core_siblings(all_cpus, (1,))
    if not cpus_to_offline:
        pytest.skip("No core has more than one CPU, cannot test core sibling offline targeting")

    _offline_cpus("--core-siblings 1", pman)

    # Make sure the 'info' subcommand works with a mixed online/offline state.
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

    # Build the expected offline CPU set. CPU 0 cannot be offlined.
    offline_set = set(cpus_to_offline) - {0}

    for cpu in all_cpus:
        if cpu in offline_set:
            assert not onl.is_online(cpu)
        else:
            assert onl.is_online(cpu)

def test_cpuhotplug_offline_core_siblings(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline' command with core sibling index targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug_offline_core_siblings(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def _test_cpuhotplug_offline_module_siblings(params: _TestParamsTypedDict):
    """
    Test CPU offline functionality with module sibling index targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    cpuinfo = params["cpuinfo"]
    all_cpus = params["cpus"]

    # Determine CPUs with module sibling index 1. Must be called while all CPUs are online to
    # ensure the complete sibling index map is available.
    cpus_to_offline = cpuinfo.select_module_siblings(all_cpus, (1,))
    if not cpus_to_offline:
        pytest.skip("No module has more than one CPU, cannot test module sibling offline targeting")

    _offline_cpus("--module-siblings 1", pman)

    # Make sure the 'info' subcommand works with a mixed online/offline state.
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

    # Build the expected offline CPU set. CPU 0 cannot be offlined.
    offline_set = set(cpus_to_offline) - {0}

    for cpu in all_cpus:
        if cpu in offline_set:
            assert not onl.is_online(cpu)
        else:
            assert onl.is_online(cpu)

def test_cpuhotplug_offline_module_siblings(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline' command with module sibling index targeting.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug_offline_module_siblings(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def _test_cpuhotplug_offline_all(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline --cpus all' code path.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    onl = params["cpuonline"]
    all_cpus = params["cpus"]

    # '--cpus all' uses 'skip_unsupported=True' internally, so CPU 0 is silently skipped and
    # remains online even though it is included in the target set.
    _offline_cpus("--cpus all", pman)

    # Make sure the 'info' subcommand works with a mixed online/offline state.
    _TestsPropsCommonCmdl.run_pepc("cpu-hotplug info", pman)

    for cpu in all_cpus:
        if cpu == 0:
            assert onl.is_online(cpu)
        else:
            assert not onl.is_online(cpu)

def test_cpuhotplug_offline_all(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline --cpus all' command.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]
    _online_all_cpus(pman)

    try:
        _test_cpuhotplug_offline_all(params)
    finally:
        with contextlib.suppress(Error):
            _online_all_cpus(pman)

def test_cpuhotplug_online_bad(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug online' command with invalid input options.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]

    bad = ["",
           "--cpus -1",
           f"--cpus {params['cpus'][-1] + 1}"]

    for option in bad:
        _TestsPropsCommonCmdl.run_pepc(f"cpu-hotplug online {option}", pman, exp_exc=Error)

def test_cpuhotplug_offline_bad(params: _TestParamsTypedDict):
    """
    Test the 'pepc cpu-hotplug offline' subcommand with invalid input options.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]

    bad = ["--cpus 0",
           "--cpus -1",
           f"--cpus {params['cpus'][-1] + 1}",
           "--packages -1",
           f"--packages {params['packages'][-1] + 1}",
           "--cores -1"]

    for option in bad:
        _TestsPropsCommonCmdl.run_pepc(f"cpu-hotplug offline {option}", pman, exp_exc=Error)
