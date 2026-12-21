# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'ToolChecker' module. The tests use the local host."""

from __future__ import annotations

import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager, OSRelease, ToolChecker
from pepclibs.helperlibs.Exceptions import ErrorNotFound, ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from pathlib import Path

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

def test_check_tool_no_osinfo(monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'check_tool()' raises 'ErrorNotFound' for a missing tool if the OS information cannot
    be read.
    """

    def _read_os_release(pman: ProcessManagerType, sysroot: str | Path = "/") -> dict[str, str]:
        """Raise an error as if the 'os-release' file could not be read."""

        raise ErrorPermissionDenied(f"Permission denied to read '{sysroot}etc/os-release'"
                                    f"{pman.hostmsg}")

    monkeypatch.setattr(OSRelease, "read_os_release", _read_os_release)

    with LocalProcessManager.LocalProcessManager() as pman, \
         ToolChecker.ToolChecker(pman) as tchk, \
         pytest.raises(ErrorNotFound, match="Failed to find tool 'pepc-no-such-tool'"):
        tchk.check_tool("pepc-no-such-tool")

def test_osinfo_cache_empty(monkeypatch: pytest.MonkeyPatch):
    """Test that 'ToolChecker' reads the OS information once even if it has no keys."""

    # The hosts and system roots of the 'read_os_release()' calls, for example 'localhost:/'.
    calls: list[str] = []

    def _read_os_release(pman: ProcessManagerType, sysroot: str | Path = "/") -> dict[str, str]:
        """Return no OS information, as for an 'os-release' file without assignments."""

        calls.append(f"{pman.hostname}:{sysroot}")
        return {}

    monkeypatch.setattr(OSRelease, "read_os_release", _read_os_release)

    with LocalProcessManager.LocalProcessManager() as pman, \
         ToolChecker.ToolChecker(pman) as tchk:
        for _ in range(2):
            with pytest.raises(ErrorNotFound, match="Cannot determine OS ID"):
                tchk.get_osid()

    assert len(calls) == 1, f"Read the OS information {len(calls)} times, expected 1 time"
