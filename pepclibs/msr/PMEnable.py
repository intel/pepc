# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide an API for accessing MSR 0x770 (MSR_PM_ENABLE), an architectural MSR present on many Intel
platforms.

Public classes overview.

    - 'PMEnable' - read the MSR_PM_ENABLE features.

Public functions overview.

    - 'get_hwp_disabled_cpus()' - return CPUs that do not support HWP or have HWP disabled.

Public constants overview.

    - 'MSR_PM_ENABLE' - the MSR address.
    - 'FEATURES' - the MSR feature descriptions.
"""

from __future__ import annotations

import copy
import typing

from pepclibs.msr import _FeaturedMSR

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs import CPUInfo
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import PartialFeatureTypedDict

# The Power Management Enable Model Specific Register.
MSR_PM_ENABLE: Final = 0x770

# Description of CPU features controlled by 'MSR_PM_ENABLE'.
FEATURES: Final[dict[str, PartialFeatureTypedDict]] = {
    "hwp": {
        "name": "Hardware Power Management enabled",
        "sname": None,
        "iosname": None,
        "help": """When hardware power management is enabled, the platform autonomously scales CPU
                   frequency depending on the load.""",
        "cpuflags": frozenset({"hwp"}),
        "type": "bool",
        "vals": {"on": 1, "off": 0},
        "bits": (0, 0),
        "writable": False,
    },
}

def get_hwp_disabled_cpus(cpuinfo: CPUInfo.CPUInfo, msr: MSR.MSR) -> list[int]:
    """
    Return CPUs that do not support HWP or have HWP disabled. HWP support and the enabled status
    are checked for the first CPU of each package, and all CPUs of a package are assumed to be the
    same.

    Args:
        cpuinfo: The CPU information object.
        msr: The 'MSR.MSR()' object to use for reading 'MSR_PM_ENABLE'.

    Returns:
        List of CPU numbers with HWP unsupported or disabled.
    """

    bits = FEATURES["hwp"]["bits"]
    if typing.TYPE_CHECKING:
        assert bits is not None

    proc_percpuinfo = cpuinfo.get_proc_percpuinfo()
    disabled_cpus: list[int] = []

    for pkg in cpuinfo.get_packages():
        cpus = cpuinfo.package_to_cpus(pkg)

        if "hwp" in proc_percpuinfo["flags"][cpus[0]] and \
           msr.read_cpu_bits(MSR_PM_ENABLE, bits, cpus[0]):
            continue

        disabled_cpus += cpus

    return disabled_cpus

class PMEnable(_FeaturedMSR.FeaturedMSR):
    """
    Provide an API for accessing MSR 0x770 (MSR_PM_ENABLE), an architectural MSR present on many
    Intel platforms.

    Refer to '_FeaturedMSR.FeaturedMSR' docstring for public methods overview.
    """

    regaddr = MSR_PM_ENABLE
    regname = "MSR_PM_ENABLE"
    vendor_name = "GenuineIntel"

    def __init__(self,
                 cpuinfo: CPUInfo.CPUInfo,
                 pman: ProcessManagerType | None = None,
                 msr: MSR.MSR | None = None):
        """
        Initialize a class instance.

        Args:
            cpuinfo: The CPU information object.
            pman: The process manager object that defines the target host. If not provided, a
                  local process manager will be used.
            msr: An optional 'MSR.MSR()' object to use for writing to the MSR register. If not
                 provided, a new MSR object will be created.

        Raises:
            ErrorNotSupported: CPU vendor is not supported or the CPU does not have the MSR.
        """

        self._partial_features = copy.deepcopy(FEATURES)

        sname = self._get_clx_ap_adjusted_msr_scope(cpuinfo)
        for finfo in self._partial_features.values():
            finfo["sname"] = finfo["iosname"] = sname

        super().__init__(cpuinfo, pman=pman, msr=msr)
