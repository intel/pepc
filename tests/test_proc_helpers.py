# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'ProcHelpers' module.

The test commands run through '/bin/sh', which may be 'dash', not 'bash'. Refer to the
'_ProcessManagerBase' module docstring for the pitfalls.
"""

from __future__ import annotations

import io
import os
import re
import signal
import time
import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager, ProcHelpers, Trivial
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
)
from tests import _TestCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import IO, Any, Final, cast

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from tests._TestCommon import CommonTestParamsTypedDict

    class _TestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        Test parameters dictionary for 'ProcHelpers' tests.

        Attributes:
            next_secs: The 'sleep' duration to use for the next test.
        """

        next_secs: int

# Maximum time in seconds to wait for the test processes to start or to exit.
_WAIT_TIMEOUT: Final = 5

# The Linux capability number of 'CAP_SYS_PTRACE'.
_CAP_SYS_PTRACE: Final = 19

def _find_procs(secs: int, pman: ProcessManagerType) -> list[tuple[int, str]]:
    """
    Find the test processes, which are the processes that have 'sleep <secs>' in the command line.

    Args:
        secs: The 'sleep' duration that identifies the test processes.
        pman: The process manager to search on.

    Returns:
        The list of '(pid, command_line)' tuples for the test processes.
    """

    return ProcHelpers.grep_processes(rf"sleep {secs}\b", pman=pman)

def _wait_for_procs(secs: int, count: int, pman: ProcessManagerType) -> list[tuple[int, str]]:
    """
    Poll until the number of the test processes is 'count' or '_WAIT_TIMEOUT' seconds elapse.

    Args:
        secs: The 'sleep' duration that identifies the test processes.
        count: The expected number of the test processes.
        pman: The process manager to search on.

    Returns:
        The list of '(pid, command_line)' tuples for the test processes found by the last poll.
    """

    start = time.monotonic()
    while True:
        procs = _find_procs(secs, pman)
        if len(procs) == count or time.monotonic() - start > _WAIT_TIMEOUT:
            return procs
        time.sleep(0.1)

