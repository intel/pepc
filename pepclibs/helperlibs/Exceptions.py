# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Exception types used in this project.

Exception Hierarchy:
====================

Error (base)
  ├─ ErrorIO                                (I/O failed, has path attribute)
  │    └─ ErrorVerifyFailedPath             (has path + expected + actual)
  │
  ├─ ErrorPerCPU                            (has cpu attribute)
  │    └─ ErrorPerCPUPath                   (has cpu + path)
  │         └─ ErrorVerifyFailedPerCPUPath  (has cpu + path + expected + actual)
  │
  ├─ ErrorVerifyFailed                      (has expected + actual attributes)
  │    ├─ ErrorVerifyFailedPath             (also inherits from ErrorIO)
  │    └─ ErrorVerifyFailedPerCPUPath       (also inherits from ErrorPerCPUPath)
  │
  ├─ ErrorConnect          (connection failures)
  ├─ ErrorOutOfRange       (value out of valid range)
  ├─ ErrorBadOrder         (incorrect ordering)
  ├─ ErrorTimeOut          (timeout occurred)
  ├─ ErrorExists           (already exists)
  ├─ ErrorNotFound         (not found)
  ├─ ErrorNotSupported     (feature not supported)
  ├─ ErrorPermissionDenied (permission denied)
  └─ ErrorBadFormat        (bad format, for example of file contents)

Key Patterns:
  - Use ErrorIO when an I/O operation, such as reading or writing a file, fails
  - Use ErrorPerCPU when CPU number is involved
  - Use ErrorPerCPUPath when both CPU and path are involved (multiple inheritance)
  - Use ErrorVerifyFailed* variants when write-verify operations fail

Public types overview.

    - 'ErrorAttrsTypedDict' - data attached to an error, such as a path or a CPU number.
    - 'ExceptionTypeType' - the type of exception classes derived from 'Error'.
