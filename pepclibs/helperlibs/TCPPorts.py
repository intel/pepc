# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Find the TCP ports in use on a host.

Public functions overview.

    - 'list_listening()' - return the listening TCP ports and the processes listening on them.
    - 'list_established()' - return the local TCP ports of the established connections.
    - 'find_free_port()' - return the first unused TCP port in a range.

Public constants overview.

    - 'MAX_PORT' - the largest TCP port number.
"""

from __future__ import annotations

import re
import typing

from pepclibs.helperlibs import ProcessManager
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from collections.abc import Set as AbstractSet
    from typing import Final

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

# The largest TCP port number.
MAX_PORT: Final = 65535

def _split_local_addr(line: str) -> tuple[str, int] | None:
    """
    Split the local address of an 'ss' output line into the address and the port.

    Args:
        line: The 'ss' output line.

    Returns:
        The address and the port, or 'None' if the line has no address with a port.
    """

    # The first field with a port is the local address, the peer address may end with '*'.
    for field in line.split():
        mobj = re.fullmatch(r"(.*):(\d+)", field)
        if mobj:
            return mobj.group(1), int(mobj.group(2))
    return None

def list_listening(pman: ProcessManagerType | None = None) -> dict[int, list[tuple[str, int]]]:
    """
    Return the listening TCP ports and the processes listening on them.

    Args:
        pman: The process manager object for the host to check. Use the local host by default.

    Returns:
        A dictionary mapping the port to the list of the listening process names and PIDs. The
        list is empty if 'ss' does not show the processes.

    Notes:
        - 'ss' shows the processes of other users only to the superuser.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        stdout, _ = wpman.run_verify_join("ss -Hltnp")

    listening: dict[int, list[tuple[str, int]]] = {}
    for line in stdout.splitlines():
        local = _split_local_addr(line)
        if not local:
            continue

        users = listening.setdefault(local[1], [])

        # The 'users:(("<name>",pid=<PID>,fd=<FD>))' column.
        for name, pid_str in re.findall(r'\("([^"]*)",pid=(\d+)', line):
            users.append((name, int(pid_str)))

    return listening

def list_established(address: str = "", pman: ProcessManagerType | None = None) -> set[int]:
    """
    Return the local TCP ports of the established connections.

    Args:
        address: Return only the ports of this local address, such as '127.0.0.1' or '[::1]'. By
                 default, return the ports of all local addresses.
        pman: The process manager object for the host to check. Use the local host by default.

    Returns:
        The local ports.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        stdout, _ = wpman.run_verify_join("ss -Htn state established")

    ports: set[int] = set()
    for line in stdout.splitlines():
        local = _split_local_addr(line)
        if local and (not address or local[0] == address):
            ports.add(local[1])
    return ports

def find_free_port(start: int,
                   excluded: AbstractSet[int] = frozenset(),
                   end: int = MAX_PORT,
                   pman: ProcessManagerType | None = None) -> int:
    """
    Return the first TCP port in an inclusive range that no process listens on.

    Args:
        start: The first port to try.
        excluded: Ports to skip.
        end: The last port to try.
        pman: The process manager object for the host to check. Use the local host by default.

    Returns:
        The port.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        listening = list_listening(pman=wpman)
        for port in range(start, end + 1):
            if port not in listening and port not in excluded:
                return port
        raise Error(f"No free TCP port from {start} to {end}{wpman.hostmsg}")
