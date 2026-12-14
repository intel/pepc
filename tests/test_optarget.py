#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the public methods of the '_OpTarget' module."""

from __future__ import annotations

import typing

import pytest

from pepclibs import CPUOnline
from pepctools import _OpTarget
from pepctools._OpTarget import Error, ErrorNoTarget
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence

    from tests._TestsCommon import CommonTestParamsAndCPUInfoTypedDict

    _TestParamsTypedDict = CommonTestParamsAndCPUInfoTypedDict

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Yield a dictionary with testing parameters.

    Arguments are the same as in '_TestsCommon.get_cpuinfo_params()'.
    """

    yield from _TestsCommon.get_cpuinfo_params(hostspec, username)

def test_all(params: _TestParamsTypedDict):
    """
    Test that the '_OpTarget' class handles "all" on various levels correctly.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    pman = params["pman"]

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, cpus="all") as optar:
        assert optar.cpus == cpuinfo.get_cpus(), \
               "cpus='all' did not select all CPUs"

        assert optar.get_cpus() == cpuinfo.get_cpus(), \
               "cpus='all' did not select all CPUs"

        assert optar.get_all_dies() == cpuinfo.get_compute_dies(), \
               "cpus='all' did not select all dies"

        assert optar.get_packages() == cpuinfo.get_packages(), \
               "cpus='all' did not select all packages"

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, cores="all") as optar:
        assert optar.cores == cpuinfo.get_cores(), \
               "cores='all' did not select all cores"

        assert optar.get_cpus() == cpuinfo.get_cpus(order="package"), \
               "cores='all' did not select all CPUs"

        assert optar.get_all_dies() == cpuinfo.get_compute_dies(), \
               "cores='all' did not select all dies"

        assert optar.get_packages() == cpuinfo.get_packages(), \
               "cores='all' did not select all packages"

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, dies="all") as optar:
        assert optar.get_cpus() == cpuinfo.get_cpus(order="package"), \
               "dies='all' did not select all CPUs"

        assert optar.get_all_dies() == cpuinfo.get_all_dies(), \
               "dies='all' did not select all dies"

        assert optar.get_packages() == cpuinfo.get_packages(), \
               "dies='all' did not select all packages"

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, packages="all") as optar:
        assert optar.packages == cpuinfo.get_packages(), \
               "packages='all' did not select all packages"

        assert optar.get_cpus() == cpuinfo.get_cpus(), \
               "packages='all' did not select all CPUs"

        assert optar.get_all_dies() == cpuinfo.get_all_dies(), \
               "packages='all' did not select all dies"

        assert optar.get_packages() == cpuinfo.get_packages(), \
               "packages='all' did not select all packages"

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, cpus="all", cores="all", dies="all",
                            packages="all") as optar:
        assert optar.cpus == cpuinfo.get_cpus(), \
               "*='all' did not select all CPUs"

        assert optar.cores == cpuinfo.get_cores(), \
               "*='all' did not select all cores"

        assert optar.dies == cpuinfo.get_all_dies(), \
               "*='all' did not select all dies"

        assert optar.packages == cpuinfo.get_packages(), \
               "*='all' did not select all packages"

        assert optar.get_cpus() == cpuinfo.get_cpus(), \
               "*='all' did not select all CPUs"

        assert optar.get_all_dies() == cpuinfo.get_all_dies(), \
               "*='all' did not select all dies"

        assert optar.get_packages() == cpuinfo.get_packages(), \
               "*='all' did not select all packages"

