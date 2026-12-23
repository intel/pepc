# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'Dmesg' module. The tests use a fake 'dmesg' command and do not need a host."""

from __future__ import annotations

import shlex
import subprocess
import typing

import pytest

from pepclibs.helperlibs import Dmesg, LocalProcessManager
from pepclibs.helperlibs.Exceptions import ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import IO, Final

# The output of the fake 'dmesg' command.
_DMESG_LINES: Final = ("line 1\n", "line 2\n", "line 3\n")

class _FakeDmesgProcessManager(LocalProcessManager.LocalProcessManager):
    """
    A local process manager that prints '_DMESG_LINES' instead of running every command, and
    records the 'su' argument values in 'su_args'.
    """

    def __init__(self):
        """Initialize a class instance."""

        super().__init__()
        self.su_args: list[bool] = []

    def _run_async(self,
                   command: str | Path,
                   cwd: str | Path | None = None,
                   stdin: IO | int = subprocess.PIPE,
                   stdout: IO | int = subprocess.PIPE,
                   stderr: IO | int = subprocess.PIPE,
                   env: Mapping[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> LocalProcessManager.LocalProcess:
        """Print '_DMESG_LINES' instead of running 'command'."""

        self.su_args.append(su)
        cmd = "printf %s " + shlex.quote("".join(_DMESG_LINES))
        return super()._run_async(cmd, cwd=cwd, stdin=stdin, stdout=stdout, stderr=stderr,
                                  env=env, newgrp=newgrp, su=su)

def test_captured():
    """Test the 'captured' argument, the previously captured output to compare new output to."""

    with _FakeDmesgProcessManager() as pman:
        with Dmesg.Dmesg(pman=pman) as dmesg:
            assert dmesg.get_new_messages(join=False) == list(_DMESG_LINES)

        with Dmesg.Dmesg(pman=pman, captured=_DMESG_LINES[:2]) as dmesg:
            assert dmesg.get_new_messages() == _DMESG_LINES[2]

        # A capture by one object works as the 'captured' argument of another object.
        with Dmesg.Dmesg(pman=pman) as dmesg:
            dmesg.run(capture=True)
            captured = dmesg.captured
        with Dmesg.Dmesg(pman=pman, captured=captured) as dmesg:
            assert not dmesg.get_new_messages()

def test_su(monkeypatch: pytest.MonkeyPatch):
    """
    Test the 'su' argument, which makes 'dmesg' run with superuser privileges.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """

    with _FakeDmesgProcessManager() as pman:
        with Dmesg.Dmesg(pman=pman) as dmesg:
            dmesg.run()
        assert pman.su_args == [False]

        # Claim superuser access, so that the command runs without 'sudo'.
        monkeypatch.setattr(pman, "is_superuser", lambda: True)
        with Dmesg.Dmesg(pman=pman, su=True) as dmesg:
            assert dmesg.run() == list(_DMESG_LINES)
        assert pman.su_args == [False, True]

        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: False)
        with Dmesg.Dmesg(pman=pman, su=True) as dmesg, pytest.raises(ErrorPermissionDenied):
            dmesg.run()