def _spawn(script: str, secs: int, count: int, pman: ProcessManagerType) -> int:
    """
    Run a 'bash' script in the background and wait for the test processes to start.

    Args:
        script: The script to run. Must not include single quotes.
        secs: The 'sleep' duration that identifies the test processes.
        count: The number of the test processes the script is expected to start, including the
               'bash' process that runs the script.
        pman: The process manager to run the script with.

    Returns:
        The PID of the process that runs the script.
    """

    stdout, _ = pman.run_verify(f"nohup bash -c '{script}' >/dev/null 2>&1 & echo $!")
    pid = Trivial.str_to_int(stdout.strip(), what="background process PID")

    procs = _wait_for_procs(secs, count, pman)
    assert len(procs) == count, \
           f"Expected {count} test processes{pman.hostmsg}, but found {len(procs)}: {procs}"

    return pid

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Create and yield test parameters for the given host.

    Args:
        hostspec: The host specification to create a process manager for.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary containing the process manager and the first 'sleep' duration.
    """

    with _TestCommon.get_pman(hostspec, username=username) as pman:
        if typing.TYPE_CHECKING:
            params = cast(_TestParamsTypedDict, _TestCommon.build_params(pman))
        else:
            params = _TestCommon.build_params(pman)

        # Make the 'sleep' durations unlikely to match processes of another test run.
        params["next_secs"] = 100000000 + (Trivial.get_pid() % 100000) * 100
        yield params

@pytest.fixture(name="secs")
def get_secs(params: _TestParamsTypedDict) -> Generator[int, None, None]:
    """
    Yield a unique 'sleep' duration for a test, and kill the leftover test processes afterwards.

    Args:
        params: The test parameters.

    Yields:
        The 'sleep' duration that identifies the processes of the test.
    """

    secs = params["next_secs"]
    params["next_secs"] += 1

    yield secs

    # A test process may start a new child while being killed, so try several times.
    pman = params["pman"]
    for _ in range(5):
        procs = _find_procs(secs, pman)
        if not procs:
            break
        pids_str = " ".join(str(pid) for pid, _ in procs)
        pman.run(f"kill -9 {pids_str}")
        time.sleep(0.1)

def test_grep_processes(params: _TestParamsTypedDict, secs: int):
    """Test that 'grep_processes()' finds processes by a string and a compiled regex."""

    pman = params["pman"]
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)

    procs = ProcHelpers.grep_processes(f"^sleep {secs}$", pman=pman)
    assert procs == [(pid, f"sleep {secs}")]

    regex = re.compile(rf"SLEEP {secs}$", re.IGNORECASE)
    procs = ProcHelpers.grep_processes(regex, pman=pman)
    assert procs == [(pid, f"sleep {secs}")]

    procs = ProcHelpers.grep_processes(f"^no-such-command {secs}$", pman=pman)
    assert not procs

def test_bind_pid(params: _TestParamsTypedDict, secs: int):
    """Test that 'bind_pid()' changes the CPU affinity of a process."""

    def _get_affinity() -> list[int]:
        """Return the list of CPUs the test process is allowed to run on."""

        stdout, _ = pman.run_verify(f"taskset -pc {pid}")
        cpus_str = stdout.strip().rsplit(":", 1)[1]
        return Trivial.parse_int_list(cpus_str, what="CPU affinity list")

    pman = params["pman"]
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)

    cpu = _get_affinity()[-1]
    ProcHelpers.bind_pid(pid, [cpu], pman=pman)
    assert _get_affinity() == [cpu]

    with pytest.raises(Error):
        ProcHelpers.bind_pid(pid, [1000000], pman=pman)

def test_signal_pids_no_wait(params: _TestParamsTypedDict, secs: int):
    """Test that 'signal_pids()' delivers signals when it is not asked to wait."""

    pman = params["pman"]

    for sig in (signal.SIGTERM, signal.SIGKILL, signal.SIGUSR1):
        pid = _spawn(f"exec sleep {secs}", secs, 1, pman)
        ProcHelpers.signal_pids([pid], pman=pman, sig=sig)

        procs = _wait_for_procs(secs, 0, pman)
        assert not procs, f"Process survived the signal{pman.hostmsg}: {procs}"

def test_signal_pids_must_die(params: _TestParamsTypedDict, secs: int):
    """Test that the processes are gone when 'signal_pids()' returns with 'must_die=True'."""

    pman = params["pman"]

    for sig in (signal.SIGTERM, signal.SIGKILL):
        pid = _spawn(f"exec sleep {secs}", secs, 1, pman)
        ProcHelpers.signal_pids([pid], pman=pman, sig=sig, must_die=True)

        procs = _find_procs(secs, pman)
        assert not procs, f"Process survived the signal{pman.hostmsg}: {procs}"

def test_signal_pids_children(params: _TestParamsTypedDict, secs: int):
    """Test that 'signal_pids()' kills children only with 'include_children=True'."""

    pman = params["pman"]
    script = f"(sleep {secs} & sleep {secs} & wait) & sleep {secs} & wait"

    # The processes are 2 'bash' processes and 3 'sleep' processes.
    pid = _spawn(script, secs, 5, pman)
    ProcHelpers.signal_pids([pid], pman=pman, include_children=True, must_die=True)

    procs = _find_procs(secs, pman)
    assert not procs, f"Processes survived 'SIGTERM'{pman.hostmsg}: {procs}"

    pid = _spawn(script, secs, 5, pman)
    ProcHelpers.signal_pids([pid], pman=pman, must_die=True)

    procs = _find_procs(secs, pman)
    pids = [proc_pid for proc_pid, _ in procs]

    assert len(procs) == 4 and pid not in pids, \
           f"Expected only PID {pid} to exit{pman.hostmsg}, but found these processes: {procs}"

def test_signal_pids_sigterm_ignored(params: _TestParamsTypedDict, secs: int):
    """Test that 'signal_pids()' escalates to 'SIGKILL' when processes ignore 'SIGTERM'."""

    pman = params["pman"]

    # The ignored signal disposition is inherited, so both 'bash' and 'sleep' ignore 'SIGTERM'.
    pid = _spawn(f'trap "" TERM; sleep {secs} & wait', secs, 2, pman)

    ProcHelpers.signal_pids([pid], pman=pman, include_children=True)
    time.sleep(1)

    procs = _find_procs(secs, pman)
    assert len(procs) == 2, f"Expected 2 processes to ignore 'SIGTERM'{pman.hostmsg}: {procs}"

    ProcHelpers.signal_pids([pid], pman=pman, include_children=True, must_die=True)

    procs = _find_procs(secs, pman)
    assert not procs, f"Processes survived 'SIGKILL'{pman.hostmsg}: {procs}"

def test_signal_pids_respawn(params: _TestParamsTypedDict, secs: int):
    """
    Test that 'signal_pids()' leaves no orphans when a process that survives 'SIGTERM' restarts
    the children that were killed.
    """

    pman = params["pman"]

    # The 'bash' process handles 'SIGTERM' and continues the loop, so it starts a new 'sleep'
    # process every time the previous one exits.
    pid = _spawn(f"trap : TERM; while true; do sleep {secs}; done", secs, 2, pman)
    ProcHelpers.signal_pids([pid], pman=pman, include_children=True, must_die=True)

    # An orphaned 'sleep' process does not exit, so a short wait is enough to tell it from a
    # process that is exiting.
    time.sleep(0.5)

    procs = _find_procs(secs, pman)
    assert not procs, f"Orphaned processes left behind{pman.hostmsg}: {procs}"

def test_signal_pids_exited(params: _TestParamsTypedDict, secs: int):
    """Test that 'signal_pids()' accepts an empty PIDs list and PIDs of exited processes."""

    pman = params["pman"]

    ProcHelpers.signal_pids([], pman=pman, must_die=True)

    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)
    ProcHelpers.signal_pids([pid], pman=pman, sig=signal.SIGKILL, must_die=True)

    for sig in (signal.SIGTERM, signal.SIGKILL, signal.SIGUSR1):
        ProcHelpers.signal_pids([pid], pman=pman, sig=sig)

    ProcHelpers.signal_pids([pid], pman=pman, include_children=True, must_die=True)

def test_signal_pids_bad_args(params: _TestParamsTypedDict, secs: int):
    """Test that 'signal_pids()' rejects 'include_children' and 'must_die' for other signals."""

    pman = params["pman"]
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)

    with pytest.raises(Error):
        ProcHelpers.signal_pids([pid], pman=pman, sig=signal.SIGUSR1, must_die=True)

    with pytest.raises(Error):
        ProcHelpers.signal_pids([pid], pman=pman, sig=signal.SIGUSR1, include_children=True)

    procs = _find_procs(secs, pman)
    assert len(procs) == 1, f"Expected the process to stay alive{pman.hostmsg}: {procs}"

def test_signal_pids_sigkill_locale(monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'signal_pids()' sends 'SIGKILL' in the C locale, and accepts a process that exited
    before the 'SIGKILL'.
    """

    alive: list[list[int]] = [[1234], []]
    cmds: list[tuple[str, dict[str, str] | None]] = []

    def _wait_for_pids_to_die(*_: Any, **__: Any) -> list[int]:
        """
        Return the PIDs that are alive after the next wait.

        Returns:
            The PIDs that did not exit.
        """

        return alive.pop(0)

    def _run_verify(cmd: str,
                    env: dict[str, str] | None = None,
                    **_: Any) -> tuple[str, str]:
        """
        Record 'cmd' and 'env' instead of running 'cmd', and fail 'SIGKILL' like for an exited
        process.

        Args:
            cmd: The command to record.
            env: The 'env' argument value to record.

        Returns:
            Empty standard output and standard error.

        Raises:
            Error: 'cmd' sends 'SIGKILL'.
        """

        cmds.append((cmd, env))
        if cmd.startswith("kill -9 "):
            raise Error("kill: (1234) - No such process")
        return "", ""

    monkeypatch.setattr(ProcHelpers, "_filter_pids", lambda pids, *_args, **_kwargs: list(pids))
    monkeypatch.setattr(ProcHelpers, "_wait_for_pids_to_die", _wait_for_pids_to_die)

    with LocalProcessManager.LocalProcessManager() as pman:
        monkeypatch.setattr(pman, "run_verify", _run_verify)
        ProcHelpers.signal_pids([1234], pman=pman, must_die=True)

    assert cmds[-1] == ("kill -9 1234", {"LC_ALL": "C"})
    assert not alive

