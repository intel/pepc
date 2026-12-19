# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2023-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@intel.com>

"""
Helper functions for running tools in tests.

Public functions overview.

    - 'run_tool()' - run a tool and check that it raises the expected exception, if any.
"""

from __future__ import annotations

import contextlib
import io
import sys
import typing

from pepclibs.helperlibs import Logging
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from types import ModuleType

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def _run_tool(tool: ModuleType,
              toolname: str,
              arguments: str,
              pman: ProcessManagerType | None,
              exp_exc: type[Exception] | None,
              ignore: dict[type[Exception], str],
              re_raise: bool) -> None:
    """
    Run the tool and handle exceptions.

    Args:
        Arguments are the same as in 'run_tool()'.
    """

    try:
        tool.do_main(pman=pman)
    except Exception as err:
        err_type = type(err)
        msg = f"Command '{toolname} {arguments}' raised the following exception:\n" \
              f"- {type(err).__name__}({err})"
        if err_type in ignore and (not ignore[err_type] or ignore[err_type] in arguments):
            _LOG.debug(msg)
            return

        if re_raise:
            raise

        if exp_exc is None:
            raise AssertionError(msg) from err

        if isinstance(err, exp_exc):
            return

        raise AssertionError(f"Command '{toolname} {arguments}' raised the following exception:\n"
                             f"- {type(err).__name__}({err})\nbut it was expected to raise the "
                             f"following exception:\n- {exp_exc.__name__}") from err

    if exp_exc is not None:
        raise AssertionError(f"Command '{toolname} {arguments}' did not raise the following "
                             f"exception type:\n- {exp_exc.__name__}")

def run_tool(tool: ModuleType,
             toolname: str,
             arguments: str,
             pman: ProcessManagerType | None = None,
             exp_exc: type[Exception] | None = None,
             ignore: dict[type[Exception], str] | None = None,
             capture_output: bool = False,
             re_raise: bool = False) -> tuple[str, str]:
    """
    Run a tool and validate the outcome.

    Args:
        tool: The main Python module of the tool to run.
        toolname: The tool name used in error messages.
        arguments: Command-line arguments to pass to the tool, for example,
                   'pstate info --cpus 0-43'.
        pman: The process manager object specifying the host to run the tool on. Use the local
              host when not provided.
        exp_exc: The expected exception type. When provided, the test fails if the tool does not
                 raise this exception. When not provided, any exception is considered a test
                 failure unless 're_raise' is enabled.
        ignore: Dictionary mapping exception types to command argument substrings. Ignore
                exceptions matching both the type and substring.
        capture_output: Whether to capture and return stdout and stderr.
        re_raise: Whether to re-raise unexpected exceptions as-is instead of converting them to
                  test assertions. This mode cannot be combined with 'exp_exc' or 'ignore'.

    Returns:
        Tuple of (stdout, stderr) strings. Return empty strings when 'capture_output' is 'False'.

    Notes:
        - Raise 'AssertionError' when the tool raises an unexpected exception, or does not raise
          the exception type specified by 'exp_exc', and 're_raise' is 'False'.
        - When 'capture_output' is True, 'sys.stdout', 'sys.stderr', and the log messages are
          redirected to 'io.StringIO' buffers. 'io.StringIO.isatty()' returns 'False', so the
          logger treats output as non-TTY and suppresses ANSI color codes unless '--force-color'
          is specified.
        - Combining 're_raise' with 'exp_exc' or 'ignore' is a programming error.
    """

    if re_raise and (exp_exc is not None or ignore):
        raise Error("BUG: 're_raise=True' cannot be combined with 'exp_exc' or 'ignore'")

    if not ignore:
        ignore = {}

    cmd = f"{tool.__file__} {arguments}"
    _LOG.debug("Running: %s", cmd)

    argv = cmd.split()
    saved_argv = sys.argv.copy()
    sys.argv = argv

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    log = None
    saved_handlers = None
    saved_level = None
    saved_prefix = ""
    saved_colored = False
    saved_debug_module_names: set[str] = set()

    try:
        with contextlib.ExitStack() as stack:
            if capture_output:
                log = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")

                # Save the logger state that 'configure()' changes to restore later (for test
                # isolation).
                saved_handlers = log.handlers.copy()
                saved_level = log.level
                saved_prefix = log.prefix
                saved_colored = log.colored
                saved_debug_module_names = log.debug_module_names

                # Reconfigure logger to detect command-line flags in 'argv' (e.g., '--force-color').
                log.configure(prefix=toolname, info_stream=stdout_buf, error_stream=stderr_buf,
                              argv=argv)

                stack.enter_context(contextlib.redirect_stdout(stdout_buf))
                stack.enter_context(contextlib.redirect_stderr(stderr_buf))

            _run_tool(tool, toolname, arguments, pman, exp_exc, ignore, re_raise)
    finally:
        sys.argv = saved_argv
        if log is not None:
            # Restore the original logger state to maintain test isolation.
            if saved_handlers is not None:
                log.handlers = saved_handlers
            if saved_level is not None:
                log.setLevel(saved_level)
            log.prefix = saved_prefix
            log.colored = saved_colored
            log.debug_module_names = saved_debug_module_names

    if capture_output:
        return (stdout_buf.getvalue(), stderr_buf.getvalue())
    return ("", "")
