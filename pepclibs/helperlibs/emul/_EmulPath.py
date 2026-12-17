# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide 'EmulPath', an emulated file.

An emulated file has three parts. The diagram shows them for an EPB sysfs file.

    Emulated host                              Real host, base directory
    -------------                              -------------------------
    EmulPath, one per file                     Backing file
    +--------------------------------------+   +------------------------------------------+
    | _path: /sys/.../energy_perf_bias     |   | <basedir>/sys/.../energy_perf_bias       |
    | _readonly: False                     |   | Holds the contents, for example "6".     |
    | _backing_path: the backing file      |-->|                                          |
    | _fobj_cls: EPBFObj                   |   +------------------------------------------+
    +--------------------------------------+                         ^
        |                                                            |
        | Each 'open()' returns a new file object.                   |
        v                                                            |
    +--------------------------------------+                         |
    | EPBFObj, mode "r", position 0        |-------------------------+
    +--------------------------------------+   Reads and writes go to the backing file, with
    | EPBFObj, mode "w", position 2        |   the kernel behavior on top, for example
    +--------------------------------------+   'write("power")' stores "15".

In kernel terms, the emulated file is the inode, the file object is the 'struct file', and the
backing file is the storage behind the inode.

Public classes overview.

    - 'EmulPath' - an emulated file, open or not.

Terminology:
    - Emulated file: A file of the emulated host, such as a sysfs file, open or not. 'EmulPath'
      objects represent emulated files, one per file, and exist as long as the emulated host.
    - Backing file: The real file in the base directory that holds the contents of an emulated
      file. Users of the emulated host do not see it.
    - File object: The object that one 'open()' of an emulated file returns, an '_EmulFObj.EmulFObj'
      object, with its own mode and position. Not "emulated file object", which reads as the
      'EmulPath' object.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs.helperlibs.emul import _EmulFObj
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound, ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from typing import IO, Any

class EmulPath:
    """
    An emulated file, open or not. By default, the emulated file is a regular read-only or
    read-write file of the emulated host.

    An object of this class is not a file object. It holds the path, whether the file is read-only,
    and the backing file. 'open()' opens the backing file and returns a new file object of the
    'fobj_cls' class, which models the kernel behavior of the file. Subclasses model files that keep
    state across 'open()' calls.

    Public methods overview.

    - 'open()' - open the emulated file and return a new file object.
    """

    def __init__(self,
                 path: str,
                 basepath: Path,
                 readonly: bool = False,
                 data: str = "",
                 fobj_cls: type[_EmulFObj.EmulFObj[Any]] = _EmulFObj.EmulFObj):
        """
        Initialize a class instance.

        Args:
            path: Path to the file to emulate.
            basepath: The base directory of the backing files.
            readonly: Whether the emulated file is read-only.
            data: The initial data to populate the emulated file with.
            fobj_cls: The class of the file objects.

        Notes:
            - Create the backing file and its missing parent directories.
        """

        self._path = path
        self._basepath = basepath
        self._readonly = readonly
        self._fobj_cls = fobj_cls

        # Note about 'lstrip()': 'self._path' is usually an absolute path starting with '/', and
        # joining it directly with 'self._basepath' would ignore the base path. For example,
        # Path("/tmp") / "/sys" results in "/sys" instead of "/tmp/sys". Removing the leading '/'
        # ensures the backing file is placed under the base path.
        self._backing_path = self._basepath / self._path.lstrip("/")

        # Try creating the backing file first, and create the parent directory only if it is
        # missing. The directory usually exists, and this saves a 'mkdir()' call.
        try:
            fobj = self._open("w")
        except ErrorNotFound:
            try:
                self._backing_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as err:
                errmsg = Error(str(err)).indent(2)
                raise Error(f"Failed to create directory '{self._backing_path.parent}':\n"
                            f"{errmsg}") from err
            fobj = self._open("w")

        try:
            with fobj:
                fobj.write(data)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to prepare backing file '{self._backing_path}':\n"
                        f"{errmsg}") from err

    def _open(self, mode: str) -> IO:
        """
        Open the backing file.

        Args:
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function.

        Returns:
            The Python file object of the backing file.
        """

        encoding: str | None

        # Allow for disabling buffering only in binary mode.
        if "b" in mode:
            buffering = 0
            encoding = None
        else:
            buffering = -1
            encoding = "utf-8"

        errmsg_prefix = f"Cannot open backing file '{self._backing_path}' with mode '{mode}': "
        try:
            # pylint: disable-next=consider-using-with
            fobj = open(self._backing_path, mode, buffering=buffering, encoding=encoding)
        except PermissionError as err:
            errmsg = Error(str(err)).indent(2)
            raise ErrorPermissionDenied(f"{errmsg_prefix}\n{errmsg}") from None
        except FileNotFoundError as err:
            errmsg = Error(str(err)).indent(2)
            raise ErrorNotFound(f"{errmsg_prefix}\n{errmsg}") from None
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"{errmsg_prefix}\n{errmsg}") from None

        return fobj

    def _create_fobj(self, backing_fobj: IO, mode: str, hostmsg: str) -> _EmulFObj.EmulFObj[Any]:
        """
        Create the file object that wraps the Python file object of the backing file.

        Args:
            backing_fobj: The Python file object of the backing file.
            mode: The mode the backing file was opened with.
            hostmsg: The host description for messages, same as in
                     'ProcessManagerFObjBase.__init__()'.

        Returns:
            An object of the 'fobj_cls' class.
        """

        return self._fobj_cls(backing_fobj, self._path, mode, hostmsg)

    def open(self, mode: str, hostmsg: str) -> _EmulFObj.EmulFObj[Any]:
        """
        Open the emulated file.

        Args:
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function.
            hostmsg: The host description for messages, same as in
                     'ProcessManagerFObjBase.__init__()'.

        Returns:
            A new file object.

        Raises:
            ErrorPermissionDenied: The file is read-only and 'mode' allows writing.
        """

        # Fail before opening, like opening a read-only sysfs file for writing fails. Opening the
        # backing file first would truncate it in the "w" mode.
        if self._readonly and any(char in mode for char in "wax+"):
            raise ErrorPermissionDenied(f"Cannot open read-only file '{self._path}' with mode "
                                        f"'{mode}'")

        backing_fobj = self._open(mode)

        # Do not leak the file object of the backing file if creating the file object fails,
        # including on Ctrl-C.
        try:
            return self._create_fobj(backing_fobj, mode, hostmsg)
        except BaseException:
            backing_fobj.close()
            raise