def test_signal_processes(params: _TestParamsTypedDict, secs: int):
    """Test that 'signal_processes()' signals the processes that match a regex."""

    pman = params["pman"]
    regex = rf"sleep {secs}\b"

    procs = ProcHelpers.signal_processes(regex, must_die=True, pman=pman)
    assert not procs

    # The processes are 1 'bash' process and 2 'sleep' processes.
    _spawn(f"sleep {secs} & sleep {secs} & wait", secs, 3, pman)
    expected = _find_procs(secs, pman)

    procs = ProcHelpers.signal_processes(regex, must_die=True, log=True, name="test processes",
                                         pman=pman)
    assert sorted(procs) == sorted(expected)

    procs = _find_procs(secs, pman)
    assert not procs, f"Processes survived 'SIGTERM'{pman.hostmsg}: {procs}"

class _FakeProcProcessManager(LocalProcessManager.LocalProcessManager):
    """
    A local process manager that reads files from a dictionary instead of the file system. A
    directory exists if the dictionary has a file in it.
    """

    def __init__(self,
                 files: dict[str, str],
                 no_perm: frozenset[str] = frozenset(),
                 exiting: frozenset[str] = frozenset(),
                 sudo: bool = True):
        """
        Initialize a class instance.

        Args:
            files: The file contents to return, indexed by the file path.
            no_perm: Paths of files that only the superuser can read.
            exiting: Paths of files whose process exits while the file is read. The read fails
                     with 'ErrorNotFound', and the files of the process are gone after that.
            sudo: Whether 'sudo' can be used without a password.
        """

        super().__init__()
        self._files = files
        self._no_perm = no_perm
        self._exiting = exiting
        self._sudo = sudo

    def _read(self, path: str, su: bool) -> str:
        """
        Return the contents of file 'path' from the dictionary.

        Args:
            path: The path of the file.
            su: Whether to read the file with superuser privileges.

        Returns:
            The contents of the file.

        Raises:
            ErrorPermissionDenied: The file is in 'no_perm' and 'su' is 'False', or 'su' is 'True'
                                   and 'sudo' cannot be used without a password.
            ErrorNotFound: The file is not in the dictionary.
        """

        if su and not self._sudo:
            raise ErrorPermissionDenied(f"Cannot open file '{path}' with superuser privileges")
        if not su and path in self._no_perm:
            raise ErrorPermissionDenied(f"Permission denied to read '{path}'{self.hostmsg}")

        if path in self._exiting:
            procdir = path.rsplit("/", 1)[0]
            for fpath in list(self._files):
                if fpath.startswith(f"{procdir}/"):
                    del self._files[fpath]

        if path not in self._files:
            raise ErrorNotFound(f"File '{path}' does not exist{self.hostmsg}")
        return self._files[path]

    def read_file(self, path: Path | str, su: bool = False) -> str:
        """Return the contents of file 'path' from the dictionary."""
        return self._read(str(path), su)

    def open(self, path: str | Path, mode: str, su: bool = False) -> IO[str]:
        """Return a file object with the contents of file 'path' from the dictionary."""
        return io.StringIO(self._read(str(path), su))

    def exists(self, path: Path | str, su: bool = False) -> bool:
        """Check whether 'path' or a file in the 'path' directory is in the dictionary."""

        path = str(path)
        for fpath in self._files:
            if fpath == path or fpath.startswith(f"{path}/"):
                return True
        return False