"""

from __future__ import annotations

import re
import typing
from pathlib import Path

if typing.TYPE_CHECKING:
    from re import Match
    from typing import Any, Final, TypedDict

    from typing_extensions import Self, Unpack

    class ErrorAttrsTypedDict(TypedDict, total=False):
        """
        Data attached to an error.

        Attributes:
            path: The path of the file the failed operation used.
            cpu: The CPU number the failure relates to.
            expected: The value that a write-verify operation wrote.
            actual: The value that a write-verify operation read back.
        """

        path: Path
        cpu: int
        expected: int | str
        actual: int | str

# A unique object to distinguish "no value provided".
_DEFAULT_VALUE: Final = object()

class Error(Exception):
    """
    The base class for all exceptions raised by this project.

    Public methods overview.

    - 'indent()' - return the error message with each line indented or prefixed.
    - 'copy()' - return a copy of the error, optionally with a new message and attributes.
    """

    def __init__(self, msg: str, *args: Any, **attrs: Unpack[ErrorAttrsTypedDict]):
        """
        Initialize the exception object.

        Args:
            msg: The exception message.
            *args: Positional arguments for the message.
            **attrs: Data to attach to the error.
        """

        msg = str(msg)
        super().__init__(msg)

        self.attrs: ErrorAttrsTypedDict = attrs

        if args:
            self.msg = msg % tuple(args)
        else:
            self.msg = msg

    def indent(self, indent: int | str, capitalize: bool = False) -> str:
        """
        Indent/prefix each line in the error message.

        Args:
            indent: Can be an integer or a string. If an integer, each line of the error message is
                    prefixed with the specified number of white spaces. If a string, each line is
                    prefixed with the specified string.
            capitalize: If True, ensures the message starts with a capital letter.

        Returns:
            The modified error message.
        """

        def capitalize_mobj(mobj: Match[str]) -> str:
            """
            Capitalize the intended/prefixed message.

            Args:
                mobj: The match object from a regex search.

            Returns:
                The capitalized version of the message.
            """

            return mobj.group(1) + mobj.group(2).capitalize()

        if isinstance(indent, int):
            pfx = " " * indent
        else:
            pfx = indent

        msg = pfx + self.msg.replace("\n", f"\n{pfx}")
        if capitalize:
            msg = re.sub(r"^(\s*)(\S)", capitalize_mobj, msg)

        return msg

    def copy(self, msg: str = "", **attrs: Unpack[ErrorAttrsTypedDict]) -> Self:
        """
        Return a copy of the error, optionally with a new message and attributes.

        Args:
            msg: The message of the new error. Keep the current message if empty.
            **attrs: Attributes to add to the new error or to change in it.

        Returns:
            A new error object of the same type as this error, with the same message and
            attributes, except for the message 'msg' and the attributes in 'attrs'.

        Notes:
            - The copy is created without calling the constructor, so constructor checks and
              message changes do not run again.
            - Only the instance dictionary is copied, and the copy is shallow. Mutable values in
              it, such as the '__notes__' list, are shared with the original error. State stored
              elsewhere, for example in '__slots__', is not copied.
        """

        new = type(self).__new__(type(self))
        new.__dict__.update(self.__dict__)

        if msg:
            new.args = (msg,)
            new.msg = msg
        else:
            new.args = self.args

        new_attrs = self.attrs.copy()
        new_attrs.update(attrs)
        new.attrs = new_attrs

        return new

    def __str__(self) -> str:
        """The string representation of the exception."""
        return self.msg

class ErrorIO(Error):
    """An I/O operation, such as reading or writing a file, failed."""

    def __init__(self, msg: str, *args: Any, path: Path | None = None, **kwargs: Any):
        """
        Initialize the exception object.

        Args:
            msg: The exception message.
            *args: Positional arguments for the message.
            path: A path associated with the error.
            **kwargs: Additional keyword arguments.
        """

        assert path is not None
        super().__init__(msg, *args, path=path, **kwargs)

    @property
    def path(self) -> Path:
        """The path associated with the error."""

        return self.attrs["path"]

class ErrorPerCPU(Error):
    """Base class for per-CPU errors."""

    def __init__(self, msg: str, *args: Any, cpu: int = -1, **kwargs: Any):
        """
        Initialize the exception object.

        Args:
            msg: The exception message.
            *args: Positional arguments for the message.
            cpu: CPU number associated with the error.
            **kwargs: Additional keyword arguments.
        """

        assert cpu != -1
        super().__init__(msg, *args, cpu=cpu, **kwargs)

    @property
    def cpu(self) -> int:
        """The CPU number associated with the error."""

        return self.attrs["cpu"]

class ErrorPerCPUPath(ErrorIO, ErrorPerCPU):
    """Base class for per-CPU errors associated with a file path."""

class ErrorVerifyFailed(Error):
    """Verification failed."""

    def __init__(self,
                 msg: str,
                 *args: Any,
                 expected: Any = _DEFAULT_VALUE,
                 actual: Any = _DEFAULT_VALUE,
                 **kwargs: Any):
        """
        Initialize the exception object.

        Args:
            msg: The exception message.
            *args: Positional arguments for the message.
            expected: The expected value or result of an operation.
            actual: The actual value or result of the operation, which was expected to be the same
                    as 'expected', but is different.
            **kwargs: Additional keyword arguments.
        """

        assert expected is not _DEFAULT_VALUE
        assert actual is not _DEFAULT_VALUE

        super().__init__(msg, *args, expected=expected, actual=actual, **kwargs)

    @property
    def expected(self) -> int | str:
        """The expected value or result of an operation."""

        return self.attrs["expected"]

    @property
    def actual(self) -> int | str:
        """The actual value or result of the operation."""

        return self.attrs["actual"]

class ErrorVerifyFailedPath(ErrorVerifyFailed, ErrorIO):
    """Verification failed, with associated file path."""

class ErrorVerifyFailedPerCPUPath(ErrorVerifyFailed, ErrorPerCPUPath):
    """Verification failed for a specific CPU, with associated file path."""

class ErrorConnect(Error):
    """Failed to connect to a remote host."""

    def __init__(self, msg: str, *args: Any, host: str | None = None, **kwargs: Any):
        """
        Initialize the exception object.

        Args:
            msg: The exception message.
            *args: Positional arguments for the message.
            host: The host the connection failed to.
            **kwargs: Additional keyword arguments.
        """

        if host:
            msg = f"Cannot connect to host '{host}'\n{msg}"

        super().__init__(msg, *args, **kwargs)

class ErrorOutOfRange(Error):
    """Something is out of range."""

class ErrorBadOrder(Error):
    """Something is in the wrong order."""

class ErrorTimeOut(Error):
    """Something timed out."""

class ErrorExists(Error):
    """Something already exists."""

class ErrorNotFound(Error):
    """Something was not found."""

class ErrorNotSupported(Error):
    """Feature/option/etc is not supported."""

class ErrorPermissionDenied(Error):
    """Permission denied."""

class ErrorBadFormat(Error):
    """Bad format of something, e.g., file contents."""

if typing.TYPE_CHECKING:
    ExceptionTypeType = type[Error]