def test_core_siblings(params: _TestParamsTypedDict):
    """
    Test that the '_OpTarget' class handles core siblings correctly.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    pman = params["pman"]

    # Run the test for the first and the last cores.
    tlines = cpuinfo.get_topology(snames=("core", "package"), order="core")
    for tline in (tlines[0], tlines[cpuinfo.get_cpus_count() - 1]):
        core = tline["core"]
        package = tline["package"]

        cpus = cpuinfo.cores_to_cpus(cores=(core,), packages=(package,), order="core")
        if len(cpus) < 2:
            continue

        for indices in ((0,), (len(cpus) - 1,), (0, len(cpus) - 1)):
            with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, packages=(package,),
                                    cores=(core,), core_siblings=indices) as optar:
                sib_cpus = [cpus[i] for i in indices]
                assert optar.cores == {package: [core]}, \
                       f"core_siblings={indices} did not select the specified core"

                assert optar.packages == [package], \
                       f"core_siblings={indices} did not select the specified package"

                assert optar.core_sib_cpus == sib_cpus, \
                       f"core_siblings={indices} did not select the specified CPU"

                assert optar.get_cpus() == sib_cpus, \
                       f"core_siblings={indices} did not select the specified CPU"

def test_module_siblings(params: _TestParamsTypedDict):
    """
    Test that the '_OpTarget' class handles module siblings correctly.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    pman = params["pman"]

    # Run the test for the first and the last modules.
    tlines = cpuinfo.get_topology(snames=("module",), order="module")
    for tline in (tlines[0], tlines[cpuinfo.get_cpus_count() - 1]):
        module = tline["module"]

        module_cpus = cpuinfo.modules_to_cpus(modules=(module,), order="module")
        if len(module_cpus) < 2:
            continue

        module_indices: Sequence[int]
        for module_indices in ((0,), (len(module_cpus) - 1,), (0, len(module_cpus) - 1)):
            with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, modules=(module,),
                                    module_siblings=module_indices) as optar:
                module_sibling_cpus = [module_cpus[i] for i in module_indices]
                assert optar.modules == [module], \
                       f"module_siblings={module_indices} did not select the specified module"

                assert optar.module_sib_cpus == module_sibling_cpus, \
                       f"module_siblings={module_indices} did not select the specified CPU"

                assert optar.get_cpus() == module_sibling_cpus, \
                       f"module_siblings={module_indices} did not select the specified CPU"

            if module_cpus[-1] == 0:
                # CPU 0 cannot be offlined.
                continue
            if module_cpus[-1] not in module_sibling_cpus:
                # The CPU that is going to be offlined is not in the selection, skip the test.
                continue

            # Offline the last CPU in the module and check that the selection still works.
            with CPUOnline.CPUOnline(pman=pman, cpuinfo=cpuinfo) as onl:
                onl.offline(cpus=(module_cpus[-1],))

                # The 'offline_ok' argument should be ignored since we are not specifying target
                # CPUs directly.
                with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, modules=(module,),
                                        module_siblings=module_indices, offline_ok=False) as optar:
                    try:
                        selected_cpus = optar.get_cpus()
                    except ErrorNoTarget:
                        # Expected when all CPUs in selection are offline.
                        pass
                    else:
                        # When some CPUs remain online, verify selection excludes offline CPUs.
                        cpus = [cpu for cpu in module_sibling_cpus if cpu != module_cpus[-1]]
                        assert selected_cpus == cpus, \
                               f"module_siblings={module_indices} did not select the specified CPU"

                # Now specify target CPUs directly and check that an exception is raised when one of
                # them is offline.
                with pytest.raises(Error), \
                     _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, modules=(module,),
                                        module_siblings=module_indices, cpus=module_sibling_cpus,
                                        offline_ok=False):
                    pass
                onl.online(cpus=(module_cpus[-1],))

def test_all_dies_keeps_compute_dies(params: _TestParamsTypedDict):
    """
    Test that 'get_all_dies()' does not add non-compute dies to the 'get_compute_dies()' result.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    pman = params["pman"]

    noncomp_dies = cpuinfo.get_noncomp_dies()
    if not noncomp_dies.get(0):
        pytest.skip("Package 0 has no non-compute dies")

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, packages=(0,)) as optar:
        compute_dies = optar.get_compute_dies()
        exp_compute_dies = {0: list(compute_dies[0])}
        exp_all_dies = {0: compute_dies[0] + noncomp_dies[0]}

        assert optar.get_all_dies() == exp_all_dies, \
               "'get_all_dies()' did not return compute and non-compute dies of package 0"

        assert optar.get_compute_dies() == exp_compute_dies, \
               "'get_compute_dies()' changed after 'get_all_dies()'"

def test_strict_after_non_strict(params: _TestParamsTypedDict):
    """
    Test that 'strict=True' raises 'ErrorNoTarget' after a 'strict=False' call with the same target.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    pman = params["pman"]

    cpus = cpuinfo.package_to_cpus(0)[:-1]
    if not cpus:
        pytest.skip("Package 0 has only one CPU")

    _, rem_cpus = cpuinfo.cpus_div_dies(cpus)

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, cpus=cpus) as optar:
        optar.get_packages(strict=False)
        with pytest.raises(ErrorNoTarget):
            optar.get_packages(strict=True)

        if rem_cpus:
            optar.get_compute_dies(strict=False)
            with pytest.raises(ErrorNoTarget):
                optar.get_compute_dies(strict=True)

            optar.get_all_dies(strict=False)
            with pytest.raises(ErrorNoTarget):
                optar.get_all_dies(strict=True)