def test_signal_su_hidden(monkeypatch: pytest.MonkeyPatch):
    """
    Test that finding and signalling processes with 'su' includes the processes that the user cannot
    see, for example when '/proc' is mounted with 'hidepid'.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        if pman.is_superuser() or not pman.has_passwdless_sudo():
            pytest.skip("A non-root user with passwordless 'sudo' is required")

        # A unique command line, so that 'grep_processes()' finds only this process, and not the
        # shells that run it.
        cmd = "sleep 1000.25"
        regex = r"^sleep 1000\.25$"
        with pman.run_async(f"echo $$; exec {cmd}", su=True) as proc:
            stdout, _, _ = proc.wait(timeout=10, lines=(1, 0), join=False)
            root_pid = int(stdout[0])

            # Make the 'ps' commands without superuser privileges list only the processes of the
            # user, like with 'hidepid'.
            uid = os.getuid()
            run_verify = pman.run_verify

            def _run_verify(command: str, *args: Any, su: bool = False, **kwargs: Any) -> Any:
                """
                Run the command, but hide the processes of other users from 'ps' without 'su'.

                Args:
                    command: The command to run.
                    *args: The positional arguments of 'run_verify()'.
                    su: Same as in 'run_verify()'.
                    **kwargs: The keyword arguments of 'run_verify()'.

                Returns:
                    The result of 'run_verify()'.
                """

                if not su:
                    command = command.replace("ps -e ", f"ps -u {uid} ")
                    command = command.replace("ps -ww axo ", f"ps -ww -u {uid} -o ")
                return run_verify(command, *args, su=su, **kwargs)

            monkeypatch.setattr(pman, "run_verify", _run_verify)

            assert not ProcHelpers.grep_processes(regex, pman=pman), "Found a hidden process"
            procs = ProcHelpers.grep_processes(regex, pman=pman, su=True)
            assert [pid for pid, _ in procs] == [root_pid], f"Bad processes found: {procs}"

            try:
                ProcHelpers.signal_pids([root_pid], pman=pman, sig=signal.SIGKILL,
                                        must_die=True, su=True)
                # A zombie has no command line, so it does not match.
                procs = ProcHelpers.grep_processes(regex, pman=pman, su=True)
                assert not procs, f"The process was not killed: {procs}"
            except BaseException:
                pman.run(f"kill -9 {root_pid}", su=True)
                raise

def test_get_argv():
    """Test that 'get_argv()' splits '/proc/<pid>/cmdline' into arguments."""

    files = {"/proc/1/cmdline": "qemu\0-name\0guest one\0\0",
             "/proc/2/cmdline": "renamed\0title with spaces",
             "/proc/3/cmdline": ""}

    with _FakeProcProcessManager(files) as pman:
        assert ProcHelpers.get_argv(1, pman=pman) == ["qemu", "-name", "guest one", ""]
        assert ProcHelpers.get_argv(2, pman=pman) == ["renamed", "title with spaces"]
        assert ProcHelpers.get_argv(3, pman=pman) == []

        with pytest.raises(ErrorNotFound):
            ProcHelpers.get_argv(4, pman=pman)

def test_get_argv_exit_during_read(params: _TestParamsTypedDict, secs: int,
                                   monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'get_argv()' raises 'ErrorNotFound' for a process that exits after its
    '/proc/<pid>/cmdline' file is opened and before the file is read.
    """

    pman = params["pman"]
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)
    procdir = f"/proc/{pid}"
    orig_open = pman.open

    def _open(path: Path | str, mode: str, su: bool = False) -> IO[str]:
        """
        Open the file, kill the process, and wait until it is reaped.

        Args:
            path: The path of the file to open.
            mode: The mode to open the file with.
            su: Whether to open the file with superuser privileges.

        Returns:
            The file object of the opened file.
        """

        fobj = orig_open(path, mode, su=su)
        pman.run_verify(f"kill -9 {pid}")

        # The '/proc/<pid>' files of a zombie process are still readable, so wait until the
        # process is reaped.
        start = time.monotonic()
        while pman.exists(procdir):
            if time.monotonic() - start > _WAIT_TIMEOUT:
                fobj.close()
                pytest.skip(f"Process {pid} was not reaped in {_WAIT_TIMEOUT} seconds"
                            f"{pman.hostmsg}")
            time.sleep(0.1)

        return fobj

    monkeypatch.setattr(pman, "open", _open)

    with pytest.raises(ErrorNotFound, match="cmdline"):
        ProcHelpers.get_argv(pid, pman=pman)

