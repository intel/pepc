# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Test that closing a 'LocalProcessManager' process reaps the process and closes its output pipes,
unless the process keeps running.

The test commands run through '/bin/sh', which may be 'dash', not 'bash'. Refer to the
'_ProcessManagerBase' module docstring for the pitfalls.
"""

from __future__ import annotations

import contextlib
import os
import signal
import time
import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import LocalProcessManager
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    import subprocess
    from typing import Any, NoReturn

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

def _wait_dead(pid: int) -> None:
    """
    Wait for a process that is not a child of the test to exit or to become a zombie.

    Args:
        pid: The PID of the process.
    """

    deadline = time.monotonic() + 10
    while True:
        try:
            stat = Path(f"/proc/{pid}/stat").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            return

        # The process state follows the command name, for example 'Z' in '1250 (sleep) Z 1 ...'.
        if stat.rsplit(b")", 1)[-1].split()[0] == b"Z":
            return

        assert time.monotonic() < deadline, f"PID {pid} did not exit"
        time.sleep(0.01)

def test_local_close_kill_descendants():
    """Test that closing a running process kills its descendants, and closes its pipes."""

    with LocalProcessManager.LocalProcessManager() as pman:
        with pman.run_async("sh -c 'sleep 100 & echo $!; wait' & wait") as proc:
            pobj = proc.pobj

            stdout, _, _ = proc.wait(timeout=10, lines=(1, 0), join=False)
            grandchild_pid = int(stdout[0])

        try:
            assert pobj.returncode == -signal.SIGKILL, "The killed process was not reaped"
            _wait_dead(grandchild_pid)
            assert pobj.stdout and pobj.stdout.closed, "The stdout pipe is open"
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.kill(grandchild_pid, signal.SIGKILL)

def test_local_close_kill_sudo():
    """Test that closing a running process that runs through 'sudo' kills the command."""

    with LocalProcessManager.LocalProcessManager() as pman:
        if pman.is_superuser() or not pman.has_passwdless_sudo():
            pytest.skip("A non-root user with passwordless 'sudo' is required")

        # '$$' is the PID of the shell that 'sudo' starts, and 'exec' replaces the shell with the
        # command, so the command runs as a child of 'sudo'.
        with pman.run_async("echo $$; exec sleep 100", su=True) as proc:
            pobj = proc.pobj

            stdout, _, _ = proc.wait(timeout=10, lines=(1, 0), join=False)
            cmd_pid = int(stdout[0])

        try:
            _wait_dead(cmd_pid)
        except BaseException:
            pman.run(f"kill -9 {cmd_pid}", su=True)
            raise

        assert pobj.stdout and pobj.stdout.closed, "The stdout pipe is open"

def test_local_close_kill_sudo_no_descendants(monkeypatch: pytest.MonkeyPatch):
    """
    Test that closing a running process that runs through 'sudo' kills the process when getting its
    descendants is interrupted.
    """

    def _get_descendants() -> NoReturn:
        """
        Fail like 'LocalProcess._get_descendants()' interrupted by Ctrl-C.

        Raises:
            KeyboardInterrupt: Always.
        """

        raise KeyboardInterrupt()

    cmds: list[str] = []

    with LocalProcessManager.LocalProcessManager() as pman:
        proc = pman.run_async("exec sleep 100")

        # Pretend that the process runs through 'sudo', and record the kill commands instead of
        # running them with superuser privileges.
        proc.sudo = True
        monkeypatch.setattr(proc, "_get_descendants", _get_descendants)
        monkeypatch.setattr(proc, "_run_kill_cmd", lambda cmd, **_kwargs: cmds.append(cmd))

        try:
            with pytest.raises(KeyboardInterrupt):
                proc.close()

            assert cmds == [f"kill -9 {proc.pid}"], f"Unexpected kill commands: {cmds}"
        finally:
            monkeypatch.undo()
            proc.sudo = False
            # Finish the interrupted 'close()'.
            proc.close()

@pytest.mark.parametrize("exc", (Error("Failed to get descendants"), KeyboardInterrupt()))
def test_local_close_kill_no_descendants(monkeypatch: pytest.MonkeyPatch, exc: BaseException):
    """
    Test that closing a running process kills it when getting its descendants fails or is
    interrupted.
    """

    def _get_descendants(*_: Any, **__: Any) -> NoReturn:
        """
        Fail like 'get_descendants()' with 'exc'.

        Raises:
            BaseException: Always.
        """

        raise exc

    with LocalProcessManager.LocalProcessManager() as pman:
        proc = pman.run_async("exec sleep 100")
        pobj = proc.pobj
        monkeypatch.setattr(pman, "get_descendants", _get_descendants)

        try:
            if isinstance(exc, KeyboardInterrupt):
                ctx: contextlib.AbstractContextManager = pytest.raises(KeyboardInterrupt)
            else:
                ctx = contextlib.nullcontext()
            with ctx:
                proc.close()

            assert pobj.wait(timeout=10) == -signal.SIGKILL, "The process was not killed"
        finally:
            monkeypatch.undo()
            if isinstance(exc, KeyboardInterrupt):
                # Finish the interrupted 'close()'.
                proc.close()

def test_local_close_child_holds_pipes():
    """
    Test that closing a process does not close its output pipes while a detached child of the
    process keeps them open and a stream fetcher thread reads them.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        # The subshell exits right away, so the child gets a new parent and is no longer a
        # descendant of the process.
        proc = pman.run_async("(sleep 100 & echo $!); exec sleep 100")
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
