# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'EmulProcessManager', 'LocalProcessManager', and 'SSHProcessManager' modules."""

from __future__ import annotations

import json
import os
import shlex
import signal
import stat
import time
import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import (
    LocalProcessManager,
    SSHProcessManager,
    Trivial,
    _DetachedProcess,
    _ProcessManagerBase,
)
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorConnect,
    ErrorExists,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorTimeOut,
)
from tests import _Common

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from typing import Final

    from pepclibs.helperlibs.ProcessManager import DetachedProcessType, ProcessManagerType
    from tests._Common import CommonTestParamsTypedDict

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

    with _Common.get_pman(hostspec, username=username) as pman:
        params = _Common.build_params(pman)
        yield params

def test_get_envar(params: CommonTestParamsTypedDict):
    """Test the 'get_envar()' method."""

    pman = params["pman"]

    # Let's assume the 'SHELL' environment variable is set.
    shell = pman.get_envar("SHELL")
    assert shell is not None
    assert isinstance(shell, str)

def test_which(params: CommonTestParamsTypedDict):
    """Test the 'which()' method."""

    pman = params["pman"]

    path = pman.which("sh")
    assert path is not None
    assert pman.is_exe(path)

    # Test the 'must_find' argument.
    with pytest.raises(ErrorNotFound):
        pman.which("_bogus_777")

    assert pman.which_or_none("_bogus_777") is None

def test_get_python_path(params: CommonTestParamsTypedDict):
    """Test the 'get_python_path()', 'is_exe()' and 'exists()' methods."""

    pman = params["pman"]
    python_path = pman.get_python_path()

    assert pman.exists(python_path)
    assert pman.is_exe(python_path)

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

# The SSH options disabling host key verification.
_NO_HOSTKEY_OPTS: Final = ("-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                           "-o", "GlobalKnownHostsFile=/dev/null")

def test_run_verify_join_capture_output(params: CommonTestParamsTypedDict):
    """Test the 'join' and 'capture_output' arguments of the 'run_verify()' method."""

    pman = params["pman"]
    python_path = pman.get_python_path()
    cmd = f"{python_path} {_HELLO_WORLD_CMD}"

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=True, capture_output=True)
    assert stdout == "1: hello\n2: world\n"
    assert stderr == "1: hello-x\n2: world-x\n"

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=False, capture_output=True)
    assert stdout == ["1: hello\n", "2: world\n"]
    assert stderr == ["1: hello-x\n", "2: world-x\n"]

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=True, capture_output=False)
    assert stdout == ""
    assert stderr == ""

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=False, capture_output=False)
    assert stdout == []
    assert stderr == []

    stdout, stderr = pman.run_verify(cmd, timeout=_TIMEOUT, join=False, capture_output=True,
                                     mix_output=True)
    assert sorted(stdout) == ["1: hello\n", "1: hello-x\n", "2: world\n", "2: world-x\n"]
    assert stderr == []

