# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Global variables for the 'CPUInfo' module. This file is separated to allow importing constants
without loading the entire module, improving import efficiency.

Public constants overview.

    - 'SCOPE_NAMES' - CPU topology scope names, from the smallest to the largest scope.
    - 'HYBRID_TYPE_INFO' - hybrid CPU types information.
"""

from __future__ import annotations

import typing
from types import MappingProxyType

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs.CPUInfoTypes import HybridCPUKeyInfoTypedDict, HybridCPUKeyType, ScopeNameType

# Must be in the order from the smallest to the largest scope.
SCOPE_NAMES: Final[tuple[ScopeNameType, ...]] = ("CPU", "core", "module", "die", "node", "package")

# The hybrid CPU information dictionary.
HYBRID_TYPE_INFO: Final[MappingProxyType[HybridCPUKeyType, HybridCPUKeyInfoTypedDict]] = \
    MappingProxyType({
        "pcore":   {"name": "P-core", "title": "Performance core"},
        "ecore":   {"name": "E-core", "title": "Efficiency core"},
        "lpecore": {"name": "LPE-core", "title": "Low Power Efficiency core"},
    })
