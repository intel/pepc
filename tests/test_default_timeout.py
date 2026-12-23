# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the process manager default timeout that do not need a host. The tests use local process
managers and an SSH server that runs in the test process.
"""

from __future__ import annotations

import subprocess
import time
import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import Dmesg, LocalProcessManager, _DetachedProcess
from pepclibs.helperlibs.Exceptions import ErrorBadFormat, ErrorTimeOut
from tests import _TestFakeSSHServer

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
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
                   env: Mapping[str, str] | None = None,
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

def test_sftp_default_timeout(tmp_path: Path):
    """Test that SFTP file operations honor the default timeout."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        assert pman.read_file("/hello") == _TestFakeSSHServer.HELLO_DATA.decode()

        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut) as excinfo:
            pman.read_file("/frozen-read")
        assert "127.0.0.1" in str(excinfo.value)
        with pytest.raises(ErrorTimeOut):
            pman.read_file("/frozen-open")

        dproc = _DetachedProcess.DetachedProcess(pman, "true", 1, 1, 1, 1, Path("/frozen-read"),
                                                 None, None, False)
        with pytest.raises(ErrorTimeOut):
            dproc.read_stdout()
        assert time.monotonic() - start_time < 10

        # A new SFTP session replaces the one that timed out.
        assert pman.read_file("/hello") == _TestFakeSSHServer.HELLO_DATA.decode()

def test_sftp_line_read_timeout(tmp_path: Path):
    """Test that the SFTP line read methods and iteration honor the default timeout."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        start_time = time.monotonic()
        for method in ("readline", "readlines", "__next__"):
            with pman.open("/frozen-read", "r") as fobj, pytest.raises(ErrorTimeOut):
                getattr(fobj, method)()
        assert time.monotonic() - start_time < 10

        # A new SFTP session replaces the one that timed out.
        assert pman.read_file("/hello") == _TestFakeSSHServer.HELLO_DATA.decode()

def test_sftp_session_timeout(tmp_path: Path):
    """Test that establishing an SFTP session does not wait forever for a frozen host."""

    server = _TestFakeSSHServer.FakeSSHServer(freeze_subsystem=True)
    with server, _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        # Opening the SFTP session waits for the connection timeout.
        pman.connection_timeout = 1

        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut):
            pman.read_file("/hello")
        assert time.monotonic() - start_time < 8