# The contents of '/proc/<pid>/io' for the 'get_io_counters()' tests.
_IO_CONTENTS: Final = "rchar: 5714\nwchar: 12\nsyscr: 8\nsyscw: 1\nread_bytes: 4096\n" \
                      "write_bytes: 8192\ncancelled_write_bytes: 0\n"

def test_get_io_counters_parse():
    """Test that 'get_io_counters()' parses '/proc/<pid>/io' and reports bad contents."""

    files = {"/proc/1/io": _IO_CONTENTS,
             "/proc/2/io": "rchar: 5714\nwchar: 12\n",
             "/proc/3/io": _IO_CONTENTS.replace("8192", "many"),
             "/proc/4/status": "State:\tS (sleeping)\n"}

    with _FakeProcProcessManager(files) as pman:
        counters = ProcHelpers.get_io_counters(1, pman=pman)
        expected = {"rchar": 5714, "wchar": 12, "syscr": 8, "syscw": 1, "read_bytes": 4096,
                    "write_bytes": 8192, "cancelled_write_bytes": 0}
        assert counters == expected, f"Bad I/O counters {counters}, expected {expected}"

        with pytest.raises(ErrorBadFormat, match="No 'syscr'"):
            ProcHelpers.get_io_counters(2, pman=pman)

        with pytest.raises(ErrorBadFormat, match="write_bytes 'many'"):
            ProcHelpers.get_io_counters(3, pman=pman)

        # Process 4 exists, but the kernel does not provide its 'io' file.
        with pytest.raises(ErrorNotSupported):
            ProcHelpers.get_io_counters(4, pman=pman)

        with pytest.raises(ErrorNotFound, match="Process 5 does not exist"):
            ProcHelpers.get_io_counters(5, pman=pman)

def _has_proc_io(pman: ProcessManagerType) -> bool:
    """
    Check whether the kernel provides the '/proc/<pid>/io' files.

    Args:
        pman: The process manager for the host to check.

    Returns:
        'True' if the kernel provides the files, 'False' otherwise.

    Notes:
        - The files need 'CONFIG_TASK_IO_ACCOUNTING', which depends on 'CONFIG_TASKSTATS'.
    """

    return pman.exists("/proc/self/io")

def test_get_io_counters(params: _TestParamsTypedDict, secs: int):
    """
    Test that 'get_io_counters()' returns the I/O counters of a running process and raises
    'ErrorNotFound' after the process exits. If the kernel does not provide '/proc/<pid>/io',
    expect 'ErrorNotSupported' while the process exists.
    """

    pman = params["pman"]
    has_io = _has_proc_io(pman)
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)

    if has_io:
        counters = ProcHelpers.get_io_counters(pid, pman=pman)
        for field, val in counters.items():
            assert isinstance(val, int) and val >= 0, f"Bad '{field}' I/O counter value '{val}'"
    else:
        with pytest.raises(ErrorNotSupported):
            ProcHelpers.get_io_counters(pid, pman=pman)

    pman.run_verify(f"kill -9 {pid}")

    # A zombie process still has the I/O counters, so wait until the process is reaped. The kernel
    # makes '/proc/<pid>/io' of an exiting process owned by root, so a non-superuser may get
    # 'ErrorPermissionDenied' before the process is reaped.
    start = time.monotonic()
    while True:
        try:
            ProcHelpers.get_io_counters(pid, pman=pman)
        except ErrorNotFound:
            break
        except ErrorPermissionDenied:
            pass
        except ErrorNotSupported:
            # Without '/proc/<pid>/io', expect this error until the process is reaped.
            if has_io:
                raise
        assert time.monotonic() - start < _WAIT_TIMEOUT, \
               f"Process {pid} still exists{pman.hostmsg} {_WAIT_TIMEOUT} seconds after 'SIGKILL'"
        time.sleep(0.1)

def test_get_io_counters_progress():
    """
    Test that the read system calls counter of the test process grows with the reads it does.
    If the kernel does not provide '/proc/<pid>/io', expect 'ErrorNotSupported'.
    """

    reads = 100
    pid = Trivial.get_pid()

    with LocalProcessManager.LocalProcessManager() as pman:
        if not _has_proc_io(pman):
            with pytest.raises(ErrorNotSupported):
                ProcHelpers.get_io_counters(pid, pman=pman)
            return

        syscr_before = ProcHelpers.get_io_counters(pid, pman=pman)["syscr"]
        for _ in range(reads):
            pman.read_file("/proc/self/status")
        syscr_after = ProcHelpers.get_io_counters(pid, pman=pman)["syscr"]

    assert syscr_after - syscr_before >= reads, \
           f"The 'syscr' counter grew from {syscr_before} to {syscr_after} after {reads} reads"

