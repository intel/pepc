# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide 'CPUOnlineEmulFile' class to emulate CPU online state files ('/proc/cpuinfo' and
'/sys/devices/system/cpu/online').

Public classes overview.

    - 'CPUOnlineEmulFile' - an emulated file with contents that depend on CPU online state.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.emul import _EmulFileBase
from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat

if typing.TYPE_CHECKING:
    from typing import Any

    from pepclibs.helperlibs.emul import _EmulFileIO

def _get_online_cpus(basepath: Path) -> list[int]:
    """
    Scan per-CPU online files under the base directory and return a list of online CPU numbers.

    Args:
        basepath: The base directory where per-CPU online files are located.

    Returns:
        A sorted list of online CPU numbers.
    """

    cpuonline_dir = basepath / "sys" / "devices" / "system" / "cpu"

    online_cpus: list[int] = []
    for dirname in cpuonline_dir.iterdir():
        # Only process directories matching the "cpu\d+" pattern.
        if not dirname.name.startswith("cpu"):
            continue
        try:
            cpu = Trivial.str_to_int(dirname.name[3:])
        except ErrorBadFormat:
            continue

        try:
            with open(dirname / "online", "r", encoding="utf-8") as fobj:
                data = fobj.read().strip()
        except FileNotFoundError:
            # Like in Linux, a CPU without the "online" file cannot go offline, so it is online.
            # For example, CPU 0 usually has no "online" file.
            online_cpus.append(cpu)
            continue
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to read '{dirname / 'online'}':\n{errmsg}") from err

        if data == "1":
            online_cpus.append(cpu)

    return sorted(online_cpus)

class CPUOnlineEmulFile(_EmulFileBase.EmulFileBase):
    """
    Emulate files containing per-CPU information, such as '/proc/cpuinfo' and
    '/sys/devices/system/cpu/online' file. The problem with these files is that when a CPU goes
    online or offline, the contents of these files change.

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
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

        # The '/proc/cpuinfo' consists of blocks of text, one block per CPU. Store these blocks in a
        # dictionary keyed by CPU number in order to quickly generate the contents of the emulated
        # '/proc/cpuinfo' file based on which CPUs are online.
        self._proc_cpuinfo_blocks: dict[int, str] = {}

        if path == Path("/proc/cpuinfo"):
            self._init_proc_cpuinfo_blocks(data)

    def _init_proc_cpuinfo_blocks(self, data: str):
        """
        Parse the contents of the '/proc/cpuinfo' file and store the blocks for online and offline
        CPUs. The end goal is to be able to quickly generate the contents of the emulated
        '/proc/cpuinfo' file based on which CPUs are online.

        This method assumes that initially all CPUs are online.
        """

        for block in data.strip().split("\n\n"):
            for line in block.split("\n"):
                if not line.startswith("processor"):
                    continue
                cpu = Trivial.str_to_int(line.split(":", 1)[1].strip())
                self._proc_cpuinfo_blocks[cpu] = block
                break

    def _get_contents(self) -> str:
        """
        Return the contents of the emulated file for the current CPU online state.

        Returns:
            The '/proc/cpuinfo' blocks of the online CPUs, or the online CPU numbers as a range,
            such as "0-1,3", for the global CPU online file.
        """

        online_cpus = _get_online_cpus(self.basepath)

        if self.path == Path("/proc/cpuinfo"):
            return "\n\n".join(self._proc_cpuinfo_blocks[cpu] for cpu in online_cpus)

        return Trivial.rangify(online_cpus)

    def open(self, mode: str, hostmsg: str) -> _EmulFileIO.EmulFileIO[Any]:
        """
        Open the emulated file. Generate the contents for the current CPU online state first, so
        that all read methods of the file object, such as 'read()' and 'readline()', return them.

        Args:
            mode: Same as in 'EmulFileBase.open()'.
            hostmsg: Same as in 'EmulFileBase.open()'.

        Returns:
            The opened emulated file object.
        """

        contents = self._get_contents()

        try:
            with self._open("w") as fobj:
                fobj.write(contents)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to update emulated file '{self.fullpath}':\n{errmsg}") from err

        return super().open(mode, hostmsg)
