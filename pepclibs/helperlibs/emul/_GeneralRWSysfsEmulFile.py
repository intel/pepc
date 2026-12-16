# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide the 'SysfsFileIO' class for emulating general sysfs read-write files.

The specific feature of these files is that writes always start at offset 0, as opposed to starting
from the current file offset.

Public classes overview.

    - 'SysfsFileIO' - an opened emulated sysfs file.
"""

from __future__ import annotations

from pepclibs.helperlibs.emul import _EmulFileIO


# pylint: disable-next=inherit-non-class
class SysfsFileIO(_EmulFileIO.EmulFileIO[str]):
    """
    An opened emulated sysfs file. A write replaces the file contents, like in sysfs.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def write(self, data: str) -> int:
        """
        Replace the file contents with 'data'.

        Args:
            data: The string to write to the sysfs file.

        Returns:
            The number of characters written to the file.
        """

        self.truncate(len(data))
        self.seek(0)
        return super().write(data)
