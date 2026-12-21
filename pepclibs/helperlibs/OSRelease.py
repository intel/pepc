# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@intel.com>

"""
Provide a function for reading the OS identification data from the 'os-release' file.

Public functions overview.

    - 'read_os_release()' - read and parse the 'os-release' file.
"""

from __future__ import annotations

import contextlib
import typing
from pathlib import Path

from pepclibs.helperlibs import Logging
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound

if typing.TYPE_CHECKING:
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def read_os_release(pman: ProcessManagerType, sysroot: str | Path = "/") -> dict[str, str]:
    """
    Read and parse the 'os-release' file, and return its contents as a dictionary.

    Args:
        pman: The process manager object that defines the host to read the 'os-release' file on.
        sysroot: The system root directory to look for the 'os-release' file in.

    Returns:
        The 'os-release' keys and values, for example '{"ID": "fedora", "VERSION_ID": "44"}'.

    Raises:
        ErrorNotFound: No 'os-release' file with OS information exists.
    """

    # The '/etc/os-release' file takes precedence, '/usr/lib/os-release' is the fallback. Unlike
    # os-release(5), which falls back only if '/etc/os-release' does not exist, fall back also if
    # '/etc/os-release' has no data or cannot be read.
    path_strs = ("/etc/os-release", "/usr/lib/os-release")
    paths = [Path(sysroot) / path.lstrip("/") for path in path_strs]
    osinfo: dict[str, str] = {}

    for path in paths:
        with contextlib.suppress(Error), pman.open(path, "r") as fobj:
            for line in fobj:
                line = line.strip()
                if not line:
                    continue
                if line.startswith("#"):
                    continue

                split_line = line.split("=", 1)
                if len(split_line) != 2:
                    _LOG.warning("Unexpected line in '%s'%s:\n%s\nExpected lines have "
                                 "'key=value' format.", path, pman.hostmsg, line)
                    continue

                osinfo[split_line[0]] = split_line[1].strip("\"")
        if osinfo:
            break

    if not osinfo:
        files = "\n".join([str(path) for path in paths])
        raise ErrorNotFound(f"Cannot discover OS information{pman.hostmsg}, these files "
                            f"were checked:\n{files}")

    return osinfo
