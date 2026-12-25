# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for detached processes started by the process manager 'run_detached()' method.

The test commands run through '/bin/sh', which may be 'dash', not 'bash'. Refer to the
'_ProcessManagerBase' module docstring for the pitfalls.
"""

from __future__ import annotations

import shlex
import signal
import time
import typing

import pytest

from pepclibs.helperlibs import Trivial, _DetachedProcess, _ProcessBase
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported, ErrorTimeOut
from tests import _TestCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from pathlib import Path
    from typing import Final

    from pepclibs.helperlibs.ProcessManager import DetachedProcessType, ProcessManagerType
    from tests._TestCommon import CommonTestParamsTypedDict

# The timeout for waiting for detached processes in seconds.
_TIMEOUT: Final = 16

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[CommonTestParamsTypedDict, None, None]:
    """
    Generate a dictionary with testing parameters.

    Establish a connection to the host described by 'hostspec' and build a dictionary of parameters
    required for testing.

    Args:
        hostspec: Host specification used to establish the connection.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary containing test parameters.
    """

    with _TestCommon.get_pman(hostspec, username=username) as pman:
        params = _TestCommon.build_params(pman)
        yield params

def _cleanup_detached(pman: ProcessManagerType,
                      dprocs: Sequence[DetachedProcessType],
                      tmpdir: Path):
    """
    Kill the detached processes that still run and remove the temporary directory.

    Args:
        pman: The process manager to use.
        dprocs: The detached processes to kill.
        tmpdir: The temporary directory to remove.
    """

    for dproc in dprocs:
        dproc.pman = pman
        dproc.signal(signal.SIGKILL)

    pman.rmtree(tmpdir)

def _wait_for_detached(dproc: DetachedProcessType, exited: bool = True) -> None:
    """
    Wait for a detached process to exit or to write its exit code.

    Args:
        dproc: The detached process to wait for.
        exited: If True, wait until the process is not running. If False, wait until the process
                writes its exit code.
    """

    start_time = time.monotonic()
    while time.monotonic() - start_time < _TIMEOUT:
        if exited:
            if not dproc.is_running():
                return
        elif dproc.get_exitcode() is not None:
            return
        time.sleep(0.1)

    assert False, f"Timed out waiting for detached process {dproc.pid}:\n  {dproc.cmd}"

def test_run_detached_survives_pman(params: CommonTestParamsTypedDict,
                                    hostspec: str,
                                    username: str):
    """
    Test that 'run_detached()' returns right away, and that the detached process keeps running
    after the process manager that started it is closed.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        # The command prints "alive" only after the marker file appears, and the test creates it
        # only after the process manager that started the command is closed.
        marker_q = shlex.quote(str(tmpdir / "marker"))
        cmd = f"while [ ! -e {marker_q} ]; do sleep 0.1; done; echo alive; exec sleep 30"
        with _TestCommon.get_pman(hostspec, username=username) as start_pman:
            start_time = time.monotonic()
            dproc = start_pman.run_detached(cmd, tmpdir / "stdout")
            dprocs.append(dproc)
            assert time.monotonic() - start_time < _TIMEOUT

        dproc.pman = pman
        assert dproc.is_running()

        pman.run_verify(f"touch {marker_q}")
        start_time = time.monotonic()
        while dproc.read_stdout() != "alive\n" and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)
        assert dproc.read_stdout() == "alive\n"
        assert dproc.is_running()

        # After "alive", the command process execs 'sleep', so 'dproc.pid' must show 'sleep'.
        comm_path = f"/proc/{dproc.pid}/comm"
        start_time = time.monotonic()
        comm = pman.read_file(comm_path).strip()
        while comm != "sleep" and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)
            comm = pman.read_file(comm_path).strip()
        assert comm == "sleep", f"Process {dproc.pid} runs '{comm}', expected 'sleep'"

        # The wrapper shell waits for the detached process even without the exit code file. The
        # detached process leads its own process group, and the wrapper shell is not in it.
        assert dproc.pgid == dproc.pid
        wrapper_stat = pman.read_file(f"/proc/{dproc.wrapper_pid}/stat")
        _, _, wrapper_pgid, wrapper_start_time = _DetachedProcess.parse_proc_stat(wrapper_stat,
                                                                                  "stat")
        assert wrapper_pgid != dproc.pgid
        assert wrapper_start_time == dproc.wrapper_start_time
        assert dproc.wrapper_start_time <= dproc.start_time

        with pytest.raises(Error):
            dproc.get_exitcode()

        assert dproc.signal()
        _wait_for_detached(dproc)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_output_exitcode(params: CommonTestParamsTypedDict):
    """Test the standard output file and the exit code file of a detached process."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        cmd = "echo out; echo err >&2; exit 3"
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)

        assert dproc.get_exitcode() == 3
        assert dproc.read_stdout() == "out\nerr\n"

        _wait_for_detached(dproc)
        assert not dproc.signal()

        # The exit code file is truncated before the command starts.
        cmd = "sleep 30"
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        assert dproc.get_exitcode() is None

        assert dproc.signal()
        _wait_for_detached(dproc)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_stderr(params: CommonTestParamsTypedDict):
    """Test the standard error file of a detached process."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        cmd = "echo out; echo err >&2"
        dproc = pman.run_detached(cmd, tmpdir / "stdout", stderr_path=tmpdir / "stderr",
                                  exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)

        assert dproc.get_exitcode() == 0
        assert dproc.read_stdout() == "out\n"
        assert dproc.read_stderr() == "err\n"

        # Without the standard error file, the standard error goes to the standard output file.
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)

        assert dproc.read_stdout() == "out\nerr\n"
        with pytest.raises(Error):
            dproc.read_stderr()
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_signal(params: CommonTestParamsTypedDict):
    """
    Test that 'signal()' kills the detached process and the processes it started, and that the exit
    code of the detached process is still available.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            # Start a child process and print its PID to the log.
            cmd = "sleep 30 & echo $!; wait"
            dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
            dprocs.append(dproc)

            start_time = time.monotonic()
            while not dproc.read_stdout() and time.monotonic() - start_time < _TIMEOUT:
                time.sleep(0.1)

            child_pid = Trivial.str_to_int(dproc.read_stdout().strip(), base=10, what="child PID")
            assert pman.exists(f"/proc/{child_pid}")

            assert dproc.signal(sig)

            # The signal does not reach the wrapper shell, so it writes the exit code.
            assert dproc.wait_exitcode(_TIMEOUT) == 128 + sig
            _wait_for_pid_exit(pman, child_pid)
            assert not dproc.signal()
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_signal_exited(params: CommonTestParamsTypedDict,
                                    monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'signal()' returns False if the detached process exits after the 'is_running()'
    check and before the signal is sent.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        dproc = pman.run_detached("true", tmpdir / "stdout")
        dprocs.append(dproc)
        _wait_for_detached(dproc)

        # Emulate the race: the first 'is_running()' check still finds the process running.
        real_is_running = dproc.is_running
        calls: list[bool] = []

        def _is_running_once() -> bool:
            """Return True on the first call, and the real result after that."""

            if not calls:
                calls.append(True)
                return True
            return real_is_running()

        monkeypatch.setattr(dproc, "is_running", _is_running_once)
        assert not dproc.signal()
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_pid(params: CommonTestParamsTypedDict):
    """
    Test that the PID of a detached process is the PID of the command, with and without the exit
    code file.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        for exitcode_path in ("", tmpdir / "exitcode"):
            # The command prints its own PID to the log.
            dproc = pman.run_detached("echo $$; sleep 30", tmpdir / "stdout",
                                      exitcode_path=exitcode_path)
            dprocs.append(dproc)

            start_time = time.monotonic()
            while not dproc.read_stdout() and time.monotonic() - start_time < _TIMEOUT:
                time.sleep(0.1)

            pid = Trivial.str_to_int(dproc.read_stdout().strip(), base=10, what="command PID")
            assert pid == dproc.pid

            assert dproc.signal()
            _wait_for_detached(dproc)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def _wait_for_pid_exit(pman: ProcessManagerType, pid: int):
    """
    Wait for a process to exit.

    Args:
        pman: The process manager to use.
        pid: The PID of the process to wait for.
    """

    start_time = time.monotonic()
    while pman.exists(f"/proc/{pid}") and time.monotonic() - start_time < _TIMEOUT:
        time.sleep(0.1)

    assert not pman.exists(f"/proc/{pid}"), f"Timed out waiting for PID {pid} to exit"

