# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for 'SSHProcessManager' passing 'KeyboardInterrupt' (Ctrl-C) through, instead of turning it
into an error. The tests use an SSH server that runs in the test process and do not need a host.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
import typing
from pathlib import Path

import paramiko
import pytest

from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound
from tests import _TestFakeSSHServer

if typing.TYPE_CHECKING:
    from typing import Any, Callable, NoReturn

    from pepclibs.helperlibs import SSHProcessManager

def _interrupt(mpatch: pytest.MonkeyPatch,
               cls: type,
               method: str,
               after: bool = False) -> list[Any]:
    """
    Make the first call of a paramiko method in the main thread raise 'KeyboardInterrupt', like a
    Ctrl-C in the middle of the call.

    Args:
        mpatch: The pytest monkeypatch object to replace the method with.
        cls: The paramiko class with the method.
        method: The name of the method.
        after: If True, raise 'KeyboardInterrupt' after the original method returns, like a Ctrl-C
               right at the end of the call.

    Returns:
        The list with the object whose method was interrupted, empty until the interrupt happens.

    Notes:
        - The fake SSH server runs in other threads of the test process and uses the same paramiko
          classes, so the method works as usual there.
        - A Ctrl-C is one event, so the later calls of the method work as usual too.
        - Calls from finalizers work as usual. The garbage collector may run a finalizer, such as
          'Channel.__del__()', for an object of an earlier test, and the finalizer ignores the
          exception.
    """

    orig = getattr(cls, method)
    objs: list[Any] = []

    def _method(obj: Any, *args: Any, **kwargs: Any) -> Any:
        """Raise 'KeyboardInterrupt' in the main thread, call the original method otherwise."""

        if objs or threading.current_thread() is not threading.main_thread():
            return orig(obj, *args, **kwargs)

        frame = inspect.currentframe()
        if frame and frame.f_back and frame.f_back.f_code.co_name == "__del__":
            return orig(obj, *args, **kwargs)

        objs.append(obj)
        if after:
            orig(obj, *args, **kwargs)
        raise KeyboardInterrupt

    mpatch.setattr(cls, method, _method)
    return objs

def test_ssh_interrupt_finalizer(monkeypatch: pytest.MonkeyPatch):
    """Test that '_interrupt()' does not interrupt a call from a finalizer."""

    _interrupt(monkeypatch, paramiko.Channel, "close")

    # Run the 'Channel.__del__()' finalizer, which calls 'close()'.
    chan = paramiko.Channel(0)
    del chan

    with pytest.raises(KeyboardInterrupt):
        paramiko.Channel(1).close()

def test_ssh_interrupt_connect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while connecting to the SSH server is not turned into an error, and that
    the connection is closed.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server:
        # Interrupt the authentication, after the SSH handshake. The fake SSH server waits for a
        # connection when it closes, and fails if the client disconnects during the handshake.
        transports = _interrupt(monkeypatch, paramiko.Transport, "auth_publickey")
        with pytest.raises(KeyboardInterrupt):
            _TestFakeSSHServer.get_ssh_pman(server, tmp_path)

        assert transports, "The authentication was not interrupted"
        assert not transports[0].is_active(), "The interrupted SSH connection is not closed"

