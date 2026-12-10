# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Types for users of property modules (e.g., 'PStates').

Public types overview.

    - 'PropsClassType' - a property class, such as 'PStates.PStates'.

    All types of the '_PropsTypes' module are re-exported as well.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from typing import Union

    from pepclibs import CStates, PMQoS, PStates, Uncore

    # pylint: disable=wildcard-import,unused-wildcard-import
    from pepclibs._PropsTypes import *

    PropsClassType = Union[CStates.CStates, PStates.PStates, Uncore.Uncore, PMQoS.PMQoS]