def test_run_detached_interrupt_before_go(params: CommonTestParamsTypedDict,
                                          monkeypatch: pytest.MonkeyPatch):
    """
    Test that the command does not run if 'run_detached()' is interrupted before it sends the "go"
    line.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    real_parse_proc_stat = _DetachedProcess.parse_proc_stat
    pids: list[int] = []

    def _parse_and_interrupt(stat: str, what: str) -> tuple[int, str, int, int]:
        """Record the PID of the detached process and emulate Ctrl-C."""

        pids.append(real_parse_proc_stat(stat, what)[0])
        raise KeyboardInterrupt

    monkeypatch.setattr(_DetachedProcess, "parse_proc_stat", _parse_and_interrupt)

    try:
        marker_path = tmpdir / "ran"
        with pytest.raises(KeyboardInterrupt):
            pman.run_detached(f"touch {marker_path}", tmpdir / "stdout")

        # The detached process reads end of file instead of "go" and exits without running the
        # command.
        _wait_for_pid_exit(pman, pids[0])
        assert not pman.exists(marker_path)
    finally:
        pman.rmtree(tmpdir)

def test_run_detached_interrupt_after_go(params: CommonTestParamsTypedDict,
                                         monkeypatch: pytest.MonkeyPatch):
    """
    Test that the detached process is killed if 'run_detached()' is interrupted after it sends the
    "go" line.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    real_parse_proc_stat = _DetachedProcess.parse_proc_stat
    real_wait = _ProcessBase.ProcessBase.wait
    stats: list[tuple[int, str, int, int]] = []
    interrupted: list[bool] = []

    def _parse_and_record(stat: str, what: str) -> tuple[int, str, int, int]:
        """Record the parsed '/proc/<pid>/stat' line."""

        result = real_parse_proc_stat(stat, what)
        stats.append(result)
        return result

    def _wait_and_interrupt(self: _ProcessBase.ProcessBase, *args, **kwargs):
        """Emulate Ctrl-C in the first 'wait()' after the detached process PID is parsed."""

        if stats and not interrupted:
            interrupted.append(True)
            raise KeyboardInterrupt
        return real_wait(self, *args, **kwargs)

    monkeypatch.setattr(_DetachedProcess, "parse_proc_stat", _parse_and_record)
    monkeypatch.setattr(_ProcessBase.ProcessBase, "wait", _wait_and_interrupt)

    try:
        for exitcode_path in ("", tmpdir / "exitcode"):
            stats.clear()
            interrupted.clear()

            with pytest.raises(KeyboardInterrupt):
                pman.run_detached("sleep 30", tmpdir / "stdout", exitcode_path=exitcode_path)

            # The detached process is killed, and then the wrapper shell exits.
            pid = stats[0][0]
            wrapper_pid = stats[1][0]
            _wait_for_pid_exit(pman, pid)
            _wait_for_pid_exit(pman, wrapper_pid)
    finally:
        pman.rmtree(tmpdir)

