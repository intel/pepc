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
  ├─ ErrorIO               (I/O operation failed)
  ├─ ErrorVerifyFailed     (write-verify operation read back a different value)
  ├─ ErrorConnect          (connection failures)
  ├─ ErrorOutOfRange       (value out of valid range)
  ├─ ErrorBadOrder         (incorrect ordering)
  ├─ ErrorTimeOut          (timeout occurred)
  ├─ ErrorExists           (already exists)
  ├─ ErrorNotFound         (not found)
  ├─ ErrorNotSupported     (feature not supported)
  ├─ ErrorPermissionDenied (permission denied)
  ├─ ErrorBadFormat        (bad format, for example of file contents)
  └─ ErrorNoSpace          (no space left, for example on a device or in a kernel resource)

The error classes describe the kind of failure. Data about the failure, such as the path of a file
or the CPU number, is in the 'attrs' attribute of the error object, see 'ErrorAttrsTypedDict'. Any
error class may have any of the attributes.

Users of this module can attach their own data to errors in the 'extra' attribute, a dictionary with
any keys and values. Unlike 'attrs', 'extra' is not type-checked.

Public types overview.

    - 'ErrorAttrsTypedDict' - data attached to an error, such as a path or a CPU number.
    - 'ExceptionTypeType' - the type of exception classes derived from 'Error'.
"""

from __future__ import annotations

import re
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from re import Match
    from typing import Any, TypedDict, TypeVar

    from typing_extensions import Self, Unpack

    _ErrorT = TypeVar("_ErrorT", bound="Error")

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

class Error(Exception):
    """
    The base class for all exceptions raised by this project.

    Public methods overview.

    - 'indent()' - return the error message with each line indented or prefixed.
    - 'copy_as()' - return a copy of the error as an error of another class.
    - 'copy()' - return a copy of the error, optionally with a new message and attributes.
    - 'wrap_as()' - like 'wrap()', but return an error of another class.
    - 'wrap()' - return a copy of the error with context added before the message.
    """

    def __init__(self,
                 msg: str,
                 *args: Any,
                 extra: Mapping[str, Any] | None = None,
                 **attrs: Unpack[ErrorAttrsTypedDict]):
        """
        Initialize the exception object.

        Args:
            msg: The exception message.
            *args: Positional arguments for the message.
            extra: Data to attach to the error that is not in 'ErrorAttrsTypedDict'.
            **attrs: Data to attach to the error.
        """

        msg = str(msg)
        super().__init__(msg)

        self.attrs: ErrorAttrsTypedDict = attrs
        self.extra: dict[str, Any] = dict(extra) if extra else {}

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

    def copy_as(self,
                cls: type[_ErrorT],
                msg: str = "",
                extra: Mapping[str, Any] | None = None,
                **attrs: Unpack[ErrorAttrsTypedDict]) -> _ErrorT:
        """
        Return a copy of the error as an error of class 'cls', optionally with a new message and
        attributes.

        Args:
            cls: The class of the new error.
            msg: The message of the new error. Keep the current message if empty.
            extra: Items to add to the 'extra' dictionary of the new error or to change in it.
            **attrs: Attributes to add to the new error or to change in it.

        Returns:
            A new error object of class 'cls', with the same message, attributes, and 'extra'
            items as this error, except for the message 'msg', the attributes in 'attrs', and the
            items in 'extra'.

        Notes:
            - The copy is created without calling the constructor, so constructor checks and
              message changes do not run again.
            - The 'attrs' and 'extra' dictionaries of the copy are new, changing them does not
              change the original error. There is no way to remove an attribute or an 'extra'
              item in the copy.
            - Only the instance dictionary is copied, and the copy is shallow. Mutable values in
              it, such as the '__notes__' list, are shared with the original error. State stored
              elsewhere, for example in '__slots__', is not copied.
        """

        new = cls.__new__(cls)
        new.__dict__.update(self.__dict__)

        if msg:
            new.args = (msg,)
            new.msg = msg
        else:
            new.args = self.args

        new_attrs = self.attrs.copy()
        new_attrs.update(attrs)
        new.attrs = new_attrs

        new.extra = self.extra.copy()
        if extra:
            new.extra.update(extra)

        return new

    def copy(self,
             msg: str = "",
             extra: Mapping[str, Any] | None = None,
             **attrs: Unpack[ErrorAttrsTypedDict]) -> Self:
        """
        Return a copy of the error, optionally with a new message and attributes.

        Args:
            msg: The message of the new error. Keep the current message if empty.
            extra: Items to add to the 'extra' dictionary of the new error or to change in it.
            **attrs: Attributes to add to the new error or to change in it.

        Returns:
            A new error object of the same type as this error, with the same message, attributes,
            and 'extra' items, except for the message 'msg', the attributes in 'attrs', and the
            items in 'extra'.

        Notes:
            - The copy is created the same way as in 'copy_as()'.
        """

        return self.copy_as(type(self), msg, extra=extra, **attrs)

    def wrap_as(self,
                cls: type[_ErrorT],
                msg: str,
                extra: Mapping[str, Any] | None = None,
                **attrs: Unpack[ErrorAttrsTypedDict]) -> _ErrorT:
        """
        Return a copy of the error as an error of class 'cls', with the message 'msg' followed by
        the indented message of this error.

        Args:
            cls: The class of the new error.
            msg: The text to put before the message of this error.
            extra: Items to add to the 'extra' dictionary of the new error or to change in it.
            **attrs: Attributes to add to the new error or to change in it.

        Returns:
            A new error object of class 'cls'. The message of the new error is 'msg', a colon, a
            newline, and the message of this error indented by 2 spaces.

        Notes:
            - The copy is created the same way as in 'copy_as()'.
        """

        return self.copy_as(cls, f"{msg}:\n{self.indent(2)}", extra=extra, **attrs)

    def wrap(self,
             msg: str,
             extra: Mapping[str, Any] | None = None,
             **attrs: Unpack[ErrorAttrsTypedDict]) -> Self:
        """
        Return a copy of the error with the message 'msg' followed by the indented message of this
        error.

        Args:
            msg: The text to put before the message of this error.
            extra: Items to add to the 'extra' dictionary of the new error or to change in it.
            **attrs: Attributes to add to the new error or to change in it.

        Returns:
            A new error object of the same type as this error. The message of the new error is
            'msg', a colon, a newline, and the message of this error indented by 2 spaces.

        Notes:
            - The copy is created the same way as in 'copy_as()'.
        """

        return self.wrap_as(type(self), msg, extra=extra, **attrs)

    def __str__(self) -> str:
        """The string representation of the exception."""
        return self.msg

class ErrorIO(Error):
    """An I/O operation, such as reading or writing a file, failed."""

class ErrorVerifyFailed(Error):
    """Verification failed."""

class ErrorConnect(Error):
    """Failed to connect to a remote host."""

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

class ErrorNoSpace(Error):
    """No space left, for example on a device or in a kernel resource ('ENOSPC')."""

if typing.TYPE_CHECKING:
    ExceptionTypeType = type[Error]
