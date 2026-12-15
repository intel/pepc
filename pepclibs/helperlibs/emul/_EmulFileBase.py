# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide 'EmulFileBase', the base class for emulated files.

Public classes overview.

    - 'EmulFileBase' - the base class for emulated files.

Terminology:
    - Emulated file: A file of the emulated host, such as a sysfs file. There is one 'EmulFileBase'
      object per path, and it exists as long as the emulated host.
    - Backing file: The real file in the base directory that holds the contents of an emulated
      file.
    - Opened emulated file: The file object that opening an emulated file returns, an
      '_EmulFileIO.EmulFileIO' object. Each 'open()' creates a new one.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound, ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from typing import IO

class EmulFileBase:
    """
    The base class for emulated files. Represent a regular read-only or read-write file of the
    emulated host.

    An object of this class is not a file object. It holds the path, whether the file is read-only,
    and the backing file, and 'open()' opens the backing file. Subclasses model the kernel behavior
    of special files.

    Public methods overview.

    - 'open()' - open the backing file and return its file object.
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

        self.path = path
        self.basepath = basepath
        self.readonly = readonly

        # Note about 'lstrip()': 'self.path' is usually an absolute path starting with '/', and
        # joining it directly with 'self.basepath' would ignore the base path. For example,
        # Path("/tmp") / "/sys" results in "/sys" instead of "/tmp/sys". Removing the leading '/'
        # ensures the file is placed under the base path.
        self.fullpath = self.basepath / str(self.path).lstrip("/")

        try:
            self.fullpath.parent.mkdir(parents=True, exist_ok=True)
            with self._open("w") as fobj:
                fobj.write(data)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to prepare '{self.fullpath}':\n{errmsg}") from err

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

        errmsg_prefix = f"Cannot open file '{self.fullpath}' with mode '{mode}': "
        try:
            # pylint: disable-next=consider-using-with
            fobj = open(self.fullpath, mode, buffering=buffering, encoding=encoding)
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

    def open(self, mode: str) -> IO:
        """
        Open the backing file, with the checks of the emulated file.

        Args:
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function.

        Returns:
            The file object of the backing file.

        Raises:
            ErrorPermissionDenied: The file is read-only and 'mode' allows writing.
        """

        # Fail before opening, like opening a read-only sysfs file for writing fails. Opening the
        # underlying file first would truncate it in the "w" mode.
        if self.readonly and any(char in mode for char in "wax+"):
            raise ErrorPermissionDenied(f"Cannot open read-only file '{self.path}' with mode "
                                        f"'{mode}'")

        return self._open(mode)