def test_ssh_interrupt_jump_chan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while opening the tunnel through the jump host is not turned into an
    error.
    """

    (tmp_path / "jump").mkdir()
    (tmp_path / "peer").mkdir()

    # The tunnel leads to the jump host itself, because the interrupt comes before the tunnel
    # connects anywhere, and a fake SSH server without a connection waits for one when it closes.
    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path / "jump") as jump_pman:
        _interrupt(monkeypatch, paramiko.Transport, "open_channel")
        with pytest.raises(KeyboardInterrupt):
            _TestFakeSSHServer.get_ssh_pman(server, tmp_path / "peer", jump_pman=jump_pman)

def _run_new_session(pman: SSHProcessManager.SSHProcessManager):
    """
    Run a command in a new SSH session.

    Args:
        pman: The SSH process manager to run the command with.
    """

    pman.run_async("sleep 100", intsh=False)

def _read_file(pman: SSHProcessManager.SSHProcessManager):
    """
    Read a file of the test SFTP server.

    Args:
        pman: The SSH process manager to read the file with.
    """

    pman.read_file("/hello")

def _check_connected(pman: SSHProcessManager.SSHProcessManager):
    """
    Check whether the SSH connection is active.

    Args:
        pman: The SSH process manager to check.
    """

    pman.is_connected()

# The paramiko methods to interrupt, the process manager operation that calls them, and whether
# the operation needs an SFTP session established before the interrupt.
_INTERRUPT_CASES: tuple[tuple[type, str, Callable[[SSHProcessManager.SSHProcessManager], None],
                              bool], ...] = (
    (paramiko.Transport, "open_session", _run_new_session, False),
    (paramiko.Channel, "exec_command", _run_new_session, False),
    (paramiko.SFTPClient, "file", _read_file, True),
    (paramiko.Transport, "is_active", _check_connected, False),
)

@pytest.mark.parametrize(("cls", "method", "operation", "need_sftp"), _INTERRUPT_CASES,
                         ids=[f"{case[0].__name__}.{case[1]}" for case in _INTERRUPT_CASES])
def test_ssh_interrupt_operation(tmp_path: Path,
                                 monkeypatch: pytest.MonkeyPatch,
                                 cls: type,
                                 method: str,
                                 operation: Callable[[SSHProcessManager.SSHProcessManager], None],
                                 need_sftp: bool):
    """
    Test that a Ctrl-C in the middle of a process manager operation is not turned into an error.

    Args:
        tmp_path: The pytest temporary directory.
        monkeypatch: The pytest monkeypatch fixture.
        cls: The paramiko class with the method to interrupt.
        method: The name of the method to interrupt.
        operation: The process manager operation that calls the method.
        need_sftp: Whether to establish an SFTP session before the interrupt.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        if need_sftp:
            pman.read_file("/hello")

        with monkeypatch.context() as mpatch:
            _interrupt(mpatch, cls, method)
            with pytest.raises(KeyboardInterrupt):
                operation(pman)

@pytest.mark.parametrize("after", (False, True), ids=("before", "after"))
def test_ssh_interrupt_exec_chan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: bool):
    """
    Test that a Ctrl-C while running a command in a new SSH session closes the channel of the
    session.

    Args:
        tmp_path: The pytest temporary directory.
        monkeypatch: The pytest monkeypatch fixture.
        after: Whether to interrupt after the command execution request succeeded, as opposed to
               before sending it.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            chans = _interrupt(mpatch, paramiko.Channel, "exec_command", after=after)
            with pytest.raises(KeyboardInterrupt):
                _run_new_session(pman)

        assert chans, "The command execution request was not interrupted"
        assert chans[0].closed, "The channel of the interrupted SSH session is open"

def test_ssh_interrupt_request_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while sending a channel request is not turned into a timeout error, even
    when the request timeout expired before the Ctrl-C.
    """

    def _exec_command(chan: paramiko.Channel, _command: str | bytes):
        """Wait until the request timeout closes the channel, then raise 'KeyboardInterrupt'."""

        deadline = time.monotonic() + 10
        while not chan.closed:
            assert time.monotonic() < deadline, "The request timeout did not close the channel"
            time.sleep(0.01)
        raise KeyboardInterrupt

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        pman.connection_timeout = 0.2
        monkeypatch.setattr(paramiko.Channel, "exec_command", _exec_command)
        with pytest.raises(KeyboardInterrupt):
            pman.run_async("sleep 100", intsh=False)