def test_get_wait_state_parse():
    """Test that 'get_wait_state()' parses the process files and handles unavailable files."""

    stack = "[<0>] blk_mq_get_tag+0x11e/0x2b0\n[<0>] submit_bio+0x6c/0x90\n"
    status = "Name:\tstress-ng-hdd\nUmask:\t0022\nState:\tD (disk sleep)\nTgid:\t1\n"
    files = {"/proc/1/status": status,
             "/proc/1/wchan": "blk_mq_get_tag",
             "/proc/1/stack": stack,
             "/proc/2/status": "State:\tR (running)\n",
             "/proc/2/wchan": "0",
             "/proc/3/status": "State:\tS (sleeping)\n",
             "/proc/3/wchan": "do_nanosleep",
             "/proc/3/stack": stack,
             "/proc/4/status": "Name:\tbad\n",
             "/proc/5/status": "State:\tS (sleeping)\n",
             "/proc/5/wchan": "do_nanosleep",
             "/proc/5/stack": stack,
             "/proc/6/status": "State:\tD (disk sleep)\n",
             "/proc/6/stack": stack,
             "/proc/7/status": "State:\tS (sleeping)\n",
             "/proc/7/wchan": "do_nanosleep",
             "/proc/7/stack": stack,
             "/proc/9/status": "State:\tS (sleeping)\n",
             "/proc/9/wchan": "do_nanosleep",
             "/proc/10/status": "State:\tS (sleeping)\n"}
    no_perm = frozenset({"/proc/3/stack", "/proc/9/wchan", "/proc/10/status"})
    exiting = frozenset({"/proc/5/wchan", "/proc/7/stack"})

    with _FakeProcProcessManager(files, no_perm=no_perm, exiting=exiting) as pman:
        wait_state = ProcHelpers.get_wait_state(1, pman=pman)
        expected = {"state": "D (disk sleep)", "wchan": "blk_mq_get_tag", "stack": stack.strip()}
        assert wait_state == expected, f"Bad wait state {wait_state}, expected {expected}"

        # Process 2 has no 'stack' file, and its 'wchan' is "0".
        wait_state = ProcHelpers.get_wait_state(2, pman=pman)
        expected = {"state": "R (running)", "wchan": "", "stack": ""}
        assert wait_state == expected, f"Bad wait state {wait_state}, expected {expected}"

        # The 'stack' file of process 3 cannot be read without superuser privileges.
        wait_state = ProcHelpers.get_wait_state(3, pman=pman)
        expected = {"state": "S (sleeping)", "wchan": "do_nanosleep", "stack": ""}
        assert wait_state == expected, f"Bad wait state {wait_state}, expected {expected}"

        with pytest.raises(ErrorBadFormat, match="No 'State:' line"):
            ProcHelpers.get_wait_state(4, pman=pman)

        # Process 5 exits after its 'status' file is read, while its 'wchan' file is read.
        with pytest.raises(ErrorNotFound, match="Process 5 does not exist"):
            ProcHelpers.get_wait_state(5, pman=pman)

        # Process 6 has no 'wchan' file, as with a kernel without 'CONFIG_KALLSYMS'.
        wait_state = ProcHelpers.get_wait_state(6, pman=pman)
        expected = {"state": "D (disk sleep)", "wchan": "", "stack": stack.strip()}
        assert wait_state == expected, f"Bad wait state {wait_state}, expected {expected}"

        # Process 7 exits while its 'stack' file is read.
        with pytest.raises(ErrorNotFound, match="Process 7 does not exist"):
            ProcHelpers.get_wait_state(7, pman=pman)

        with pytest.raises(ErrorNotFound):
            ProcHelpers.get_wait_state(8, pman=pman)

        # The 'wchan' file of process 9 cannot be read, as for a process of another user.
        wait_state = ProcHelpers.get_wait_state(9, pman=pman)
        expected = {"state": "S (sleeping)", "wchan": "", "stack": ""}
        assert wait_state == expected, f"Bad wait state {wait_state}, expected {expected}"

        # The 'status' file of process 10 cannot be read, as with the 'hidepid=1' mount option.
        with pytest.raises(ErrorPermissionDenied):
            ProcHelpers.get_wait_state(10, pman=pman)

def test_get_wait_state(params: _TestParamsTypedDict, secs: int):
    """
    Test that 'get_wait_state()' reports a sleeping process and raises 'ErrorNotFound' after the
    process exits.
    """

    pman = params["pman"]
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)

    wait_state = ProcHelpers.get_wait_state(pid, pman=pman)
    assert wait_state["state"] == "S (sleeping)", f"Bad state of 'sleep': {wait_state}"

    # The wait function of a sleeping process does not change, so compare with the file contents.
    wchan = pman.read_file(f"/proc/{pid}/wchan").strip()
    expected_wchan = "" if wchan == "0" else wchan
    assert wait_state["wchan"] == expected_wchan, \
           f"Bad wait function of 'sleep': {wait_state}, '/proc/{pid}/wchan' is '{wchan}'"

    pman.run_verify(f"kill -9 {pid}")

    # A zombie process still has the 'status' file, so wait until the process is reaped.
    start = time.monotonic()
    while True:
        try:
            ProcHelpers.get_wait_state(pid, pman=pman)
        except ErrorNotFound:
            break
        assert time.monotonic() - start < _WAIT_TIMEOUT, \
               f"Process {pid} still exists{pman.hostmsg} {_WAIT_TIMEOUT} seconds after 'SIGKILL'"
        time.sleep(0.1)

