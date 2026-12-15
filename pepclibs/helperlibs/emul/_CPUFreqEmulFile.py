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

    - 'ScalingGovernorFileIO' - an opened emulated 'scaling_governor' sysfs file.
    - 'EPPFileIO' - an opened emulated 'energy_performance_preference' sysfs file.
    - 'ScalingGovernorEmulFile' - an emulated 'scaling_governor' sysfs file.
    - 'EPPEmulFile' - an emulated 'energy_performance_preference' sysfs file.
"""

from __future__ import annotations

import typing

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.emul import _GeneralRWSysfsEmulFile
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import IO, Final

# The cpufreq drivers that accept raw EPP values in addition to the EPP policy names.
_RAW_EPP_DRIVERS: Final = frozenset(("intel_pstate", "intel_cpufreq"))

class _ValidatedCPUFreqFileIO(_GeneralRWSysfsEmulFile.SysfsFileIO):
    """
    The base class for opened emulated cpufreq policy sysfs files that validate the written value
    using the other sysfs files of the policy.

    Refer to '_ProcessManagerFileBase.ProcessManagerFileBase' docstring for public methods
    overview.
    """

    def __init__(self, fobj: IO, path: str, mode: str, hostmsg: str, dirpath: Path):
        """
        Initialize a class instance.

        Args:
            fobj: Same as in 'ProcessManagerFileBase.__init__()'.
            path: Same as in 'ProcessManagerFileBase.__init__()'.
            mode: Same as in 'ProcessManagerFileBase.__init__()'.
            hostmsg: Same as in 'ProcessManagerFileBase.__init__()'.
            dirpath: The directory of the backing files of the cpufreq policy sysfs files.
        """

        super().__init__(fobj, path, mode, hostmsg)

        self._dirpath = dirpath

    def _read_sibling_file(self, name: str) -> str:
        """
        Read a sysfs file of the same cpufreq policy.

        Args:
            name: Name of the sysfs file to read.

        Returns:
            The contents of the sysfs file, without the surrounding white space.
        """

        path = self._dirpath / name
        try:
            return path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to read emulated sysfs file '{path}':\n{errmsg}") from err

class ScalingGovernorFileIO(_ValidatedCPUFreqFileIO):
    """
    An opened emulated 'scaling_governor' sysfs file. A write accepts only the available governors.

    Refer to '_ProcessManagerFileBase.ProcessManagerFileBase' docstring for public methods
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

class EPPFileIO(_ValidatedCPUFreqFileIO):
    """
    An opened emulated 'energy_performance_preference' sysfs file. A write accepts only the
    available EPP policies and, with some cpufreq drivers, raw EPP values.

    Refer to '_ProcessManagerFileBase.ProcessManagerFileBase' docstring for public methods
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

class ScalingGovernorEmulFile(_GeneralRWSysfsEmulFile.GeneralRWSysfsEmulFile):
    """
    Emulate the 'scaling_governor' sysfs file of a cpufreq policy.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def _create_fileio(self, fobj: IO, mode: str, hostmsg: str) -> ScalingGovernorFileIO:
        """Refer to '_EmulFileBase.EmulFileBase._create_fileio()'."""
        return ScalingGovernorFileIO(fobj, str(self.path), mode, hostmsg, self.fullpath.parent)

class EPPEmulFile(_GeneralRWSysfsEmulFile.GeneralRWSysfsEmulFile):
    """
    Emulate the 'energy_performance_preference' sysfs file of a cpufreq policy.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def _create_fileio(self, fobj: IO, mode: str, hostmsg: str) -> EPPFileIO:
        """Refer to '_EmulFileBase.EmulFileBase._create_fileio()'."""
        return EPPFileIO(fobj, str(self.path), mode, hostmsg, self.fullpath.parent)
