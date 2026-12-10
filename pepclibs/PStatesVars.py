# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Global variables for the 'PStates' module. This file is separated to allow importing constants
without loading the entire module, improving import efficiency.

Public constants overview.

    - 'PROPS' - the P-state property descriptions.
"""

from __future__ import annotations

import typing
from types import MappingProxyType

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs._PropsTypes import PropertyTypedDict

# Special values for writable CPU frequency properties.
_SPECIAL_FREQ_VALS: Final = frozenset({"min", "max", "base", "hfm"})

# This properties dictionary defines the CPU properties supported by this module.
#
# Although this dictionary is user-visible and may be accessed directly, it is not recommended
# because it is incomplete. Prefer using 'PStates.props' instead.
#
# Some properties have their scope name set to 'None' because the scope may vary depending on the
# platform. In such cases, the scope can be determined using 'PStates.get_sname()'.
PROPS: Final[MappingProxyType[str, PropertyTypedDict]] = MappingProxyType({
    "turbo": {
        "name": "Turbo",
        "type": "bool",
        "sname": "global",
        "mnames": ("sysfs",),
        "writable": True,
    },
    "min_freq": {
        "name": "Min. CPU frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": True,
        "special_vals": _SPECIAL_FREQ_VALS,
    },
    "max_freq": {
        "name": "Max. CPU frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": True,
        "special_vals": _SPECIAL_FREQ_VALS,
    },
    "min_freq_limit": {
        "name": "Min. supported CPU frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "max_freq_limit": {
        "name": "Max. supported CPU frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "base_freq": {
        "name": "CPU base frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "fixed_base_freq": {
        "name": "Fixed CPU base frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "global",
        "mnames": ("msr",),
        "writable": False,
    },
    "frequencies": {
        "name": "Acceptable CPU frequencies",
        "unit": "Hz",
        "type": "list[int]",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "bus_clock": {
        "name": "Bus clock speed",
        "unit": "Hz",
        "type": "int",
        "sname": None,
        "mnames": ("msr", "doc"),
        "writable": False,
    },
    "hwp": {
        "name": "Hardware power management",
        "type": "bool",
        "sname": "global",
        "mnames": ("msr",),
        "writable": False,
    },
    "epp": {
        "name": "EPP",
        "type": "str",
        "sname": "CPU",
        "mnames": ("sysfs", "msr"),
        "writable": True,
    },
    "epb": {
        "name": "EPB",
        "type": "str",
        "sname": None,
        "mnames": ("sysfs", "msr"),
        "writable": True,
    },
    "driver": {
        "name": "CPU frequency driver",
        "type": "str",
        "sname": "global",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "intel_pstate_mode": {
        "name": "Mode of 'intel_pstate' driver",
        "type": "str",
        "sname": "global",
        "mnames": ("sysfs",),
        "writable": True,
    },
    "governor": {
        "name": "CPU frequency governor",
        "type": "str",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": True,
    },
    "governors": {
        "name": "Available CPU frequency governors",
        "type": "list[str]",
        "sname": "global",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "cppc_lowest_perf": {
        "name": "ACPI CPPC lowest performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "cppc_lowest_nonlinear_perf": {
        "name": "ACPI CPPC lowest nonlinear performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "cppc_guaranteed_perf": {
        "name": "ACPI CPPC guaranteed performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "cppc_nominal_perf": {
        "name": "ACPI CPPC nominal performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "cppc_highest_perf": {
        "name": "ACPI CPPC highest performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "cppc_nominal_freq": {
        "name": "ACPI CPPC nominal frequency",
        "unit": "Hz",
        "type": "int",
        "sname": "CPU",
        "mnames": ("sysfs",),
        "writable": False,
    },
    "hwp_lowest_perf": {
        "name": "HWP lowest performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("msr",),
        "writable": False,
    },
    "hwp_efficient_perf": {
        "name": "HWP most efficient performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("msr",),
        "writable": False,
    },
    "hwp_guaranteed_perf": {
        "name": "HWP guaranteed performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("msr",),
        "writable": False,
    },
    "hwp_highest_perf": {
        "name": "HWP highest performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("msr",),
        "writable": False,
    },
    "hwp_min_perf": {
        "name": "Min. HWP performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("msr",),
        "writable": True,
    },
    "hwp_max_perf": {
        "name": "Max. HWP performance level",
        "type": "int",
        "sname": "CPU",
        "mnames": ("msr",),
        "writable": True,
    },
})
