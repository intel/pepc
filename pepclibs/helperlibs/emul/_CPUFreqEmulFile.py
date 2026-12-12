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

    - 'ScalingGovernorEmulFile' - an emulated 'scaling_governor' sysfs file.
    - 'EPPEmulFile' - an emulated 'energy_performance_preference' sysfs file.
"""

from __future__ import annotations

import types
import typing

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.emul import _GeneralRWSysfsEmulFile
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import IO, Callable, Final

# The cpufreq drivers that accept raw EPP values in addition to the EPP policy names.
_RAW_EPP_DRIVERS: Final = frozenset(("intel_pstate", "intel_cpufreq"))

def _read_sibling_file(self: IO[str], name: str) -> str:
    """
    Read a sysfs file from the directory of an emulated cpufreq policy sysfs file.

    Args:
        self: The file object of the emulated cpufreq policy sysfs file.
        name: Name of the sysfs file to read.

    Returns:
        The contents of the sysfs file, without the surrounding white space.
    """

    dirpath: Path = getattr(self, "__dirpath")
    path = dirpath / name

    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to read emulated sysfs file '{path}':\n{errmsg}") from err

def _scaling_governor_emul_file_write(self: IO[str], data: str) -> int:
    """
    Write a governor name to an emulated 'scaling_governor' sysfs file.

    Args:
        self: The file object of the emulated 'scaling_governor' sysfs file.
        data: The governor name to write.

    Returns:
        The number of characters written to the file.

    Raises:
        ErrorNotSupported: The governor is not in 'scaling_available_governors'.
    """

    value = data.strip()
    governors = _read_sibling_file(self, "scaling_available_governors").split()

    if value not in governors:
        raise ErrorNotSupported(f"Unsupported governor '{value}', available governors: "
                                f"{', '.join(governors)}")

    orig_write: Callable[[str], int] = getattr(self, "__sysfs_write")
    return orig_write(data)

def _epp_emul_file_write(self: IO[str], data: str) -> int:
    """
    Write an EPP policy name or a raw EPP value to an emulated 'energy_performance_preference'
    sysfs file.

    Args:
        self: The file object of the emulated 'energy_performance_preference' sysfs file.
        data: The EPP policy name or the raw EPP value to write.

    Returns:
        The number of characters written to the file.

    Raises:
        ErrorNotSupported: The value is not in 'energy_performance_available_preferences', and the
                           cpufreq driver does not accept raw EPP values or the value is not an
                           integer.
        ErrorOutOfRange: The value is a raw EPP value outside the 0-255 range.
    """

    value = data.strip()
    policies = _read_sibling_file(self, "energy_performance_available_preferences").split()

    if value not in policies:
        driver = _read_sibling_file(self, "scaling_driver")
        if driver not in _RAW_EPP_DRIVERS or not Trivial.is_int(value):
            raise ErrorNotSupported(f"Unsupported EPP value '{value}' with the '{driver}' "
                                    f"driver, available EPP policies: {', '.join(policies)}")

        Trivial.str_to_int_in_range(value, 0, 255, what="EPP value")

    orig_write: Callable[[str], int] = getattr(self, "__sysfs_write")
    return orig_write(data)

class _ValidatedCPUFreqEmulFile(_GeneralRWSysfsEmulFile.GeneralRWSysfsEmulFile):
    """
    The base class for emulated cpufreq policy sysfs files that validate the written value.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def _open_validated(self,
                        mode: str,
                        write_func: Callable[[IO[str], str], int]) -> IO[str]:
        """
        Open the emulated sysfs file and patch its 'write()' method.

        Args:
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function.
            write_func: The function that validates the written value and writes it.

        Returns:
            An emulated file object with a patched 'write()' method.
        """

        fobj = super().open(mode)

        # Save the 'write()' method of the general sysfs file and set up the new 'write()' method
        # by monkey-patching the file object.
        setattr(fobj, "__dirpath", self.fullpath.parent)
        setattr(fobj, "__sysfs_write", fobj.write)
        setattr(fobj, "write", types.MethodType(write_func, fobj))  # noqa: B010

        return fobj

class ScalingGovernorEmulFile(_ValidatedCPUFreqEmulFile):
    """
    Emulate the 'scaling_governor' sysfs file of a cpufreq policy.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def open(self, mode: str) -> IO[str]:
        """Refer to '_EmulFileBase.EmulFileBase.open()'."""

        return self._open_validated(mode, _scaling_governor_emul_file_write)

class EPPEmulFile(_ValidatedCPUFreqEmulFile):
    """
    Emulate the 'energy_performance_preference' sysfs file of a cpufreq policy.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def open(self, mode: str) -> IO[str]:
        """Refer to '_EmulFileBase.EmulFileBase.open()'."""

        return self._open_validated(mode, _epp_emul_file_write)