def _wait_for_child(pid: int, pman: ProcessManagerType) -> int:
    """
    Wait for a process to have exactly one child process and return its PID.

    Args:
        pid: The PID of the parent process.
        pman: The process manager of the host.

    Returns:
        The PID of the child process.
    """

    start = time.monotonic()
    while True:
        stdout, _ = pman.run_verify("ps -e -o pid=,ppid=")
        children: list[int] = []
        for line in stdout.splitlines():
            child_pid, ppid = line.split()
            if int(ppid) == pid:
                children.append(int(child_pid))

        if len(children) == 1:
            return children[0]

        assert time.monotonic() - start < _WAIT_TIMEOUT, \
               f"Process {pid}{pman.hostmsg} has {len(children)} child processes instead of one " \
               f"after {_WAIT_TIMEOUT} seconds: {children}"
        time.sleep(0.1)

def test_get_wait_state_zombie(params: _TestParamsTypedDict, secs: int):
    """
    Test that 'get_wait_state()' reports a zombie process with an empty wait function and stack.
    Test with 'su=True' too, if the login has superuser privileges or passwordless sudo.
    """

    pman = params["pman"]

    # The shell starts 'sleep 1' and replaces itself with 'sleep {secs}', which does not reap its
    # child. So the child becomes a zombie when it exits a second later, after the 'exec'.
    pid = _spawn(f"sleep 1 & exec sleep {secs}", secs, 1, pman)
    zombie_pid = _wait_for_child(pid, pman)

    su_vals: tuple[bool, ...] = (False,)
    if pman.has_su():
        su_vals = (False, True)

    for su in su_vals:
        start = time.monotonic()
        while True:
            wait_state = ProcHelpers.get_wait_state(zombie_pid, pman=pman, su=su)
            if wait_state["state"] == "Z (zombie)":
                break
            assert time.monotonic() - start < _WAIT_TIMEOUT, \
                   f"Process {zombie_pid}{pman.hostmsg} is not a zombie after {_WAIT_TIMEOUT} " \
                   f"seconds: {wait_state}"
            time.sleep(0.1)

        # Since Linux 4.9 the kernel releases the stack of an exited process, so it shows "0" in
        # 'wchan' and an empty 'stack' for a zombie.
        expected = {"state": "Z (zombie)", "wchan": "", "stack": ""}
        assert wait_state == expected, \
               f"Bad wait state of a zombie with su={su}: {wait_state}, expected {expected}"

# Fields 3 to 21 of '/proc/<pid>/stat' for the 'get_start_time()' tests.
_STAT_FIELDS_3_21: Final = "S 1 100 100 0 -1 4194560 90 0 0 0 0 0 0 0 20 0 1 0"

def test_get_start_time_parse():
    """Test that 'get_start_time()' parses '/proc/<pid>/stat' and reports bad contents."""

    files = {"/proc/1/stat": f"1 (sleep) {_STAT_FIELDS_3_21} 123456 8478720 180\n",
             "/proc/2/stat": f"2 ((a) b (c)) {_STAT_FIELDS_3_21} 654321 8478720 180\n",
             "/proc/3/stat": f"3 sleep {_STAT_FIELDS_3_21} 123456 8478720 180\n",
             "/proc/4/stat": f"4 (sleep) {_STAT_FIELDS_3_21}\n",
             "/proc/5/stat": f"5 (sleep) {_STAT_FIELDS_3_21} 0x10 8478720 180\n"}

    with _FakeProcProcessManager(files) as pman:
        assert ProcHelpers.get_start_time(1, pman=pman) == 123456

        # The command name of process 2 contains spaces and parentheses.
        assert ProcHelpers.get_start_time(2, pman=pman) == 654321

        with pytest.raises(ErrorBadFormat, match="Bad contents"):
            ProcHelpers.get_start_time(3, pman=pman)

        with pytest.raises(ErrorBadFormat, match="Bad contents"):
            ProcHelpers.get_start_time(4, pman=pman)

        with pytest.raises(ErrorBadFormat, match="start time.* '0x10'"):
            ProcHelpers.get_start_time(5, pman=pman)

        with pytest.raises(ErrorNotFound, match="Process 6 does not exist"):
            ProcHelpers.get_start_time(6, pman=pman)

def test_get_start_time():
    """Test that 'get_start_time()' returns the same positive start time of the test process."""

    pid = Trivial.get_pid()

    start_time = ProcHelpers.get_start_time(pid)
    assert start_time > 0, f"Bad start time {start_time} of the test process"
    assert ProcHelpers.get_start_time(pid) == start_time

