# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide API to MSR 0x1B0 (MSR_ENERGY_PERF_BIAS). This is an architectural MSR found on many Intel
platforms.

Public classes overview.

    - 'EnergyPerfBias' - read and write the MSR_ENERGY_PERF_BIAS features.

Public constants overview.

    - 'MSR_ENERGY_PERF_BIAS' - the MSR address.
    - 'FEATURES' - the MSR feature descriptions.
"""

from __future__ import annotations

import copy
import typing

from pepclibs import CPUModels
from pepclibs.msr import _FeaturedMSR

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs import CPUInfo
    from pepclibs.CPUInfoTypes import ScopeNameType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import PartialFeatureTypedDict

# The Energy Performance Bias Model Specific Register.
MSR_ENERGY_PERF_BIAS: Final = 0x1B0

# MSR_ENERGY_PERF_BIAS features have CPU scope, except for the following CPUs.
_CORE_SCOPE_VFMS: Final = CPUModels.CPU_GROUPS["SILVERMONT"]
_PACKAGE_SCOPE_VFMS: Final = CPUModels.CPU_GROUPS["WESTMERE"] + CPUModels.CPU_GROUPS["SANDYBRIDGE"]

# Description of CPU features controlled by 'MSR_ENERGY_PERF_BIAS'.
FEATURES: Final[dict[str, PartialFeatureTypedDict]] = {
    "epb": {
        "name": "Energy Performance Bias",
        "sname": None,
        "iosname": None,
        "help": """Energy Performance Bias is a hint to the CPU about the power and performance
                   preference. Value 0 indicates highest performance and value 15 indicates
                   maximum energy savings.""",
        "cpuflags": frozenset({"epb"}),
        "type": "int",
        "bits": (3, 0),
        "writable": True,
    },
}

class EnergyPerfBias(_FeaturedMSR.FeaturedMSR):
    """
    Provide API to MSR 0x1B0 (MSR_ENERGY_PERF_BIAS). This is an architectural MSR found on many
    Intel platforms.

    Refer to '_FeaturedMSR.FeaturedMSR' docstring for public methods overview.
    """

    regaddr = MSR_ENERGY_PERF_BIAS
    regname = "MSR_ENERGY_PERF_BIAS"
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

        proc_cpuinfo = cpuinfo.get_proc_cpuinfo()
        vfm = proc_cpuinfo["vfm"]

        sname: ScopeNameType
        if vfm in _CORE_SCOPE_VFMS:
            sname = "core"
        elif vfm in _PACKAGE_SCOPE_VFMS:
            sname = "package"
        else:
            sname = "CPU"

        for finfo in self._partial_features.values():
            finfo["sname"] = finfo["iosname"] = sname

        super().__init__(cpuinfo, pman=pman, msr=msr)
