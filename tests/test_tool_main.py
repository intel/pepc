#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the error and Ctrl-C handling of the 'main()' functions of the pepc tools."""

from __future__ import annotations

import sys
import typing

import pytest

from pepclibs.helperlibs import Logging
from pepctools import (
    InstallPepc,
    _EmulDataGen,
    _MakeARelease,
    _MakeStandalone,
    _MSRIOScope,
    _Pepc,
    _TestInContainer,
    _TPMISpecFilesGenerator,
)

if typing.TYPE_CHECKING:
    from types import ModuleType
    from typing import Any, Final

# The tool modules with a 'main()' function.
_TOOL_MODULES: Final = (_EmulDataGen, _MakeARelease, _MakeStandalone, _MSRIOScope, _Pepc,
                        _TestInContainer, _TPMISpecFilesGenerator, InstallPepc)

@pytest.mark.parametrize("module", _TOOL_MODULES, ids=lambda module: module.__name__)
def test_logger_configure_error(module: ModuleType,
                                monkeypatch: pytest.MonkeyPatch,
                                caplog: pytest.LogCaptureFixture):
    """
    Test that 'main()' reports a logger configuration error and returns exit code 1.

    Args:
        module: The tool module to test.
        monkeypatch: The pytest monkeypatch fixture.
        caplog: The pytest log capture fixture.
    """

    log = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")
    level = log.level
    handlers = log.handlers.copy()
    prefix = log.prefix
    debug_module_names = log.debug_module_names

    # Without 'colorama', the logger configuration fails on the '--force-color' option.
    monkeypatch.setattr(Logging, "colorama", None)
    monkeypatch.setattr(sys, "argv", [sys.argv[0], "--force-color"])

    try:
        exitcode = module.main()
    finally:
        log.setLevel(level)
        log.handlers = handlers
        log.prefix = prefix
        log.debug_module_names = debug_module_names

    assert exitcode == 1, f"'{module.__name__}.main()' returned {exitcode}, expected 1"

    errors = [rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR"]
    assert any("--force-color" in msg for msg in errors), \
           f"'{module.__name__}.main()' did not report the '--force-color' error, got: {errors}"

@pytest.mark.parametrize("module", _TOOL_MODULES, ids=lambda module: module.__name__)
def test_keyboard_interrupt(module: ModuleType, monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'main()' returns exit code 130 on Ctrl-C.

    Args:
        module: The tool module to test.
        monkeypatch: The pytest monkeypatch fixture.
    """

    def _interrupt(*args: Any, **kwargs: Any):
        """
        Raise 'KeyboardInterrupt', as Ctrl-C does.

        Args:
            *args: Ignored.
            **kwargs: Ignored.

        Raises:
            KeyboardInterrupt: Always.
        """

        raise KeyboardInterrupt

    monkeypatch.setattr(Logging.Logger, "configure", _interrupt)

    exitcode = module.main()
    assert exitcode == 130, f"'{module.__name__}.main()' returned {exitcode}, expected 130"
