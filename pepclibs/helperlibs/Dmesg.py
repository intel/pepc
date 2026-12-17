# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide API to the Linux 'dmesg' tool.

Public classes overview.

    - 'Dmesg' - run 'dmesg' and get new kernel log messages.

Public constants overview.

    - 'ERROR_LEVELS' - the kernel log levels of errors.
    - 'WARNING_LEVELS' - the kernel log levels of warnings and errors.
"""

from __future__ import annotations

import difflib
import itertools
import typing

from pepclibs.helperlibs import ClassHelpers, LocalProcessManager, Logging

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Literal

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    DmesgLevelType = Literal["emerg", "alert", "crit", "err", "warn", "notice", "info", "debug"]

# Kernel log levels for the 'levels' argument of 'Dmesg()'.
#   * ERROR_LEVELS: Select error messages ('err') and more severe messages.
#   * WARNING_LEVELS: Select warning messages ('warn') and more severe messages.
ERROR_LEVELS: Final = ("emerg", "alert", "crit", "err")
WARNING_LEVELS: Final = (*ERROR_LEVELS, "warn")

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class Dmesg(ClassHelpers.SimpleCloseContext):
    """
    Provide API to the Linux 'dmesg' tool.

    Public methods overview.

    - 'run()' - run 'dmesg' and return its output, optionally capturing it.
    - 'get_new_messages()' - return kernel log messages added since the last capture.
    - 'close()' - uninitialize the class instance.
    """

    def __init__(self,
                 pman: ProcessManagerType | None = None,
                 levels: Sequence[DmesgLevelType] = (),
                 captured: Sequence[str] = (),
                 su: bool = False):
        """
        Initialize a class instance.

        Args:
            pman: The process manager object that defines the target host. Use a local process
                  manager if not provided.
            levels: Kernel log levels of the messages to include, such as 'err' and 'warn', the
                    'dmesg --level' option values. Include messages of all levels if empty. Use
                    'ERROR_LEVELS' or 'WARNING_LEVELS' to include errors or warnings and errors.
            captured: The initial capture, refer to 'get_new_messages()'.
            su: Run 'dmesg' with superuser privileges, for example when the
                'kernel.dmesg_restrict' sysctl allows only privileged users to read the kernel log.
        """

        self._close_pman = pman is None

        self._pman: ProcessManagerType
        if not pman:
            self._pman = LocalProcessManager.LocalProcessManager()
        else:
            self._pman = pman

        self.captured: list[str] = list(captured)
        self._su = su

        self._cmd = "dmesg"
        if levels:
            self._cmd += f" --level={','.join(levels)}"

    def close(self):
        """Uninitialize the class object."""

        ClassHelpers.close(self, close_attrs={"_pman": self._close_pman})

    def run(self, strip: bool = False, capture: bool = False) -> list[str]:
        """
        Run the 'dmesg' command and return its output as a list of lines.

        Args:
            strip: If True, strip leading and trailing whitespace from each line.
            capture: If True, replace the capture with the output, refer to 'get_new_messages()'.

        Returns:
            The output of the 'dmesg' command as a list of lines.

        Raises:
            ErrorPermissionDenied: 'su' was True in the constructor, but there is no superuser
                                   access and 'sudo' cannot be used without a password.
        """

        output, _ = self._pman.run_verify(self._cmd, join=False, su=self._su)

        if capture:
            self.captured = output

        if strip:
            return [line.strip() for line in output]
        return output

    @typing.overload
    def get_new_messages(self, join: Literal[True] = ..., strip: bool = ...) -> str:
        ...

    @typing.overload
    def get_new_messages(self, join: Literal[False], strip: bool = ...) -> list[str]:
        ...

    @typing.overload
    def get_new_messages(self, join: bool = ..., strip: bool = ...) -> str | list[str]:
        ...

    def get_new_messages(self, join: bool = True, strip: bool = False) -> str | list[str]:
        """
        Run the 'dmesg' command and return the new lines.

        The capture is a list of 'dmesg' output lines in the 'captured' attribute. The 'captured'
        argument of the constructor sets it, and 'run(capture=True)' replaces it. Compare the
        'dmesg' output to the capture with a line diff, and return the lines that the output adds.
        If the capture is empty, all lines are new.

        Args:
            join: If True, join the new lines into a single string. If False, return a list of
                  lines.
            strip: If True, strip leading and trailing whitespace from each line or the joined
                   string.

        Returns:
            New 'dmesg' messages as a single string (if join is True) or as a list of lines.

        Raises:
            ErrorPermissionDenied: 'su' was True in the constructor, but there is no superuser
                                   access and 'sudo' cannot be used without a password.
        """

        new_output = self.run(strip=False, capture=False)

        new_lines: list[str] = []
        diff = difflib.unified_diff(self.captured, new_output, n=0,
                                    fromfile=f"{self._pman.hostname}-dmesg-before",
                                    tofile=f"{self._pman.hostname}-dmesg-after")

        for line in itertools.islice(diff, 2, None):
            if line[0] == "+":
                new_lines.append(line[1:])

        if join:
            joined_new_lines = "".join(new_lines)
            if strip:
                return joined_new_lines.strip()
            return joined_new_lines

        if strip:
            return [line.strip() for line in new_lines]
        return new_lines
