# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Test that closing a 'LocalProcessManager' process reaps the process and closes its output pipes,
unless the process keeps running.
"""

from __future__ import annotations

import os
import signal
import time
import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager

if typing.TYPE_CHECKING:
    import subprocess

# A 'Popen' object or a pipe that nobody closed causes a 'ResourceWarning' when it is freed.
pytestmark = pytest.mark.filterwarnings("error::ResourceWarning",
                                        "error::pytest.PytestUnraisableExceptionWarning")

def _wait_exited(pobj: subprocess.Popen):
    """
    Wait for a process to exit without reaping it.

    Args:
        pobj: The 'Popen' object of the process.
    """

    deadline = time.monotonic() + 10
    while not os.waitid(os.P_PID, pobj.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
        assert time.monotonic() < deadline, f"PID {pobj.pid} did not exit"
        time.sleep(0.01)

def test_local_close_run():
    """Test that running a command leaves no unclosed pipes."""

    with LocalProcessManager.LocalProcessManager() as pman:
        assert pman.run_verify("echo hello")[0] == "hello\n"

def test_local_close_exited():
    """Test that closing an exited process that was not waited for reaps it."""

    with LocalProcessManager.LocalProcessManager() as pman:
        with pman.run_async("true") as proc:
            pobj = proc.pobj
            _wait_exited(pobj)

        assert pobj.returncode == 0, "The exited process was not reaped"
        assert pobj.stdout and pobj.stdout.closed, "The stdout pipe is open"
        assert pobj.stderr and pobj.stderr.closed, "The stderr pipe is open"

def test_local_close_kill():
    """Test that closing a running process kills it, reaps it, and closes its pipes."""

    with LocalProcessManager.LocalProcessManager() as pman:
        with pman.run_async("sleep 100") as proc:
            pobj = proc.pobj

            # Start the stream fetcher threads.
            proc.wait(timeout=0.1)

        assert pobj.returncode == -signal.SIGKILL, "The killed process was not reaped"
        assert pobj.stdout and pobj.stdout.closed, "The stdout pipe is open"
        assert pobj.stderr and pobj.stderr.closed, "The stderr pipe is open"

def test_local_close_running():
    """Test that closing a process with 'kill_on_close' unset does not wait for the process."""

    with LocalProcessManager.LocalProcessManager() as pman:
        proc = pman.run_async("sleep 100")
        pobj = proc.pobj
        proc.kill_on_close = False

        start = time.monotonic()
        proc.close()
        assert time.monotonic() - start < 0.5, "Closing a running process waited for it"

        try:
            assert pobj.poll() is None, "The process does not run"
            assert pobj.stdout and not pobj.stdout.closed, "The pipe of a running process is closed"
        finally:
            # Do not use 'communicate()': 'close()' closed the standard input, and 'communicate()'
            # fails on a closed standard input before Python 3.13.
            pobj.kill()
            pobj.wait()
            for stream in (pobj.stdout, pobj.stderr):
                if stream:
                    stream.close()

def test_local_close_child_holds_pipes():
    """
    Test that closing a process does not close its output pipes while a child of the process keeps
    them open and a stream fetcher thread reads them.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        proc = pman.run_async("sleep 100 & echo $!; exec sleep 100")
        pobj = proc.pobj

        stdout, _, _ = proc.wait(timeout=10, lines=(1, 0), join=False)
        child_pid = int(stdout[0])
        # pylint: disable-next=protected-access
        threads = [thread for thread in proc._threads if thread]

        try:
            proc.close()

            assert pobj.returncode == -signal.SIGKILL, "The killed process was not reaped"
            assert pobj.stdout and not pobj.stdout.closed, \
                   "The pipe that a child of the process keeps open is closed"
        finally:
            os.kill(child_pid, signal.SIGKILL)
            for thread in threads:
                thread.join(timeout=10)
            for stream in (pobj.stdout, pobj.stderr):
                if stream:
                    stream.close()
