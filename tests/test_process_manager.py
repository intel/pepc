# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'LocalProcessManager' and 'SSHProcessManager' modules.

The test commands run through '/bin/sh', which may be 'dash', not 'bash'. Refer to the
'_ProcessManagerBase' module docstring for the pitfalls.
"""

from __future__ import annotations

import errno
import functools
import io
import logging
import os
import shlex
import signal
import stat
import time
import typing
from pathlib import Path
from types import MappingProxyType

import pytest

from pepclibs.helperlibs import (
    LocalProcessManager,
    SSHProcessManager,
    Trivial,
    _ProcessManagerBase,
    _SSHProcess,
)
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorConnect,
    ErrorExists,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorTimeOut,
)
from tests import _TestCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any, Final, NoReturn

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from tests._TestCommon import CommonTestParamsTypedDict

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

def test_get_envar(params: CommonTestParamsTypedDict, monkeypatch: pytest.MonkeyPatch):
    """Test the 'get_envar()' method."""

    pman = params["pman"]

    # Use 'PATH', because some environments, such as containers, do not set 'SHELL'.
    path = pman.get_envar("PATH")
    assert isinstance(path, str) and path, f"Bad 'PATH' value {path!r}{pman.hostmsg}"

    name = "PEPC_TEST_UNSET_ENVAR"
    value = pman.get_envar(name)
    assert value is None, f"Variable '{name}' is set to {value!r}{pman.hostmsg}"

    if not pman.is_remote:
        # An empty variable is the same as an unset one.
        monkeypatch.setenv(name, "")
        value = pman.get_envar(name)
        assert value is None, f"Got {value!r} for empty variable '{name}'"

def _check_get_descendants(pman: ProcessManagerType, su: bool = False) -> int:
    """
    Check 'get_descendants()' on a process tree and on a non-existing process.

    Args:
        pman: The process manager to check.
        su: The 'su' argument for 'get_descendants()'.

    Returns:
        A PID of a non-existing process.
    """

    # Start a child, and a shell child that starts a grandchild. Print their PIDs, for example:
    #   child 1240
    #   sub 1241
    #   grandchild 1250
    cmd = "sleep 100 & echo child $!; " \
          "sh -c 'sleep 100 & echo grandchild $!; wait' & echo sub $!; " \
          "wait"

    # Use a new process group, so that closing the process kills the descendants too.
    with pman.run_async(cmd, newgrp=True) as proc:
        stdout, _, _ = proc.wait(timeout=_TIMEOUT, lines=(3, 0), join=False)

        pids: dict[str, int] = {}
        for line in stdout:
            name, pid = line.split()
            pids[name] = int(pid)

        descendants = pman.get_descendants([proc.pid], su=su)

        assert set(pids.values()) <= set(descendants), \
               f"Not all descendants of PID {proc.pid} found: {pids}, got {descendants}"
        assert proc.pid not in descendants, "The process is its own descendant"
        assert descendants.index(pids["sub"]) < descendants.index(pids["grandchild"]), \
               "A grandchild comes before its parent"

        descendants = pman.get_descendants([proc.pid, pids["sub"]], su=su)
        assert pids["sub"] not in descendants, "A PID from the argument is its own descendant"
        assert pids["grandchild"] in descendants, f"Grandchild PID {pids['grandchild']} not found"

    pid_max = Trivial.str_to_int(pman.read_file("/proc/sys/kernel/pid_max").strip())
    assert pman.get_descendants([pid_max], su=su) == [], "A non-existing process has descendants"

    return pid_max

def test_get_descendants(params: CommonTestParamsTypedDict, monkeypatch: pytest.MonkeyPatch):
    """Test the 'get_descendants()' method."""

    pman = params["pman"]
    _check_get_descendants(pman)

    # The local process manager reads the process tree from '/proc'. Check the 'ps' based reader of
    # the base class too.
    assert isinstance(pman, _ProcessManagerBase.ProcessManagerBase)
    # pylint: disable-next=protected-access
    get_children = functools.partial(_ProcessManagerBase.ProcessManagerBase._get_children, pman)
    monkeypatch.setattr(pman, "_get_children", get_children)
    pid_max = _check_get_descendants(pman)

    monkeypatch.setattr(pman, "run_verify", lambda *_args, **_kwargs: (["garbage"], ""))
    with pytest.raises(Error):
        pman.get_descendants([pid_max])

def test_get_descendants_su(params: CommonTestParamsTypedDict):
    """Test the 'get_descendants()' method with superuser privileges."""

    pman = params["pman"]
    if not pman.has_su():
        pytest.skip("No root access or passwordless sudo available")

    _check_get_descendants(pman, su=True)

def test_get_descendants_su_hidden(monkeypatch: pytest.MonkeyPatch):
    """
    Test that the local 'get_descendants()' with superuser privileges finds the processes that
    '/proc' hides from the user.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        if pman.is_superuser() or not pman.has_passwdless_sudo():
            pytest.skip("A non-root user with passwordless 'sudo' is required")

        cmd = "sleep 100 & echo $!; wait"
        with pman.run_async(cmd, newgrp=True) as proc:
            stdout, _, _ = proc.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
            child_pid = int(stdout[0])

            # Hide all processes from the user, like the 'hidepid' option of '/proc' hides the
            # processes of other users.
            monkeypatch.setattr(os, "listdir", lambda *_args, **_kwargs: [])
            assert not pman.get_descendants([proc.pid]), "Found hidden descendants"

            descendants = pman.get_descendants([proc.pid], su=True)
            assert child_pid in descendants, \
                   f"Child PID {child_pid} not found with 'su=True', got {descendants}"

def test_get_descendants_proc_comm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that the local 'get_descendants()' does not start processes, and finds a child, whose
    command name looks like the fields of '/proc/<pid>/stat'.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        sleep_path = tmp_path / "x) S 1 (y"
        sleep_path.symlink_to(pman.which("sleep"))

        cmd = f"{shlex.quote(str(sleep_path))} 100 & echo $!; wait"
        with pman.run_async(cmd, newgrp=True) as proc:
            stdout, _, _ = proc.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
            child_pid = int(stdout[0])

            monkeypatch.setattr(pman, "_run_async", lambda *_args, **_kwargs: pytest.fail())
            descendants = pman.get_descendants([proc.pid])
            assert child_pid in descendants, \
                   f"Child PID {child_pid} not found, got {descendants}"

@pytest.mark.parametrize("contents", (b"garbage", b"1240 (sleep) S abc 0"))
def test_get_descendants_bad_proc_stat(monkeypatch: pytest.MonkeyPatch, contents: bytes):
    """Test that the local 'get_descendants()' rejects bad '/proc/<pid>/stat' contents."""

    monkeypatch.setattr(Path, "read_bytes", lambda _self: contents)

    with LocalProcessManager.LocalProcessManager() as pman, pytest.raises(Error):
        pman.get_descendants([1])

@pytest.mark.parametrize("errno_val", (errno.ENOENT, errno.ESRCH, errno.EACCES, errno.EIO))
def test_get_descendants_proc_stat_errors(monkeypatch: pytest.MonkeyPatch, errno_val: int):
    """
    Test that the local 'get_descendants()' skips the processes that exited or are hidden, and
    fails on other errors reading '/proc/<pid>/stat'.
    """

    def _read_bytes(_: Path) -> NoReturn:
        """
        Fail like reading '/proc/<pid>/stat' with 'errno_val'.

        Raises:
            OSError: Always.
        """

        raise OSError(errno_val, os.strerror(errno_val))

    monkeypatch.setattr(Path, "read_bytes", _read_bytes)

    with LocalProcessManager.LocalProcessManager() as pman:
        if errno_val == errno.EIO:
            with pytest.raises(Error):
                pman.get_descendants([1])
        else:
            descendants = pman.get_descendants([1])
            assert not descendants, f"Unreadable processes have descendants: {descendants}"

def test_which(params: CommonTestParamsTypedDict, monkeypatch: pytest.MonkeyPatch):
    """Test the 'which()' method."""

    pman = params["pman"]

    path = pman.which("sh")
    assert path is not None
    assert pman.is_exe(path)

    # Test the 'must_find' argument.
    with pytest.raises(ErrorNotFound):
        pman.which("_bogus_777")

    assert pman.which_or_none("_bogus_777") is None

    # A program name with a slash is a path to check, not a name to search for.
    tmpdir = pman.mkdtemp()
    prog = tmpdir / "_pepc_which_test"
    with pman.open(prog, "w") as fobj:
        fobj.write("#!/bin/sh\n")
    pman.run_verify(f"chmod +x -- {shlex.quote(str(prog))}")

    assert pman.which(prog) == prog
    with pytest.raises(ErrorNotFound):
        pman.which(tmpdir / "_bogus_777")
    with pytest.raises(ErrorNotFound):
        pman.which(tmpdir)

    if not pman.is_remote:
        monkeypatch.chdir(tmpdir)

        # A program in the current directory is not found by its name, unless '$PATH' has an
        # empty entry. A relative path to it gives the absolute path.
        assert pman.which_or_none(prog.name) is None
        assert pman.which(f"./{prog.name}") == prog

        monkeypatch.setenv("PATH", f"/bogus_777::{os.environ['PATH']}")
        assert pman.which(prog.name) == prog

        monkeypatch.delenv("PATH")
        assert pman.which_or_none(prog.name) is None

        monkeypatch.undo()

    pman.rmtree(tmpdir)

def test_get_python_path(params: CommonTestParamsTypedDict):
    """Test the 'get_python_path()', 'is_exe()' and 'exists()' methods."""

    pman = params["pman"]
    python_path = pman.get_python_path()

    assert pman.exists(python_path)
    assert pman.is_exe(python_path)