def _record_sessions(mpatch: pytest.MonkeyPatch) -> list[paramiko.Channel]:
    """
    Remember the session channels that paramiko opens.

    Args:
        mpatch: The pytest monkeypatch object to replace 'paramiko.Transport.open_session()' with.

    Returns:
        The list of the opened session channels, filled in when the channels are opened.
    """

    chans: list[paramiko.Channel] = []
    orig_open_session = paramiko.Transport.open_session

    def _open_session(*args: Any, **kwargs: Any) -> paramiko.Channel:
        """Open a session channel and remember it."""

        chan = orig_open_session(*args, **kwargs)
        chans.append(chan)
        return chan

    mpatch.setattr(paramiko.Transport, "open_session", _open_session)
    return chans

def test_ssh_interrupt_sftp_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while establishing an SFTP session is not turned into an error, and that
    the channel of the session is closed.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            chans = _record_sessions(mpatch)
            _interrupt(mpatch, paramiko.Channel, "invoke_subsystem")
            with pytest.raises(KeyboardInterrupt):
                pman.read_file("/hello")

        assert chans, "No SFTP session channel was opened"
        assert all(chan.closed for chan in chans), "The interrupted SFTP session channel is open"

@pytest.mark.parametrize(("cls", "method"), ((paramiko.Channel, "sendall"),
                                             (paramiko.Transport, "open_session")),
                         ids=("send", "start"))
def test_ssh_interrupt_intsh(tmp_path: Path,
                             monkeypatch: pytest.MonkeyPatch,
                             caplog: pytest.LogCaptureFixture,
                             cls: type,
                             method: str):
    """
    Test that a Ctrl-C while starting the interactive shell or sending a command to it is not
    turned into a run in a new SSH session, and that the next command starts a new interactive
    shell.

    Args:
        tmp_path: The pytest temporary directory.
        monkeypatch: The pytest monkeypatch fixture.
        caplog: The pytest log capture fixture.
        cls: The paramiko class with the method to interrupt.
        method: The name of the method to interrupt.
    """

    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            _interrupt(mpatch, cls, method)
            with pytest.raises(KeyboardInterrupt):
                pman.run_async("sleep 100", intsh=True)

        ncmds = len(server.exec_cmds)
        with caplog.at_level(logging.WARNING), pman.run_async("sleep 100", intsh=True):
            pass

        assert not caplog.records, f"Unexpected warnings:\n{caplog.text}"

        cmds = server.exec_cmds[ncmds:]
        assert any(cmd.endswith("'sh -s'") for cmd in cmds), \
               "No new interactive shell, the commands were:\n" + "\n".join(cmds)

def test_ssh_interrupt_close_sftp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while closing the SFTP session in 'close()' is not suppressed, and that the
    process manager does not keep the interrupted session.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            sessions = _record_sessions(mpatch)
            pman.read_file("/hello")

        assert len(sessions) == 1, f"Expected one SFTP session channel, got {len(sessions)}"

        with monkeypatch.context() as mpatch:
            chans = _interrupt(mpatch, paramiko.Channel, "close", after=True)
            with pytest.raises(KeyboardInterrupt):
                pman.close()

        assert chans == sessions, "Closing the SFTP session channel was not interrupted"

        # The interrupt came before the SSH connection was closed, so the connection still works,
        # and reading a file establishes a new SFTP session.
        assert pman.read_file("/hello") == _TestFakeSSHServer.HELLO_DATA.decode()

def _open_file(pman: SSHProcessManager.SSHProcessManager):
    """
    Open a file of the test SFTP server.

    Args:
        pman: The SSH process manager to open the file with.
    """

    with pman.openb("/hello", "rb"):
        pass

def _read_fobj(pman: SSHProcessManager.SSHProcessManager):
    """
    Read from a file object of the test SFTP server.

    Args:
        pman: The SSH process manager to open the file with.
    """

    with pman.openb("/hello", "rb") as fobj:
        fobj.read()

@pytest.mark.parametrize(("cls", "method", "operation"),
                         ((paramiko.SFTPClient, "file", _open_file),
                          (paramiko.SFTPFile, "read", _read_fobj)),
                         ids=("open", "read"))
