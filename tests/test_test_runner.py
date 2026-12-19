# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'TestRunner' module."""

from __future__ import annotations

import sys
import types
import typing

from pepclibs.helperlibs import Logging, TestRunner

if typing.TYPE_CHECKING:
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def _do_main(pman: ProcessManagerType | None = None):
    """
    The main function of the fake tool: write to the standard streams directly and via the logger.

    Args:
        pman: The process manager object, unused.
    """

    _ = pman

    print("Direct stdout")
    _LOG.info("Logged info")
    print("Direct stderr", file=sys.stderr)
    _LOG.warning("Logged warning")

def test_capture_output():
    """
    Test that 'run_tool()' with 'capture_output=True' captures direct writes to 'sys.stdout' and
    'sys.stderr' together with the log messages, in the order they were written.
    """

    tool = types.ModuleType("fake_tool")
    tool.__file__ = "fake_tool"
    tool.__dict__["do_main"] = _do_main

    stdout, stderr = TestRunner.run_tool(tool, "fake_tool", "", capture_output=True)

    assert stdout == "Direct stdout\nLogged info\n", f"Bad captured stdout:\n{stdout}"

    expected = "Direct stderr\nfake_tool: warning: Logged warning\n"
    assert stderr == expected, f"Bad captured stderr:\n{stderr}"

def test_capture_output_restores_logger():
    """
    Test that 'run_tool()' with 'capture_output=True' restores the logger state that the
    command-line options of the tool change.
    """

    tool = types.ModuleType("fake_tool")
    tool.__file__ = "fake_tool"
    tool.__dict__["do_main"] = _do_main

    log = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")
    state = (log.prefix, log.colored, log.debug_module_names)

    TestRunner.run_tool(tool, "fake_tool", "--debug-modules TPMI", capture_output=True)

    new_state = (log.prefix, log.colored, log.debug_module_names)
    assert new_state == state, f"Logger state {new_state} was not restored to {state}"