def test_run_verify_output_fobjs(params: CommonTestParamsTypedDict, tmp_path: Path):
    """Test the 'output_fobjs' argument of the 'run_verify()' method."""

    pman = params["pman"]
    python_path = pman.get_python_path()
    cmd = f"{python_path} {_HELLO_WORLD_CMD}"

    stdout_path = tmp_path / "stdout.txt"
    stderr_path = tmp_path / "stderr.txt"
    with stdout_path.open("w+", encoding="utf-8") as stdout_fobj, \
         stderr_path.open("w+", encoding="utf-8") as stderr_fobj:
        stdout, stderr = pman.run_verify_join(cmd, timeout=_TIMEOUT, mix_output=False,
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

        _stdout, _stderr = pman.run_verify_nojoin(cmd, timeout=_TIMEOUT, mix_output=True,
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

def test_run_verify_newgrp(params: CommonTestParamsTypedDict):
    """Test the 'newgrp' argument of the 'run_verify()' method."""

    pman = params["pman"]

    pid = Trivial.get_pid()
    pgid = Trivial.get_pgid(pid)

    # Note, in case of a remote host, the 'newgrp' argument is useless, and the PGID of the remote
    # process will always be different from the PGID of the local process.
    for intsh in (True, False):
        stdout, stderr = pman.run_verify_join("ps -o pgid= -p $$",
                                              timeout=_TIMEOUT, newgrp=False, intsh=intsh)
        if not pman.is_remote:
            assert stdout.strip() == str(pgid)
            assert stderr == ""

        stdout, _ = pman.run_verify_join("ps -o pgid= -p $$",
                                         timeout=_TIMEOUT, newgrp=True, intsh=intsh)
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
    stdout, stderr, exitcode = pman.run(cmd, timeout=_TIMEOUT, join=False)
    assert stdout == ["1: hello\n", "2: world\n"]
    assert stderr == ["1: hello-x\n", "2: world-x\n"]
    assert exitcode == 7

    errmsg = pman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode, startmsg="Test_")
    assert errmsg.startswith("Test_\n")

    errmsg = pman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode)
    assert "hello-x" in errmsg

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
        res = proc.wait(timeout=_TIMEOUT, lines=(0, 1), join=False)
        stdouts += res.stdout
        assert res.stderr == ["1: hello-x\n"]
        if len(stdouts) < 2:
            assert res.exitcode is None

        res = proc.wait(timeout=_TIMEOUT, lines=(0, 1), join=False)
        stdouts += res.stdout
        assert res.stderr == ["2: world-x\n"]
        if len(stdouts) < 2:
            assert res.exitcode is None

        res = proc.wait(timeout=_TIMEOUT, join=False)
        stdouts += res.stdout
        assert res.stderr == []
        assert res.exitcode == 0

        assert stdouts == ["1: hello\n", "2: world\n"]

    # Test running several async processes in parallel.
    proc1 = pman.run_async(cmd, intsh=False)
    proc2 = pman.run_async(cmd, intsh=True)
    proc3 = pman.run_async(cmd, intsh=False)

    res = proc1.wait(timeout=_TIMEOUT, lines=(1, 1))
    assert res.stdout == "1: hello\n"
    assert res.stderr == "1: hello-x\n"
    assert res.exitcode is None

    res = proc2.wait(timeout=_TIMEOUT, lines=(1, 0), join=False)
    assert res.stdout == ["1: hello\n"]
    assert res.exitcode is None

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
    su_vals = (False, True) if pman.is_superuser() or pman.has_passwdless_sudo() else (False,)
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
    if pman.is_superuser() or pman.has_passwdless_sudo():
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

@pytest.mark.usefixtures("params")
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

def _get_fake_ssh_pman(tmp_path: Path,
                       hostname: str = "testhost",
                       jump_pman: SSHProcessManager.SSHProcessManager | None = None) -> \
                                                            SSHProcessManager.SSHProcessManager:
    """
    Return an unconnected 'SSHProcessManager' object, suitable only for building commands.

    Args:
        tmp_path: The temporary directory for the private key path.
        hostname: The host name.
        jump_pman: The jump host process manager. If provided, the object connects to
                   '127.0.0.1:7000' through 'jump_pman'.

    Returns:
        The 'SSHProcessManager' object.
    """

    pman = SSHProcessManager.SSHProcessManager.__new__(SSHProcessManager.SSHProcessManager)
    pman.hostname = hostname
    pman.ipaddr = ""
    # pylint: disable-next=protected-access
    pman._jump_pman = jump_pman
    pman.port = 22
    if jump_pman:
        # pylint: disable-next=protected-access
        pman._connhost = "127.0.0.1"
        pman.port = 7000
    pman.username = "testuser"
    pman.privkeypaths = [str(tmp_path / "key ' and \" spaces")]
    return pman

def _get_proxy_cmd(ssh_args: Sequence[str]) -> list[str]:
    """
    Return the 'ProxyCommand' option from 'ssh' arguments, split the way the shell splits it.

    Args:
        ssh_args: The 'ssh' arguments.

    Returns:
        The 'ProxyCommand' arguments.
    """

    assert ssh_args[0] == "-o" and ssh_args[1].startswith("ProxyCommand=")
    return shlex.split(ssh_args[1].removeprefix("ProxyCommand="))

