# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2021 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide an API for MSR 0x1AE (MSR_TURBO_RATIO_LIMIT1). Depending on the platform, use this MSR to
retrieve either turbo ratio information or turbo ratio group encoding. In the latter case, refer to
it as 'MSR_TURBO_GROUP_CORECNT' (for Atom CPUs) or 'MSR_TURBO_RATIO_LIMIT_CORES' (for big cores).

Public classes overview.

    - 'TurboRatioLimit1' - read the MSR_TURBO_RATIO_LIMIT1 features.

Public constants overview.

    - 'MSR_TURBO_RATIO_LIMIT1' - the MSR address.
    - 'MSR_TURBO_GROUP_CORECNT', 'MSR_TURBO_RATIO_LIMIT_CORES' - the same MSR address, under the
      alternative MSR names.
    - 'FEATURES' - the MSR feature descriptions.
"""

from __future__ import annotations

import copy
import typing

from pepclibs.msr import TurboRatioLimit, _FeaturedMSR

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs import CPUInfo
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import PartialFeatureTypedDict

# The Turbo Ratio Limit 1 Model Specific Register.
MSR_TURBO_RATIO_LIMIT1: Final = 0x1AE
MSR_TURBO_GROUP_CORECNT: Final = 0x1AE
MSR_TURBO_RATIO_LIMIT_CORES: Final = 0x1AE

# Description of CPU features controlled by 'MSR_TURBO_RATIO_LIMIT1'.
FEATURES: Final[dict[str, PartialFeatureTypedDict]] = {
    "g0_cpu_cnt": {
        "name": "Group 0 cores count",
        "sname": None,
        "iosname": None,
        "help": """Count of cores in group 0. This group is used in MSR 0x1AD
                   (MSR_TURBO_RATIO_LIMIT) for encoding the maximum group of cores turbo
                   frequency.""",
        "vfms": TurboRatioLimit.FEATURES["max_g0_turbo_ratio"]["vfms"],
        "type": "int",
        "bits": (7, 0),
        "writable": False,
    },
}

class TurboRatioLimit1(_FeaturedMSR.FeaturedMSR):
    """
    Provide an API for MSR 0x1AE (MSR_TURBO_RATIO_LIMIT1). Depending on the platform, use this MSR
    to retrieve either turbo ratio information or turbo ratio group encoding. In the latter case,
    refer to it as 'MSR_TURBO_GROUP_CORECNT' (for Atom CPUs) or 'MSR_TURBO_RATIO_LIMIT_CORES' (for
    big cores).

    Refer to '_FeaturedMSR.FeaturedMSR' docstring for public methods overview.
    """

    regaddr = MSR_TURBO_RATIO_LIMIT1
    regname = "MSR_TURBO_RATIO_LIMIT1"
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