def test_ssh_interrupt_sftp_request(tmp_path: Path,
                                    monkeypatch: pytest.MonkeyPatch,
                                    cls: type,
                                    method: str,
                                    operation: Callable[[SSHProcessManager.SSHProcessManager],
                                                        None]):
    """
    Test that a Ctrl-C in the middle of an SFTP request closes the SFTP session, and that the next
    SFTP operation establishes a new one.

    Args:
        tmp_path: The pytest temporary directory.
        monkeypatch: The pytest monkeypatch fixture.
        cls: The paramiko class with the method to interrupt.
        method: The name of the method to interrupt.
        operation: The process manager operation that calls the method.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            sessions = _record_sessions(mpatch)
            pman.read_file("/hello")

        assert len(sessions) == 1, f"Expected one SFTP session channel, got {len(sessions)}"

        # Errors and the end of the iteration over a file object keep the SFTP session.
        with pytest.raises(ErrorNotFound):
            pman.read_file("/missing")
        with pytest.raises(Error):
            pman.read_file("/failing")
        with pman.openb("/hello", "rb") as fobj:
            for _ in fobj:
                pass
        assert not sessions[0].closed, "An SFTP operation without a Ctrl-C closed the SFTP session"

        with monkeypatch.context() as mpatch:
            objs = _interrupt(mpatch, cls, method)
            with pytest.raises(KeyboardInterrupt):
                operation(pman)

        assert objs, f"'{cls.__name__}.{method}()' was not interrupted"
        assert sessions[0].closed, "The interrupted SFTP session is open"
        assert pman.read_file("/hello") == _TestFakeSSHServer.HELLO_DATA.decode()

@pytest.mark.parametrize(("cls", "method", "after"), ((paramiko.Transport, "open_session", False),
                                                      (paramiko.Channel, "close", True)),
                         ids=("kill", "close"))
def test_ssh_interrupt_drop_busy_intsh(tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch,
                                       caplog: pytest.LogCaptureFixture,
                                       cls: type,
                                       method: str,
                                       after: bool):
    """
    Test that a Ctrl-C while dropping the interactive shell with a running command is not
    suppressed, that the shell channel is closed, and that the next interactive shell command
    starts a new shell.

    Args:
        tmp_path: The pytest temporary directory.
        monkeypatch: The pytest monkeypatch fixture.
        caplog: The pytest log capture fixture.
        cls: The paramiko class with the method to interrupt: opening the session of the kill
             command, or closing a channel.
        method: The name of the method to interrupt.
        after: Same as in '_interrupt()'.
    """

    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            sessions = _record_sessions(mpatch)
            proc = pman.run_async("sleep 100", intsh=True)

        assert len(sessions) == 1, f"Expected one interactive shell channel, got {len(sessions)}"

        # The command did not finish, so 'close()' of the process kills it and drops the shell.
        with monkeypatch.context() as mpatch:
            objs = _interrupt(mpatch, cls, method, after=after)
            with pytest.raises(KeyboardInterrupt):
                proc.close()

        assert objs, "Dropping the interactive shell was not interrupted"
        assert sessions[0].closed, "The interactive shell channel is open"

        ncmds = len(server.exec_cmds)
        with caplog.at_level(logging.WARNING), pman.run_async("sleep 100", intsh=True):
            pass

        assert not caplog.records, f"Unexpected warnings:\n{caplog.text}"

        cmds = server.exec_cmds[ncmds:]
        assert any(cmd.endswith("'sh -s'") for cmd in cmds), \
               "No new interactive shell, the commands were:\n" + "\n".join(cmds)

def test_ssh_interrupt_reconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while closing the old SSH connection in 'reconnect()' is not suppressed, and
    that the SFTP session of the old connection is closed anyway.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            sessions = _record_sessions(mpatch)
            pman.read_file("/hello")

        assert len(sessions) == 1, f"Expected one SFTP session channel, got {len(sessions)}"

        old_client = pman.ssh
        with monkeypatch.context() as mpatch:
            clients = _interrupt(mpatch, paramiko.SSHClient, "close")
            with pytest.raises(KeyboardInterrupt):
                pman.reconnect()

        assert clients == [old_client], \
               f"Expected the old SSH connection close to be interrupted once, got {clients}"
        assert sessions[0].closed, "The SFTP session channel of the old connection is open"

def _fail(*args: Any, **kwargs: Any):
    """
    Raise a paramiko error, like a failed paramiko call.

    Args:
        *args: The positional arguments of the replaced paramiko method.
        **kwargs: The keyword arguments of the replaced paramiko method.
    """

    raise paramiko.SSHException("Fake failure")

def test_ssh_interrupt_connect_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while closing the connection after a failed connect is not turned into an
    error.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server:
        # Fail the authentication, after the SSH handshake. The fake SSH server waits for a
        # connection when it closes.
        monkeypatch.setattr(paramiko.Transport, "auth_publickey", _fail)
        monkeypatch.setattr(paramiko.Transport, "auth_password", _fail)
        clients = _interrupt(monkeypatch, paramiko.SSHClient, "close")
        with pytest.raises(KeyboardInterrupt):
            _TestFakeSSHServer.get_ssh_pman(server, tmp_path)

        assert clients, "Closing the failed SSH connection was not interrupted"

def test_ssh_interrupt_connect_jump_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while closing the connection after a failed connect through a jump host is
    not turned into an error, and that the jump host tunnel is closed anyway.
    """

    (tmp_path / "jump").mkdir()
    (tmp_path / "peer").mkdir()

    tunnels: list[paramiko.Channel] = []
    orig_open_channel = paramiko.Transport.open_channel

    def _open_channel(*args: Any, **kwargs: Any) -> paramiko.Channel:
        """Open a channel and remember it."""

        chan = orig_open_channel(*args, **kwargs)
        tunnels.append(chan)
        return chan

    with _TestFakeSSHServer.FakeSSHServer() as jump_server, \
         _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(jump_server, tmp_path / "jump") as jump_pman:
        with monkeypatch.context() as mpatch:
            mpatch.setattr(paramiko.Transport, "open_channel", _open_channel)
            mpatch.setattr(paramiko.Transport, "auth_publickey", _fail)
            mpatch.setattr(paramiko.Transport, "auth_password", _fail)
            clients = _interrupt(mpatch, paramiko.SSHClient, "close")
            with pytest.raises(KeyboardInterrupt):
                _TestFakeSSHServer.get_ssh_pman(server, tmp_path / "peer", jump_pman=jump_pman)

        assert clients, "Closing the failed SSH connection was not interrupted"
        assert len(tunnels) == 1, f"Expected one jump host tunnel, got {len(tunnels)}"
        assert tunnels[0].closed, "The jump host tunnel is open"