@pytest.mark.usefixtures("params")
def test_ssh_jump_opts(tmp_path: Path):
    """Test 'SSHProcessManager' SSH options for connecting through a jump host."""

    jump = _get_fake_ssh_pman(tmp_path, hostname="jumphost")
    jump.ipaddr = "10.0.0.1"
    guest = _get_fake_ssh_pman(tmp_path, hostname="guest1", jump_pman=jump)

    args = shlex.split(guest.get_ssh_opts())
    jump_args = shlex.split(jump.get_ssh_opts())
    assert _get_proxy_cmd(args) == ["ssh", *jump_args, "-W", "[127.0.0.1]:7000", "jumphost"]
    assert args[2:12] == [*_NO_HOSTKEY_OPTS, "-o", "Port=7000", "-o", "User=testuser"]

    # A chain of two jump hosts: the inner 'ProxyCommand' is nested in the outer one.
    guest2 = _get_fake_ssh_pman(tmp_path, hostname="guest2", jump_pman=guest)
    proxy_cmd = _get_proxy_cmd(shlex.split(guest2.get_ssh_opts()))
    assert proxy_cmd == ["ssh", *args, "-W", "[127.0.0.1]:7000", "guest1"]

    # The 'ssh' tool expands '%' tokens in 'ProxyCommand', so they must be escaped.
    jump.privkeypaths = ["/key %h"]
    proxy_cmd = _get_proxy_cmd(shlex.split(guest.get_ssh_opts()))
    assert "/key %%h" in proxy_cmd