def test_is_exe_dir(params: CommonTestParamsTypedDict):
    """Test that 'is_exe()' returns 'False' for a directory with the execute permission bit."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    try:
        assert not pman.is_exe(tmpdir), f"Directory '{tmpdir}' was reported as an executable file"
    finally:
        pman.rmtree(tmpdir)

def test_time_time(params: CommonTestParamsTypedDict):
    """Test the 'time_time()' method."""

    pman = params["pman"]
    timestamp1 = pman.time_time()
    timestamp2 = pman.time_time()

    assert isinstance(timestamp1, float)
    assert timestamp1 > 0
    assert 0 <= timestamp2 - timestamp1 < 1

    # Verify sub-second precision. Both timestamps having a zero fractional part is very unlikely.
    assert timestamp1 % 1 or timestamp2 % 1

_HELLO_WORLD_START: Final = """-c 'import sys
print("1: hello")
print("2: world")
print("1: hello-x", file=sys.stderr)
print("2: world-x", file=sys.stderr)"""

_HELLO_WORLD_CMD: Final = _HELLO_WORLD_START + "'"
_HELLO_WORLD_CMD_EXIT_7: Final = _HELLO_WORLD_START + "\nraise SystemExit(7)'"

# The timeout for run* and 'wait()' operations in seconds.
_TIMEOUT: Final = 16

def test_run_verify_join_capture_output(params: CommonTestParamsTypedDict):
    """Test the 'join' and 'capture_output' arguments of the 'run_verify()' method."""

    pman = params["pman"]
    python_path = pman.get_python_path()
    cmd = f"{python_path} {_HELLO_WORLD_CMD}"

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=True, capture_output=True)
    assert stdout == "1: hello\n2: world\n"
    assert stderr == "1: hello-x\n2: world-x\n"

    outlines, errlines = pman.run_verify(cmd, timeout=_TIMEOUT, join=False, capture_output=True)
    assert outlines == ["1: hello\n", "2: world\n"]
    assert errlines == ["1: hello-x\n", "2: world-x\n"]

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=True, capture_output=False)
    assert stdout == ""
    assert stderr == ""

    outlines, errlines = pman.run_verify(cmd, timeout=_TIMEOUT, join=False, capture_output=False)
    assert outlines == []
    assert errlines == []

    outlines, errlines = pman.run_verify(cmd, timeout=_TIMEOUT, join=False, capture_output=True,
                                         mix_output=True)
    assert sorted(outlines) == ["1: hello\n", "1: hello-x\n", "2: world\n", "2: world-x\n"]
    assert errlines == []

def test_run_verify_output_fobjs(params: CommonTestParamsTypedDict, tmp_path: Path):
    """Test the 'output_fobjs' argument of the 'run_verify()' method."""

    pman = params["pman"]
    python_path = pman.get_python_path()
    cmd = f"{python_path} {_HELLO_WORLD_CMD}"

    stdout_path = tmp_path / "stdout.txt"
    stderr_path = tmp_path / "stderr.txt"
    with stdout_path.open("w+", encoding="utf-8") as stdout_fobj, \
         stderr_path.open("w+", encoding="utf-8") as stderr_fobj:
        stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, mix_output=False,
                                         output_fobjs=(stdout_fobj, stderr_fobj))
        assert stdout == "1: hello\n2: world\n"
        assert stderr == "1: hello-x\n2: world-x\n"

        stdout_fobj.seek(0)
        stdout = stdout_fobj.read()
        stderr_fobj.seek(0)
        stderr = stderr_fobj.read()

        assert stdout == "1: hello\n2: world\n"
        assert stderr == "1: hello-x\n2: world-x\n"

        stdout_fobj.seek(0)
        stdout_fobj.truncate(0)
        stderr_fobj.seek(0)
        stderr_fobj.truncate(0)

        _stdout, _stderr = pman.run_verify(cmd, timeout=_TIMEOUT, mix_output=True, join=False,
                                           output_fobjs=(stdout_fobj, stderr_fobj))

        assert sorted(_stdout) == ["1: hello\n", "1: hello-x\n",
                                   "2: world\n", "2: world-x\n"]
        assert _stderr == []

        stdout_fobj.seek(0)
        stdout = stdout_fobj.read()
        stderr_fobj.seek(0)
        stderr = stderr_fobj.read()

        assert sorted(stdout.splitlines()) == ["1: hello", "1: hello-x",
                                               "2: world", "2: world-x"]
        assert stderr == ""

def test_run_verify_output_fobjs_partial_line(params: CommonTestParamsTypedDict):
    """
    Test that 'run_verify()' writes the output that does not end with a newline to the output file
    objects.
    """

    pman = params["pman"]
    cmd = "printf 'out1\\nout2'; printf 'err1\\nerr2' >&2"
    expected = ("out1\nout2", "err1\nerr2")

    for capture_output in (False, True):
        fobjs = (io.StringIO(), io.StringIO())
        stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, capture_output=capture_output,
                                         output_fobjs=fobjs)

        written = (fobjs[0].getvalue(), fobjs[1].getvalue())
        assert written == expected, \
               f"Bad output written with capture_output={capture_output}: {written}"

        if capture_output:
            assert (stdout, stderr) == expected, f"Bad captured output: {(stdout, stderr)}"
        else:
            assert (stdout, stderr) == ("", ""), \
                   f"Output returned with capture_output=False: {(stdout, stderr)}"

def test_wait_no_capture_partial_line(params: CommonTestParamsTypedDict):
    """
    Test that 'wait()' without 'capture_output' does not keep the partial last line, so that it
    returns the exit code.
    """

    pman = params["pman"]

    for intsh in (True, False):
        with pman.run_async("printf 'out1\\nout2'", intsh=intsh) as proc:
            # With -1, the stdout lines buffered in the process object are not returned.
            res = proc.wait(timeout=_TIMEOUT, capture_output=False, lines=(-1, 0))
            assert res.exitcode == 0, f"Bad exit code {res.exitcode} with intsh={intsh}"

            res = proc.wait(timeout=_TIMEOUT)
            assert (res.stdout, res.exitcode) == ("", 0), \
                   f"Bad output or exit code {res} with intsh={intsh}"

def test_wait_partial_line_stream_closed(params: CommonTestParamsTypedDict):
    """
    Test that 'wait()' returns the partial last line of a stream once the stream is closed, before
    the process exits.
    """

    pman = params["pman"]

    # Close stderr first, so that closing stdout closes the last stream. Over SSH, the closed
    # stdout shows only when stderr is closed too.
    with pman.run_async("exec 2>&-; sleep 0.1; printf out; exec >&-; sleep 1", intsh=False) as proc:
        res = proc.wait(timeout=_TIMEOUT, lines=(1, 0))
        assert (res.stdout, res.exitcode) == ("out", None), f"Bad result {res}"

        res = proc.wait(timeout=_TIMEOUT)
        assert (res.stdout, res.exitcode) == ("", 0), f"Bad result {res}"

def test_run_verify_cwd(params: CommonTestParamsTypedDict):
    """Test the 'cwd' argument of the 'run_verify()' method."""

    pman = params["pman"]

    for intsh in (True, False):
        cwd = "/"
        stdout, stderr = pman.run_verify("pwd", timeout=_TIMEOUT, cwd=cwd, intsh=intsh)
        assert stdout == f"{cwd}\n"
        assert stderr == ""

        cwd = "/etc"
        stdout, stderr = pman.run_verify("pwd", timeout=_TIMEOUT, cwd=cwd, intsh=intsh)
        assert stdout == f"{cwd}\n"
        assert stderr == ""

        # And verify that 'cwd' is not retained across calls.
        stdout, _ = pman.run_verify("pwd", timeout=_TIMEOUT, intsh=intsh)
        assert stdout != f"{cwd}\n"

def test_run_verify_env(params: CommonTestParamsTypedDict):
    """Test the 'env' argument of the 'run_verify()' method."""

    pman = params["pman"]

    for intsh in (True, False):
        env = {"TEST_ENV_VAR": "test_value"}
        stdout, stderr = pman.run_verify("echo $TEST_ENV_VAR", timeout=_TIMEOUT, env=env,
                                         intsh=intsh)
        assert stdout == "test_value\n"
        assert stderr == ""

        # Verify that the environment variable value is not retained across calls.
        stdout, stderr = pman.run_verify("echo $TEST_ENV_VAR", timeout=_TIMEOUT, intsh=intsh)
        assert stdout == "\n"
        assert stderr == ""

        stdout, stderr = pman.run_verify("sh -c 'echo $TEST_ENV_VAR'",
                                         timeout=_TIMEOUT, env=env, intsh=intsh)
        assert stdout == "test_value\n"
        assert stderr == ""

        # Verify that the environment variable value is not retained across calls.
        stdout, stderr = pman.run_verify("sh -c 'echo $TEST_ENV_VAR'",
                                         timeout=_TIMEOUT, intsh=intsh)
        assert stdout == "\n"
        assert stderr == ""

        # Verify that 'env' adds to the environment and does not replace it.
        home, _ = pman.run_verify("echo $HOME", timeout=_TIMEOUT, intsh=intsh)
        stdout, _ = pman.run_verify("echo $HOME", timeout=_TIMEOUT, env=env, intsh=intsh)
        assert home != "\n"
        assert stdout == home

        # And add 'cwd' to test that it works together with 'env'.
        cwd = "/etc"
        stdout, _ = pman.run_verify("sh -c 'echo $TEST_ENV_VAR; pwd'",
                                    timeout=_TIMEOUT, cwd=cwd, env=env, intsh=intsh)
        assert stdout == f"test_value\n{cwd}\n"

        # Verify that 'env' accepts a read-only mapping.
        ro_env = MappingProxyType(env)
        stdout, _ = pman.run_verify("echo $TEST_ENV_VAR", timeout=_TIMEOUT, env=ro_env,
                                    intsh=intsh)
        assert stdout == "test_value\n"

def test_run_bad_env(params: CommonTestParamsTypedDict):
    """Test that the run methods reject 'env' variable names that are not valid shell names."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    try:
        for key in ("BAD NAME", "1BAD", "BAD=X", "BAD;true", ""):
            env = {key: "value"}
            for intsh in (True, False):
                with pytest.raises(ErrorBadFormat):
                    pman.run_verify("true", timeout=_TIMEOUT, env=env, intsh=intsh)
                with pytest.raises(ErrorBadFormat):
                    pman.run_async("true", env=env, intsh=intsh)

            with pytest.raises(ErrorBadFormat):
                pman.run_detached("true", tmpdir / "stdout", env=env)
    finally:
        pman.rmtree(tmpdir)

def _wait_dead(pman: ProcessManagerType, pid: int) -> None:
    """
    Wait for a process to exit or to become a zombie.

    Args:
        pman: The process manager of the host the process runs on.
        pid: The PID of the process.
    """

    deadline = time.monotonic() + _TIMEOUT
    while True:
        stdout, _, exitcode = pman.run(f"cat /proc/{pid}/stat", timeout=_TIMEOUT, intsh=False)
        if exitcode != 0:
            return

        # The process state follows the command name, for example 'Z' in '1250 (sleep) Z 1 ...'.
        assert isinstance(stdout, str)
        if stdout.rsplit(")", 1)[-1].split()[0] == "Z":
            return

        assert time.monotonic() < deadline, f"PID {pid} did not exit{pman.hostmsg}"
        time.sleep(0.1)

def test_close_kill_descendants(params: CommonTestParamsTypedDict):
    """
    Test that closing a running process kills its children, also in the interactive shell, and
    starts no interactive shell.
    """

    pman = params["pman"]

    for intsh in (True, False):
        proc = pman.run_async("sleep 100 & echo $!; wait", intsh=intsh)
        try:
            stdout, _, _ = proc.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
            child_pid = int(stdout[0])
        except BaseException:
            proc.close()
            raise

        proc.close()

        if intsh and isinstance(pman, SSHProcessManager.SSHProcessManager):
            # Closing a running interactive shell command closes the interactive shell.
            # pylint: disable-next=protected-access
            assert not pman._intsh, "Closing the process started an interactive shell"

        try:
            _wait_dead(pman, child_pid)
        except BaseException:
            pman.run(f"kill -9 {child_pid}", intsh=False)
            raise

def test_close_twice(params: CommonTestParamsTypedDict):
    """Test that closing a running process twice kills it and does not fail."""

    pman = params["pman"]

    for intsh in (True, False):
        proc = pman.run_async("exec sleep 100", intsh=intsh)
        pid = proc.pid

        proc.close()
        proc.close()

        try:
            _wait_dead(pman, pid)
        except BaseException:
            pman.run(f"kill -9 {pid}", intsh=False)
            raise

def test_close_after_interrupt(params: CommonTestParamsTypedDict, monkeypatch: pytest.MonkeyPatch):
    """Test that closing a process again after an interrupted 'close()' kills the process."""

    def _kill() -> NoReturn:
        """
        Interrupt the kill.

        Raises:
            KeyboardInterrupt: Always.
        """

        raise KeyboardInterrupt()

    pman = params["pman"]

    proc = pman.run_async("exec sleep 100", intsh=False)
    pid = proc.pid

    try:
        monkeypatch.setattr(proc, "_kill", _kill)
        with pytest.raises(KeyboardInterrupt):
            proc.close()
        monkeypatch.undo()

        proc.close()
        _wait_dead(pman, pid)
    except BaseException:
        pman.run(f"kill -9 {pid}", intsh=False)
        raise

def test_close_intsh_after_interrupt(params: CommonTestParamsTypedDict,
                                     monkeypatch: pytest.MonkeyPatch):
    """
    Test that closing an interactive shell command again after an interrupted 'close()' kills the
    command and its children.
    """

    def _run_kill_cmd(*_: Any, **__: Any) -> NoReturn:
        """
        Interrupt the kill command.

        Raises:
            KeyboardInterrupt: Always.
        """

        raise KeyboardInterrupt()

    pman = params["pman"]
    if not isinstance(pman, SSHProcessManager.SSHProcessManager):
        pytest.skip("Only SSH process managers have an interactive shell")

    proc = pman.run_async("sleep 100 & echo $!; wait", intsh=True)
    pids = [proc.pid]

    try:
        # pylint: disable-next=protected-access
        assert proc is pman._intsh, "The command does not run in the interactive shell"

        stdout, _, _ = proc.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
        pids.append(int(stdout[0]))

        with monkeypatch.context() as mpatch:
            mpatch.setattr(proc, "_run_kill_cmd", _run_kill_cmd)
            with pytest.raises(KeyboardInterrupt):
                proc.close()

        # pylint: disable-next=protected-access
        assert not pman._intsh, "Closing the process did not close the interactive shell"

        proc.close()
        for pid in pids:
            _wait_dead(pman, pid)
    except BaseException:
        pman.run(f"kill -9 {' '.join(str(pid) for pid in pids)}", intsh=False)
        raise

def _get_intsh_proc(pman: ProcessManagerType, cmd: str) -> _SSHProcess.SSHProcess:
    """
    Run a command in the interactive shell of an SSH process manager.

    Args:
        pman: The process manager to run the command with.
        cmd: The command to run.

    Returns:
        The process object of the command.
    """

    if not isinstance(pman, SSHProcessManager.SSHProcessManager):
        pytest.skip("Only SSH process managers have an interactive shell")

    proc = pman.run_async(cmd, intsh=True)
    # pylint: disable-next=protected-access
    if proc is not pman._intsh:
        proc.close()
        raise AssertionError("The command does not run in the interactive shell")

    assert isinstance(proc, _SSHProcess.SSHProcess)
    return proc

def test_close_intsh_kill_once(params: CommonTestParamsTypedDict,
                               monkeypatch: pytest.MonkeyPatch):
    """Test that closing an interactive shell command twice runs the kill command once."""

    pman = params["pman"]
    proc = _get_intsh_proc(pman, "exec sleep 100")
    pid = proc.pid

    cmds: list[str] = []
    # pylint: disable-next=protected-access
    run_kill_cmd = proc._run_kill_cmd

    def _run_kill_cmd(cmd: str, su: bool = False) -> None:
        """
        Record the kill command and run it.

        Args:
            cmd: The kill command.
            su: Whether to run the kill command with superuser privileges.
        """

        cmds.append(cmd)
        run_kill_cmd(cmd, su=su)

    try:
        monkeypatch.setattr(proc, "_run_kill_cmd", _run_kill_cmd)
        proc.close()
        proc.close()

        assert len(cmds) == 1, f"Expected one kill command, got: {cmds}"
        _wait_dead(pman, pid)
    except BaseException:
        pman.run(f"kill -9 {pid}", intsh=False)
        raise

