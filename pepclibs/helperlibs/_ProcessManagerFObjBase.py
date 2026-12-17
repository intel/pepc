# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'ProcessManagerFObjBase', the base class for file objects that process managers return
from 'open()' and 'openb()'.

Public classes overview.

    - 'ProcessManagerFObjBase' - the base class for the file objects that process managers return
                                 from 'open()' and 'openb()'.

Naming conventions:
    - 'fobj': A file object. Class names use 'FObj' for the same term, for example
      'ProcessManagerFObjBase'.
"""

from __future__ import annotations

import errno
import io
import typing
from typing import IO, AnyStr

from pepclibs.helperlibs import ClassHelpers
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorPermissionDenied,
)

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from typing import Any

class ProcessManagerFObjBase(ClassHelpers.SimpleCloseContext, IO[AnyStr]):
    """
    The base class for the file objects that process managers return from 'open()' and 'openb()'.

    Process managers unify file I/O and provide the same interface for local and remote files. Each
    process manager defines its own file object class, a subclass of this class, which implements
    the 'IO' interface. This class provides the common functionality.

    This class holds the underlying file object, which the process manager opened, rather than
    inheriting from its class. The 'IO' methods of this class call the same methods of the
    underlying file object, and subclasses override them as needed, for example to add a timeout
    for a remote host.

    The class translates the exceptions of the underlying file object into 'Error' exceptions with
    the file path and the host in the message:
        - 'PermissionError' becomes 'ErrorPermissionDenied'.
        - 'FileNotFoundError' becomes 'ErrorNotFound'.
        - 'OSError' with 'ENOSPC' becomes 'ErrorNoSpace'.
        - Other exceptions derived from 'Exception' become 'ErrorNotFound' if the file object is
          not closed and the file no longer exists, and 'Error' otherwise. For example, reading a
          '/proc/<pid>' file fails with 'ESRCH' after the process exits.
        - Exceptions derived from 'Error', 'StopIteration', and exceptions not derived from
          'Exception' pass through unchanged.

    Public methods overview.

    - The 'IO' interface methods - call the same methods of the underlying file object.
    - 'isatty()' - return 'False'.
    - 'fileno()' - raise 'io.UnsupportedOperation'.
    """

    def __init__(self, fobj: Any, path: str, mode: str, hostmsg: str):
        """
        Initialize a class instance.

        Args:
            fobj: The underlying file object, for example a Python file object or a paramiko
                  'SFTPFile' object.
            path: The path of the file.
            mode: The mode the file was opened with.
            hostmsg: The host description for messages, for example " on host 'srv1'", or an empty
                     string for the local host.
        """

        self._fobj = fobj
        self._path = path
        self._mode = mode
        self._hostmsg = hostmsg

    def close(self):
        """Close the file."""

        self._call("close", self._fobj.close)

    def _get_err_prefix(self, method: str) -> str:
        """
        Return the error message prefix for a failed file method.

        Args:
            method: The name of the method that failed.

        Returns:
            The prefix with the method name, the file path, and the host.
        """

        return f"Method '{method}()' failed for file '{self._path}'{self._hostmsg}"

    def _is_gone(self) -> bool:
        """
        Check whether the file no longer exists.

        Returns:
            'True' if the file no longer exists, 'False' if it exists or if the check is not
            possible. The base class cannot check and returns 'False'.
        """

        return False

    def _translate_error(self, err: Exception, method: str) -> Error:
        """
        Translate an exception raised by the underlying file object into an 'Error' exception.

        Args:
            err: The exception raised by the underlying file object.
            method: The name of the method that raised the exception.

        Returns:
            The translated error object:
                - 'ErrorPermissionDenied' for a 'PermissionError'.
                - 'ErrorNotFound' for a 'FileNotFoundError', or if the file no longer exists.
                - 'ErrorNoSpace' for an 'OSError' with 'ENOSPC'.
                - 'Error' otherwise.
        """

        msg = f"{self._get_err_prefix(method)}:\n{Error(str(err)).indent(2)}"

        if isinstance(err, PermissionError):
            return ErrorPermissionDenied(msg)
        if isinstance(err, FileNotFoundError):
            return ErrorNotFound(msg)
        if isinstance(err, OSError) and err.errno == errno.ENOSPC:
            return ErrorNoSpace(msg)
        if not self.closed and self._is_gone():
            return ErrorNotFound(msg)
        return Error(msg)

    def _call(self, method: str, func: Callable[..., Any], *args: Any) -> Any:
        """
        Call a method of the underlying file object and translate its exceptions.

        Args:
            method: The name of the method, for error messages.
            func: The method of the underlying file object to call.
            *args: The arguments to pass to 'func'.

        Returns:
            The value 'func' returns.
        """

        try:
            return func(*args)
        except (Error, StopIteration):
            raise
        except Exception as err:
            raise self._translate_error(err, method) from err

    @property
    def name(self) -> str:
        """The file path."""
        return self._path

    @property
    def mode(self) -> str:
        """The mode the file was opened with."""
        return self._mode

    @property
    def closed(self) -> bool:
        """Whether the file is closed."""
        return self._fobj.closed

    def read(self, size: int = -1) -> AnyStr:
        """Read and return up to 'size' bytes or characters, or until the end of the file."""
        return self._call("read", self._fobj.read, size)

    def readline(self, size: int = -1) -> AnyStr:
        """Read and return one line, at most 'size' bytes or characters."""
        return self._call("readline", self._fobj.readline, size)

    def readlines(self, hint: int = -1) -> list[AnyStr]:
        """Read and return the lines, stop after 'hint' bytes or characters."""
        return self._call("readlines", self._fobj.readlines, hint)

    def __iter__(self) -> Iterator[AnyStr]:
        """Return an iterator over the lines of the file."""
        return self

    def __next__(self) -> AnyStr:
        """Return the next line of the file."""
        return self._call("__next__", self._fobj.__next__)

    def write(self, data: AnyStr) -> int: # pyright: ignore[reportIncompatibleMethodOverride]
        """Write 'data' and return the number of bytes or characters written."""
        return self._call("write", self._fobj.write, data)

    def writelines(self, # pyright: ignore[reportIncompatibleMethodOverride]
                   lines: Iterable[AnyStr]):
        """Write the lines by calling 'write()' for each one."""

        for line in lines:
            self.write(line)

    def flush(self):
        """Flush the write buffers."""
        self._call("flush", self._fobj.flush)

    def seek(self, offset: int, whence: int = 0) -> int:
        """Change the file position to 'offset', relative to 'whence'."""
        return self._call("seek", self._fobj.seek, offset, whence)

    def tell(self) -> int:
        """Return the current file position."""
        return self._call("tell", self._fobj.tell)

    def truncate(self, size: int | None = None) -> int:
        """Truncate the file to at most 'size' bytes, the current position by default."""
        return self._call("truncate", self._fobj.truncate, size)

    def readable(self) -> bool:
        """Whether the file is readable."""
        return self._call("readable", self._fobj.readable)

    def writable(self) -> bool:
        """Whether the file is writable."""
        return self._call("writable", self._fobj.writable)

    def seekable(self) -> bool:
        """Whether the file supports seeking."""
        return self._call("seekable", self._fobj.seekable)

    def isatty(self) -> bool:
        """Whether the file is interactive."""
        return False

    def fileno(self) -> int:
        """Return the underlying file descriptor."""
        raise io.UnsupportedOperation("fileno")
