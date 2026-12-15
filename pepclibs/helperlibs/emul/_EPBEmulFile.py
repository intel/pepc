# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide 'EPBEmulFile' class to emulate EPB sysfs files, for example
'/sys/devices/system/cpu/cpu10/power/energy_perf_bias'.

Public classes overview.

    - 'EPBFileIO' - an opened emulated EPB sysfs file.
    - 'EPBEmulFile' - an emulated EPB sysfs file.
"""

from __future__ import annotations

import typing
from types import MappingProxyType

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.emul import _EmulFileBase, _GeneralRWSysfsEmulFile

if typing.TYPE_CHECKING:
    from typing import IO, Final

# Dictionary mapping EPB policy names to their corresponding EPB values.
_EPB_POLICIES: Final = MappingProxyType({
    "performance": 0,
    "balance-performance": 4,
    "normal": 6,
    "balance-power": 8,
    "power": 15,
})

class EPBFileIO(_GeneralRWSysfsEmulFile.SysfsFileIO):
    """
    An opened emulated EPB sysfs file. A write accepts an EPB value or an EPB policy name.

    Refer to '_ProcessManagerFileBase.ProcessManagerFileBase' docstring for public methods
    overview.
    """

    def write(self, data: str) -> int:
        """
        Write an EPB value or an EPB policy name to the EPB sysfs file.

        Args:
            data: The integer EPB value or the EPB policy name to write.

        Returns:
            The number of characters written to the file.

        Raises:
            ErrorBadFormat: The value is neither an integer nor an EPB policy name.
            ErrorOutOfRange: The value is an integer outside the 0-15 range.
        """

        value = data.strip()
        if value in _EPB_POLICIES:
            data = f"{_EPB_POLICIES[value]}\n"
        else:
            # Like the kernel, accept only the EPB values 0-15.
            Trivial.str_to_int_in_range(value, 0, 15, what="EPB value")

        return super().write(data)

class EPBEmulFile(_EmulFileBase.EmulFileBase):
    """
    Emulate EPB sysfs files, for example '/sys/devices/system/cpu/cpu10/power/energy_perf_bias'.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def _create_fileio(self, fobj: IO, mode: str, hostmsg: str) -> EPBFileIO:
        """Refer to '_EmulFileBase.EmulFileBase._create_fileio()'."""
        return EPBFileIO(fobj, str(self.path), mode, hostmsg)
