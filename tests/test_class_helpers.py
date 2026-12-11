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

    def __init__(self, close_obj: bool):
        """
        Initialize the instance.

        Args:
            close_obj: The value of the '_close_obj' flag.
        """

        self._obj: _Closable | None = _Closable()
        self._close_obj = close_obj

class _ClashingOwner:
    """An object with a '_close_obj()' method, which clashes with the '_close_obj' flag."""

    def __init__(self):
        """Initialize the instance."""

        self._obj: _Closable | None = _Closable()

    def _close_obj(self):
        """A method with the name of the '_close_obj' flag."""

def test_close_flag():
    """Test that the '_close_<attr>' flag controls closing the attribute."""

    for close_obj in (True, False):
        owner = _Owner(close_obj)
        # pylint: disable-next=protected-access
        obj = owner._obj
        assert obj is not None

        ClassHelpers.close(owner, close_attrs=("_obj",))

        # pylint: disable-next=protected-access
        assert owner._obj is None
        assert obj.closed == close_obj

def test_close_bad_flag():
    """Test that a '_close_<attr>' attribute that is not a boolean is reported as a bug."""

    owner = _ClashingOwner()
    with pytest.raises(Error, match="BUG: .*'_close_obj'"):
        ClassHelpers.close(owner, close_attrs=("_obj",))
