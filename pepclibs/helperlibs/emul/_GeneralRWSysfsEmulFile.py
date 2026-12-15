# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide the 'GeneralRWSysfsEmulFile' class for emulating general sysfs read-write files.

The specific feature of these files is that writes always start at offset 0, as opposed to starting
from the current file offset.

Public classes overview.

    - 'SysfsFileIO' - an opened emulated sysfs file.
    - 'GeneralRWSysfsEmulFile' - an emulated general sysfs read-write file.
"""

from __future__ import annotations

import typing

from pepclibs.helperlibs.emul import _EmulFileBase, _EmulFileIO

if typing.TYPE_CHECKING:
    from typing import IO

# pylint: disable-next=inherit-non-class
class SysfsFileIO(_EmulFileIO.EmulFileIO[str]):
    """
    An opened emulated sysfs file. A write replaces the file contents, like in sysfs.

    Refer to '_ProcessManagerFileBase.ProcessManagerFileBase' docstring for public methods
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

class GeneralRWSysfsEmulFile(_EmulFileBase.EmulFileBase):
    """
    Emulate a general sysfs read-write file.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def _create_fileio(self, fobj: IO, mode: str, hostmsg: str) -> SysfsFileIO:
        """Refer to '_EmulFileBase.EmulFileBase._create_fileio()'."""
        return SysfsFileIO(fobj, str(self.path), mode, hostmsg)
