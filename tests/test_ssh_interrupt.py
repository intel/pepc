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

import logging
import threading
import time
import typing
from pathlib import Path

import paramiko
import pytest

from tests import _TestFakeSSHServer

if typing.TYPE_CHECKING:
    from typing import Any, Callable

    from pepclibs.helperlibs import SSHProcessManager

def _interrupt(mpatch: pytest.MonkeyPatch, cls: type, method: str) -> list[Any]:
    """
    Make a paramiko method raise 'KeyboardInterrupt' in the main thread, like a Ctrl-C in the
    middle of the call.

    Args:
        mpatch: The pytest monkeypatch object to replace the method with.
        cls: The paramiko class with the method.
        method: The name of the method.

    Returns:
        The list of the objects whose method was interrupted, filled in when the interrupts happen.

    Notes:
        - The fake SSH server runs in other threads of the test process and uses the same paramiko
          classes, so the method works as usual there.
    """

    orig = getattr(cls, method)
    objs: list[Any] = []

    def _method(obj: Any, *args: Any, **kwargs: Any) -> Any:
        """Raise 'KeyboardInterrupt' in the main thread, call the original method otherwise."""

        if threading.current_thread() is threading.main_thread():
            objs.append(obj)
            raise KeyboardInterrupt
        return orig(obj, *args, **kwargs)

    mpatch.setattr(cls, method, _method)
    return objs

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

def test_ssh_interrupt_request_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while sending a channel request is not turned into a timeout error, even
    when the request timeout expired before the Ctrl-C.
    """

    def _exec_command(chan: paramiko.Channel, _command: str | bytes):
        """Wait until the request timeout closes the channel, then raise 'KeyboardInterrupt'."""

        while not chan.closed:
            time.sleep(0.01)
        raise KeyboardInterrupt

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        pman.connection_timeout = 0.2
        monkeypatch.setattr(paramiko.Channel, "exec_command", _exec_command)
        with pytest.raises(KeyboardInterrupt):
            pman.run_async("sleep 100", intsh=False)

def test_ssh_interrupt_sftp_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that a Ctrl-C while establishing an SFTP session is not turned into an error, and that
    the channel of the session is closed.
    """

    chans: list[paramiko.Channel] = []
    orig_open_session = paramiko.Transport.open_session

    def _open_session(*args: Any, **kwargs: Any) -> paramiko.Channel:
        """Open a session channel and remember it."""

        chan = orig_open_session(*args, **kwargs)
        chans.append(chan)
        return chan

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            mpatch.setattr(paramiko.Transport, "open_session", _open_session)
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