def test_close_intsh_interrupted_descendants(params: CommonTestParamsTypedDict,
                                             monkeypatch: pytest.MonkeyPatch):
    """
    Test that closing an interactive shell command kills it when getting its descendants is
    interrupted, and that closing it again does not run the kill command again.
    """

    def _get_descendants() -> NoReturn:
        """
        Interrupt getting the descendants.

        Raises:
            KeyboardInterrupt: Always.
        """

        raise KeyboardInterrupt()

    pman = params["pman"]
    proc = _get_intsh_proc(pman, "exec sleep 100")
    pid = proc.pid

    cmds: list[str] = []

    try:
        with monkeypatch.context() as mpatch:
            mpatch.setattr(proc, "_get_descendants", _get_descendants)
            with pytest.raises(KeyboardInterrupt):
                proc.close()

        _wait_dead(pman, pid)

        monkeypatch.setattr(proc, "_run_kill_cmd", lambda cmd, **_kwargs: cmds.append(cmd))
        proc.close()
        assert not cmds, f"Closing the process again ran kill commands: {cmds}"
    except BaseException:
        pman.run(f"kill -9 {pid}", intsh=False)
        raise

def test_close_kill_sudo_hidden(params: CommonTestParamsTypedDict, monkeypatch: pytest.MonkeyPatch):
    """
    Test that closing a running process that runs through 'sudo' kills the command when the user
    cannot see the processes of 'sudo', for example when '/proc' hides the processes of other users
    ('hidepid').
    """

    pman = params["pman"]
    if pman.is_superuser() or not pman.has_passwdless_sudo():
        pytest.skip("A non-root user with passwordless 'sudo' is required")

    # Pretend that the user sees no descendants, like with 'hidepid'.
    monkeypatch.setattr(pman, "get_descendants", lambda *_args, **_kwargs: [])

    for intsh in (True, False):
        # '$$' is the PID of the shell that 'sudo' starts, and 'exec' replaces the shell with the
        # command, so the command runs as a child of 'sudo'.
        with pman.run_async("echo $$; exec sleep 100", su=True, intsh=intsh) as proc:
            stdout, _, _ = proc.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
            cmd_pid = int(stdout[0])

        try:
            _wait_dead(pman, cmd_pid)
        except BaseException:
            pman.run(f"kill -9 {cmd_pid}", su=True, intsh=False)
            raise

def test_run_verify_newgrp(params: CommonTestParamsTypedDict):
    """Test the 'newgrp' argument of the 'run_verify()' method."""

    pman = params["pman"]

    pid = Trivial.get_pid()
    pgid = Trivial.get_pgid(pid)

    # Note, in case of a remote host, the 'newgrp' argument is useless, and the PGID of the remote
    # process will always be different from the PGID of the local process.
    for intsh in (True, False):
        stdout, stderr = pman.run_verify("ps -o pgid= -p $$", timeout=_TIMEOUT, newgrp=False,
                                         intsh=intsh)
        if not pman.is_remote:
            assert stdout.strip() == str(pgid)
            assert stderr == ""

        stdout, _ = pman.run_verify("ps -o pgid= -p $$", timeout=_TIMEOUT, newgrp=True, intsh=intsh)
        if not pman.is_remote:
            assert stdout.strip() != str(pgid)

