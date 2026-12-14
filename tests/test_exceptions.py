# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'Exceptions' module."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import Exceptions
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound, ErrorNotSupported

if typing.TYPE_CHECKING:
    from typing import Final

    from pepclibs.helperlibs.Exceptions import ErrorAttrsTypedDict, ExceptionTypeType

_ATTRS: Final[ErrorAttrsTypedDict] = {
    "path": Path("/sys/devices/system/cpu/cpu3/cpufreq/energy_performance_preference"),
    "cpu": 3,
    "expected": "power",
    "actual": "performance",
}

def _get_error_classes() -> list[ExceptionTypeType]:
    """
    Return all 'Error' classes defined in the 'Exceptions' module.

    Returns:
        A list of 'Error' and all its subclasses defined in the 'Exceptions' module.
    """

    errclasses: list[ExceptionTypeType] = []
    for obj in vars(Exceptions).values():
        if isinstance(obj, type) and issubclass(obj, Error):
            errclasses.append(obj)

    return errclasses

_ERROR_CLASSES: Final = _get_error_classes()

def _create_error(errcls: ExceptionTypeType) -> Error:
    """
    Create an error object with all the attributes in '_ATTRS'.

    Args:
        errcls: The class of the error object to create.

    Returns:
        The created error object.
    """

    return errcls("Original message", **_ATTRS)

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_copy_new_msg(errcls: ExceptionTypeType):
    """Test that 'copy()' with a message keeps the type and the attributes."""

    err = _create_error(errcls)
    new = err.copy("New message")

    assert new.__class__ is errcls
    assert str(new) == "New message"
    assert new.args == ("New message",)
    assert new.indent(2) == "  New message"
    assert new.attrs == _ATTRS
    assert new.attrs is not err.attrs

    assert str(err) == "Original message"
    assert err.args == ("Original message",)

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_copy_keep_msg(errcls: ExceptionTypeType):
    """Test that 'copy()' without a message keeps the message, the type, and the attributes."""

    err = _create_error(errcls)
    new = err.copy()

    assert new.__class__ is errcls
    assert new is not err
    assert str(new) == "Original message"
    assert new.args == ("Original message",)
    assert new.attrs == _ATTRS
    assert new.attrs is not err.attrs

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_copy_change_attrs(errcls: ExceptionTypeType):
    """Test that 'copy()' changes the attributes passed to it and keeps the other ones."""

    err = _create_error(errcls)
    new = err.copy(cpu=5, actual=1)

    expected_attrs: ErrorAttrsTypedDict = {**_ATTRS, "cpu": 5, "actual": 1}

    assert new.__class__ is errcls
    assert str(new) == "Original message"
    assert new.attrs == expected_attrs
    assert err.attrs == _ATTRS

def test_copy_add_attrs():
    """Test that 'copy()' adds attributes that the original error does not have."""

    err = Error("Original message")
    new = err.copy(cpu=5)

    assert new.attrs == {"cpu": 5}
    assert not err.attrs