def test_run_detached_pid_reuse(params: CommonTestParamsTypedDict):
    """Test that a detached process with a different start time is treated as not running."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout")
        dprocs.append(dproc)
        assert dproc.is_running()

        # Emulate PID reuse: the process with the PID has a different start time.
        dproc.start_time += 1
        assert not dproc.is_running()
        assert not dproc.signal()
        assert pman.exists(f"/proc/{dproc.pid}")

        dproc.start_time -= 1
        assert dproc.signal()
        _wait_for_detached(dproc)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_cwd_env(params: CommonTestParamsTypedDict):
    """Test the 'cwd' and 'env' arguments of the 'run_detached()' method."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        env = {"TEST_DETACHED_VAR": "a b'c\"d$e"}
        cmd = 'echo "$TEST_DETACHED_VAR"; pwd'
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode",
                                  cwd="/etc", env=env)
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)

        assert dproc.get_exitcode() == 0
        assert dproc.read_stdout() == f"{env['TEST_DETACHED_VAR']}\n/etc\n"

        # A bad working directory makes the command fail, but the exit code is still written.
        dproc = pman.run_detached("true", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode",
                                  cwd=tmpdir / "bogus")
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)
        assert dproc.get_exitcode() != 0
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_bad_paths(params: CommonTestParamsTypedDict):
    """
    Test that 'run_detached()' fails if the standard output file, the standard error file, or the
    exit code file cannot be created.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    try:
        with pytest.raises(Error, match="bogus"):
            pman.run_detached("true", tmpdir / "bogus" / "stdout")

        with pytest.raises(Error, match="bogus"):
            pman.run_detached("true", tmpdir / "stdout", stderr_path=tmpdir / "bogus" / "stderr")

        with pytest.raises(Error, match="bogus"):
            pman.run_detached("true", tmpdir / "stdout",
                              exitcode_path=tmpdir / "bogus" / "exitcode")
    finally:
        pman.rmtree(tmpdir)

def test_run_detached_su(params: CommonTestParamsTypedDict):
    """Test the 'su' argument of the 'run_detached()' method."""

    pman = params["pman"]
    if not pman.has_su():
        pytest.skip("No root access or passwordless sudo available")

    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        dproc = pman.run_detached("id -u", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode",
                                  su=True)
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)

        assert dproc.get_exitcode() == 0
        assert dproc.read_stdout() == "0\n"

        dproc = pman.run_detached("sleep 30", tmpdir / "stdout", su=True)
        dprocs.append(dproc)
        assert dproc.is_running()

        assert dproc.signal()
        _wait_for_detached(dproc)
    finally:
        # The directory belongs to the user, so the user can remove the files created by root.
        _cleanup_detached(pman, dprocs, tmpdir)

def test_run_detached_default_signals(params: CommonTestParamsTypedDict,
                                      monkeypatch: pytest.MonkeyPatch):
    """
    Test that a detached command starts with the default action for all signals, and gets the
    signals it handles.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        # The shell runs 'grep' directly, so '/proc/self' is the 'grep' process.
        cmd = "grep SigIgn /proc/self/status"
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        _wait_for_detached(dproc, exited=False)
        assert dproc.read_stdout() == "SigIgn:\t0000000000000000\n"

        # A command that handles SIGINT gets it, and its exit code is available.
        cmd = "trap 'echo got SIGINT; exit 7' INT; echo ready; while :; do sleep 0.1; done"
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)

        start_time = time.monotonic()
        while dproc.read_stdout() != "ready\n" and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)

        assert dproc.signal(signal.SIGINT)
        assert dproc.wait_exitcode(_TIMEOUT) == 7
        assert dproc.read_stdout() == "ready\ngot SIGINT\n"

        monkeypatch.setattr(pman, "_env_default_signal", False)
        with pytest.raises(ErrorNotSupported):
            pman.run_detached("true", tmpdir / "stdout")
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_wait_exitcode_finish(params: CommonTestParamsTypedDict, hostspec: str, username: str):
    """Test that 'wait_exitcode()' returns the exit code of a detached process that finishes."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        # The process manager that started the process is closed before the wait.
        with _TestCommon.get_pman(hostspec, username=username) as start_pman:
            dproc = start_pman.run_detached("sleep 1; exit 5", tmpdir / "stdout",
                                            exitcode_path=tmpdir / "exitcode")
            dprocs.append(dproc)

        dproc.pman = pman
        assert dproc.is_running()
        assert dproc.wait_exitcode(_TIMEOUT) == 5

        # The process and the wrapper shell exited before the wait.
        dproc = pman.run_detached("exit 4", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        _wait_for_pid_exit(pman, dproc.wrapper_pid)
        assert dproc.wait_exitcode(0) == 4

        with pytest.raises(Error):
            dproc.wait_exitcode(-1)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def test_wait_exitcode_timeout(params: CommonTestParamsTypedDict):
    """Test that 'wait_exitcode()' raises 'ErrorTimeOut' if a detached process does not finish."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)

        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut):
            dproc.wait_exitcode(1)
        elapsed = time.monotonic() - start_time
        assert 1 <= elapsed < _TIMEOUT

        with pytest.raises(ErrorTimeOut):
            dproc.wait_exitcode(0)
        assert dproc.is_running()
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)