def test_run_path_cmd(params: CommonTestParamsTypedDict):
    """Test running a 'pathlib.Path' command with a space and a shell metacharacter in the path."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    try:
        scriptdir = tmpdir / "a b;c"
        pman.mkdir(scriptdir)
        script = scriptdir / "script"
        with pman.open(script, "w") as fobj:
            fobj.write("#!/bin/sh\necho ran\n")
        pman.run_verify(f"chmod +x {shlex.quote(str(script))}")

        for intsh in (True, False):
            stdout, _ = pman.run_verify(script, timeout=_TIMEOUT, intsh=intsh)
            assert stdout == "ran\n", f"intsh={intsh}"

            with pman.run_async(script, intsh=intsh) as proc:
                res = proc.wait(timeout=_TIMEOUT, join=True)
            assert res.stdout == "ran\n", f"intsh={intsh}"

        dproc = pman.run_detached(script, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        start_time = time.monotonic()
        while dproc.get_exitcode() is None and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)
        assert dproc.get_exitcode() == 0
        assert dproc.read_stdout() == "ran\n"
    finally:
        pman.rmtree(tmpdir)

def test_run_verify_fail(params: CommonTestParamsTypedDict):
    """Test the 'run_verify()' method with a failing command."""

    pman = params["pman"]
    python_path = pman.get_python_path()
    cmd = f"{python_path} {_HELLO_WORLD_CMD_EXIT_7}"

    with pytest.raises(Error) as excinfo:
        pman.run_verify(cmd, timeout=_TIMEOUT)
    assert "exit code 7" in str(excinfo.value)
    assert "hello-x" in str(excinfo.value)

    cmd = "__this_command_should_not_exist__"
    with pytest.raises(ErrorNotFound):
        pman.run_verify(cmd, timeout=_TIMEOUT)

def test_run_fail(params: CommonTestParamsTypedDict):
    """Test the 'run()' method. Cover 'get_cmd_failure_msg()' too."""

    # The 'run_verify()' method has already been tested, and it is a wrapper around the 'run()'
    # method. So test only the aspects of 'run()' that are not covered by the 'run_verify()' tests.
    pman = params["pman"]
    python_path = pman.get_python_path()
    cmd = f"{python_path} {_HELLO_WORLD_CMD_EXIT_7}"

    stdout, stderr, exitcode = pman.run(cmd, timeout=_TIMEOUT)
    assert stdout == "1: hello\n2: world\n"
    assert stderr == "1: hello-x\n2: world-x\n"
    assert exitcode == 7

    errmsg = pman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode, startmsg="Test")
    assert errmsg.startswith("Test\n")

    # And do the same with "join=False".
    outlines, errlines, exitcode = pman.run(cmd, timeout=_TIMEOUT, join=False)
    assert outlines == ["1: hello\n", "2: world\n"]
    assert errlines == ["1: hello-x\n", "2: world-x\n"]
    assert exitcode == 7

    errmsg = pman.get_cmd_failure_msg(cmd, outlines, errlines, exitcode, startmsg="Test_")
    assert errmsg.startswith("Test_\n")

    errmsg = pman.get_cmd_failure_msg(cmd, outlines, errlines, exitcode)
    assert "hello-x" in errmsg

def test_run_signal_exitcode(params: CommonTestParamsTypedDict):
    """Test the exit code of a command killed by a signal."""

    pman = params["pman"]
    cmd = "kill -9 $$"

    for intsh in (False, True):
        exitcode = pman.run(cmd, timeout=_TIMEOUT, intsh=intsh).exitcode

        # The interactive shell reports the shell '$?' value, 128 plus the signal number.
        if pman.is_remote and intsh:
            expected = 128 + signal.SIGKILL
        else:
            expected = -signal.SIGKILL
        assert exitcode == expected, \
               f"Bad exit code of '{cmd}' with intsh={intsh}{pman.hostmsg}: Expected " \
               f"{expected}, got {exitcode}"

    # The interactive shell keeps working after the command was killed.
    assert pman.run_verify("echo hello", timeout=_TIMEOUT, intsh=True) == ("hello\n", "")

def test_default_timeout(params: CommonTestParamsTypedDict):
    """Test the default timeout, the timeout of commands without an explicit one."""

    pman = params["pman"]
    saved_default_timeout = pman.get_default_timeout()

    try:
        pman.set_default_timeout(1)
        assert pman.get_default_timeout() == 1

        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut) as excinfo:
            pman.run("sleep 10")
        assert time.monotonic() - start_time < 8

        errmsg = str(excinfo.value)
        assert "sleep 10" in errmsg
        assert "within 1 seconds" in errmsg
        if pman.is_remote:
            assert pman.hostname in errmsg

        # An explicit timeout overrides a short default.
        pman.run_verify("sleep 2", timeout=_TIMEOUT)

        # An explicit timeout overrides a long default.
        pman.set_default_timeout(_TIMEOUT)
        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut):
            pman.run_verify("sleep 10", timeout=1)
        assert time.monotonic() - start_time < 8

        # A bad value does not replace the current default.
        for bad_timeout in (0, -1):
            with pytest.raises(ErrorBadFormat):
                pman.set_default_timeout(bad_timeout)
        assert pman.get_default_timeout() == _TIMEOUT
    finally:
        pman.set_default_timeout(saved_default_timeout)

def test_intsh_after_timeout(params: CommonTestParamsTypedDict, caplog: pytest.LogCaptureFixture):
    """Test that an interactive shell command that timed out does not affect the next one."""

    pman = params["pman"]

    with pytest.raises(ErrorTimeOut):
        pman.run_verify("echo first; sleep 10; echo late", intsh=True, timeout=1)

    with caplog.at_level(logging.WARNING):
        stdout, stderr = pman.run_verify("echo second", intsh=True)

    assert stdout == "second\n"
    assert not stderr
    assert not caplog.records, f"Unexpected warnings:\n{caplog.text}"

def test_run_async_wait(params: CommonTestParamsTypedDict):
    """Test the 'run_async()', 'poll()' and 'wait()' methods."""

    # The already tested 'run_verify()' method is based on 'run_async()' and then "wait for the
    # command to finish" call to 'wait()'. So a big part of the 'run_async()' functionality is
    # covered by the 'run_verify()' tests. Focus on testing 'run_async()' and 'wait()' methods with
    # use-cases that were not yet covered.
    pman = params["pman"]
    python_path = pman.get_python_path()

    cmd = f"{python_path} {_HELLO_WORLD_CMD}"
    for intsh in (True, False):
        proc = pman.run_async(cmd, intsh=intsh)

        res = proc.wait(timeout=_TIMEOUT, lines=(1, 1))
        assert res.stdout == "1: hello\n"
        assert res.stderr == "1: hello-x\n"
        assert res.exitcode is None

        res = proc.wait(timeout=_TIMEOUT, lines=(1, 1))
        assert res.stdout == "2: world\n"
        assert res.stderr == "2: world-x\n"

        res = proc.wait(timeout=_TIMEOUT)
        assert res.stdout == ""
        assert res.stderr == ""
        assert res.exitcode == 0
        assert proc.poll() == 0

        proc = pman.run_async(cmd, intsh=intsh)

        res = proc.wait(timeout=_TIMEOUT, lines=(1, -1))
        assert res.stdout == "1: hello\n"
        assert res.stderr == ""
        assert res.exitcode is None

        res = proc.wait(timeout=_TIMEOUT, lines=(-1, 1))
        assert res.stdout == ""
        assert res.stderr == "1: hello-x\n"

        res = proc.wait(timeout=_TIMEOUT, lines=(1, -1))
        assert res.stdout == "2: world\n"
        assert res.stderr == ""
        assert res.exitcode is None

        res = proc.wait(timeout=_TIMEOUT, lines=(-1, 1))
        assert res.stdout == ""
        assert res.stderr == "2: world-x\n"

        res = proc.wait(timeout=_TIMEOUT)
        assert res.stdout == ""
        assert res.stderr == ""
        assert res.exitcode == 0
        assert proc.poll() == 0

        proc = pman.run_async(cmd, intsh=intsh)

        stdouts: list[str] = []
        lres = proc.wait(timeout=_TIMEOUT, lines=(0, 1), join=False)
        stdouts += lres.stdout
        assert lres.stderr == ["1: hello-x\n"]
        if len(stdouts) < 2:
            assert lres.exitcode is None

        lres = proc.wait(timeout=_TIMEOUT, lines=(0, 1), join=False)
        stdouts += lres.stdout
        assert lres.stderr == ["2: world-x\n"]
        if len(stdouts) < 2:
            assert lres.exitcode is None

        lres = proc.wait(timeout=_TIMEOUT, join=False)
        stdouts += lres.stdout
        assert lres.stderr == []
        assert lres.exitcode == 0

        assert stdouts == ["1: hello\n", "2: world\n"]

    # Test running several async processes in parallel.
    proc1 = pman.run_async(cmd, intsh=False)
    proc2 = pman.run_async(cmd, intsh=True)
    proc3 = pman.run_async(cmd, intsh=False)

    res = proc1.wait(timeout=_TIMEOUT, lines=(1, 1))
    assert res.stdout == "1: hello\n"
    assert res.stderr == "1: hello-x\n"
    assert res.exitcode is None

    lres = proc2.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
    assert lres.stdout == ["1: hello\n"]
    assert lres.exitcode is None

    res = proc3.wait(timeout=_TIMEOUT, lines=(0, 1))
    assert res.stderr == "1: hello-x\n"
    assert res.exitcode is None

    res = proc1.wait(timeout=_TIMEOUT)
    assert res.exitcode == 0
    res = proc2.wait(timeout=_TIMEOUT)
    assert res.exitcode == 0
    res = proc3.wait(timeout=_TIMEOUT)
    assert res.exitcode == 0

    # Test unusual 'lines' values.
    proc = pman.run_async(cmd)
    res = proc.wait(timeout=_TIMEOUT, lines=(-1, -1))
    assert res.stdout == ""
    assert res.stderr == ""
    assert res.exitcode is None

    res = proc.wait(timeout=_TIMEOUT, lines=(-1, 0))
    assert res.stdout == ""
    assert res.exitcode is None

    res = proc.wait(timeout=_TIMEOUT, lines=(0, -1))
    assert res.stderr == ""

    res = proc.wait(timeout=_TIMEOUT)
    assert res.exitcode == 0

    # Test running 'wait()' on a finished process.
    res = proc.wait(timeout=_TIMEOUT)
    assert res.stdout == ""
    assert res.stderr == ""
    assert res.exitcode == 0

def test_wait_timeout_with_output(params: CommonTestParamsTypedDict):
    """Test that 'wait()' does not overrun its timeout when the process prints output."""

    pman = params["pman"]

    # The second line arrives shortly before the timeout expires. Waiting the full timeout again
    # after that line would make 'wait()' take about 2.5 seconds.
    for intsh in (True, False):
        with pman.run_async("echo x; sleep 1; echo y; sleep 30", intsh=intsh) as proc:
            start_time = time.monotonic()
            res = proc.wait(timeout=1.5)
            elapsed = time.monotonic() - start_time

            assert res.exitcode is None
            assert res.stdout == "x\ny\n"
            assert elapsed < 2.2, f"'wait(timeout=1.5)' took {elapsed:.1f} seconds"

def test_wait_after_streams_closed(params: CommonTestParamsTypedDict):
    """
    Test that 'wait()' returns the exit code of a process that closed its output streams in an
    earlier 'wait()' call, before exiting.
    """

    pman = params["pman"]

    # The interactive shell is not used, because closing its streams would break the shell.
    with pman.run_async("exec >&- 2>&-; sleep 1", intsh=False) as proc:
        res = proc.wait(timeout=0.2)
        assert res.exitcode is None

        res = proc.wait(timeout=_TIMEOUT)
        assert res.exitcode == 0

def test_stdin(params: CommonTestParamsTypedDict):
    """Test the 'write_stdin()' and 'close_stdin()' methods."""

    pman = params["pman"]

    with pman.run_async("head -n 1", intsh=False) as proc:
        proc.write_stdin(b"line 1\n")
        res = proc.wait(timeout=_TIMEOUT, join=True)
    assert res.exitcode == 0
    assert res.stdout == "line 1\n"

    with pman.run_async("cat", intsh=False) as proc:
        proc.write_stdin(b"line 1\n")
        proc.close_stdin()

        # Closing again does nothing.
        proc.close_stdin()

        with pytest.raises(Error) as excinfo:
            proc.write_stdin(b"line 2\n")
        errmsg = str(excinfo.value)
        assert "standard input" in errmsg and "cat" in errmsg, \
               f"The error message does not name the standard input and the command:\n{errmsg}"

        # 'cat' exits when it reads end of file.
        res = proc.wait(timeout=_TIMEOUT, join=True)
    assert res.exitcode == 0
    assert res.stdout == "line 1\n"

def test_stdin_not_available(tmp_path: Path):
    """
    Test that 'write_stdin()' raises 'ErrorNotSupported' and 'close_stdin()' does nothing for a
    process started with a caller-provided standard input.
    """

    path = tmp_path / "stdin.txt"
    path.write_text("line 1\n")

    with LocalProcessManager.LocalProcessManager() as lpman, path.open("rb") as fobj, \
         lpman.run_async("cat", stdin=fobj) as proc:
        with pytest.raises(ErrorNotSupported):
            proc.write_stdin(b"line 2\n")
        proc.close_stdin()

        res = proc.wait(timeout=_TIMEOUT, join=True)
    assert res.exitcode == 0
    assert res.stdout == "line 1\n"

def test_run_async_cwd_env(params: CommonTestParamsTypedDict):
    """Test the 'cwd' and 'env' arguments of the 'run_async()' method."""

    pman = params["pman"]

    for intsh in (True, False):
        # Test 'cwd'.
        for cwd in ("/", "/etc"):
            with pman.run_async("pwd", cwd=cwd, intsh=intsh) as proc:
                res = proc.wait(timeout=_TIMEOUT, join=True)
            assert res.exitcode == 0
            assert res.stdout == f"{cwd}\n"
            assert res.stderr == ""

        # Test 'env'.
        env = {"TEST_ASYNC_VAR": "async_value"}
        with pman.run_async("echo $TEST_ASYNC_VAR", env=env, intsh=intsh) as proc:
            res = proc.wait(timeout=_TIMEOUT, join=True)
        assert res.exitcode == 0
        assert res.stdout == "async_value\n"
        assert res.stderr == ""

        # Verify the environment variable is not retained across calls.
        with pman.run_async("echo $TEST_ASYNC_VAR", intsh=intsh) as proc:
            res = proc.wait(timeout=_TIMEOUT, join=True)
        assert res.stdout == "\n"

        # Test 'env' in a sub-shell.
        with pman.run_async("sh -c 'echo $TEST_ASYNC_VAR'", env=env, intsh=intsh) as proc:
            res = proc.wait(timeout=_TIMEOUT, join=True)
        assert res.exitcode == 0
        assert res.stdout == "async_value\n"

        # Verify not retained across calls.
        with pman.run_async("sh -c 'echo $TEST_ASYNC_VAR'", intsh=intsh) as proc:
            res = proc.wait(timeout=_TIMEOUT, join=True)
        assert res.stdout == "\n"

        # Verify that 'env' adds to the environment and does not replace it.
        with pman.run_async("echo $HOME", intsh=intsh) as proc:
            home = proc.wait(timeout=_TIMEOUT, join=True).stdout
        with pman.run_async("echo $HOME", env=env, intsh=intsh) as proc:
            res = proc.wait(timeout=_TIMEOUT, join=True)
        assert home != "\n"
        assert res.stdout == home

        # Test 'cwd' and 'env' together.
        cwd = "/etc"
        with pman.run_async("sh -c 'echo $TEST_ASYNC_VAR; pwd'",
                            cwd=cwd, env=env, intsh=intsh) as proc:
            res = proc.wait(timeout=_TIMEOUT, join=True)
        assert res.exitcode == 0
        assert res.stdout == f"async_value\n{cwd}\n"

def test_mkdir(params: CommonTestParamsTypedDict):
    """Test the 'mkdir()', 'rmtree()', and 'is_dir()' methods."""

    pman = params["pman"]

    tmpdir = pman.mkdtemp()
    test_dir = tmpdir / "test_dir"

    pman.mkdir(test_dir)
    assert pman.is_dir(test_dir)

    # Test the 'parents' argument.
    test_dir = tmpdir / "test_dir1" / "test_dir2" / "test_dir3"
    pman.mkdir(test_dir, parents=True)
    assert pman.is_dir(test_dir)

    # Test the 'exist_ok' argument.
    pman.mkdir(test_dir, exist_ok=True)

    with pytest.raises(ErrorExists):
        pman.mkdir(test_dir, exist_ok=False)

    # A symlink to a directory is a directory.
    test_link = tmpdir / "test_link"
    pman.run_verify(f"ln -s -- {shlex.quote(str(test_dir))} {shlex.quote(str(test_link))}")
    pman.mkdir(test_link, exist_ok=True)
    with pytest.raises(ErrorExists):
        pman.mkdir(test_link, exist_ok=False)

    # An existing regular file, FIFO, dangling symlink, or symlink loop is not a directory, even
    # with 'exist_ok'.
    test_file = tmpdir / "test_file"
    with pman.open(test_file, "w") as fobj:
        fobj.write("data")
    test_fifo = tmpdir / "test_fifo"
    pman.mkfifo(test_fifo)
    test_dangling = tmpdir / "test_dangling"
    pman.run_verify(f"ln -s -- bogus {shlex.quote(str(test_dangling))}")
    test_loop = tmpdir / "test_loop"
    pman.run_verify(f"ln -s -- test_loop {shlex.quote(str(test_loop))}")

    for path in (test_file, test_fifo, test_dangling, test_loop):
        for exist_ok in (False, True):
            with pytest.raises(ErrorExists):
                pman.mkdir(path, exist_ok=exist_ok)
            with pytest.raises(ErrorExists):
                pman.mkdir(path, parents=True, exist_ok=exist_ok)

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_mksocket(params: CommonTestParamsTypedDict):
    """Test the 'mksocket()' and 'is_socket()' methods."""

    pman = params["pman"]

    tmpdir = pman.mkdtemp()
    test_socket = tmpdir / "test_socket"

    pman.mksocket(test_socket)

    # Test the 'exist_ok' argument.
    pman.mksocket(test_socket, exist_ok=True)
    with pytest.raises(ErrorExists):
        pman.mksocket(test_socket, exist_ok=False)

    # Must fail with an error message, not with a Python traceback from the remote script.
    with pytest.raises(Error) as excinfo:
        pman.mksocket(tmpdir / "bogus" / "test_socket")
    assert "Traceback" not in str(excinfo.value)

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_mkfifo(params: CommonTestParamsTypedDict):
    """Test the 'mkfifo()' and 'is_fifo()' methods."""

    pman = params["pman"]

    tmpdir = pman.mkdtemp()
    test_fifo = tmpdir / "test_fifo"

    pman.mkfifo(test_fifo)
    assert pman.is_fifo(test_fifo)

    # Test the 'exist_ok' argument.
    pman.mkfifo(test_fifo, exist_ok=True)
    with pytest.raises(ErrorExists):
        pman.mkfifo(test_fifo, exist_ok=False)

    # A dangling symlink exists too.
    test_dangling = tmpdir / "test_dangling"
    pman.run_verify(f"ln -s -- bogus {shlex.quote(str(test_dangling))}")
    pman.mkfifo(test_dangling, exist_ok=True)
    with pytest.raises(ErrorExists):
        pman.mkfifo(test_dangling, exist_ok=False)

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_mkdtemp(params: CommonTestParamsTypedDict):
    """Test the 'mkdtemp()' method and 'rmtree()' methods."""

    pman = params["pman"]

    # Test creating a temporary.
    tmpdir = pman.mkdtemp()
    assert pman.is_dir(tmpdir)

    # Create a sub-directory in it to test that the directory is writable.
    subdir = tmpdir / "subdir"
    pman.mkdir(subdir)
    assert pman.is_dir(subdir)

    # Test creating a temporary with a prefix and a base directory.
    tmpdir1 = pman.mkdtemp(prefix="test_", basedir=subdir)
    assert str(tmpdir1.name).startswith("test_")
    assert str(tmpdir1).startswith(str(subdir))
    assert pman.is_dir(tmpdir1)

    # Delete the temporary directory (cleanup step).
    pman.rmtree(tmpdir)
    assert not pman.exists(tmpdir)

def test_rmtree(params: CommonTestParamsTypedDict):
    """Test the 'rmtree()' method."""

    pman = params["pman"]

    tmpdir = pman.mkdtemp()
    test_dir = tmpdir / "test_dir"
    _create_test_dir(pman, test_dir)
    test_file = test_dir / "subdir" / "test.txt"

    # Remove symlinks, including a dangling one, but not their targets.
    links = {"dir_link": test_dir, "file_link": test_file, "dangling_link": tmpdir / "bogus"}
    for name, target in links.items():
        link = tmpdir / name
        pman.run_verify(f"ln -s -- {shlex.quote(str(target))} {shlex.quote(str(link))}")
        pman.rmtree(link)

        # Do not use 'exists()', because it follows symlinks.
        names = [info["name"] for info in pman.lsdir(tmpdir)]
        assert name not in names, f"Symlink '{link}' was not removed{pman.hostmsg}"
    assert pman.is_file(test_file), f"Symlink target '{test_file}' was removed{pman.hostmsg}"

    # A path that does not exist is not an error.
    pman.rmtree(tmpdir / "missing")

    pman.rmtree(test_file)
    assert not pman.exists(test_file)

    # Removing a tree removes the symlinks in it, but not their targets outside of the tree.
    outer_link = test_dir / "outer_link"
    pman.run_verify(f"ln -s -- {shlex.quote(str(tmpdir / 'outer'))} {shlex.quote(str(outer_link))}")
    outer_file = tmpdir / "outer" / "test.txt"
    pman.mkdir(outer_file.parent)
    with pman.open(outer_file, "w") as fobj:
        fobj.write("data")

    pman.rmtree(test_dir)
    assert not pman.exists(test_dir)
    assert pman.is_file(outer_file), f"Symlink target '{outer_file}' was removed{pman.hostmsg}"

    pman.rmtree(tmpdir)
    assert not pman.exists(tmpdir)

def test_file_ops_shell_metachars(params: CommonTestParamsTypedDict):
    """Test file operation methods with shell metacharacters in paths."""

    pman = params["pman"]
    name = "x ' \" $HOME `id`"

    tmpdir = pman.mkdtemp(prefix=f"{name} ")
    assert pman.is_dir(tmpdir)
    assert tmpdir.name.startswith(f"{name} ")

    subdir = tmpdir / name
    pman.mkdir(subdir)
    assert pman.exists(subdir)
    assert pman.is_dir(subdir)
    pman.mkdir(subdir / name / name, parents=True)
    assert pman.is_dir(subdir / name / name)

    basedir_tmpdir = pman.mkdtemp(prefix=name, basedir=subdir)
    assert basedir_tmpdir.parent == subdir

    fifo = subdir / f"{name}.fifo"
    pman.mkfifo(fifo)
    assert pman.is_fifo(fifo)
    pman.unlink(fifo)
    assert not pman.exists(fifo)

    file = subdir / f"{name}.txt"
    with pman.open(file, "w") as fobj:
        fobj.write("data")
    assert pman.is_file(file)
    assert pman.get_mtime(file) > 0
    assert pman.abspath(subdir / name / ".." / f"{name}.txt") == file

    sock = subdir / f"{name}.sock"
    pman.mksocket(sock)
    assert pman.is_socket(sock)

    lsdir_dir = subdir / name / name
    with pman.open(lsdir_dir / name, "w") as fobj:
        fobj.write("data")
    with pman.open(lsdir_dir / "new\nline", "w") as fobj:
        fobj.write("data")
    su_vals = (False, True) if pman.has_su() else (False,)
    for su in su_vals:
        names = [info["name"] for info in pman.lsdir(lsdir_dir, sort_by="alphabetic", su=su)]
        assert names == sorted([name, "new\nline"])

    assert pman.which_or_none(name) is None

    pman.rmtree(tmpdir)
    assert not pman.exists(tmpdir)

def test_open(params: CommonTestParamsTypedDict):
    """Test the 'open()', 'get_mtime()', and 'is_file()' methods."""

    pman = params["pman"]

    tmpdir = pman.mkdtemp()

    mtime = pman.get_mtime(tmpdir)
    assert isinstance(mtime, float)
    assert mtime > 0

    test_file = tmpdir / "test.txt"

    su_vals: tuple[bool, ...]
    if pman.has_su():
        su_vals = (False, True)
    else:
        su_vals = (False,)

    for su in su_vals:
        # Test opening a file for writing.
        with pman.open(test_file, "w", su=su) as fobj:
            fobj.write("Hello, world!")
            assert pman.is_file(test_file)

        assert pman.is_file(test_file)

        mtime = pman.get_mtime(test_file)
        assert isinstance(mtime, float)
        assert mtime > 0

        # Test opening a file for reading.
        with pman.open(test_file, "r", su=su) as fobj:
            assert fobj.read(6) == "Hello,"
            assert fobj.read(1) == " "
            assert fobj.read(6) == "world!"
            assert fobj.read(1) == ""
            assert fobj.read() == ""

        # Test binary mode.
        fobjb = pman.openb(test_file, "w+", su=su)
        fobjb.write(b"Hello, world!")
        assert pman.is_file(test_file)
        fobjb.seek(0)
        assert fobjb.read() == b"Hello, world!"
        assert fobjb.read() == b""
        fobjb.close()

        # Test truncate.
        with pman.open(test_file, "r+", su=su) as fobj:
            fobj.truncate(6)
            fobj.seek(0)
            assert fobj.read() == "Hello,"

    # Cleanup step.
    pman.rmtree(tmpdir)

def _create_copy_src_dir(pman: ProcessManagerType, path: Path):
    """
    Create a directory to test copying directories with.

    Args:
        pman: The process manager defining the host to create the directory on.
        path: The path to the directory.
    """

    pman.mkdir(path / "subdir", parents=True)
    with pman.open(path / "subdir" / "test.txt", "w") as fobj:
        fobj.write("Hello, dude!")

    link = shlex.quote(str(path / "link.txt"))
    pman.run_verify(f"ln -s -- subdir/test.txt {link}")

def _check_copy_dst_dir(pman: ProcessManagerType, path: Path):
    """
    Check that a directory is a copy of the directory '_create_copy_src_dir()' creates.

    Args:
        pman: The process manager defining the host the directory is on.
        path: The path to the directory.
    """

    for fpath in (path / "subdir" / "test.txt", path / "link.txt"):
        with pman.open(fpath, "r") as fobj:
            assert fobj.read() == "Hello, dude!", f"Bad copy '{fpath}'{pman.hostmsg}"

    # The copy of a symlink must be a regular file. 'open()' follows symlinks, so check the mode
    # 'lsdir()' gets with 'lstat()'.
    modes = {info["name"]: info["mode"] for info in pman.lsdir(path)}
    assert "link.txt" in modes, f"No 'link.txt' in '{path}'{pman.hostmsg}"
    assert stat.S_ISREG(modes["link.txt"]), \
           f"Copy '{path / 'link.txt'}' is not a regular file{pman.hostmsg}"

def _prepare_copy_merge(pman: ProcessManagerType, path: Path):
    """
    Create an outdated copy of the directory '_create_copy_src_dir()' creates, with an extra file.

    Args:
        pman: The process manager defining the host to create the copy on.
        path: The path to the copy.
    """

    with pman.open(path / "subdir" / "test.txt", "w") as fobj:
        fobj.write("Outdated")
    with pman.open(path / "extra.txt", "w") as fobj:
        fobj.write("Extra")

def test_get(params: CommonTestParamsTypedDict, tmp_path: Path):
    """Test the 'get()' method."""

    pman = params["pman"]

    # Test getting a file.
    remote_tmpdir = pman.mkdtemp()
    remote_src_file = remote_tmpdir / "test ' file.txt"
    with pman.open(remote_src_file, "w") as fobj:
        fobj.write("Hello, dude!")

    local_dst_file = tmp_path / "test ' copy.txt"
    pman.get(remote_src_file, local_dst_file)
    with local_dst_file.open("r", encoding="utf-8") as fobj:
        assert fobj.read() == "Hello, dude!"

    # Test getting a file into an existing directory.
    pman.get(remote_src_file, tmp_path)
    with (tmp_path / remote_src_file.name).open("r", encoding="utf-8") as fobj:
        assert fobj.read() == "Hello, dude!"

    # Test getting a directory to a new path, into an existing directory, and over an outdated
    # copy in an existing directory.
    remote_src_dir = remote_tmpdir / "test ' dir"
    _create_copy_src_dir(pman, remote_src_dir)

    with LocalProcessManager.LocalProcessManager() as lpman:
        local_dst_dir = tmp_path / "test ' dir copy"
        pman.get(remote_src_dir, local_dst_dir)
        _check_copy_dst_dir(lpman, local_dst_dir)

        pman.get(remote_src_dir, local_dst_dir)
        local_copy = local_dst_dir / remote_src_dir.name
        _check_copy_dst_dir(lpman, local_copy)

        _prepare_copy_merge(lpman, local_copy)
        pman.get(remote_src_dir, local_dst_dir)
        _check_copy_dst_dir(lpman, local_copy)
        assert lpman.is_file(local_copy / "extra.txt")

    # Cleanup step.
    pman.rmtree(remote_tmpdir)

def test_put(params: CommonTestParamsTypedDict, tmp_path: Path):
    """Test the 'put()' method."""

    pman = params["pman"]
    local_src_file = tmp_path / "test ' file.txt"
    with local_src_file.open("w", encoding="utf-8") as fobj:
        fobj.write("Hello, dude!")

    remote_tmpdir = pman.mkdtemp()
    remote_dst_file = remote_tmpdir / "test ' copy.txt"
    pman.put(local_src_file, remote_dst_file)
    assert pman.is_file(remote_dst_file)

    with pman.open(remote_dst_file, "r") as fobj:
        assert fobj.read() == "Hello, dude!"

    # Test putting a file into an existing directory.
    pman.put(local_src_file, remote_tmpdir)
    with pman.open(remote_tmpdir / local_src_file.name, "r") as fobj:
        assert fobj.read() == "Hello, dude!"

    # Test putting a directory to a new path, into an existing directory, and over an outdated
    # copy in an existing directory.
    local_src_dir = tmp_path / "test ' dir"
    with LocalProcessManager.LocalProcessManager() as lpman:
        _create_copy_src_dir(lpman, local_src_dir)

    remote_dst_dir = remote_tmpdir / "test ' dir copy"
    pman.put(local_src_dir, remote_dst_dir)
    _check_copy_dst_dir(pman, remote_dst_dir)

    pman.put(local_src_dir, remote_dst_dir)
    remote_copy = remote_dst_dir / local_src_dir.name
    _check_copy_dst_dir(pman, remote_copy)

    _prepare_copy_merge(pman, remote_copy)
    pman.put(local_src_dir, remote_dst_dir)
    _check_copy_dst_dir(pman, remote_copy)
    assert pman.is_file(remote_copy / "extra.txt")

    # Cleanup step.
    pman.rmtree(remote_tmpdir)

def _create_test_dir(pman: ProcessManagerType, path: Path):
    """
    Create a test directory with a test sub-directory and test files.

    Args:
        pman: The process manager defining the host to create the test directory on.
        path: The path to the test directory.
    """

    pman.mkdir(path)

    subdir = path / "subdir"
    pman.mkdir(subdir)
    with pman.open(subdir / "test.txt", "w") as fobj:
        fobj.write("Hello, test!")

    pman.mksocket(path / "test.socket")
    pman.mkfifo(path / "test.fifo")

def _get_tunnelled_pman(pman: SSHProcessManager.SSHProcessManager,
                        jump_pman: SSHProcessManager.SSHProcessManager,
                        port: int = -1) -> SSHProcessManager.SSHProcessManager:
    """
    Connect to the SSH server of the 'pman' host through 'jump_pman' and the jump host loopback.

    Args:
        pman: The process manager to take the connection parameters from.
        jump_pman: The jump host process manager.
        port: The port to connect to on the jump host loopback. Defaults to the 'pman' port.

    Returns:
        The 'SSHProcessManager' object connected through 'jump_pman'.
    """

    if port < 0:
        port = pman.port

    return SSHProcessManager.SSHProcessManager(pman.hostname, ipaddr="127.0.0.1", port=port,
                                               username=pman.username, password=pman.password,
                                               connection_timeout=_TIMEOUT, jump_pman=jump_pman)

def test_ssh_jump_host(params: CommonTestParamsTypedDict, tmp_path: Path):
    """
    Test 'SSHProcessManager' connecting through a jump host.

    Use the tested host as both the jump host and the target: connect to it, then connect through
    that connection to the SSH server on the host loopback.
    """

    pman = params["pman"]
    if not isinstance(pman, SSHProcessManager.SSHProcessManager):
        pytest.skip("Connecting through a jump host requires a remote host")

    with _get_tunnelled_pman(pman, pman) as tpman:
        stdout, _ = tpman.run_verify("echo hello", intsh=False)
        assert stdout == "hello\n"
        stdout, _ = tpman.run_verify("echo intsh", intsh=True)
        assert stdout == "intsh\n"
        assert tpman.run_async("echo async").wait().stdout == "async\n"

        tmpdir = tpman.mkdtemp()
        try:
            src = tmp_path / "src"
            src.write_text("put and get\n", encoding="utf-8")
            tpman.put(src, tmpdir / "file")
            assert tpman.read_file(tmpdir / "file") == "put and get\n"
            tpman.get(tmpdir / "file", tmp_path / "dst")
            assert (tmp_path / "dst").read_text(encoding="utf-8") == "put and get\n"
        finally:
            tpman.rmtree(tmpdir)

    # Closing the tunnelled process manager must not close the jump host process manager.
    stdout, _ = pman.run_verify("echo jump")
    assert stdout == "jump\n"

    # Nothing listens on port 1, the error must name the jump host.
    with pytest.raises(ErrorConnect, match=f"via {pman.hostname}"):
        _get_tunnelled_pman(pman, pman, port=1)

    # After the jump host connection is closed, the tunnelled process manager must fail, not hang.
    jump_pman = SSHProcessManager.SSHProcessManager(pman.hostname, ipaddr=pman.ipaddr,
                                                    port=pman.port, username=pman.username,
                                                    password=pman.password,
                                                    connection_timeout=_TIMEOUT)
    with jump_pman, _get_tunnelled_pman(pman, jump_pman) as tpman:
        tpman.run_verify("true")
        jump_pman.close()
        with pytest.raises(ErrorConnect):
            tpman.run_verify("true")

def _check_test_dir(pman: ProcessManagerType, path: Path):
    """
    Check the contents of a test directory.

    Args:
        pman: The process manager defining the host to check the test directory on.
        path: The path to the test directory.
    """

    assert pman.is_dir(path)

    subdir = path / "subdir"
    assert pman.is_dir(subdir)
    assert pman.is_file(subdir / "test.txt")

    with pman.open(subdir / "test.txt", "r") as fobj:
        assert fobj.read() == "Hello, test!"

    assert pman.is_socket(path / "test.socket")
    assert pman.is_fifo(path / "test.fifo")

def test_rsync(params: CommonTestParamsTypedDict, tmp_path: Path) -> None:
    """Test the 'rsync()' method."""

    pman = params["pman"]

    if pman.is_remote:
        tmpdir = pman.mkdtemp()
    else:
        tmpdir = tmp_path

    # Create a test directory.
    src = tmpdir / "src"
    _create_test_dir(pman, src)
    _check_test_dir(pman, src)

    if not pman.is_remote:
        dst = tmpdir / "dst"
        pman.rsync(str(src) + "/", dst, remotesrc=False, remotedst=False)
        _check_test_dir(pman, dst)

        pman.rsync(src, dst, remotesrc=False, remotedst=False)
        _check_test_dir(pman, dst / src.name)

        # Check over-writing the destination directory.
        pman.rsync(src, dst, remotesrc=False, remotedst=False)
        _check_test_dir(pman, dst / src.name)

        # Local process manager supports only local-to-local rsync. There is nothing more to test.
        return

    # Test remote-to-remote rsync.
    dst = tmpdir / "dst"
    pman.rsync(str(src) + "/", dst, remotesrc=True, remotedst=True)
    _check_test_dir(pman, dst)

    pman.rsync(src, dst, remotesrc=True, remotedst=True)
    _check_test_dir(pman, dst / src.name)

    # Check over-writing the destination directory.
    pman.rsync(src, dst, remotesrc=True, remotedst=True)
    _check_test_dir(pman, dst / src.name)

    # Test remote-to-local rsync.
    dst = tmp_path / "dst"
    pman.rsync(str(src) + "/", dst, remotesrc=True, remotedst=False)
    with LocalProcessManager.LocalProcessManager() as lpman:
        _check_test_dir(lpman, dst)

    remote_dst = tmpdir / "from local directory"
    pman.rsync(str(dst) + "/", remote_dst, remotedst=True)
    _check_test_dir(pman, remote_dst)

    pman.rsync(src, dst, remotesrc=True, remotedst=False)
    with LocalProcessManager.LocalProcessManager() as lpman:
        _check_test_dir(lpman, dst)

    # Check over-writing the destination directory.
    pman.rsync(src, dst, remotesrc=True, remotedst=False)
    with LocalProcessManager.LocalProcessManager() as lpman:
        _check_test_dir(lpman, dst)

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_rsync_quoted_paths(tmp_path: Path):
    """Test rsync paths and exclude patterns containing shell metacharacters."""

    src = tmp_path / "source ' $(printf changed) directory"
    dst = tmp_path / "destination ' $(printf changed) directory"
    src.mkdir()
    (src / "keep file").write_text("keep", encoding="utf-8")
    (src / "exclude ' file").write_text("exclude", encoding="utf-8")

    with LocalProcessManager.LocalProcessManager() as pman:
        pman.rsync(str(src) + "/", dst, exclude=("exclude ' file",))

    assert (dst / "keep file").read_text(encoding="utf-8") == "keep"
    assert not (dst / "exclude ' file").exists()

def test_rsync_remote_quoted_paths(params: CommonTestParamsTypedDict, tmp_path: Path):
    """Test rsync transfers involving remote paths with shell metacharacters."""

    pman = params["pman"]
    if not pman.is_remote:
        pytest.skip("Remote host required")

    with pman.mkdtemp_ctx() as tmpdir:
        remote_src = tmpdir / "source ' $(printf changed) directory"
        remote_dst = tmpdir / "destination ' $(printf changed) directory"
        local_dst = tmp_path / "local ' $(printf changed) directory"
        pman.run_verify(f"mkdir -- {shlex.quote(str(remote_src))}")
        with pman.open(remote_src / "keep file", "w") as fobj:
            fobj.write("keep")
        with pman.open(remote_src / "exclude ' file", "w") as fobj:
            fobj.write("exclude")

        pman.rsync(str(remote_src) + "/", local_dst, remotesrc=True,
                   exclude=("exclude ' file",))
        assert (local_dst / "keep file").read_text(encoding="utf-8") == "keep"
        assert not (local_dst / "exclude ' file").exists()

        pman.rsync(str(local_dst) + "/", remote_dst, remotedst=True)
        with pman.open(remote_dst / "keep file", "r") as fobj:
            assert fobj.read() == "keep"

        remote_copy = tmpdir / "copy ' directory"
        pman.rsync(str(remote_src) + "/", remote_copy, remotesrc=True, remotedst=True,
                   exclude=("exclude ' file",))
        with pman.open(remote_copy / "keep file", "r") as fobj:
            assert fobj.read() == "keep"
        with pytest.raises(ErrorNotFound):
            pman.open(remote_copy / "exclude ' file", "r")

def test_read(params: CommonTestParamsTypedDict):
    """Test the 'read()' method."""

    pman = params["pman"]

    # Create a test file.
    tmpdir = pman.mkdtemp()
    test_file = tmpdir / "test.txt"
    with pman.open(test_file, "w") as fobj:
        fobj.write("Hello, world!")

    # Test reading the file.
    assert pman.read_file(test_file) == "Hello, world!"

    # Test the 'ErrorNotFound' exception.
    bogus_path = tmpdir / "bogus.txt"
    with pytest.raises(ErrorNotFound):
        pman.read_file(bogus_path)

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_lsdir(params: CommonTestParamsTypedDict):
    """Test the 'lsdir()' method."""

    pman = params["pman"]

    # Create a test directory.
    tmpdir = pman.mkdtemp()
    test_dir = tmpdir / "test_dir"
    _create_test_dir(pman, test_dir)

    # Test listing the directory with no sorting (sort_by="none").
    count = 0
    names_unsorted = []
    for info in pman.lsdir(test_dir, sort_by="none"):
        count += 1
        names_unsorted.append(info["name"])
        if info["name"] == "subdir":
            assert stat.S_ISDIR(info["mode"])
        elif info["name"] == "test.socket":
            assert stat.S_ISSOCK(info["mode"])
        elif info["name"] == "test.fifo":
            assert stat.S_ISFIFO(info["mode"])
        else:
            assert False, f"Unexpected file name: {info['name']}"

        assert info["path"] == test_dir / info["name"]
        assert isinstance(info["ctime"], float)

    assert count == 3, f"Expected 3 entries, got {count}"
    assert set(names_unsorted) == {"subdir", "test.fifo", "test.socket"}, \
           f"sort_by='none' returned unexpected names: {names_unsorted}"

    # Test sorting by name.
    names = [info["name"] for info in pman.lsdir(test_dir, sort_by="alphabetic")]
    assert names == ["subdir", "test.fifo", "test.socket"], \
           f"sort_by='alphabetic' failed: {names}"

    # Test reverse sorting by name.
    names = [info["name"] for info in pman.lsdir(test_dir, sort_by="alphabetic", reverse=True)]
    assert names == ["test.socket", "test.fifo", "subdir"], \
           f"sort_by='alphabetic', reverse=True failed: {names}"

    # Test that reverse is ignored when sort_by="none".
    names_none = [info["name"] for info in pman.lsdir(test_dir, sort_by="none")]
    infos = pman.lsdir(test_dir, sort_by="none", reverse=True)
    names_none_reverse = [info["name"] for info in infos]

    assert set(names_none) == set(names_none_reverse) == {"subdir", "test.fifo", "test.socket"}, \
           "sort_by='none' should ignore reverse parameter"

    # Test sorting by ctime. Create files with staggered creation times to ensure reliable test.
    test_ctime_dir = tmpdir / "test_ctime"
    pman.mkdir(test_ctime_dir)

    # Create files with deliberate delays to ensure different ctimes.
    file1 = test_ctime_dir / "file1.txt"
    with pman.open(file1, "w") as fobj:
        fobj.write("first")

    # Sleep to ensure different ctime.
    time.sleep(0.2)

    file2 = test_ctime_dir / "file2.txt"
    with pman.open(file2, "w") as fobj:
        fobj.write("second")

    time.sleep(0.2)

    file3 = test_ctime_dir / "file3.txt"
    with pman.open(file3, "w") as fobj:
        fobj.write("third")

    # Test sorting by ctime (ascending order: oldest first).
    names = [info["name"] for info in pman.lsdir(test_ctime_dir, sort_by="ctime")]
    assert names == ["file1.txt", "file2.txt", "file3.txt"], \
           f"sort_by='ctime' failed: {names}"

    # Test reverse sorting by ctime (descending order: newest first).
    names = [info["name"] for info in pman.lsdir(test_ctime_dir, sort_by="ctime", reverse=True)]
    assert names == ["file3.txt", "file2.txt", "file1.txt"], \
           f"sort_by='ctime', reverse=True failed: {names}"

    # Test natural sorting. Create files with multiple numeric parts to demonstrate correct
    # sorting.
    test_natural_dir = tmpdir / "test_natural"
    pman.mkdir(test_natural_dir)

    # Create files in a deliberately unsorted order.
    fnames = ("row5col7", "z", "row52col7", "row5col0", "row5col10", "row")
    for name in fnames:
        with pman.open(test_natural_dir / name, "w") as fobj:
            fobj.write(name)

    # Test alphabetic sort (incorrect for numeric suffixes).
    names = [info["name"] for info in pman.lsdir(test_natural_dir, sort_by="alphabetic")]
    assert names == ["row", "row52col7", "row5col0", "row5col10", "row5col7", "z"], \
           f"sort_by='alphabetic' failed: {names}"

    # Test natural sort (correct for numeric suffixes).
    names = [info["name"] for info in pman.lsdir(test_natural_dir, sort_by="natural")]
    assert names == ["row", "row5col0", "row5col7", "row5col10", "row52col7", "z"], \
           f"sort_by='natural' failed: {names}"

    # Test reverse natural sort.
    infos = pman.lsdir(test_natural_dir, sort_by="natural", reverse=True)
    names = [info["name"] for info in infos]

    assert names == ["z", "row52col7", "row5col10", "row5col7", "row5col0", "row"], \
           f"sort_by='natural', reverse=True failed: {names}"

    # Test the 'ErrorNotFound' exception.
    bogus_dir = test_dir / "bogus"
    with pytest.raises(ErrorNotFound):
        for info in pman.lsdir(bogus_dir):
            pass

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_unlink(params: CommonTestParamsTypedDict):
    """Test the 'unlink()' method."""

    pman = params["pman"]

    # Create a test file.
    tmpdir = pman.mkdtemp()
    test_dir = tmpdir / "tst_dir"
    _create_test_dir(pman, test_dir)

    test_file = test_dir / "subdir" / "test.txt"
    pman.unlink(test_file)
    assert not pman.is_file(test_file)

    test_file = test_dir / "test.socket"
    pman.unlink(test_file)
    assert not pman.is_socket(test_file)

    test_file = test_dir / "test.fifo"
    pman.unlink(test_file)
    assert not pman.is_fifo(test_file)

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_abspath(params: CommonTestParamsTypedDict):
    """Test the 'abspath()' method."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()

    test_dir = tmpdir / "test_dir"
    pman.mkdir(test_dir)

    assert pman.abspath(test_dir) == test_dir
    assert pman.abspath(str(test_dir)) == test_dir
    assert pman.abspath(str(test_dir) + "/") == test_dir

    assert pman.abspath(test_dir / ".." / "test_dir") == test_dir
    assert pman.abspath(test_dir / "..") == tmpdir

    # Test the 'ErrorNotFound' exception.
    bogus_path = tmpdir / "bogus"
    with pytest.raises(ErrorNotFound):
        pman.abspath(bogus_path)

    # A symlink loop does not exist either.
    loop_path = tmpdir / "loop"
    pman.run_verify(f"ln -s -- loop {shlex.quote(str(loop_path))}")
    with pytest.raises(ErrorNotFound):
        pman.abspath(loop_path)

    pman.rmtree(tmpdir)

