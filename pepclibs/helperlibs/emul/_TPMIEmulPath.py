# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'TPMIEmulPath' class to emulate TPMI debugfs 'mem_write' files.

Public classes overview.

    - 'TPMIFObj' - a file object of an emulated TPMI debugfs 'mem_write' file.
    - 'TPMIEmulPath' - an emulated TPMI debugfs 'mem_write' file.
"""

from __future__ import annotations

import re
import typing
from pathlib import Path

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.emul import _EmulFObj, _EmulPath
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from typing import IO

# pylint: disable-next=inherit-non-class
class TPMIFObj(_EmulFObj.EmulFObj[str]):
    """
    A file object of an emulated TPMI debugfs 'mem_write' file. A write updates the 'mem_dump' file
    instead of the 'mem_write' file.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def __init__(self,
                 fobj: IO,
                 path: str,
                 mode: str,
                 hostmsg: str,
                 md_backing_path: Path,
                 mdmap: dict[int, dict[int, int]]):
        """
        Initialize a class instance.

        Args:
            fobj: Same as in 'ProcessManagerFObjBase.__init__()'.
            path: Same as in 'ProcessManagerFObjBase.__init__()'.
            mode: Same as in 'ProcessManagerFObjBase.__init__()'.
            hostmsg: Same as in 'ProcessManagerFObjBase.__init__()'.
            md_backing_path: The backing file of the 'mem_dump' file.
            mdmap: The 'mem_dump' file map, same as 'TPMIEmulPath._mdmap'.
        """

        super().__init__(fobj, path, mode, hostmsg)

        self._md_backing_path = md_backing_path
        self._mdmap = mdmap

    def _update_mem_dump(self, instance: int, offset: int, value_str: str):
        """
        Write a value to the 'mem_dump' file.

        Args:
            instance: The TPMI instance number.
            offset: The offset of the value in the TPMI instance.
            value_str: The value to write, formatted like in the 'mem_dump' file.
        """

        try:
            with open(self._md_backing_path, "r+", encoding="utf-8") as fobj:
                fobj.seek(self._mdmap[instance][offset])
                fobj.write(value_str)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise type(err)(f"Failed to update 'mem_dump' backing file '{self._md_backing_path}':\n"
                            f"{errmsg}") from err

    def write(self, data: str) -> int:
        """
        Write a value to the TPMI memory, formatted as "<instance>,<offset>,<value>".

        Args:
            data: The string to write to the TPMI 'mem_write' debugfs file.

        Returns:
            The number of characters written to the file.
        """

        split = data.split(",")
        if len(split) != 3:
            raise Error(f"Invalid TPMI 'mem_write' file data format '{data}'")

        instance_str, offset_str, value_str = split

        instance = Trivial.str_to_int(instance_str, what="TPMI instance")
        offset = Trivial.str_to_int(offset_str, what=f"TPMI instance {instance_str} offset")
        value = Trivial.str_to_int(value_str, base=16,
                                   what=f"TPMI instance {instance_str}, offset {offset_str} value")

        # The value has to be a 32-bit value.
        if value < 0 or value > 0xffffffff:
            raise Error(f"Bad value for TPMI 'mem_write' file in '{data}': Must be a 32-bit "
                        f"integer")

        # Format a string for the 'mem_dump' file. The value has to be in hex format, without the
        # 0x prefix, and include exactly 8 digits.
        value_str = f"{value:08x}"

        # Translate the exceptions of the update, for example 'KeyError' for an unknown instance or
        # offset, like the exceptions of the backing file.
        self._call("write", self._update_mem_dump, instance, offset, value_str)

        return len(data)

