# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the exception translation of '_ProcessManagerFObjBase.ProcessManagerFObjBase'.

The tests wrap a fake underlying file object, which raises the given exception from the given
method. A real file object cannot fail this way after a successful 'open()', for example with
'PermissionError' on a read.
"""

from __future__ import annotations

import errno
import io
import typing

import pytest

from pepclibs.helperlibs import _ProcessManagerFObjBase
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorPermissionDenied,
)

if typing.TYPE_CHECKING:
    from typing import Any, Final

_PATH: Final = "/test/file"
_HOSTMSG: Final = " on host 'testhost'"

# The methods of the underlying file object that the tests make raise.
_METHODS: Final = ("read", "write", "__next__", "close")

# The exceptions of the underlying file object and the expected 'Error' types.
_TRANSLATIONS: Final = ((PermissionError("Permission denied"), ErrorPermissionDenied),
                        (FileNotFoundError("No such file"), ErrorNotFound),
                        (OSError(errno.ENOSPC, "No space left on device"), ErrorNoSpace),
                        (OSError("Input/output error"), Error),
                        (ValueError("I/O operation on closed file"), Error))

class _RaisingFObj(io.BytesIO):
    """A 'BytesIO' file object that raises an exception from one method, once."""

    def __init__(self, data: bytes, method: str = "", exc: BaseException | None = None):
        """
        Initialize a class instance.

        Args:
            data: The file data.
            method: The name of the method that raises 'exc'. No method raises if empty.
            exc: The exception to raise.
        """

        super().__init__(data)
        self._method = method
        self._exc = exc

    def _maybe_raise(self, method: str):
        """
        Raise the exception if 'method' is the raising method and the exception was not raised
        yet.

        Args:
            method: The name of the called method.
        """

        if method == self._method and self._exc is not None:
            exc = self._exc
            # Raise only once, so that 'close()' from '__del__()' does not raise again.
            self._exc = None
            raise exc

    def read(self, size: int | None = -1) -> bytes:
        """Read data, or raise the exception."""

        self._maybe_raise("read")
        return super().read(size)

    def write(self, data: Any) -> int:
        """Write data, or raise the exception."""

        self._maybe_raise("write")
        return super().write(data)

    def __next__(self) -> bytes:
        """Return the next line, or raise the exception."""

        self._maybe_raise("__next__")
        return super().__next__()

    def close(self):
        """Close the file object, or raise the exception."""

        self._maybe_raise("close")
        super().close()

def _get_fobj(method: str = "",
              exc: BaseException | None = None) -> \
                                            _ProcessManagerFObjBase.ProcessManagerFObjBase[bytes]:
    """
    Return a 'ProcessManagerFObjBase' object that wraps a '_RaisingFObj' object.

    Args:
        method: Same as in '_RaisingFObj.__init__()'.
        exc: Same as in '_RaisingFObj.__init__()'.

    Returns:
        The file object.
    """

    raising_fobj = _RaisingFObj(b"line 1\nline 2\n", method=method, exc=exc)
    return _ProcessManagerFObjBase.ProcessManagerFObjBase(raising_fobj, _PATH, "r+b", _HOSTMSG)

def _call_method(fobj: _ProcessManagerFObjBase.ProcessManagerFObjBase[bytes], method: str):
    """
    Call a method of a file object.

    Args:
        fobj: The file object.
        method: The name of the method to call.
    """

    if method == "read":
        fobj.read()
    elif method == "write":
        fobj.write(b"data")
    elif method == "__next__":
        next(fobj)
    else:
        fobj.close()

@pytest.mark.parametrize("method", _METHODS)
@pytest.mark.parametrize(("exc", "exc_type"), _TRANSLATIONS)
def test_translated(method: str, exc: Exception, exc_type: type[Error]):
    """
    Test that an exception from a method of the underlying file object becomes an 'Error' of the
    expected type, with the method, the path, the host, and the original message in the message.
    """

    fobj = _get_fobj(method=method, exc=exc)

    with pytest.raises(Error) as excinfo:
        _call_method(fobj, method)

    err = excinfo.value

    # Check the exact type, because 'isinstance()' accepts a subclass, such as 'ErrorNotFound' for
    # an expected plain 'Error'.
    # pylint: disable-next=unidiomatic-typecheck
    assert type(err) is exc_type, \
           f"'{method}()' raised '{type(err).__name__}' for '{type(exc).__name__}', expected " \
           f"'{exc_type.__name__}'"

    errmsg = str(err)
    for part in (f"'{method}()'", _PATH, _HOSTMSG.strip(), str(exc)):
        assert part in errmsg, f"No \"{part}\" in the error message:\n{errmsg}"

    assert err.__cause__ is exc, "The original exception is not the cause"

@pytest.mark.parametrize("method", _METHODS)
def test_not_translated(method: str):
    """
    Test that 'Error' exceptions and exceptions not derived from 'Exception' pass through
    unchanged.
    """

    for exc in (ErrorNotFound("Already a pepc error"), KeyboardInterrupt()):
        fobj = _get_fobj(method=method, exc=exc)

        with pytest.raises(type(exc)) as excinfo:
            _call_method(fobj, method)
        assert excinfo.value is exc, f"'{method}()' replaced '{type(exc).__name__}'"

def test_iteration():
    """
    Test that iteration returns all the lines, and that 'StopIteration' from the underlying file
    object ends the iteration untranslated.
    """

    fobj = _get_fobj()
    assert list(fobj) == [b"line 1\n", b"line 2\n"]

    fobj = _get_fobj(method="__next__", exc=StopIteration())
    assert not list(fobj), "Iteration did not end at 'StopIteration'"

# pylint: disable-next=inherit-non-class
class _GoneFObj(_ProcessManagerFObjBase.ProcessManagerFObjBase[bytes]):
    """A file object of a file that no longer exists."""

    def _is_gone(self) -> bool:
        """Return 'True', the file no longer exists."""
        return True

def test_gone():
    """
    Test that a failed method of an open file object raises 'ErrorNotFound' if the file no longer
    exists, and a plain 'Error' if the file object is closed.
    """

    for close in (False, True):
        raising_fobj = _RaisingFObj(b"line 1\n", method="read", exc=OSError("No such process"))
        fobj = _GoneFObj(raising_fobj, _PATH, "rb", _HOSTMSG)
        if close:
            raising_fobj.close()

        with pytest.raises(Error) as excinfo:
            fobj.read()

        exc_type = Error if close else ErrorNotFound
        # pylint: disable-next=unidiomatic-typecheck
        assert type(excinfo.value) is exc_type, \
               f"'read()' raised '{type(excinfo.value).__name__}', expected " \
               f"'{exc_type.__name__}', closed: {close}"
