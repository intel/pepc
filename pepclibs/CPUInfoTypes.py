# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide types related to the 'CPUInfo' module.

Public types overview.

    - 'AbsNumsType' - absolute topology numbers, such as CPU or package numbers.
    - 'RelNumsType' - package-relative topology numbers, such as core or die numbers.
    - 'ScopeNameType' - a CPU topology scope name.
    - 'HybridCPUKeyType' - a hybrid CPU type key.
    - 'HybridCPUKeyInfoTypedDict' - hybrid CPU type information.
    - 'AgentType' - a TPMI agent type, re-exported from '_DieInfo'.
    - 'DieInfoTypedDict' - information about a die, re-exported from '_DieInfo'.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Literal, TypedDict

    from pepclibs._DieInfo import AgentType, DieInfoTypedDict

    # The type for absolute topology numbers: CPU, module, node, package numbers.
    AbsNumsType = Sequence[int]

    # The type for topology numbers that are relative to the package: core and die numbers.
    RelNumsType = Mapping[int, AbsNumsType]

    ScopeNameType = Literal["CPU", "core", "module", "die", "node", "package", "global"]

    HybridCPUKeyType = Literal["pcore", "ecore", "lpecore"]

    class HybridCPUKeyInfoTypedDict(TypedDict, total=False):
        """
        Type for the hybrid CPUs key information dictionary.

        Attributes:
            name: The name of the hybrid CPU type (e.g., E-core, P-core).
            title: Longer title for the hybrid CPU type (e.g., "Efficient core", "Performance
                   core").
        """

        name: str
        title: str