@pytest.mark.usefixtures("params")
def test_ssh_rsync_quoted_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test SSH rsync commands with shell metacharacters in their arguments."""

    bindir = tmp_path / "bin"
    bindir.mkdir()
    ssh = bindir / "ssh"
    script = ('#!/usr/bin/env python3\n'
              'import json, os, sys\n'
              'args = sys.argv[1:]\n'
              'with open(os.environ["COPY_ARGS"], "w", encoding="utf-8") as fobj:\n'
              '    json.dump(args, fobj)\n'
              'while args[0] in ("-o", "-i"):\n'
              '    del args[:2]\n'
              'os.execv("/bin/sh", ["sh", "-c", " ".join(args[1:])])\n')
    ssh.write_text(script, encoding="utf-8")
    ssh.chmod(0o755)
    args_path = tmp_path / "args.json"
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv("COPY_ARGS", str(args_path))

    pman = _get_fake_ssh_pman(tmp_path)

    src = tmp_path / "source ' $(printf changed) directory"
    dst = tmp_path / "destination ' $(printf changed) directory"
    src.mkdir()
    (src / "keep file").write_text("keep", encoding="utf-8")
    (src / "exclude ' file").write_text("exclude", encoding="utf-8")

    pman.rsync(str(src) + "/", dst, remotedst=True, exclude=("exclude ' file",))
    assert (dst / "keep file").read_text(encoding="utf-8") == "keep"
    assert not (dst / "exclude ' file").exists()
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[:12] == [*_NO_HOSTKEY_OPTS, "-o", "Port=22", "-o", "User=testuser", "-i",
                         pman.privkeypaths[0]]

    # With 'ipaddr', 'ssh' must connect to it rather than to whatever 'hostname' resolves to.
    pman.ipaddr = "127.0.0.1"
    pman.rsync(str(src) + "/", dst, remotedst=True)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[6:10] == ["-o", "HostName=127.0.0.1", "-o", "Port=22"]
    pman.ipaddr = ""

    # Through a jump host, the 'ProxyCommand' option must survive the 'rsync -e' quoting.
    jump = _get_fake_ssh_pman(tmp_path, hostname="jumphost")
    guest = _get_fake_ssh_pman(tmp_path, hostname="guest1", jump_pman=jump)
    guest.rsync(str(src) + "/", dst, remotedst=True)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    opts = shlex.split(guest.get_ssh_opts())
    assert args[:len(opts) + 1] == [*opts, "guest1"]

    remote_src = tmp_path / "remote ' source"
    pman.rsync(str(dst) + "/", remote_src, remotesrc=True)
    assert (remote_src / "keep file").read_text(encoding="utf-8") == "keep"

    remote_dst = tmp_path / "remote ' destination"
    with LocalProcessManager.LocalProcessManager() as lpman:
        monkeypatch.setattr(pman, "run", lpman.run)
        pman.rsync(str(src) + "/", remote_dst, remotesrc=True, remotedst=True,
                   exclude=("exclude ' file",))
    assert (remote_dst / "keep file").read_text(encoding="utf-8") == "keep"
    assert not (remote_dst / "exclude ' file").exists()

@pytest.mark.usefixtures("params")
def test_scp_quoted_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test 'SSHProcessManager' 'scp' commands with shell metacharacters in paths."""

    bindir = tmp_path / "bin"
    bindir.mkdir()
    scp = bindir / "scp"
    script = ('#!/usr/bin/env python3\n'
              'import json, os, sys\n'
              'if "SCP_NO_SFTP" in os.environ and "-s" in sys.argv:\n'
              '    sys.exit("unknown option -- s")\n'
              'with open(os.environ["COPY_ARGS"], "w", encoding="utf-8") as fobj:\n'
              '    json.dump(sys.argv[1:], fobj)\n')
    scp.write_text(script, encoding="utf-8")
    scp.chmod(0o755)
    args_path = tmp_path / "args.json"
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv("COPY_ARGS", str(args_path))

    pman = _get_fake_ssh_pman(tmp_path)
    pman._scp_has_sftp = None  # pylint: disable=protected-access

    src = "/source ' $(printf changed) path"
    dst = "/destination ' $(printf changed) path"

    pman.put(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[:14] == ["-r", "-s", *_NO_HOSTKEY_OPTS, "-o", "Port=22", "-o", "User=testuser",
                         "-i", pman.privkeypaths[0]]
    assert args[-2:] == [src, f"testhost:{dst}"]
    pman.get(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[-2:] == [f"testhost:{src}", dst]

    # With 'ipaddr', 'scp' must connect to it rather than to whatever 'hostname' resolves to.
    pman.ipaddr = "127.0.0.1"
    pman.get(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[8:12] == ["-o", "HostName=127.0.0.1", "-o", "Port=22"]
    pman.ipaddr = ""

    # Through a jump host, 'scp' gets the jump host options and the target host name.
    jump = _get_fake_ssh_pman(tmp_path, hostname="jumphost")
    guest = _get_fake_ssh_pman(tmp_path, hostname="guest1", jump_pman=jump)
    guest._scp_has_sftp = None  # pylint: disable=protected-access
    guest.put(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args == ["-r", "-s", *shlex.split(guest.get_ssh_opts()), "--", src, f"guest1:{dst}"]

    # Older 'scp' without '-s': remote paths are quoted for the remote shell.
    monkeypatch.setenv("SCP_NO_SFTP", "1")
    pman._scp_has_sftp = None  # pylint: disable=protected-access
    pman.put(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert "-s" not in args
    assert args[-2:] == [src, f"testhost:{shlex.quote(dst)}"]
    pman.get(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[-2:] == [f"testhost:{shlex.quote(src)}", dst]
    assert pman._scp_has_sftp is False  # pylint: disable=protected-access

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
                                               timeout=_TIMEOUT, jump_pman=jump_pman)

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
                                                    password=pman.password, timeout=_TIMEOUT)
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

def test_no_trailing_newline(params: CommonTestParamsTypedDict):
    """Test that 'run_verify_nojoin()' captures the last line when it has no trailing newline."""

    pman = params["pman"]

    have_su = pman.is_superuser() or pman.has_passwdless_sudo()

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

            stdout, _ = pman.run_verify_nojoin(f"cat {test_file}", timeout=_TIMEOUT,
                                               intsh=intsh, su=su)

            assert stdout == ["line1\n", "line2\n", "no newline here"], \
                   f"Last line without newline was lost or mangled (intsh={intsh}, su={su})"

    # Cleanup step.
    pman.rmtree(tmpdir)

def test_compound_command(params: CommonTestParamsTypedDict):
    """Test that compound commands work."""

    pman = params["pman"]

    have_su = pman.is_superuser() or pman.has_passwdless_sudo()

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
    """Test that 'su=True' succeeds when root access or passwordless sudo is available."""

    pman = params["pman"]

    # Determine whether 'su=True' is expected to succeed.
    if not pman.is_remote and Trivial.is_root():
        su_must_work = True
    elif pman.is_remote:
        stdout, _, _ = pman.run_join("id -u")
        su_must_work = stdout.strip() == "0"
    else:
        su_must_work = False

    if not su_must_work:
        _, _, exitcode = pman.run("sudo -n true")
        su_must_work = exitcode == 0

    if not su_must_work:
        pytest.skip("No root access or passwordless sudo available")

    stdout, stderr = pman.run_verify_join("id -u", su=True)
    assert stdout.strip() == "0"
    assert stderr == ""

def test_run_verify_su(params: CommonTestParamsTypedDict):
    """Test the 'su' argument of the 'run_verify_nojoin()' method."""

    pman = params["pman"]

    # 'su=False' should always succeed. Verify both stdout and stderr are captured correctly.
    cmd = "sh -c 'echo out; echo err >&2'"
    stdout, stderr = pman.run_verify_join(cmd, su=False)
    assert stdout == "out\n"
    assert stderr == "err\n"

    # 'su=True' requires root access or passwordless sudo. If neither is available,
    # 'ErrorPermissionDenied' is raised. If it succeeds, the process must run as root (UID 0).
    try:
        stdout, stderr = pman.run_verify_join("id -u", su=True)
        assert stdout.strip() == "0"
        assert stderr == ""
    except ErrorPermissionDenied as err:
        pytest.skip(str(err))

    cmd = "sh -c 'echo out; echo err >&2'"
    stdout, stderr = pman.run_verify_join(cmd, su=True)
    assert stdout == "out\n"
    assert stderr == "err\n"

def test_run_su_exitcode(params: CommonTestParamsTypedDict):
    """Test that exit code propagates correctly for all 'intsh' and 'su' combinations."""

    pman = params["pman"]

    have_su = pman.is_superuser() or pman.has_passwdless_sudo()

    for intsh in (True, False):
        for su in (False, True):
            if su and not have_su:
                continue

            _, _, exitcode = pman.run("false", intsh=intsh, su=su)
            assert exitcode != 0, f"intsh={intsh}, su={su}"

def test_run_verify_cwd_env(params: CommonTestParamsTypedDict):
    """Test 'cwd' and 'env' (including special chars) for all 'intsh' and 'su' combinations."""

    pman = params["pman"]

    have_su = pman.is_superuser() or pman.has_passwdless_sudo()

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
        pman.run_verify_join("true", su=True)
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

def test_read_short(params: CommonTestParamsTypedDict):
    """Test reading a file char by char, validating that read data matches written data."""

    pman = params["pman"]

    contents = "Hello, short read!"
    tmpdir = pman.mkdtemp()
    test_file = tmpdir / "test_short.txt"

    with pman.open(test_file, "w") as fobj:
        fobj.write(contents)

    su_vals: tuple[bool, ...]
    if pman.is_superuser() or pman.has_passwdless_sudo():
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

def _wait_for_detached(dproc: DetachedProcessType, exited: bool = True):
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
        with _Common.get_pman(hostspec, username=username) as start_pman:
            start_time = time.monotonic()
            dproc = start_pman.run_detached("sleep 30", tmpdir / "stdout")
            dprocs.append(dproc)
            assert time.monotonic() - start_time < _TIMEOUT

        dproc.pman = pman
        assert dproc.is_running()

        # The wrapper shell waits for the detached process even without the exit code file.
        assert dproc.pgid != dproc.pid
        wrapper_stat = pman.read_file(f"/proc/{dproc.pgid}/stat")
        _, _, _, wrapper_start_time = _DetachedProcess.parse_proc_stat(wrapper_stat, "stat")
        assert wrapper_start_time == dproc.wrapper_start_time
        assert dproc.wrapper_start_time <= dproc.start_time

        # The detached process is the command itself, after the child shell and the 'sh -c' shell
        # exec it.
        comm_path = f"/proc/{dproc.pid}/comm"
        start_time = time.monotonic()
        while pman.read_file(comm_path) != "sleep\n" and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)
        assert pman.read_file(comm_path) == "sleep\n"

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
    """Test that 'signal()' kills the detached process and the processes it started."""

    pman = params["pman"]
    tmpdir = pman.mkdtemp()
    dprocs: list[DetachedProcessType] = []

    try:
        # Start a child process and print its PID to the log.
        cmd = "sleep 30 & echo $!; wait"
        dproc = pman.run_detached(cmd, tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)

        start_time = time.monotonic()
        while not dproc.read_stdout() and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)

        child_pid = Trivial.str_to_int(dproc.read_stdout().strip(), base=10, what="child PID")
        assert pman.exists(f"/proc/{child_pid}")

        assert dproc.signal()
        _wait_for_detached(dproc)

        start_time = time.monotonic()
        while pman.exists(f"/proc/{child_pid}") and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)
        assert not pman.exists(f"/proc/{child_pid}")

        # A 'signal()' kills the wrapper shell, so it does not write the exit code.
        assert dproc.get_exitcode() is None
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
    real_wait = _ProcessManagerBase.ProcessBase.wait
    stats: list[tuple[int, str, int, int]] = []
    interrupted: list[bool] = []

    def _parse_and_record(stat: str, what: str) -> tuple[int, str, int, int]:
        """Record the parsed '/proc/<pid>/stat' line."""

        result = real_parse_proc_stat(stat, what)
        stats.append(result)
        return result

    def _wait_and_interrupt(self: _ProcessManagerBase.ProcessBase, *args, **kwargs):
        """Emulate Ctrl-C in the first 'wait()' after the detached process PID is parsed."""

        if stats and not interrupted:
            interrupted.append(True)
            raise KeyboardInterrupt
        return real_wait(self, *args, **kwargs)

    monkeypatch.setattr(_DetachedProcess, "parse_proc_stat", _parse_and_record)
    monkeypatch.setattr(_ProcessManagerBase.ProcessBase, "wait", _wait_and_interrupt)

    try:
        for exitcode_path in ("", tmpdir / "exitcode"):
            stats.clear()
            interrupted.clear()

            with pytest.raises(KeyboardInterrupt):
                pman.run_detached("sleep 30", tmpdir / "stdout", exitcode_path=exitcode_path)

            # The detached process and its process group, including the wrapper shell, are killed.
            pid, _, pgid, _ = stats[0]
            _wait_for_pid_exit(pman, pid)
            _wait_for_pid_exit(pman, pgid)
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
    if not pman.is_superuser() and not pman.has_passwdless_sudo():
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

        # A command that handles SIGINT gets it.
        cmd = "trap 'echo got SIGINT; exit 7' INT; echo ready; while :; do sleep 0.1; done"
        dproc = pman.run_detached(cmd, tmpdir / "stdout")
        dprocs.append(dproc)

        start_time = time.monotonic()
        while dproc.read_stdout() != "ready\n" and time.monotonic() - start_time < _TIMEOUT:
            time.sleep(0.1)

        assert dproc.signal(signal.SIGINT)
        _wait_for_detached(dproc)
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
        with _Common.get_pman(hostspec, username=username) as start_pman:
            dproc = start_pman.run_detached("sleep 1; exit 5", tmpdir / "stdout",
                                            exitcode_path=tmpdir / "exitcode")
            dprocs.append(dproc)

        dproc.pman = pman
        assert dproc.is_running()
        assert dproc.wait_exitcode(_TIMEOUT) == 5

        # The process and the wrapper shell exited before the wait.
        dproc = pman.run_detached("exit 4", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        _wait_for_pid_exit(pman, dproc.pgid)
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
        # A 'signal()' kills the process and the wrapper shell.
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        assert dproc.signal(signal.SIGKILL)
        _check_exitcode_never_available(dproc)

        # Only the wrapper shell is killed, and the process keeps running.
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout", exitcode_path=tmpdir / "exitcode")
        dprocs.append(dproc)
        pman.run_verify(f"kill -9 {dproc.pgid}")
        _wait_for_pid_exit(pman, dproc.pgid)
        _check_exitcode_never_available(dproc)
        assert dproc.is_running()

        # The process was started without an exit code file.
        dproc = pman.run_detached("sleep 30", tmpdir / "stdout")
        dprocs.append(dproc)
        _check_exitcode_never_available(dproc)
    finally:
        _cleanup_detached(pman, dprocs, tmpdir)