class TPMIEmulPath(_EmulPath.EmulPath):
    """
    An emulated TPMI debugfs 'mem_write' file.

    Writes to TPMI 'mem_write' files follow the format: <instance>,<offset>,<value>. In case of real
    hardware, the writes are consumed by the hardware. Writes update the TPMI memory buffer, and
    become visible via the corresponding 'mem_dump' debugfs file. The 'mem_dump' file contains a
    structured hexdump representing TPMI data for all instances.

    This class keeps the map of the 'mem_dump' file. The file objects of the 'mem_write' file use
    the map to update the 'mem_dump' file on writes.

    Refer to '_EmulPath.EmulPath' docstring for public methods overview.

    Example file path handled by this class:
        /sys/kernel/debug/tpmi-0000:00:03.1/tpmi-id-02/mem_write
    """

    def __init__(self, path: Path, basepath: Path, readonly: bool = False, data: str = ""):
        """
        Initialize a class instance.

        Args:
            path: Path to the file to emulate.
            basepath: Path to the base directory (where the emulated files are stored).
            readonly: Whether the emulated file is read-only.
            data: The initial data to populate the emulated file with.
        """

        super().__init__(path, basepath, readonly=readonly, data=data)

        self._md_backing_path = self._backing_path.parent / "mem_dump"

        # The 'mem_dump' file map (mdmap) is a dictionary that maps TPMI instance and offset values
        # to corresponding offsets within the 'mem_dump' file. Writing "<instance>,<offset>,<value>"
        # to a TPMI 'mem_write' file updates 'mem_dump' file position mdmap[<instance>][<offset>]
        # with <value>.
        self._mdmap: dict[int, dict[int, int]] = {}

    def _do_build_mdmap(self, fobj: IO[str]):
        """
        Build the 'mem_dump' file map (mdmap) from the contents of the provided file object.

        Args:
            fobj: A file object to read memory dump data from.
        """

        mdmap: dict[int, dict[int, int]] = {}
        pos = 0
        instance = -1

        for line in fobj:
            line = line.rstrip()
            line_pos = 0

            # Sample line to match: "TPMI Instance:1 offset:0x40005000".
            match = re.match(r"TPMI Instance:(\d+) offset:(0x[0-9a-f]+)", line)
            if match:
                instance = Trivial.str_to_int(match.group(1), what="instance number")
                mdmap[instance] = {}
            else:
                if instance == -1:
                    raise Error(f"Unexpected line in 'mem_dump' backing file "
                                f"'{self._md_backing_path}' before any instance is defined:\n"
                                f"{line}")

                # Matches two different line formats:
                #   " 00000020: 013afd40 00004000 2244aacc deadbeef" and
                #   "[00000020] 013afd40 00004000 2244aacc deadbeef".
                # Some older kernels have the second format in place.
                match = re.match(r"^( |\[)([0-9a-f]+)(:|\]) (.*)$", line)
                if match:
                    offs = Trivial.str_to_int(match.group(2), base=16, what="TPMI offset")
                    regvals = Trivial.split_csv_line(match.group(4), sep=" ")
                    line_pos += 3 + len(match.group(2))
                    for regval in regvals:
                        # Sanity-check register values and drop them.
                        Trivial.str_to_int(regval, base=16, what="TPMI value")
                        mdmap[instance][offs] = pos + line_pos
                        line_pos += 9
                        offs += 4
                else:
                    raise Error(f"Unexpected line in 'mem_dump' backing file "
                                f"'{self._md_backing_path}':\n{line}")

            pos += len(line) + 1

        self._mdmap = mdmap

    def _build_mdmap(self):
        """Build the 'mem_dump' file map (mdmap) from the 'mem_dump' file contents."""

        try:
            with open(self._md_backing_path, "r", encoding="utf-8") as fobj:
                self._do_build_mdmap(fobj)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to build 'mem_dump' file map from backing file "
                        f"'{self._md_backing_path}':\n{errmsg}") from err

    def _create_fobj(self, backing_fobj: IO, mode: str, hostmsg: str) -> TPMIFObj:
        """Refer to '_EmulPath.EmulPath._create_fobj()'."""

        if not self._md_backing_path.exists():
            raise Error(f"No 'mem_dump' backing file found at '{self._md_backing_path}'")

        if not self._mdmap:
            self._build_mdmap()

        return TPMIFObj(backing_fobj, str(self._path), mode, hostmsg, self._md_backing_path,
                        self._mdmap)
