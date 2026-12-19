# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide miscellaneous helper functions for file system operations.

Public functions overview.

    - 'get_mount_points()' - yield mount point information from '/proc/mounts'.
    - 'mount_debugfs()' - mount debugfs, unless it is already mounted.
    - 'wait_for_a_file()' - wait for a file or directory to appear.
    - 'realpath()' - resolve all symlinks in a local path, without failing on a symlink loop.

Public types overview.

    - 'MountInfoTypedDict' - mount point information yielded by 'get_mount_points()'.

Public constants overview.

    - 'DEBUGFS_MOUNT_POINT' - the default debugfs mount point.
"""

from __future__ import annotations

import os
import re
import shlex
import time
import typing
from pathlib import Path

from pepclibs.helperlibs import Human, Logging, ProcessManager
from pepclibs.helperlibs.Exceptions import Error, ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Final, TypedDict

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    class MountInfoTypedDict(TypedDict, total=False):
        """
        Typed dictionary for mount point information.

        Attributes:
            device: Name of the mounted device.
            mntpoint: Mount point path.
            fstype: File-system type.
            options: List of mount options.
        """

        device: str
        mntpoint: str
        fstype: str
        options: list[str]

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# The debugfs mount point path.
DEBUGFS_MOUNT_POINT: Final = Path("/sys/kernel/debug")

def _unescape_mounts_field(field: str) -> str:
    """
    Decode the octal escapes in a '/proc/mounts' field.

    Args:
        field: The field to decode.

    Returns:
        The decoded field.

    Examples:
        >>> _unescape_mounts_field("/mnt/my\\040disk")
        "/mnt/my disk"
    """

    # Linux escapes special characters, such as space and backslash, as a backslash followed by 3
    # octal digits.
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), field)

def get_mount_points(pman: ProcessManagerType | None = None) -> \
                                                        Generator[MountInfoTypedDict, None, None]:
    """
    Parse and yield mount points information from '/proc/mounts' on a local or remote host.

    Args:
        pman: The process manager object for the host to read '/proc/mounts' from. If not provided,
              the local host is used.

    Yields:
        Instances of 'MountInfoTypedDict' for each mount point found in '/proc/mounts'.

    Raises:
        ErrorNotFound: '/proc/mounts' does not exist on the host.
    """

    mounts_file = Path("/proc/mounts")

    with ProcessManager.pman_or_local(pman) as wpman, wpman.open(mounts_file, "r") as fobj:
        try:
            contents: str = fobj.read()
        except Error as err:
            raise err.wrap(f"Failed to read '{mounts_file}'{wpman.hostmsg}") from err

    for line in contents.splitlines():
        if not line:
            continue

        device, mntpoint, fstype, options, _ = line.split(maxsplit=4)

        mntinfo: MountInfoTypedDict = {}
        mntinfo["device"] = _unescape_mounts_field(device)
        mntinfo["mntpoint"] = _unescape_mounts_field(mntpoint)
        mntinfo["fstype"] = _unescape_mounts_field(fstype)
        mntinfo["options"] = [_unescape_mounts_field(opt) for opt in options.split(",")]
        yield mntinfo

def mount_debugfs(mnt: Path | str = "",
                  pman: ProcessManagerType | None = None,
                  su: bool = False) -> tuple[Path, bool]:
    """
    Mount the debugfs file system at the specified mount point.

    Args:
        mnt: The mount point path. Use 'DEBUGFS_MOUNT_POINT' if empty.
        pman: The process manager object specifying the host to mount debugfs on. If not provided,
              the local host is used.
        su: Run 'mount' with superuser privileges.

    Returns:
        A tuple containing:
            - The mount point path.
            - True if debugfs was mounted by this function, False if it was already mounted.

    Raises:
        ErrorNotFound: The mount point directory does not exist on the host.
        ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and 'sudo' cannot be
                               used without a password, or the kernel refused the mount, for
                               example in a container without the 'CAP_SYS_ADMIN' capability.

    Notes:
        - If debugfs is already mounted at the specified mount point, do not remount it.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        if not mnt:
            mount_point = DEBUGFS_MOUNT_POINT
        else:
            try:
                mount_point = wpman.abspath(mnt)
            except Error as err:
                raise err.wrap(f"Failed to resolve path '{mnt}'{wpman.hostmsg}") from err

        for mntinfo in get_mount_points(pman=wpman):
            if mntinfo["fstype"] == "debugfs" and Path(mntinfo["mntpoint"]) == mount_point:
                # Already mounted.
                return mount_point, False

        # The error check below matches English 'mount' messages, so force the C locale.
        cmd = f"mount -t debugfs none {shlex.quote(str(mount_point))}"
        stdout, stderr, exitcode = wpman.run(cmd, env={"LC_ALL": "C"}, su=su)
        if exitcode == 0:
            return mount_point, True

        msg = wpman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode)

        # The 'mount' tool says "must be superuser" for a non-root user, and "permission denied"
        # when the kernel refuses the mount.
        errmsg = stderr.lower()
        if "permission denied" in errmsg or "must be superuser" in errmsg:
            raise ErrorPermissionDenied(msg)
        raise Error(msg)

def wait_for_a_file(path: Path,
                    interval: int = 1,
                    timeout: float = 60,
                    pman: ProcessManagerType | None = None) -> None:
    """
    Wait for a file or directory to be created within a specified timeout.

    Args:
        path: Path to the file or directory to wait for.
        interval: Number of seconds to wait between polling attempts.
        timeout: Maximum number of seconds to wait before raising an exception.
        pman: The process manager object specifying the host where 'path' resides. If not provided,
               the local host is used.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        start_time = time.monotonic()
        while time.monotonic() - start_time < timeout:
            if wpman.exists(path):
                return
            time.sleep(interval)

        timeout_str = Human.duration(timeout)
        raise Error(f"File '{path}' did not appear{wpman.hostmsg} within '{timeout_str}'")

def realpath(path: str | Path) -> Path:
    """
    Return the absolute local path with all symlinks resolved.

    Use it instead of 'Path.resolve()', which raises 'RuntimeError' on a symlink loop before
    Python 3.13, so callers that expect 'Error' exceptions would get a 'RuntimeError'.

    Args:
        path: The path to resolve.

    Returns:
        The resolved path. For a symlink loop, the path resolved up to the loop.

    Notes:
        - Do not raise an exception on a symlink loop or a missing path.
    """

    # Switch to 'Path.resolve()' when the minimum Python version is 3.13.
    return Path(os.path.realpath(path))
