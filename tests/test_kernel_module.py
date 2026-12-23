# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'KernelModule' module. The tests use fake 'modprobe', 'rmmod', and 'dmesg' commands
and do not need a host.
"""

from __future__ import annotations

import subprocess
import typing

import pytest

from pepclibs.helperlibs import Dmesg, KernelModule, LocalProcessManager
from pepclibs.helperlibs.Exceptions import ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import IO, Final

# A module name that is not in '/proc/modules'.
_MODNAME: Final = "pepc_test_no_such_module"

class _FakeCmdProcessManager(LocalProcessManager.LocalProcessManager):
    """
    A local process manager that runs 'echo line' instead of every command, and records the
    commands and their 'su' argument values in 'cmds'.
    """

    def __init__(self):
        """Initialize a class instance."""

        super().__init__()
        self.cmds: list[tuple[str, bool]] = []

    def _run_async(self,
                   command: str | Path,
                   cwd: str | Path | None = None,
                   stdin: IO | int = subprocess.PIPE,
                   stdout: IO | int = subprocess.PIPE,
                   stderr: IO | int = subprocess.PIPE,
                   env: Mapping[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> LocalProcessManager.LocalProcess:
        """Record 'command' and 'su', and run 'echo line' instead of 'command'."""

        self.cmds.append((str(command).split()[0], su))
        return super()._run_async("echo line", cwd=cwd, stdin=stdin, stdout=stdout, stderr=stderr,
                                  env=env, newgrp=newgrp, su=su)

def test_su(monkeypatch: pytest.MonkeyPatch):
    """
    Test that loading and unloading a module runs 'modprobe', 'rmmod', and 'dmesg' with superuser
    privileges.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """

    with _FakeCmdProcessManager() as pman:
        # Claim superuser access, so that the commands run without 'sudo'.
        monkeypatch.setattr(pman, "is_superuser", lambda: True)

        with KernelModule.KernelModule(_MODNAME, pman=pman) as kmod:
            kmod.load()
            assert pman.cmds == [("dmesg", True), ("modprobe", True)]

            pman.cmds.clear()
            monkeypatch.setattr(kmod, "is_loaded", lambda: True)
            kmod.unload()
            assert pman.cmds == [("rmmod", True)]

def test_su_dmesg_obj(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a 'Dmesg' object passed to the constructor is used as is, without superuser
    privileges forced on it.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """

    with _FakeCmdProcessManager() as pman:
        monkeypatch.setattr(pman, "is_superuser", lambda: True)

        with Dmesg.Dmesg(pman=pman) as dmesg, \
             KernelModule.KernelModule(_MODNAME, pman=pman, dmesg=dmesg) as kmod:
            kmod.load()
            assert pman.cmds == [("dmesg", False), ("modprobe", True)]

@pytest.mark.parametrize("dmesg", (True, False))
def test_no_su(monkeypatch: pytest.MonkeyPatch, dmesg: bool):
    """
    Test that loading a module without superuser access raises 'ErrorPermissionDenied' at the first
    command, which is 'dmesg' if the 'KernelModule' object has its own 'Dmesg' object.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        dmesg: The 'dmesg' argument of the 'KernelModule' constructor.
    """

    with _FakeCmdProcessManager() as pman:
        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: False)

        with KernelModule.KernelModule(_MODNAME, pman=pman, dmesg=dmesg) as kmod, \
             pytest.raises(ErrorPermissionDenied):
            kmod.load()

        if dmesg:
            assert pman.cmds == [("dmesg", True)]
        else:
            assert pman.cmds == [("modprobe", True)]