def test_no_trailing_newline(params: CommonTestParamsTypedDict):
    """Test that 'run_verify(join=False)' captures the last line without a trailing newline."""

    pman = params["pman"]

    have_su = pman.has_su()

    # Write a file where the last line has no trailing newline.
    tmpdir = pman.mkdtemp()
    test_file = tmpdir / "no_newline.txt"

    with pman.open(test_file, "w") as fobj:
        fobj.write("line1\nline2\nno newline here")

    # Read it back via 'cat', which will output the last line without a trailing newline.
    for intsh in (True, False):
        for su in (False, True):
            if su and not have_su:
                continue

            stdout, _ = pman.run_verify(f"cat {test_file}", timeout=_TIMEOUT, join=False,
                                        intsh=intsh, su=su)

            assert stdout == ["line1\n", "line2\n", "no newline here"], \
                   f"Last line without newline was lost or mangled (intsh={intsh}, su={su})"

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_compound_command(params: CommonTestParamsTypedDict):
    """Test that compound commands work."""

    pman = params["pman"]

    have_su = pman.has_su()

    for intsh in (True, False):
        for su in (False, True):
            if su and not have_su:
                continue

            # Two commands separated by ';': both always run.
            stdout, stderr = pman.run_verify("printf 'abc\\n' ; printf 'def\\n'",
                                             timeout=_TIMEOUT, intsh=intsh, su=su)
            assert stdout == "abc\ndef\n", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

            # Mix of stdout and stderr across subcommands, separated by ';'.
            cmd = "printf 'out1\\n' ; printf 'err1\\n' >&2 ; printf 'out2\\n'"
            stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, intsh=intsh, su=su)
            assert stdout == "out1\nout2\n", f"intsh={intsh}, su={su}"
            assert stderr == "err1\n", f"intsh={intsh}, su={su}"

            # '&&' chain that stops early when the first command fails (exit code propagation).
            stdout, stderr, exitcode = pman.run("false && printf 'should not print\\n'",
                                                timeout=_TIMEOUT, intsh=intsh, su=su)
            assert exitcode != 0, f"intsh={intsh}, su={su}"
            assert stdout == "", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

