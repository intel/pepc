# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Miscellaneous common helpers for class objects.

Public classes overview.

    - 'SimpleCloseContext' - a context manager base class that calls 'close()' on exit.

Public functions overview.

    - 'close()' - uninitialize a class object by closing and unreferencing its attributes.
"""

from __future__ import annotations

import typing
from collections.abc import Mapping

from pepclibs.helperlibs import Logging
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any

    from typing_extensions import Self

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class SimpleCloseContext:
    """
    Provide a simple context manager implementation for classes.

    This class can be subclassed to avoid duplicating the implementation of the
    '__enter__()' and '__exit__()' methods. It ensures that the 'close()' method
    is called automatically when exiting the runtime context.

    Public methods overview.

    - 'close()' - uninitialize the class object, implemented by the subclass.
    """

    def close(self):
        """Uninitialize the class object. Supposed to be implemented by the subclass."""

    def __enter__(self) -> Self:
        """Enter the run-time context."""
        return self

    def __exit__(self, *_: object):
        """Exit from the runtime context."""

        self.close()

def close(cls_obj: Any,
          close_attrs: Iterable[str] | Mapping[str, bool] = (),
          unref_attrs: Iterable[str] = ()):
    """
    Uninitialize a class object by freeing objects referred to by its attributes.

    Args:
        cls_obj: The class object to uninitialize.
        close_attrs: Attributes referring to objects that the class object may own. Close an owned
                     object by calling its 'close()' method, and set every attribute to 'None'. A
                     mapping gives for each attribute name whether the object is owned. An iterable
                     of names means that all the objects are owned.
        unref_attrs: Attribute names referring to objects that the class object does not own. Set
                     these attributes to 'None'.

    Notes:
        - Skip attributes that are 'None'. An attribute that does not exist, for example because of
          a typo in its name, is a bug.
    """

    for attr in (*close_attrs, *unref_attrs):
        if not hasattr(cls_obj, attr):
            raise Error(f"BUG: Attribute '{attr}' does not exist in '{cls_obj}'")

    for attr in close_attrs:
        obj = getattr(cls_obj, attr)
        if not obj:
            continue

        run_close = True
        if isinstance(close_attrs, Mapping):
            run_close = close_attrs[attr]

        if run_close:
            if hasattr(obj, "close"):
                obj.close()
            else:
                _LOG.debug("No 'close()' method in '%s'", obj)
                _LOG.debug_print_stacktrace()

        setattr(cls_obj, attr, None)

    for attr in unref_attrs:
        if getattr(cls_obj, attr):
            setattr(cls_obj, attr, None)