def test_ssh_interrupt_sftp_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while closing the channel of a failed SFTP session is not turned into an
    error.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            mpatch.setattr(paramiko.Channel, "invoke_subsystem", _fail)
            chans = _interrupt(mpatch, paramiko.Channel, "close")
            with pytest.raises(KeyboardInterrupt):
                pman.read_file("/hello")

        assert chans, "Closing the channel of the failed SFTP session was not interrupted"

def test_ssh_interrupt_intsh_kill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that closing an interactive shell command again after a Ctrl-C in the kill command of
    'close()' runs the kill command again.
    """

    def _run_kill_cmd(*_: Any, **__: Any) -> NoReturn:
        """
        Interrupt the kill command.

        Raises:
            KeyboardInterrupt: Always.
        """

        raise KeyboardInterrupt()

    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        proc = pman.run_async("sleep 100", intsh=True)

        with monkeypatch.context() as mpatch:
            mpatch.setattr(proc, "_run_kill_cmd", _run_kill_cmd)
            with pytest.raises(KeyboardInterrupt):
                proc.close()

        ncmds = len(server.exec_cmds)
        proc.close()

        cmds = server.exec_cmds[ncmds:]
        assert any(f"kill -9 {proc.pid}" in cmd for cmd in cmds), \
               "No kill command, the commands were:\n" + "\n".join(cmds)