def test_su_available(params: CommonTestParamsTypedDict):
    """
    Test that 'has_su()' reports whether root access or passwordless sudo is available, and that
    'su=True' succeeds when it is.
    """

    pman = params["pman"]

    # Determine whether 'su=True' is expected to succeed, without the process manager methods.
    if not pman.is_remote and Trivial.is_root():
        su_must_work = True
    elif pman.is_remote:
        stdout, _, _ = pman.run("id -u")
        su_must_work = stdout.strip() == "0"
    else:
        su_must_work = False

    if not su_must_work:
        _, _, exitcode = pman.run("sudo -n true")
        su_must_work = exitcode == 0

    has_su = pman.has_su()
    assert has_su == su_must_work, \
           f"'has_su()' returned {has_su}, but root access or passwordless sudo is " \
           f"{'available' if su_must_work else 'not available'}{pman.hostmsg}"

    if not su_must_work:
        pytest.skip("No root access or passwordless sudo available")

    stdout, stderr = pman.run_verify("id -u", su=True)
    assert stdout.strip() == "0"
    assert stderr == ""

def test_run_verify_su(params: CommonTestParamsTypedDict):
    """Test the 'su' argument of the 'run_verify()' method."""

    pman = params["pman"]

    # 'su=False' should always succeed. Verify both stdout and stderr are captured correctly.
    cmd = "sh -c 'echo out; echo err >&2'"
    stdout, stderr = pman.run_verify(cmd, su=False)
    assert stdout == "out\n"
    assert stderr == "err\n"

    # 'su=True' requires root access or passwordless sudo. If neither is available,
    # 'ErrorPermissionDenied' is raised. If it succeeds, the process must run as root (UID 0).
    try:
        stdout, stderr = pman.run_verify("id -u", su=True)
        assert stdout.strip() == "0"
        assert stderr == ""
    except ErrorPermissionDenied as err:
        pytest.skip(str(err))

    cmd = "sh -c 'echo out; echo err >&2'"
    stdout, stderr = pman.run_verify(cmd, su=True)
    assert stdout == "out\n"
    assert stderr == "err\n"

