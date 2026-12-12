#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the 'Systemctl' module."""

from __future__ import annotations

import shlex
import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import LocalProcessManager, Systemctl
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from typing import Any

def test_unit_name_quoting(monkeypatch: pytest.MonkeyPatch):
    """
    Test that unit names with shell special characters reach 'systemctl' as a single unchanged
    argument.
    """

    unit = "it's $(touch x) a.service"
    commands: list[str] = []

    def _which(*_args: Any, **_kwargs: Any) -> Path:
        """Return a fake 'systemctl' path."""

        return Path("/usr/bin/systemctl")

    def _run(cmd: str, *_args: Any, **_kwargs: Any) -> tuple[str, str, int]:
        """Record the command and report the unit as inactive."""

        commands.append(cmd)
        return "inactive\n", "", 3

    def _run_verify(cmd: str, *_args: Any, **_kwargs: Any) -> tuple[str, str]:
        """Record the command and succeed."""

        commands.append(cmd)
        return "", ""

    with LocalProcessManager.LocalProcessManager() as pman:
        monkeypatch.setattr(pman, "which", _which)
        monkeypatch.setattr(pman, "run", _run)
        monkeypatch.setattr(pman, "run_verify", _run_verify)

        # The unit stays inactive after 'start', so 'start()' also runs 'systemctl status'.
        with Systemctl.Systemctl(pman=pman) as systemctl, \
             pytest.raises(Error, match="Failed to start systemd unit"):
            systemctl.start(unit)

    actions = [shlex.split(cmd)[1] for cmd in commands]
    assert actions == ["start", "is-active", "status"], \
           f"Unexpected 'systemctl' commands: {commands}"

    for cmd in commands:
        args = shlex.split(cmd)
        assert args[-2:] == ["--", unit], f"The unit name was not quoted correctly in '{cmd}'"
