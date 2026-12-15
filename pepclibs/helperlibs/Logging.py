# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Logging support.

Public classes overview.

    - 'Logger' - a logger with colors, per-level prefixes, and extra log levels and methods.

Public functions overview.

    - 'getLogger()' - get a logger by name, similar to 'logging.getLogger()'.

Public constants overview.

    - 'DEBUG', 'INFO', 'NOTICE', 'WARNING', 'ERROR', 'ERRINFO', 'CRITICAL' - the log levels.
    - 'MAIN_LOGGER_NAME' - the name of the main logger.
"""

from __future__ import annotations

import logging
import sys
import traceback
import typing
from pathlib import Path

try:
    colorama: types.ModuleType | None
    import colorama
except ImportError:
    # We can live without colorama, we only lose colored output.
    colorama = None

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    import types
    from collections.abc import Sequence
    from typing import IO, Any, Final, NoReturn, cast

# Log levels.
#   * INFO: No prefixes, just the message.
#   * NOTICE: An INFO message, but with a prefix.
#   * DEBUG, WARNING, ERROR, CRITICAL: Also have the prefix.
#   * ERRINFO: An ERROR message, but without a prefix.
INFO: Final = logging.INFO
NOTICE: Final = logging.INFO + 1
DEBUG: Final = logging.DEBUG
WARNING: Final = logging.WARNING
ERROR: Final = logging.ERROR
ERRINFO: Final = logging.ERROR + 1
CRITICAL: Final = logging.CRITICAL

# All log levels except for 'INFO'.
_NON_INFO_LEVELS: Final = (DEBUG, WARNING, NOTICE, ERROR, ERRINFO, CRITICAL)

# Name of the main logger instance. Other project loggers are supposed to be children of this one.
MAIN_LOGGER_NAME: Final = "main"

# The default prefix for debug messages.
_DEFAULT_DBG_PREFIX: Final = "[%(created)f] [%(asctime)s] [%(module)s,%(lineno)d]"

def _parse_debug_modules(argv: Sequence[str]) -> set[str]:
    """
    Parse the '--debug-modules' option from 'argv' and return the module names as a set.

    Args:
        argv: Command-line arguments to search for '--debug-modules'.

    Returns:
        A set of module names specified via '--debug-modules', or an empty set if the option is
        not present.
    """

    for idx, arg in enumerate(argv):
        # Space form: --debug-modules a,b,c
        # argv: ['--debug-modules', 'a,b,c']
        if arg == "--debug-modules" and idx + 1 < len(argv):
            return set(Trivial.split_csv_line(argv[idx + 1]))

        # Equals form: --debug-modules=a,b,c
        # argv: ['--debug-modules=a,b,c']
        if arg.startswith("--debug-modules="):
            return set(Trivial.split_csv_line(arg.split("=", 1)[1]))

    return set()

class _MyFormatter(logging.Formatter):
    """
    A custom formatter for logging messages. Provides different message formats for different log
    levels.
    """

    def __init__(self,
                 prefix: str = "",
                 prefix_debug: str = _DEFAULT_DBG_PREFIX,
                 colors: dict[int, str] | None = None):
        """
        Initialize the custom logging formatter.

        Args:
            prefix: Prefix for non-info and non-debug messages. Info messages go without any
                    formatting. By default, the prefix is just the log level name.
            prefix_debug: Prefix for debug messages. The default value is '_DEFAULT_DBG_PREFIX'.
            colors: A dictionary containing colorama color codes to use for 'prefix' and
                    'prefix_debug'.
        """

        logging.Formatter.__init__(self, "%(levelname)s: %(message)s", "%H:%M:%S")

        self._prefix = ""
        self._prefix_debug = ""

        self._myfmt: dict[int, str] = {}

        if not colors or not colorama:
            colors = {}

        self._colors = colors

        self.set_prefix(prefix=prefix, prefix_debug=prefix_debug)

    def set_prefix(self, prefix: str = "", prefix_debug: str = _DEFAULT_DBG_PREFIX):
        """
        Set the prefix for messages.

        Args:
            prefix: Prefix for non-info and non-debug messages. Info messages go without any
                    formatting. By default, the prefix is just the log level name.
            prefix_debug: Prefix for debug messages. The default value is '_DEFAULT_DBG_PREFIX'.
                          Use an empty string to disable the debug prefix.
        """

        def _start(level: int) -> str:
            """
            Return the "start color output" code for the given log level.

            Args:
                level: The log level for which to get the "start color" code.

            Returns:
                The "start color output" code as a string.
            """

            return str(self._colors.get(level, ""))

        def _end(level: int) -> str:
            """
            Return the "end color output" code for the given log level.

            Args:
                level: The log level for which to get the "end color" code.

            Returns:
                The "end color output" code as a string.
            """

            if colorama and level in self._colors:
                return str(colorama.Style.RESET_ALL)
            return ""

        if not prefix:
            prefix = ""
        if prefix:
            prefix += ": "

        self._prefix = prefix

        lvl_pfxs = ((WARNING, "warning"), (ERROR, "error"), (CRITICAL, "critical error"),
                    (NOTICE, "notice"))
        for lvl, pfx in lvl_pfxs:
            if not prefix:
                pfx = pfx.title()
            self._myfmt[lvl] = _start(lvl) + prefix + pfx + _end(lvl) + ": %(message)s"

        # Debug messages formatting.
        lvl = DEBUG
        if not prefix_debug:
            prefix_debug = ""
        else:
            prefix_debug += ": "

        self._prefix_debug = prefix_debug

        self._myfmt[lvl] = prefix_debug + "%(message)s"
        self._myfmt[lvl] = self._myfmt[lvl].replace("[", "[" + _start(lvl))
        self._myfmt[lvl] = self._myfmt[lvl].replace("]", _end(lvl) + "]")

        # Leave the info messages without any formatting.
        self._myfmt[ERRINFO] = self._myfmt[INFO] = "%(message)s"

    def format(self, record: logging.LogRecord) -> str:
        """
        Format the log record. Prefix debugging messages with a timestamp and keep info messages
        unchanged.

        Args:
            record: The log record to format.

        Returns:
            The formatted log record.
        """

        # pylint: disable=protected-access
        self._style._fmt = self._myfmt[record.levelno]
        return logging.Formatter.format(self, record)

class _MyFilter(logging.Filter):
    """A custom filter which allows only certain log levels to go through."""

    def __init__(self, let_go: Sequence[int], logger: logging.Logger | None = None):
        """
        Initialize the logging filter.

        Args:
            let_go: A list of logging levels to let go through the filter.
            logger: The logger instance to read 'debug_module_names' from. If 'None', debug
                    messages from all modules are allowed through.
        """

        logging.Filter.__init__(self)

        self._let_go: set[int] = set(let_go)
        self._logger = logger

    def filter(self, record: logging.LogRecord) -> bool:
        """
        Filter log records based on their log level and other criteria.

        Args:
            record: The log record to filter.

        Returns:
            True if the log record should be allowed through the filter, False if it should be
            blocked.
        """

        if record.levelno in self._let_go:
            if record.levelno == DEBUG:
                debug_module_names: set[str] = getattr(self._logger, "debug_module_names", set())
                if debug_module_names:
                    # Example of a record name: "main.pepc.pepclibs._PropsClassBase".
                    modname = record.name.rsplit(".", maxsplit=1)[-1]
                    return modname in debug_module_names
            return True
        return False

class Logger(logging.Logger):
    """
    A custom logger class that provides the following functionality on top of the standard logger:
        - Message coloring.
        - Different prefixes for different log levels.
        - Debug messages with timestamps and file line numbers.
        - Error messages with stack traces.
        - The NOTICE and ERRINFO log levels.

    Public methods overview.

    1. Configuration.
        - 'configure()' - configure the logger.
        - 'configure_log_file()' - mirror all stdout and stderr messages to a log file.
        - 'set_prefix()' - set the prefix for log messages.
    2. Logging messages.
        - 'notice()' - log a message with the 'NOTICE' level.
        - 'notice_once()' - log a notice message only once.
        - 'warn_once()' - log a warning message only once.
        - 'error_out()' - log an error message and terminate the program.
    3. Stack traces.
        - 'print_stacktrace()' - print an exception or stack traceback.
        - 'debug_print_stacktrace()' - print the stack trace if debugging is enabled.
    4. Additional output streams.
        - 'add_info_stream()' - add a stream for 'INFO' messages.
        - 'add_error_stream()' - add a stream for all messages except 'INFO'.
        - 'remove_info_stream()' - remove a previously added 'INFO' stream.
        - 'remove_error_stream()' - remove a previously added error stream.
    """

    def __init__(self, name: str = ""):
        """
        Setup and return a configured logger.

        Args:
            name: The name of the logger (same as in 'logging.Logger()').
        """

        self.prefix = ""
        self.colored = True
        self.info_stream = sys.stdout
        self.error_stream = sys.stderr
        self.debug_module_names: set[str] = set()

        self._colors: dict[int, str] = {}
        self._seen_msgs: set = set()
        self._formatters: list[_MyFormatter] = []
        self._extra_info_handlers: dict[IO[str], logging.Handler] = {}
        self._extra_error_handlers: dict[IO[str], logging.Handler] = {}

        if not name:
            name = "default"

        super().__init__(name)

    def _init_colors(self) -> None:
        """Initialize the colorama colors for different log levels."""

        if not colorama:
            return

        self._colors[DEBUG] = colorama.Fore.GREEN
        self._colors[WARNING] = colorama.Fore.YELLOW + colorama.Style.BRIGHT
        self._colors[NOTICE] = colorama.Fore.CYAN + colorama.Style.BRIGHT
        self._colors[ERROR] = self._colors[CRITICAL] = colorama.Fore.RED + colorama.Style.BRIGHT

    def configure(self,
                  prefix: str | None = None,
                  level: int = -1,
                  colored: bool | None = None,
                  info_stream: IO[str] = sys.stdout,
                  error_stream: IO[str] = sys.stderr,
                  argv: Sequence[str] | None = None) -> Logger:
        """
        Configure the logger.

        Args:
            prefix: The prefix for log messages, used for all levels except 'INFO' and 'ERRINFO'.
            level: The default log level. If not provided (default is '-1'), it is automatically
                   detected: '-q' sets 'WARNING', '-d' sets 'DEBUG', otherwise 'INFO' is used.
            colored: Whether to use colored output. By default, colored output is used for TTYs and
                     uncolored output for non-TTYs, unless the '--force-color' command line option
                     is specified, in which case colored output is used for non-TTYs as well.
            info_stream: The stream for 'INFO' level messages. Default is 'sys.stdout'.
            error_stream: The stream for messages of all levels except 'INFO'. Default is
                          'sys.stderr'.
            argv: Command-line arguments to check for flags like '-d', '-q', '--force-color'.
                  Defaults to 'sys.argv' if not provided.

        Returns:
            Logger: The configured logger instance.
        """

        if argv is None:
            argv = sys.argv

        self.debug_module_names = _parse_debug_modules(argv)

        if not prefix:
            prefix = ""

        self.prefix = prefix

        if level == -1:
            if "-q" in argv:
                level = WARNING
            elif "-d" in argv:
                level = DEBUG
            else:
                level = INFO

        self.setLevel(level)

        if not colorama:
            if "--force-color" in argv:
                raise Error("Cannot use '--force-color': 'colorama' module is not installed")
            colored = False

        if colored is None:
            if "--force-color" in argv:
                colored = True
            else:
                colored = info_stream.isatty() and error_stream.isatty()

        self.colored = colored

        if colored:
            self._init_colors()

        # Remove existing handlers.
        self.handlers = []
        self._formatters = []

        formatter = _MyFormatter(prefix=self.prefix, colors=self._colors)
        self._formatters.append(formatter)

        stream_handler = logging.StreamHandler(info_stream)
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(_MyFilter([INFO]))
        self.addHandler(stream_handler)

        stream_handler = logging.StreamHandler(error_stream)
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(_MyFilter(_NON_INFO_LEVELS, logger=self))
        self.addHandler(stream_handler)

        return self

    def configure_log_file(self, fpath: Path, contents: str = "", colored: bool = True) -> Path:
        """
        Configure the logger to mirror all stdout and stderr messages to the specified log file.

        Args:
            fpath: The file path to mirror the output to.
            contents: The initial contents to write to the log file.
            colored: Use the colors of the console output in the log file, if the console output
                     is colored. If 'False', write the log file without colors.

        Returns:
            The log file path, same as 'fpath'.
        """

        if contents:
            try:
                with fpath.open("w+", encoding="utf-8") as fobj:
                    fobj.write(contents)
            except OSError as err:
                msg = Error(str(err)).indent(2)
                raise Error(f"Failed to write to '{fpath}':\n{msg}") from None

        if self.colored and colored:
            colors = self._colors
        else:
            colors = {}

        formatter = _MyFormatter(prefix=self.prefix, colors=colors)
        self._formatters.append(formatter)

        file_handler = logging.FileHandler(str(fpath))
        file_handler.setFormatter(formatter)
        file_handler.addFilter(_MyFilter(_NON_INFO_LEVELS, logger=self))
        self.addHandler(file_handler)

        file_handler = logging.FileHandler(str(fpath))
        file_handler.setFormatter(formatter)
        file_handler.addFilter(_MyFilter([INFO]))
        self.addHandler(file_handler)

        return fpath

    def set_prefix(self, prefix: str):
        """
        Set the prefix for log messages.

        Args:
            prefix: The prefix string to be added to log messages.
        """

        self.prefix = prefix

        for formatter in self._formatters:
            formatter.set_prefix(prefix=prefix)

    def print_stacktrace(self, level: int = ERRINFO):
        """
        Print an exception or stack traceback.

        Args:
            level: The logging level at which to log the traceback. Defaults to ERRINFO.
        """

        tback = []

        if sys.exc_info()[0]:
            lines = traceback.format_exc().splitlines()
        else:
            lines = [line.strip() for line in traceback.format_stack()]

        idx = 0
        last_idx = len(lines) - 1
        while idx < len(lines):
            if lines[idx].startswith('  File "'):
                idx += 2
                last_idx = idx
            else:
                idx += 1

        tback = lines[0:last_idx]

        if tback:
            if colorama:
                dim = colorama.Style.RESET_ALL + colorama.Style.DIM
                undim = colorama.Style.RESET_ALL
            else:
                dim = undim = ""
            self.log(level, "--- Stack trace starts here ---")
            tb = "\n".join(tback)
            self.log(level, "%sHere is the stack trace:\n%s%s", dim, tb, undim)
            self.log(level, "--- Stack trace ends here ---\n")

    def error_out(self, fmt: str, *args: Any, print_tb: bool = False) -> NoReturn:
        """
        Print an error message and terminate program execution.

        Args:
            fmt: The error message format string.
            *args: The arguments to format the error message.
            print_tb: If True, print the stack trace. Defaults to False.

        Notes:
            If debugging is enabled, the stack trace is printed regardless of the 'print_tb' value.
        """

        if args:
            errmsg = fmt % args
        else:
            errmsg = str(fmt)

        if print_tb or self.getEffectiveLevel() == DEBUG:
            self.print_stacktrace(level=ERRINFO)

        self.error(errmsg)

        raise SystemExit(1)

    def debug_print_stacktrace(self):
        """Print the stack trace if debugging is enabled."""

        if self.getEffectiveLevel() == DEBUG:
            self.print_stacktrace(level=DEBUG)

    def notice(self, fmt: str, *args: Any):
        """
        Log a message with level 'NOTICE'.

        Args:
            fmt: The format string for the log message.
            *args: The arguments to format the log message.
        """

        self.log(NOTICE, fmt, *args)

    def notice_once(self, fmt: str, *args: Any):
        """
        Logs a notice message, ensuring that the same message is not logged more than once.

        Args:
            fmt: The format string for the warning message.
            *args: The arguments to format the warning message.
        """

        import inspect  # pylint: disable=import-outside-toplevel

        caller_frame = inspect.stack()[1][0]
        if caller_frame:
            caller_info = inspect.getframeinfo(caller_frame)
            msg_hash = f"{caller_info.filename}:{caller_info.lineno}:{fmt}"
        else:
            raise Error("Python interpreter does not support 'inspect.stack()'")

        if msg_hash not in self._seen_msgs:
            self._seen_msgs.add(msg_hash)
            self.log(NOTICE, fmt, *args)

    def warn_once(self, fmt: str, *args: Any):
        """
        Logs a warning message, ensuring that the same message is not logged more than once.

        Args:
            fmt: The format string for the warning message.
            *args: The arguments to format the warning message.
        """

        import inspect  # pylint: disable=import-outside-toplevel

        caller_frame = inspect.stack()[1][0]
        if caller_frame:
            caller_info = inspect.getframeinfo(caller_frame)
            msg_hash = f"{caller_info.filename}:{caller_info.lineno}:{fmt}"
        else:
            raise Error("Python interpreter does not support 'inspect.stack()'")

        if msg_hash not in self._seen_msgs:
            self._seen_msgs.add(msg_hash)
            self.log(WARNING, fmt, *args)

    def add_info_stream(self, stream: IO[str]) -> None:
        """
        Add an additional stream for INFO level messages.

        Args:
            stream: The stream to add for INFO level messages.

        Notes:
            Multiple streams can be added. Use 'remove_info_stream()' with the same stream
            reference to remove it later.
        """

        if stream in self._extra_info_handlers:
            return

        formatter = _MyFormatter(prefix=self.prefix, colors=self._colors if self.colored else {})
        handler = logging.StreamHandler(stream)
        handler.setFormatter(formatter)
        handler.addFilter(_MyFilter([INFO]))
        self.addHandler(handler)
        self._extra_info_handlers[stream] = handler

    def add_error_stream(self, stream: IO[str]) -> None:
        """
        Add an additional stream for all log levels except INFO.

        Args:
            stream: The stream to add for DEBUG, WARNING, ERROR, and other non-INFO messages.

        Notes:
            Multiple streams can be added. Use 'remove_error_stream()' with the same stream
            reference to remove it later.
        """

        if stream in self._extra_error_handlers:
            return

        formatter = _MyFormatter(prefix=self.prefix, colors=self._colors if self.colored else {})
        handler = logging.StreamHandler(stream)
        handler.setFormatter(formatter)
        handler.addFilter(_MyFilter(_NON_INFO_LEVELS, logger=self))
        self.addHandler(handler)
        self._extra_error_handlers[stream] = handler

    def remove_info_stream(self, stream: IO[str]):
        """
        Remove a previously added info stream.

        Args:
            stream: The stream to remove (must be the same object passed to 'add_info_stream()').
        """

        if stream in self._extra_info_handlers:
            handler = self._extra_info_handlers[stream]
            self.removeHandler(handler)
            del self._extra_info_handlers[stream]

    def remove_error_stream(self, stream: IO[str]):
        """
        Remove a previously added error stream.

        Args:
            stream: The stream to remove (must be the same object passed to
                    'add_error_stream()').
        """

        if stream in self._extra_error_handlers:
            handler = self._extra_error_handlers[stream]
            self.removeHandler(handler)
            del self._extra_error_handlers[stream]

logging.setLoggerClass(Logger)

def getLogger(name: str | None = None) -> Logger:
    """
    Get a logger by name (similar to 'logging.getLogger()').

    Args:
        name: The name of the logger.

    Returns:
        Logger: The logger instance.
    """

    # Note, because of 'setLoggerClass()', this will return a 'Logger' instance (except for the root
    # logger case).
    logger = logging.getLogger(name=name)
    if typing.TYPE_CHECKING:
        return cast(Logger, logger)

    return logger
