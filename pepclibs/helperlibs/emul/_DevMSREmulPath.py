# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>

"""
Provide 'DevMSREmulPath' class, which emulates '/dev/cpu/*/msr' character device files for reading
and writing CPU Model Specific Registers (MSRs).

Public classes overview.

    - 'DevMSRFObj' - a file object of an emulated '/dev/cpu/*/msr' character device file.
    - 'DevMSREmulPath' - an emulated '/dev/cpu/*/msr' character device file.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs.helperlibs.emul import _EmulFObj, _EmulPath
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from typing import IO

# pylint: disable-next=inherit-non-class
class DevMSRFObj(_EmulFObj.EmulFObj[bytes]):
    """
    A file object of an emulated '/dev/cpu/*/msr' character device file. The file position is the
    MSR address, and reading or writing an MSR that the emulation data does not have fails.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def __init__(self, fobj: IO, path: str, mode: str, hostmsg: str, addrs: frozenset[int]):
        """
        Initialize a class instance.

        Args:
            fobj: Same as in 'ProcessManagerFObjBase.__init__()'.
            path: Same as in 'ProcessManagerFObjBase.__init__()'.
            mode: Same as in 'ProcessManagerFObjBase.__init__()'.
            hostmsg: Same as in 'ProcessManagerFObjBase.__init__()'.
            addrs: The addresses of the MSRs that the emulation data has.
        """

        super().__init__(fobj, path, mode, hostmsg)

        self._addrs = addrs

    def seek(self, offset: int, whence: int = 0) -> int:
        """
        Seek to an MSR, mimicking '/dev/cpu/*/msr' seek behavior.

        Args:
            offset: The MSR address to seek to.
            whence: Defines the reference point for the offset. Same as in the standard file
                    'seek()' method.

        Returns:
            The new absolute position in the backing file.
        """

        return super().seek(offset * 8, whence)

    def _check_addr(self, operation: str):
        """
        Check that the emulation data has the MSR at the current file position. Raise an error
        otherwise, like '/dev/cpu/*/msr' fails with EIO for an MSR that the CPU does not have.

        Args:
            operation: The name of the operation for the error message, such as "read".
        """

        pos = self.tell()
        if pos % 8 or pos // 8 not in self._addrs:
            raise Error(f"Cannot {operation} MSR '{pos // 8:#x}': The emulation data does not "
                        f"have this MSR")

    def read(self, size: int = -1) -> bytes:
        """
        Read the MSR value at the current file position.

        Args:
            size: Number of bytes to read. Same as in the standard file 'read()' method.

        Returns:
            The bytes read from the file.
        """

        self._check_addr("read")
        return super().read(size)

    def write(self, data: bytes) -> int: # type: ignore[override]
        """
        Write an MSR value at the current file position.

        Args:
            data: The bytes to write.

        Returns:
            The number of bytes written.
        """

        self._check_addr("write")
        return super().write(data)

class DevMSREmulPath(_EmulPath.EmulPath):
    """
    An emulated '/dev/cpu/*/msr' character device file, for reading and writing CPU Model Specific
    Registers (MSRs).

    The backing file is a sparse file with the MSR values from the emulation data. This class keeps
    the set of MSR addresses that the emulation data has, and the file objects use it to fail on
    other MSRs.

    Refer to '_EmulPath.EmulPath' docstring for public methods overview.
    """

    def __init__(self,
                 path: Path,
                 basepath: Path,
                 readonly: bool = False,
                 data: dict[int, bytes] | None = None):
        """
        Initialize a class instance.

        Args:
            path: Path to the file to emulate.
            basepath: Path to the base directory (where the emulated files are stored).
            readonly: Whether the emulated file is read-only.
            data: The initial data to populate the emulated file with. A dictionary mapping MSR
                  addresses to their byte values.
        """

        super().__init__(path, basepath, readonly=readonly)

        assert data is not None
        self._addrs = frozenset(data)
        self._populate_sparse_file(data)

    def _populate_sparse_file(self, data: dict[int, bytes]):
        """
        Create a sparse file representing the MSR device node and populate it with data.

        Args:
            data: A dictionary mapping MSR addresses to their values.
        """

        try:
            if not self._backing_path.parent.exists():
                self._backing_path.parent.mkdir(parents=True)

            with open(self._backing_path, "wb") as fobj:
                for addr, value in data.items():
                    fobj.seek(addr * 8)
                    fobj.write(value)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to prepare MSR backing file '{self._backing_path}':\n"
                        f"{errmsg}") from err

    def _create_fobj(self, backing_fobj: IO, mode: str, hostmsg: str) -> DevMSRFObj:
        """Refer to '_EmulPath.EmulPath._create_fobj()'."""
        return DevMSRFObj(backing_fobj, str(self._path), mode, hostmsg, self._addrs)