def test_extra():
    """Test that 'extra' items are kept separately from the attributes, in a copy of the input."""

    extra = {"key": "host.name"}
    err = Error("Original message", extra=extra)
    extra["key"] = "changed"

    assert err.extra == {"key": "host.name"}
    assert not err.attrs
    assert not Error("Original message").extra

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_copy_extra(errcls: ExceptionTypeType):
    """Test that 'copy()' keeps the 'extra' items and adds or changes the ones passed to it."""

    err = errcls("Original message", extra={"key": "host.name", "num": 1}, **_ATTRS)

    new = err.copy("New message")
    assert new.extra == {"key": "host.name", "num": 1}
    assert new.extra is not err.extra

    new = err.copy(extra={"num": 2, "other": "value"})
    assert new.extra == {"key": "host.name", "num": 2, "other": "value"}
    assert new.attrs == _ATTRS
    assert err.extra == {"key": "host.name", "num": 1}

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_copy_no_constructor(errcls: ExceptionTypeType, monkeypatch: pytest.MonkeyPatch):
    """Test that 'copy()' does not call the constructor of the error class."""

    def _fail_init(*_args: object, **_kwargs: object):
        """Fail the test if the constructor is called."""

        pytest.fail("The constructor was called")

    err = _create_error(errcls)
    monkeypatch.setattr(errcls, "__init__", _fail_init)

    new = err.copy("New message")

    assert str(new) == "New message"
    assert new.attrs == _ATTRS

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_copy_as(errcls: ExceptionTypeType):
    """Test that 'copy_as()' changes the type and keeps the message, attributes, and 'extra'."""

    err = errcls("Original message", extra={"key": "host.name"}, **_ATTRS)
    new = err.copy_as(ErrorNotSupported)

    assert new.__class__ is ErrorNotSupported
    assert str(new) == "Original message"
    assert new.args == ("Original message",)
    assert new.attrs == _ATTRS
    assert new.attrs is not err.attrs
    assert new.extra == {"key": "host.name"}
    assert new.extra is not err.extra
    assert err.__class__ is errcls

def test_copy_as_change():
    """Test that 'copy_as()' changes the message, the attributes, and the 'extra' items."""

    err = ErrorNotFound("Original message", extra={"key": "host.name"}, **_ATTRS)
    new = err.copy_as(Error, "New message", extra={"num": 1}, cpu=5)

    expected_attrs: ErrorAttrsTypedDict = {**_ATTRS, "cpu": 5}

    assert new.__class__ is Error
    assert str(new) == "New message"
    assert new.args == ("New message",)
    assert new.attrs == expected_attrs
    assert new.extra == {"key": "host.name", "num": 1}

    assert str(err) == "Original message"
    assert err.attrs == _ATTRS
    assert err.extra == {"key": "host.name"}

def test_copy_as_no_constructor(monkeypatch: pytest.MonkeyPatch):
    """Test that 'copy_as()' does not call the constructor of the new error class."""

    def _fail_init(*_args: object, **_kwargs: object):
        """Fail the test if the constructor is called."""

        pytest.fail("The constructor was called")

    err = ErrorNotFound("Original message", **_ATTRS)
    monkeypatch.setattr(ErrorNotSupported, "__init__", _fail_init)

    new = err.copy_as(ErrorNotSupported, "New message")

    assert str(new) == "New message"
    assert new.attrs == _ATTRS

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_wrap(errcls: ExceptionTypeType):
    """Test that 'wrap()' adds context before the message and keeps the type and the data."""

    err = errcls("Original message\nSecond line", extra={"key": "host.name"}, **_ATTRS)
    new = err.wrap("Failed to do something", cpu=5)

    expected_msg = "Failed to do something:\n  Original message\n  Second line"
    expected_attrs: ErrorAttrsTypedDict = {**_ATTRS, "cpu": 5}

    assert new.__class__ is errcls
    assert str(new) == expected_msg
    assert new.args == (expected_msg,)
    assert new.attrs == expected_attrs
    assert new.extra == {"key": "host.name"}

    assert str(err) == "Original message\nSecond line"
    assert err.attrs == _ATTRS

@pytest.mark.parametrize("errcls", _ERROR_CLASSES, ids=lambda errcls: errcls.__name__)
def test_wrap_as(errcls: ExceptionTypeType):
    """Test that 'wrap_as()' adds context before the message and changes the type."""

    err = errcls("Original message", extra={"key": "host.name"}, **_ATTRS)
    new = err.wrap_as(ErrorNotSupported, "Failed to do something", extra={"num": 1})

    assert new.__class__ is ErrorNotSupported
    assert str(new) == "Failed to do something:\n  Original message"
    assert new.attrs == _ATTRS
    assert new.extra == {"key": "host.name", "num": 1}
    assert err.__class__ is errcls
    assert err.extra == {"key": "host.name"}
