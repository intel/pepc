# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'close()' function of the 'ClassHelpers' module. The tests do not need a host."""

from __future__ import annotations

import pytest

from pepclibs.helperlibs import ClassHelpers
from pepclibs.helperlibs.Exceptions import Error


class _Closable:
    """An object that records whether it was closed."""

    def __init__(self):
        """Initialize the instance."""

        self.closed = False

    def close(self):
        """Mark the object as closed."""

        self.closed = True

class _Owner:
    """An object that refers to a closable object."""

    def __init__(self):
        """Initialize the instance."""

        self.obj: _Closable | None = _Closable()

        # 'ClassHelpers.close()' must not take this attribute as a flag for closing 'obj'.
        self._close_obj = False

def test_close_names():
    """Test that 'close()' closes the objects of a 'close_attrs' iterable."""

    owner = _Owner()
    obj = owner.obj
    assert obj is not None

    ClassHelpers.close(owner, close_attrs=("obj",))

    assert owner.obj is None
    assert obj.closed

def test_close_mapping():
    """Test that a 'close_attrs' mapping controls which objects 'close()' closes."""

    for close_obj in (True, False):
        owner = _Owner()
        obj = owner.obj
        assert obj is not None

        ClassHelpers.close(owner, close_attrs={"obj": close_obj})

        assert owner.obj is None
        assert obj.closed == close_obj

def test_unref():
    """Test that 'close()' does not close the objects of 'unref_attrs'."""

    owner = _Owner()
    obj = owner.obj
    assert obj is not None

    ClassHelpers.close(owner, unref_attrs=("obj",))

    assert owner.obj is None
    assert not obj.closed

def test_close_bad_attr():
    """Test that 'close()' reports an attribute that does not exist as a bug."""

    owner = _Owner()

    with pytest.raises(Error, match="BUG: .*'no_obj'"):
        ClassHelpers.close(owner, close_attrs=("no_obj",))
    with pytest.raises(Error, match="BUG: .*'no_obj'"):
        ClassHelpers.close(owner, close_attrs={"no_obj": True})
    with pytest.raises(Error, match="BUG: .*'no_obj'"):
        ClassHelpers.close(owner, unref_attrs=("no_obj",))

    # Nothing is closed if an attribute does not exist.
    obj = owner.obj
    assert obj is not None
    with pytest.raises(Error, match="BUG: .*'no_obj'"):
        ClassHelpers.close(owner, close_attrs=("obj", "no_obj"))
    assert not obj.closed