def test_su_fake():
    """Test that the process helpers read the files that need superuser privileges with 'su'."""

    stack = "[<0>] do_nanosleep+0x6b/0x170\n"
    files = {"/proc/1/status": "State:\tS (sleeping)\n",
             "/proc/1/io": _IO_CONTENTS,
             "/proc/1/wchan": "do_nanosleep",
             "/proc/1/stack": stack,
             "/proc/2/status": "State:\tS (sleeping)\n",
             "/proc/3/status": "State:\tS (sleeping)\n",
             "/proc/3/stack": stack}
    no_perm = frozenset({"/proc/1/io", "/proc/1/wchan", "/proc/1/stack", "/proc/2/status",
                         "/proc/3/stack"})
    exiting = frozenset({"/proc/3/stack"})
    full_state = {"state": "S (sleeping)", "wchan": "do_nanosleep", "stack": stack.strip()}
    empty_state = {"state": "S (sleeping)", "wchan": "", "stack": ""}

    with _FakeProcProcessManager(dict(files), no_perm=no_perm, exiting=exiting) as pman:
        with pytest.raises(ErrorPermissionDenied):
            ProcHelpers.get_io_counters(1, pman=pman)
        assert ProcHelpers.get_io_counters(1, pman=pman, su=True)["read_bytes"] == 4096

        wait_state = ProcHelpers.get_wait_state(1, pman=pman)
        assert wait_state == empty_state, f"Bad wait state {wait_state}, expected {empty_state}"
        wait_state = ProcHelpers.get_wait_state(1, pman=pman, su=True)
        assert wait_state == full_state, f"Bad wait state {wait_state}, expected {full_state}"

        # The 'status' file is read without superuser privileges even with 'su'.
        with pytest.raises(ErrorPermissionDenied):
            ProcHelpers.get_wait_state(2, pman=pman, su=True)

        # Process 2 exists, but has no 'io' file.
        with pytest.raises(ErrorNotSupported):
            ProcHelpers.get_io_counters(2, pman=pman, su=True)

        # Process 3 exits while its 'stack' file is read with superuser privileges.
        with pytest.raises(ErrorNotFound, match="Process 3 does not exist"):
            ProcHelpers.get_wait_state(3, pman=pman, su=True)

    with _FakeProcProcessManager(dict(files), no_perm=no_perm, sudo=False) as pman:
        with pytest.raises(ErrorPermissionDenied):
            ProcHelpers.get_io_counters(1, pman=pman, su=True)

        wait_state = ProcHelpers.get_wait_state(1, pman=pman, su=True)
        assert wait_state == empty_state, f"Bad wait state {wait_state}, expected {empty_state}"

def _su_has_cap_sys_ptrace(pman: ProcessManagerType) -> bool:
    """
    Check whether the superuser has 'CAP_SYS_PTRACE'.

    Reading '/proc/<pid>/io' of a process of another user requires it, and the superuser in a
    container may not have it.

    Args:
        pman: The process manager to check on.

    Returns:
        True if the superuser has 'CAP_SYS_PTRACE', False otherwise.
    """

    stdout, _ = pman.run_verify("grep CapEff: /proc/self/status", su=True)
    capeff = Trivial.str_to_int(stdout.split()[1], base=16, what="'CapEff' of the superuser")
    return bool(capeff & (1 << _CAP_SYS_PTRACE))

def test_su(params: _TestParamsTypedDict, secs: int):
    """
    Test that the process helpers read the files of a process with 'su=True' when superuser
    privileges are available, and report missing privileges otherwise. Without '/proc/<pid>/io'
    in the kernel, expect 'ErrorNotSupported' for the I/O counters.
    """

    pman = params["pman"]
    pid = _spawn(f"exec sleep {secs}", secs, 1, pman)

    if pman.has_su():
        if not _has_proc_io(pman):
            with pytest.raises(ErrorNotSupported):
                ProcHelpers.get_io_counters(pid, pman=pman, su=True)
        elif pman.is_superuser() or _su_has_cap_sys_ptrace(pman):
            counters = ProcHelpers.get_io_counters(pid, pman=pman, su=True)
            assert counters["syscr"] >= 0, f"Bad I/O counters: {counters}"
        else:
            with pytest.raises(ErrorPermissionDenied):
                ProcHelpers.get_io_counters(pid, pman=pman, su=True)

        wait_state = ProcHelpers.get_wait_state(pid, pman=pman, su=True)
        assert wait_state["state"] == "S (sleeping)", f"Bad state of 'sleep': {wait_state}"

        # The stack needs 'CONFIG_STACKTRACE' and capabilities that a container may not have.
        if pman.run(f"cat /proc/{pid}/stack", su=True).exitcode == 0:
            assert wait_state["stack"], f"No kernel stack with superuser privileges: {wait_state}"
        else:
            assert wait_state["stack"] == "", \
                   f"Expected an empty kernel stack, because '/proc/{pid}/stack' is not " \
                   f"readable: {wait_state}"
    else:
        with pytest.raises(ErrorPermissionDenied):
            ProcHelpers.get_io_counters(pid, pman=pman, su=True)

        wait_state = ProcHelpers.get_wait_state(pid, pman=pman, su=True)
        expected = {"state": "S (sleeping)", "wchan": "", "stack": ""}
        assert wait_state == expected, f"Bad wait state {wait_state}, expected {expected}"