def test_run_su_exitcode(params: CommonTestParamsTypedDict):
    """Test that exit code propagates correctly for all 'intsh' and 'su' combinations."""

    pman = params["pman"]

    have_su = pman.has_su()

    for intsh in (True, False):
        for su in (False, True):
            if su and not have_su:
                continue

            _, _, exitcode = pman.run("false", intsh=intsh, su=su)
            assert exitcode != 0, f"intsh={intsh}, su={su}"

def test_run_verify_cwd_env(params: CommonTestParamsTypedDict):
    """Test 'cwd' and 'env' (including special chars) for all 'intsh' and 'su' combinations."""

    pman = params["pman"]

    have_su = pman.has_su()

    tmpdir = pman.mkdtemp()
    special_dir = tmpdir / "dir \"x\" $HOME `id`"
    pman.mkdir(special_dir)

    for intsh in (True, False):
        for su in (False, True):
            if su and not have_su:
                continue

            # Verify 'cwd' works.
            for cwd in ("/", "/etc"):
                stdout, stderr = pman.run_verify("pwd", timeout=_TIMEOUT,
                                                 cwd=cwd, intsh=intsh, su=su)
                assert stdout == f"{cwd}\n", f"intsh={intsh}, su={su}"
                assert stderr == "", f"intsh={intsh}, su={su}"

            # Verify a plain env value.
            env = {"TEST_SU_VAR": "su_value"}
            stdout, stderr = pman.run_verify("sh -c 'echo $TEST_SU_VAR'", timeout=_TIMEOUT,
                                             env=env, intsh=intsh, su=su)
            assert stdout == "su_value\n", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

            # Verify an env value containing a space (tests quoting).
            env = {"TEST_SU_VAR": "hello world"}
            stdout, stderr = pman.run_verify("sh -c 'echo $TEST_SU_VAR'", timeout=_TIMEOUT,
                                             env=env, intsh=intsh, su=su)
            assert stdout == "hello world\n", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

            # Verify an env value containing a single quote (tests quoting).
            env = {"TEST_SU_VAR": "it's quoted"}
            stdout, stderr = pman.run_verify('sh -c \'echo "$TEST_SU_VAR"\'', timeout=_TIMEOUT,
                                             env=env, intsh=intsh, su=su)
            assert stdout == "it's quoted\n", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

            # Test shell metacharacters in an env value and in 'cwd'.
            value = "a \"b\" $HOME `id` 'c'"
            stdout, stderr = pman.run_verify('printf "%s\\n" "$TEST_SU_VAR"; pwd',
                                             timeout=_TIMEOUT, env={"TEST_SU_VAR": value},
                                             cwd=special_dir, intsh=intsh, su=su)
            assert stdout == f"{value}\n{special_dir}\n", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

            # Verify 'cwd' and 'env' work together.
            cwd = "/etc"
            env = {"TEST_SU_VAR": "su_value"}
            stdout, stderr = pman.run_verify("sh -c 'echo $TEST_SU_VAR; pwd'", timeout=_TIMEOUT,
                                             cwd=cwd, env=env, intsh=intsh, su=su)
            assert stdout == f"su_value\n{cwd}\n", f"intsh={intsh}, su={su}"
            assert stderr == "", f"intsh={intsh}, su={su}"

    pman.rmtree(tmpdir)

def test_open_su(params: CommonTestParamsTypedDict):
    """Test the 'open()' and 'openb()' methods with 'su=True'."""

    pman = params["pman"]

    # Skip the test if 'su=True' is not available.
    try:
        pman.run_verify("true", su=True)
    except ErrorPermissionDenied as err:
        pytest.skip(str(err))

    tmpdir = pman.mkdtemp()
    test_file = tmpdir / "test_su.txt"

    # Create the file as root and write initial content.
    with pman.open(test_file, "w", su=True) as fobj:
        fobj.write("Hello, su!")

    # Read it back without superuser privileges.
    with pman.open(test_file, "r", su=False) as fobj:
        assert fobj.read() == "Hello, su!"

    # Read it back as superuser.
    with pman.open(test_file, "r", su=True) as fobj:
        assert fobj.read() == "Hello, su!"

    # Overwrite the file with different content and verify.
    with pman.open(test_file, "w", su=True) as fobj:
        fobj.write("Updated content")

    with pman.open(test_file, "r", su=False) as fobj:
        assert fobj.read() == "Updated content"

    with pman.open(test_file, "r", su=True) as fobj:
        assert fobj.read() == "Updated content"

    # Test binary mode read and write.
    with pman.openb(test_file, "w", su=True) as fobj:
        fobj.write(b"Binary data")

    with pman.openb(test_file, "r", su=False) as fobj:
        assert fobj.read() == b"Binary data"

    with pman.openb(test_file, "r", su=True) as fobj:
        assert fobj.read() == b"Binary data"

    # Test seek.
    with pman.open(test_file, "w", su=True) as fobj:
        fobj.write("ABCDE")

    with pman.open(test_file, "r", su=True) as fobj:
        fobj.seek(2)
        assert fobj.read() == "CDE"

    # Test "r+" mode: write at an offset (splice) and truncate.
    with pman.open(test_file, "w", su=True) as fobj:
        fobj.write("Hello, su!")

    with pman.open(test_file, "r+", su=True) as fobj:
        fobj.seek(7)
        fobj.write("root!")
        fobj.seek(0)
        assert fobj.read() == "Hello, root!"

    with pman.open(test_file, "r+", su=True) as fobj:
        fobj.truncate(6)
        fobj.seek(0)
        assert fobj.read() == "Hello,"

    # Cleanup.
    pman.rmtree(tmpdir)

def test_su_sudo_noninteractive(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """
    Test that commands with 'su=True' run 'sudo' with the '-n' option, so that 'sudo' fails instead
    of asking for a password.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        tmp_path: A temporary directory for the fake 'sudo' tool.
    """

    # A fake 'sudo' tool, which fails without '-n' and runs the command otherwise.
    sudo_path = tmp_path / "sudo"
    sudo_path.write_text("#!/bin/sh\n"
                         "[ \"$1\" = -n ] || { echo \"No '-n' option\" >&2; exit 1; }\n"
                         "shift\n"
                         "exec \"$@\"\n")
    sudo_path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")

    with LocalProcessManager.LocalProcessManager() as pman:
        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: True)

        stdout, _ = pman.run_verify("echo hello", su=True)
        assert stdout == "hello\n"

