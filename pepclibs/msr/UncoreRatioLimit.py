# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2023-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide an API for MSR 0x620 (MSR_UNCORE_RATIO_LIMIT), which allows you to control and limit
uncore frequency on some older Intel platforms. Note, newer Intel platforms use TPMI for this
instead.

Public classes overview.

    - 'UncoreRatioLimit' - read and write the MSR_UNCORE_RATIO_LIMIT features.

Public constants overview.

    - 'MSR_UNCORE_RATIO_LIMIT' - the MSR address.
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
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import PartialFeatureTypedDict

# The Uncore Ratio Limit Model Specific Register.
MSR_UNCORE_RATIO_LIMIT: Final = 0x620

# CPUs that support the uncore ratio limit MSR.
_VFMS: Final = CPUModels.CPU_GROUPS["EMR"] +               \
        CPUModels.CPU_GROUPS["METEORLAKE"] +        \
        CPUModels.CPU_GROUPS["SPR"] +               \
        CPUModels.CPU_GROUPS["RAPTORLAKE"] +        \
        (CPUModels.MODELS["ALDERLAKE"]["vfm"],
         CPUModels.MODELS["ALDERLAKE_L"]["vfm"]) +  \
        CPUModels.CPU_GROUPS["ICX"] +               \
        CPUModels.CPU_GROUPS["SKX"] +               \
        (CPUModels.MODELS["BROADWELL_G"]["vfm"],
         CPUModels.MODELS["BROADWELL_D"]["vfm"],
         CPUModels.MODELS["BROADWELL_X"]["vfm"])

# Description of CPU features controlled by 'MSR_UNCORE_RATIO_LIMIT'.
FEATURES: Final[dict[str, PartialFeatureTypedDict]] = {
    "max_ratio": {
        "name": "Maximum uncore ratio",
        "sname": None,
        "iosname": None,
        "help": """The maximum allowed uncore ratio. This ratio multiplied by bus clock speed gives
                   the maximum allowed uncore frequency.""",
        "vfms": frozenset(_VFMS),
        "type": "int",
        "writable": True,
        "bits": (6, 0),
    },
    "min_ratio": {
        "name": "Minimum uncore ratio",
        "sname": None,
        "iosname": None,
        "help": """The minimum allowed uncore ratio. This ratio multiplied by bus clock speed gives
                   the minimum allowed uncore frequency.""",
        "vfms": frozenset(_VFMS),
        "type": "int",
        "writable": True,
        "bits": (14, 8),
    },
}

class UncoreRatioLimit(_FeaturedMSR.FeaturedMSR):
    """
    Provide an API for MSR 0x620 (MSR_UNCORE_RATIO_LIMIT), which allows you to control and limit
    uncore frequency on some older Intel platforms. Note, newer Intel platforms use TPMI for this
    instead.

    Refer to '_FeaturedMSR.FeaturedMSR' docstring for public methods overview.
    """

    regaddr = MSR_UNCORE_RATIO_LIMIT
    regname = "MSR_UNCORE_RATIO_LIMIT"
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
