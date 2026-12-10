# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide an API for MSR 0x772 (MSR_HWP_REQUEST_PKG), an architectural MSR available on many Intel
platforms.

Public classes overview.

    - 'HWPRequestPkg' - read and write the MSR_HWP_REQUEST_PKG features.

Public constants overview.

    - 'MSR_HWP_REQUEST_PKG' - the MSR address.
    - 'FEATURES' - the MSR feature descriptions.
"""

from __future__ import annotations

import copy
import typing

from pepclibs.msr import PMEnable, _FeaturedMSR

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs import CPUInfo
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import PartialFeatureTypedDict

# The Hardware Power Management Request Package Model Specific Register.
MSR_HWP_REQUEST_PKG: Final = 0x772

# Description of CPU features controlled by 'MSR_HWP_REQUEST_PKG'.
FEATURES: Final[dict[str, PartialFeatureTypedDict]] = {
    "min_perf": {
        "name": "Min. CPU performance",
        "sname": None,
        "iosname": None,
        "help": """The minimum desired CPU performance.""",
        "cpuflags": frozenset({"hwp", "hwp_pkg_req"}),
        "type": "int",
        "bits": (7, 0),
        "writable": True,
    },
    "max_perf": {
        "name": "Max. CPU performance",
        "sname": None,
        "iosname": None,
        "help": """The maximum desired CPU performance.""",
        "cpuflags": frozenset({"hwp", "hwp_pkg_req"}),
        "type": "int",
        "bits": (15, 8),
        "writable": True,
    },
    "epp": {
        "name": "Energy Performance Preference",
        "sname": None,
        "iosname": None,
        "help": """Energy Performance Preference is a hint to the CPU running in HWP mode about the
                   power and performance preference. Value 0 indicates highest performance and
                   value 255 indicates maximum energy savings.""",
        "cpuflags": frozenset({"hwp", "hwp_epp", "hwp_pkg_req"}),
        "type": "int",
        "bits": (31, 24),
        "writable": True,
    },
}

class HWPRequestPkg(_FeaturedMSR.FeaturedMSR):
    """
    Provide an API for MSR 0x772 (MSR_HWP_REQUEST_PKG), an architectural MSR available on many Intel
    platforms.

    Refer to '_FeaturedMSR.FeaturedMSR' docstring for public methods overview.
    """

    regaddr = MSR_HWP_REQUEST_PKG
    regname = "MSR_HWP_REQUEST_PKG"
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

        for pfinfo in self._partial_features.values():
            pfinfo["sname"] = pfinfo["iosname"] = sname

        super().__init__(cpuinfo, pman=pman, msr=msr)

        # Mark HWP features as unsupported on CPUs that do not support HWP or have it disabled.
        hwp_disabled_cpus = PMEnable.get_hwp_disabled_cpus(self._cpuinfo, self._msr)
        self._mark_cpuflag_features_unsupported("hwp", hwp_disabled_cpus)
