# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the process manager default timeout that do not need a host. The tests use local process
managers only.
"""

from __future__ import annotations

import subprocess
import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import Dmesg, LocalProcessManager, _DetachedProcess
from pepclibs.helperlibs.Exceptions import ErrorBadFormat, ErrorTimeOut

if typing.TYPE_CHECKING:
    from typing import IO

def test_default_timeout_init():
    """Test the 'default_timeout' argument of the process manager constructor."""

    with LocalProcessManager.LocalProcessManager(default_timeout=1) as pman, \
         pytest.raises(ErrorTimeOut):
        pman.run("sleep 10")

    with pytest.raises(ErrorBadFormat):
        LocalProcessManager.LocalProcessManager(default_timeout=0)

class _SlowLocalProcessManager(LocalProcessManager.LocalProcessManager):
    """A local process manager that runs 'sleep 10' instead of every command."""

    def _run_async(self,
                   command: str | Path,
                   cwd: str | Path | None = None,
                   stdin: IO | int = subprocess.PIPE,
                   stdout: IO | int = subprocess.PIPE,
                   stderr: IO | int = subprocess.PIPE,
                   env: dict[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> LocalProcessManager.LocalProcess:
        """Run 'sleep 10' instead of 'command'."""

        return super()._run_async("sleep 10", cwd=cwd, stdin=stdin, stdout=stdout, stderr=stderr,
                                  env=env, newgrp=newgrp, su=su)

def test_default_timeout_users():
    """Test that process manager users that do not pass a timeout honor the default timeout."""

    with _SlowLocalProcessManager(default_timeout=1) as pman, Dmesg.Dmesg(pman=pman) as dmesg:
        with pytest.raises(ErrorTimeOut):
            dmesg.run()
        with pytest.raises(ErrorTimeOut):
            dmesg.get_new_messages()

        # Use a process in a new session as the detached process, so that 'signal()' cannot reach
        # the test process even if the process manager runs the real 'kill' command.
        with subprocess.Popen(["sleep", "30"], start_new_session=True) as sleep_proc:
            try:
                stat_line = pman.read_file(f"/proc/{sleep_proc.pid}/stat")
                what = "'sleep' stat"
                pid, _, _, start_time = _DetachedProcess.parse_proc_stat(stat_line, what)
                dproc = _DetachedProcess.DetachedProcess(pman, "sleep 30", pid, start_time, pid,
                                                         start_time, Path("/dev/null"), None,
                                                         None, False)
                with pytest.raises(ErrorTimeOut):
                    dproc.signal()
            finally:
                sleep_proc.kill()
