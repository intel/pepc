# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide helpers for creating a process manager object for a local or remote host.

The process manager abstracts running commands and performing file I/O operations uniformly on both
local and remote hosts.

Public functions overview.

    - 'get_pman()' - create a process manager object for a local or remote host.
    - 'pman_or_local()' - return the given process manager or a new local process manager.

Public types overview.

    - 'ProcessManagerType' - the type of process manager objects.
    - 'ProcessType' - the type of process objects.
    - 'DetachedProcessType' - the type of detached process objects.
    - 'ProcWaitResultType' - the type of the 'run()' and 'wait()' method results.
    - 'LsdirTypedDict' - the type of directory entries yielded by 'lsdir()'.
    - 'LsdirSortbyType' - the type of the 'sort_by' argument of 'lsdir()'.

Public constants overview.

    - 'DEFAULT_RSYNC_OPTS' - the default options for the 'rsync' command.
"""

from __future__ import annotations

import contextlib
import typing
from pathlib import Path

from pepclibs.helperlibs import (
    EmulProcessManager,
    LocalProcessManager,
    Logging,
    SSHProcessManager,
    _ProcessManagerBase,
    _ProcessManagerTypes,
)

if typing.TYPE_CHECKING:
    from typing import Final, cast

    from pepclibs.helperlibs._ProcessManagerTypes import (
        DetachedProcessProtocol,
        LsdirSortbyType,
        LsdirTypedDict,
        ProcessManagerProtocol,
        ProcessProtocol,
    )

    ProcessManagerType = ProcessManagerProtocol
    ProcessType = ProcessProtocol
    DetachedProcessType = DetachedProcessProtocol

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# Re-exported for users of this module.
DEFAULT_RSYNC_OPTS: Final = _ProcessManagerBase.DEFAULT_RSYNC_OPTS
ProcWaitResultType = _ProcessManagerTypes.ProcWaitResultType

def get_pman(hostname: str,
             username: str = "",
             privkeypath: str | Path = "",
             connection_timeout: float = -1,
             keepalive: int = -1,
             default_timeout: float = _ProcessManagerBase.TIMEOUT) -> ProcessManagerType:
    """
    Create and return a process manager object for the specified host.

    Determine the appropriate process manager to use based on the 'hostname' argument and return an
    instance of the corresponding process manager class. The following cases are handled:

    1. If 'hostname' is "localhost":
        - If 'username' is empty, return a 'LocalProcessManager' object for efficient
          management of local processes.
        - If 'username' is not empty, return an 'SSHProcessManager' object that connects
          to the local host over SSH. This is less efficient but useful for debugging.
    2. If 'hostname' starts with "emulation":
        - Return an 'EmulProcessManager' object, which is used for testing purposes.
    3. For all other cases:
        - Return an 'SSHProcessManager' object that connects to the specified host
          over SSH and manages processes on the remote host.

    Args:
        hostname: The host name to create a process manager object for.
        username: The user name for logging into the host over SSH. Only used for
                  'SSHProcessManager'.
        privkeypath: Path to the SSH private key for authentication. Only used for
                     'SSHProcessManager'.
        connection_timeout: The SSH connection timeout in seconds. Only used for
                            'SSHProcessManager'.
        keepalive: The SSH keepalive interval in seconds. Only used for 'SSHProcessManager'.
        default_timeout: The timeout in seconds for commands that run without an explicit
                         timeout. Not used for 'EmulProcessManager', which does not run commands.

    Returns:
        An instance of the appropriate process manager class.

    Examples:
        1.  with get_pman(hostname) as pman:
                pman.run_verify(command)

        2.  pman = get_pman(hostname)
            try:
                pman.run_verify(command)
            finally:
                pman.close()
    """

    if hostname == "localhost" and not username:
        return LocalProcessManager.LocalProcessManager(default_timeout=default_timeout)
    if hostname.startswith("emulation"):
        return EmulProcessManager.EmulProcessManager(hostname=hostname)
    return SSHProcessManager.SSHProcessManager(hostname, username=username,
                                               privkeypath=privkeypath,
                                               connection_timeout=connection_timeout,
                                               keepalive=keepalive, default_timeout=default_timeout)

def pman_or_local(pman: ProcessManagerType | None) -> ProcessManagerType:
    """
    Return the provided process manager or a new 'LocalProcessManager' instance.

    Use it in methods that accept a 'pman=None' argument and use 'pman' in a 'with' statement. If
    'pman' is 'None', create and return a new 'LocalProcessManager' instance, which the 'with'
    statement closes. Otherwise, return 'pman' wrapped in a context manager that does not call
    '__exit__()', so the caller remains responsible for closing it.

    Args:
        pman: The process manager object to use. If 'None', a new 'LocalProcessManager' instance
              will be created.

    Returns:
        The provided process manager object if it is not 'None', otherwise a new instance of
        'LocalProcessManager', wrapped into a "nullcontext" context manager.
    """

    if pman:
        if typing.TYPE_CHECKING:
            return cast(ProcessManagerType, contextlib.nullcontext(enter_result=pman))
        return contextlib.nullcontext(enter_result=pman)

    return LocalProcessManager.LocalProcessManager()
