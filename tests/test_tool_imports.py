#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test that importing the pepc tool modules does not change the shared pepc logger."""

from __future__ import annotations

import importlib
import sys
import typing

import pytest

from pepclibs.helperlibs import Logging
from pepctools import (
    _EmulDataGen,
    _MakeARelease,
    _MakeStandalone,
    _MSRIOScope,
    _TestInContainer,
    _TPMISpecFilesGenerator,
)

if typing.TYPE_CHECKING:
    from types import ModuleType
    from typing import Final

# The tool modules that use the shared "main.pepc" logger.
_TOOL_MODULES: Final = (_EmulDataGen, _MakeARelease, _MakeStandalone, _MSRIOScope,
                        _TestInContainer, _TPMISpecFilesGenerator)

@pytest.mark.parametrize("module", _TOOL_MODULES, ids=lambda module: module.__name__)
def test_import_keeps_logger(module: ModuleType, monkeypatch: pytest.MonkeyPatch):
    """
    Test that importing a tool module does not change the level, the handlers, or the prefix of
    the shared pepc logger.

    Args:
        module: The tool module to import.
        monkeypatch: The pytest monkeypatch fixture.
    """

    log = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")
    level = log.level
    handlers = log.handlers.copy()
    prefix = log.prefix
    debug_module_names = log.debug_module_names

    # The logger configuration reads '-q' from the command line and sets the 'WARNING' level.
    # It also reads the '--debug-modules' value.
    monkeypatch.setattr(sys, "argv", [sys.argv[0], "-q", "--debug-modules", "Foo"])

    try:
        importlib.reload(module)

        assert log.level == level, \
               f"Importing '{module.__name__}' changed the logger level from {level} to " \
               f"{log.level}"
        assert log.handlers == handlers, \
               f"Importing '{module.__name__}' replaced the logger handlers"
        assert log.prefix == prefix, \
               f"Importing '{module.__name__}' changed the logger prefix from '{prefix}' to " \
               f"'{log.prefix}'"
        assert log.debug_module_names == debug_module_names, \
               f"Importing '{module.__name__}' changed the debug module names"
    finally:
        log.setLevel(level)
        log.handlers = handlers
        log.prefix = prefix
        log.debug_module_names = debug_module_names