def _check_exitcode_never_available(dproc: DetachedProcessType):
    """
    Check that 'wait_exitcode()' raises right away for a detached process that will never have an
    exit code, instead of waiting for the timeout.

    Args:
        dproc: The detached process to check.
    """

    start_time = time.monotonic()
    with pytest.raises(Error) as excinfo:
        dproc.wait_exitcode(_TIMEOUT * 4)
    assert not isinstance(excinfo.value, ErrorTimeOut)
    assert time.monotonic() - start_time < _TIMEOUT

def test_wait_exitcode_never(params: CommonTestParamsTypedDict):
    """
    Test that 'wait_exitcode()' raises right away if the exit code of a detached process is never
    written.
    """

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        # Only the wrapper shell is killed, and the process keeps running.
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        pman.run_verify(f"kill -9 {dproc.wrapper_pid}")
        _wait_for_pid_exit(pman, dproc.wrapper_pid)
        _check_exitcode_never_available(dproc)
        assert dproc.is_running()

        # Then the process is killed too.
        assert dproc.signal(signal.SIGKILL)
        _wait_for_detached(dproc)
        _check_exitcode_never_available(dproc)

        # The process was started without an exit code file.
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout")
        dprocs.append(dproc)
        _check_exitcode_never_available(dproc)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)
