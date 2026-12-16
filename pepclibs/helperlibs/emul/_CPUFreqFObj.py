# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide classes to emulate cpufreq policy sysfs files that accept only some values, for example
'/sys/devices/system/cpu/cpufreq/policy0/scaling_governor'.

Public classes overview.

    - 'ScalingGovernorFObj' - a file object of an emulated 'scaling_governor' sysfs file.
    - 'EPPFObj' - a file object of an emulated 'energy_performance_preference' sysfs file.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.emul import _SysfsFObj
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported

if typing.TYPE_CHECKING:
    from typing import Final

# The cpufreq drivers that accept raw EPP values in addition to the EPP policy names.
_RAW_EPP_DRIVERS: Final = frozenset(("intel_pstate", "intel_cpufreq"))

class _ValidatedCPUFreqFObj(_SysfsFObj.SysfsFObj):
    """
    The base class for file objects of emulated cpufreq policy sysfs files that validate the written
    value using the other sysfs files of the policy.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def _read_sibling_file(self, name: str) -> str:
        """
        Read a sysfs file of the same cpufreq policy.

        Args:
            name: Name of the sysfs file to read.

        Returns:
            The contents of the sysfs file, without the surrounding white space.
        """

        # The emulated sysfs files of a cpufreq policy have their backing files in one directory.
        path = Path(self._fobj.name).parent / name
        try:
            return path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to read emulated sysfs file '{path}':\n{errmsg}") from err

class ScalingGovernorFObj(_ValidatedCPUFreqFObj):
    """
    A file object of an emulated 'scaling_governor' sysfs file. A write accepts only the available
    governors.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def write(self, data: str) -> int:
        """
        Write a governor name to the 'scaling_governor' sysfs file.

        Args:
            data: The governor name to write.

        Returns:
            The number of characters written to the file.

        Raises:
            ErrorNotSupported: The governor is not in 'scaling_available_governors'.
        """

        value = data.strip()
        governors = self._read_sibling_file("scaling_available_governors").split()
        if value not in governors:
            raise ErrorNotSupported(f"Unsupported governor '{value}', available governors: "
                                    f"{', '.join(governors)}")

        return super().write(data)

class EPPFObj(_ValidatedCPUFreqFObj):
    """
    A file object of an emulated 'energy_performance_preference' sysfs file. A write accepts only
    the available EPP policies and, with some cpufreq drivers, raw EPP values.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def write(self, data: str) -> int:
        """
        Write an EPP policy name or a raw EPP value to the 'energy_performance_preference' sysfs
        file.

        Args:
            data: The EPP policy name or the raw EPP value to write.

        Returns:
            The number of characters written to the file.

        Raises:
            ErrorNotSupported: The value is not in 'energy_performance_available_preferences', and
                               the cpufreq driver does not accept raw EPP values or the value is not
                               an integer.
            ErrorOutOfRange: The value is a raw EPP value outside the 0-255 range.
        """

        value = data.strip()
        policies = self._read_sibling_file("energy_performance_available_preferences").split()
        if value not in policies:
            driver = self._read_sibling_file("scaling_driver")
            if driver not in _RAW_EPP_DRIVERS or not Trivial.is_int(value):
                raise ErrorNotSupported(f"Unsupported EPP value '{value}' with the '{driver}' "
                                        f"driver, available EPP policies: {', '.join(policies)}")
            Trivial.str_to_int_in_range(value, 0, 255, what="EPP value")

        return super().write(data)