def test_su_without_sudo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """
    Test that file and directory operations with 'su=True' raise 'ErrorPermissionDenied' when the
    process manager is not a superuser and 'sudo' needs a password.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        tmp_path: A temporary directory for the test files.
    """

    path = tmp_path / "test.txt"
    path.write_text("text")

    with LocalProcessManager.LocalProcessManager() as pman:
        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: False)

        with pytest.raises(ErrorPermissionDenied, match="Cannot open file"):
            pman.open(path, "r", su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot open file"):
            pman.openb(path, "rb", su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot list directory"):
            list(pman.lsdir(tmp_path, su=True))
        with pytest.raises(ErrorPermissionDenied, match="Cannot open file"):
            pman.read_file(path, su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot check if"):
            pman.exists(path, su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot create directory"):
            pman.mkdir(tmp_path / "new", su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot remove"):
            pman.unlink(path, su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot remove"):
            pman.rmtree(tmp_path, su=True)
        with pytest.raises(ErrorPermissionDenied, match="Cannot copy files"):
            pman.rsync(path, tmp_path / "copy", su=True)

def test_read_file_su(params: CommonTestParamsTypedDict):
    """Test the 'read_file()' method with 'su=True' on a file only the superuser can read."""

    pman = params["pman"]

    if not pman.has_su():
        pytest.skip(f"No superuser access{pman.hostmsg} and no passwordless 'sudo'")

    tmpdir = pman.mkdtemp()
    test_file = tmpdir / "test_su.txt"

    try:
        with pman.open(test_file, "w", su=True) as fobj:
            fobj.write("Hello, su!")
        pman.run_verify(f"chmod 600 -- {shlex.quote(str(test_file))}", su=True)

        assert pman.read_file(test_file, su=True) == "Hello, su!"

        if not pman.is_superuser():
            with pytest.raises(ErrorPermissionDenied):
                pman.read_file(test_file)
    finally:
        pman.rmtree(tmpdir)

def test_exists_su(params: CommonTestParamsTypedDict):
    """
    Test the 'exists()' and 'is_*()' methods with 'su=True' on paths in a directory only the
    superuser can enter.
    """

    pman = params["pman"]

    if not pman.has_su():
        pytest.skip(f"No superuser access{pman.hostmsg} and no passwordless 'sudo'")

    tmpdir = pman.mkdtemp()
    privdir = tmpdir / "private"
    exe = privdir / "exe"
    fifo = privdir / "fifo"
    qprivdir = shlex.quote(str(privdir))

    try:
        cmd = f"mkdir -m 700 -- {qprivdir} && touch -- {shlex.quote(str(exe))} && " \
              f"chmod 700 -- {shlex.quote(str(exe))} && mkfifo -- {shlex.quote(str(fifo))}"
        pman.run_verify(cmd, su=True)

        assert pman.exists(exe, su=True)
        assert not pman.exists(privdir / "missing", su=True)
        assert pman.is_file(exe, su=True)
        assert not pman.is_file(fifo, su=True)
        assert pman.is_dir(privdir, su=True)
        assert not pman.is_dir(exe, su=True)
        assert pman.is_exe(exe, su=True)
        assert not pman.is_exe(privdir, su=True)
        assert pman.is_fifo(fifo, su=True)
        assert not pman.is_fifo(exe, su=True)
        assert not pman.is_socket(exe, su=True)

        # Check that the paths are hidden without 'su'. Only on remote hosts: depending on the
        # Python version, the local 'Path.exists()' returns 'False' or raises 'PermissionError'.
        if pman.is_remote and not pman.is_superuser():
            assert not pman.exists(exe)
    finally:
        pman.run_verify(f"rm -rf -- {qprivdir}", su=True)
        pman.rmtree(tmpdir)

def _check_mkdir_su(pman: ProcessManagerType, basedir: Path):
    """
    Check the 'mkdir()' method with 'su=True' in directory 'basedir'.

    Args:
        pman: The process manager to check.
        basedir: An empty directory to create the directories in.
    """

    newdir = basedir / "new"
    pman.mkdir(newdir, su=True)
    assert pman.is_dir(newdir, su=True)

    with pytest.raises(ErrorExists):
        pman.mkdir(newdir, su=True)
    pman.mkdir(newdir, exist_ok=True, su=True)

    nested = basedir / "parent" / "child"
    with pytest.raises(Error):
        pman.mkdir(nested, su=True)
    pman.mkdir(nested, parents=True, su=True)
    assert pman.is_dir(nested, su=True)

    fpath = basedir / "file"
    with pman.open(fpath, "w", su=True) as fobj:
        fobj.write("")
    with pytest.raises(ErrorExists):
        pman.mkdir(fpath, exist_ok=True, su=True)

def test_mkdir_su(params: CommonTestParamsTypedDict):
    """Test the 'mkdir()' method with 'su=True' in a directory only the superuser can write to."""

    pman = params["pman"]

    if not pman.has_su():
        pytest.skip(f"No superuser access{pman.hostmsg} and no passwordless 'sudo'")

    tmpdir = pman.mkdtemp()
    privdir = tmpdir / "private"
    qprivdir = shlex.quote(str(privdir))

    try:
        pman.run_verify(f"mkdir -m 700 -- {qprivdir}", su=True)
        _check_mkdir_su(pman, privdir)

        if pman.is_remote and not pman.is_superuser():
            with pytest.raises(Error):
                pman.mkdir(privdir / "without-su")
    finally:
        pman.run_verify(f"rm -rf -- {qprivdir}", su=True)
        pman.rmtree(tmpdir)

def _check_remove_su(pman: ProcessManagerType, basedir: Path):
    """
    Check the 'unlink()' and 'rmtree()' methods with 'su=True' in directory 'basedir'.

    Args:
        pman: The process manager to check.
        basedir: An empty directory to create and remove the files and directories in.
    """

    fpath = basedir / "file"
    with pman.open(fpath, "w", su=True) as fobj:
        fobj.write("")
    pman.unlink(fpath, su=True)
    assert not pman.exists(fpath, su=True)

    tree = basedir / "tree"
    pman.mkdir(tree / "subdir", parents=True, su=True)
    with pman.open(tree / "subdir" / "file", "w", su=True) as fobj:
        fobj.write("")
    pman.rmtree(tree, su=True)
    assert not pman.exists(tree, su=True)

    # Removing a missing directory tree is not an error, unlinking a missing file is.
    pman.rmtree(basedir / "missing", su=True)
    with pytest.raises(Error):
        pman.unlink(basedir / "missing", su=True)

def test_remove_su(params: CommonTestParamsTypedDict):
    """
    Test the 'unlink()' and 'rmtree()' methods with 'su=True' in a directory only the superuser can
    write to.
    """

    pman = params["pman"]

    if not pman.has_su():
        pytest.skip(f"No superuser access{pman.hostmsg} and no passwordless 'sudo'")

    tmpdir = pman.mkdtemp()
    privdir = tmpdir / "private"

    try:
        pman.mkdir(privdir, su=True)
        pman.run_verify(f"chmod 700 -- {shlex.quote(str(privdir))}", su=True)
        _check_remove_su(pman, privdir)

        if pman.is_remote and not pman.is_superuser():
            fpath = privdir / "file"
            with pman.open(fpath, "w", su=True) as fobj:
                fobj.write("")
            with pytest.raises(Error):
                pman.unlink(fpath)
    finally:
        pman.rmtree(privdir, su=True)
        pman.rmtree(tmpdir)

@pytest.fixture(name="local_sudo_pman")
def get_local_sudo_pman(monkeypatch: pytest.MonkeyPatch) -> \
                           Generator[tuple[LocalProcessManager.LocalProcessManager, list[str]],
                                     None, None]:
    """
    Yield a local process manager that claims passwordless 'sudo', but runs the 'su=True' commands
    without it, and the list of those commands.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The local process manager and the list of commands it ran with 'su=True'.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        run = pman.run
        sudo_cmds: list[str] = []

        def _run_nosu(cmd: str, **kwargs: Any) -> Any:
            """
            Record a command meant to run with 'sudo', and run it without 'sudo'.

            Args:
                cmd: The command to run.
                **kwargs: The 'run()' arguments.

            Returns:
                The value 'run()' returns.
            """

            assert kwargs.get("su") is True, f"Command '{cmd}' runs without 'su=True'"
            sudo_cmds.append(cmd)
            kwargs["su"] = False
            return run(cmd, **kwargs)

        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: True)
        monkeypatch.setattr(pman, "run", _run_nosu)
        yield pman, sudo_cmds

def test_exists_via_sudo_local(local_sudo_pman: tuple[LocalProcessManager.LocalProcessManager,
                                                      list[str]],
                               tmp_path: Path):
    """
    Test the 'exists()' and 'is_*()' methods of the local process manager when 'su=True' makes them
    use 'sudo'.

    Args:
        local_sudo_pman: The local process manager that fakes 'sudo', and its 'sudo' commands.
        tmp_path: A temporary directory for the test files.
    """

    pman, sudo_cmds = local_sudo_pman

    exe = tmp_path / "exe"
    exe.write_text("")
    exe.chmod(0o700)
    plain = tmp_path / "plain"
    plain.write_text("")
    plain.chmod(0o600)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)

    assert pman.exists(exe, su=True)
    assert not pman.exists(tmp_path / "missing", su=True)
    assert pman.is_file(exe, su=True)
    assert pman.is_dir(tmp_path, su=True)
    assert pman.is_exe(exe, su=True)
    assert not pman.is_exe(plain, su=True)
    assert not pman.is_exe(tmp_path, su=True)
    assert pman.is_fifo(fifo, su=True)
    assert not pman.is_socket(exe, su=True)

    assert sudo_cmds, "No command ran with 'su=True'"

def test_mkdir_via_sudo_local(local_sudo_pman: tuple[LocalProcessManager.LocalProcessManager,
                                                     list[str]],
                              tmp_path: Path):
    """
    Test the 'mkdir()' method of the local process manager when 'su=True' makes it use 'sudo'.

    Args:
        local_sudo_pman: The local process manager that fakes 'sudo', and its 'sudo' commands.
        tmp_path: A temporary directory for the test files.
    """

    pman, sudo_cmds = local_sudo_pman

    _check_mkdir_su(pman, tmp_path)
    assert sudo_cmds, "No command ran with 'su=True'"

def test_remove_via_sudo_local(local_sudo_pman: tuple[LocalProcessManager.LocalProcessManager,
                                                      list[str]],
                               tmp_path: Path):
    """
    Test the 'unlink()' and 'rmtree()' methods of the local process manager when 'su=True' makes
    them use 'sudo'.

    Args:
        local_sudo_pman: The local process manager that fakes 'sudo', and its 'sudo' commands.
        tmp_path: A temporary directory for the test files.
    """

    pman, sudo_cmds = local_sudo_pman

    _check_remove_su(pman, tmp_path)
    assert sudo_cmds, "No command ran with 'su=True'"

def test_rsync_su(params: CommonTestParamsTypedDict, tmp_path: Path) -> None:
    """
    Test the 'rsync()' method with 'su=True' and a directory only the superuser can access.

    Args:
        params: The test parameters.
        tmp_path: A local temporary directory for the test files.
    """

    pman = params["pman"]

    if not pman.has_su():
        pytest.skip(f"No superuser access{pman.hostmsg} and no passwordless 'sudo'")

    src = tmp_path / "src"
    src.mkdir()
    (src / "file").write_text("text")

    tmpdir = pman.mkdtemp()
    privdir = tmpdir / "private"

    try:
        pman.mkdir(privdir, su=True)
        pman.run_verify(f"chmod 700 -- {shlex.quote(str(privdir))}", su=True)

        if not pman.is_remote:
            pman.rsync(str(src) + "/", privdir / "dst", su=True)
            assert pman.read_file(privdir / "dst" / "file", su=True) == "text"
            return

        pman.rsync(str(src) + "/", privdir / "l2r", remotedst=True, su=True)
        assert pman.read_file(privdir / "l2r" / "file", su=True) == "text"

        pman.rsync(str(privdir / "l2r") + "/", privdir / "r2r", remotesrc=True, remotedst=True,
                   su=True)
        assert pman.read_file(privdir / "r2r" / "file", su=True) == "text"

        dst = tmp_path / "r2l"
        pman.rsync(str(privdir / "r2r") + "/", dst, remotesrc=True, su=True)
        assert (dst / "file").read_text() == "text"

        if not pman.is_superuser():
            with pytest.raises(Error):
                pman.rsync(str(src) + "/", privdir / "nosu", remotedst=True)
    finally:
        pman.rmtree(privdir, su=True)
        pman.rmtree(tmpdir)

def test_rsync_via_sudo_local(local_sudo_pman: tuple[LocalProcessManager.LocalProcessManager,
                                                     list[str]],
                              tmp_path: Path):
    """
    Test the 'rsync()' method of the local process manager when 'su=True' makes it use 'sudo'.

    Args:
        local_sudo_pman: The local process manager that fakes 'sudo', and its 'sudo' commands.
        tmp_path: A temporary directory for the test files.
    """

    pman, sudo_cmds = local_sudo_pman

    src = tmp_path / "src"
    src.mkdir()
    (src / "file").write_text("text")

    pman.rsync(str(src) + "/", tmp_path / "dst", su=True)
    assert (tmp_path / "dst" / "file").read_text() == "text"
    assert any(cmd.startswith("rsync ") for cmd in sudo_cmds), "'rsync' ran without 'su=True'"

def test_open_no_space(params: CommonTestParamsTypedDict):
    """
    Test that writing to '/dev/full', which fails with 'ENOSPC', raises 'ErrorNoSpace'. SFTP reports
    'ENOSPC' as a generic failure, so expect only 'Error' when a remote file is written via SFTP.
    """

    pman = params["pman"]

    su_vals = (False, True) if pman.has_su() else (False,)
    for su in su_vals:
        via_sftp = pman.is_remote and (not su or pman.is_superuser())
        if via_sftp:
            exc_type: type[Error] = Error
            match = "Failure"
        else:
            exc_type = ErrorNoSpace
            match = "No space left on device"

        # Use the append mode, because writing at an offset via sudo first reads the file, and
        # reading '/dev/full' never ends.
        with pytest.raises(exc_type, match=match), pman.open("/dev/full", "a", su=su) as fobj:
            fobj.write("data")

def test_read_short(params: CommonTestParamsTypedDict):
    """Test reading a file char by char, validating that read data matches written data."""

    pman = params["pman"]

    contents = "Hello, short read!"
    tmpdir = pman.mkdtemp()
    test_file = tmpdir / "test_short.txt"

    with pman.open(test_file, "w") as fobj:
        fobj.write(contents)

    su_vals: tuple[bool, ...]
    if pman.has_su():
        su_vals = (False, True)
    else:
        su_vals = (False,)

    for su in su_vals:
        # Text mode: read char by char.
        with pman.open(test_file, "r", su=su) as fobj:
            result = ""
            while True:
                ch = fobj.read(1)
                if not ch:
                    break
                result += ch

        assert result == contents, f"Text mode char-by-char read failed (su={su})"

        # Binary mode: read byte by byte.
        with pman.openb(test_file, "rb", su=su) as fobj:
            result_bytes = b""
            while True:
                byte = fobj.read(1)
                if not byte:
                    break
                result_bytes += byte
        assert result_bytes == contents.encode("utf-8"), \
               f"Binary mode byte-by-byte read failed (su={su})"

    # Cleanup.
    pman.rmtree(tmpdir)

def test_read_exited_process_file(params: CommonTestParamsTypedDict):
    """
    Test that reading a '/proc/<pid>' file raises 'ErrorNotFound' after the process exits, when the
    file was opened before the exit.
    """

    pman = params["pman"]

    stdout, _ = pman.run_verify("nohup sleep 1000 >/dev/null 2>&1 & echo $!")
    pid = Trivial.str_to_int(stdout.strip(), what="background process PID")
    procdir = Path(f"/proc/{pid}")

    try:
        with pman.open(procdir / "status", "r") as fobj:
            pman.run_verify(f"kill -9 {pid}")

            # The '/proc/<pid>' files of a zombie process are still readable, so wait until the
            # process is reaped.
            start = time.monotonic()
            while pman.exists(procdir):
                if time.monotonic() - start > 5:
                    pytest.skip(f"Process {pid} was not reaped in 5 seconds{pman.hostmsg}")
                time.sleep(0.1)

            with pytest.raises(ErrorNotFound):
                fobj.read()
    finally:
        pman.run(f"kill -9 {pid}")
