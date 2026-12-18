# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
The description of the 'epb' property, shared by the property classes that have it. This file is
separated to allow importing it without loading the property classes.

Public constants overview.

    - 'EPB_PROP' - the 'epb' property description.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs._PropsTypes import PropertyTypedDict

# EPB (Energy Performance Bias) is a hint to the CPU on energy efficiency versus performance. On
# CPUs with EPP, the P-state bias comes from EPP, and EPB affects mostly C-states. Therefore both
# 'PStates' and 'CStates' provide the 'epb' property, and both control the same setting.
EPB_PROP: Final[PropertyTypedDict] = {
    "name": "EPB",
    "type": "str",
    "sname": None,
    "mnames": ("sysfs", "msr"),
    "writable": True,
}
