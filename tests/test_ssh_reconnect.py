# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for 'SSHProcessManager.reconnect()'. The tests use SSH servers that run in the test process
and do not need a host.
"""

from __future__ import annotations

import socket
import time
import typing

import pytest

from pepclibs.helperlibs.Exceptions import Error, ErrorConnect
from tests import _FakeSSHServer, _TestTCPRelay

if typing.TYPE_CHECKING:
    from pathlib import Path

    from pepclibs.helperlibs import SSHProcessManager

# The SSH handshake over a jump host to the in-process servers may take over 1 second in slow CI.
_CONNECT_TIMEOUT = 10

def _get_settings(pman: SSHProcessManager.SSHProcessManager) -> dict[str, typing.Any]:
    """
    Return the settings of an SSH process manager that 'reconnect()' must not change.

    Args:
        pman: The SSH process manager.

    Returns:
        A dictionary of the settings.
    """

    # pylint: disable=protected-access
    return {"username": pman.username,
            "password": pman.password,
            "privkeypaths": list(pman.privkeypaths),
            "connection_timeout": pman.connection_timeout,
            "keepalive": pman._keepalive,
            "default_timeout": pman._default_timeout}

def test_reconnect(tmp_path: Path):
    """Test that 'reconnect()' moves the object to a new route and keeps the settings."""

    for name in ("a", "b"):
        (tmp_path / name).mkdir()

    with _FakeSSHServer.FakeSSHServer() as server1, \
         _FakeSSHServer.FakeSSHServer() as server2, \
         _FakeSSHServer.FakeSSHServer() as server3, \
         _FakeSSHServer.get_ssh_pman(server1, tmp_path / "a") as pman:
        pman.set_default_timeout(5)
        settings = _get_settings(pman)
        hostmsg = pman.hostmsg

        # Omitted arguments keep the current values, including the default 'hostmsg'.
        pman.reconnect(port=server2.port)
        assert pman.is_connected()
        assert pman.port == server2.port
        assert pman.hostname == "127.0.0.1"
        assert pman.hostmsg == hostmsg

        pman.run("true", intsh=False)
        assert server2.exec_cmds and "true" in server2.exec_cmds[-1], \
               f"The command did not reach the new server, it got: {server2.exec_cmds}"

        pman.reconnect(hostname="newname", ipaddr="127.0.0.1", port=server3.port,
                       hostmsg=" on host newname")
        assert pman.hostname == "newname"
        assert pman.ipaddr == "127.0.0.1"
        assert pman.hostmsg == " on host newname"
        pman.run("true", intsh=False)
        assert server3.exec_cmds, "The command did not reach the new server"

        assert _get_settings(pman) == settings

def test_reconnect_old_processes(tmp_path: Path):
    """
    Test that processes started before 'reconnect()' report the lost connection, and that closing
    them and dropping the interactive shell send no kill commands.
    """

    (tmp_path / "a").mkdir()

    with _FakeSSHServer.FakeSSHServer(hang_cmds=10, intsh=True) as server1, \
         _FakeSSHServer.FakeSSHServer(hang_cmds=10, intsh=True) as server2, \
         _FakeSSHServer.get_ssh_pman(server1, tmp_path / "a") as pman:
        procs = (pman.run_async("sleep 100", intsh=False), pman.run_async("sleep 200", intsh=True))
        pman.reconnect(port=server2.port)

        for proc in procs:
            with pytest.raises(ErrorConnect):
                proc.wait(timeout=1)
            proc.close()

        cmds = "\n".join(server1.exec_cmds + server2.exec_cmds)
        assert "kill" not in cmds, f"Unexpected kill commands, the servers got:\n{cmds}"

        # The next interactive shell command starts a new shell.
        with pman.run_async("sleep 300", intsh=True):
            assert any(cmd.endswith("'sh -s'") for cmd in server2.exec_cmds), \
                   f"No new interactive shell, the new server got: {server2.exec_cmds}"

def test_reconnect_sftp(tmp_path: Path):
    """Test that 'reconnect()' drops the SFTP session and file operations open a new one."""

    (tmp_path / "a").mkdir()

    with _FakeSSHServer.FakeSSHServer() as server1, \
         _FakeSSHServer.FakeSSHServer() as server2, \
         _FakeSSHServer.get_ssh_pman(server1, tmp_path / "a") as pman:
        fobj = pman.open("/hello", "r")
        pman.reconnect(port=server2.port)

        with pytest.raises(Error):
            fobj.read()
        fobj.close()

        assert pman.read_file("/hello") == _FakeSSHServer.HELLO_DATA.decode()

def _get_closed_port() -> int:
    """
    Return a port of the loopback interface that nothing listens on.

    Returns:
        The port number.
    """

    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]

def test_reconnect_failure(tmp_path: Path):
    """Test the state of the object after a failed 'reconnect()'."""

    (tmp_path / "a").mkdir()
    src = tmp_path / "src"
    src.write_text("src", encoding="utf-8")

    with _FakeSSHServer.FakeSSHServer() as server1, \
         _FakeSSHServer.FakeSSHServer() as server2, \
         _FakeSSHServer.get_ssh_pman(server1, tmp_path / "a") as pman:
        pman.read_file("/hello")
        port = _get_closed_port()

        with pytest.raises(ErrorConnect):
            pman.reconnect(port=port)

        # The new route values are kept.
        assert pman.port == port
        assert not pman.is_connected()
        assert f"Port={port}" in pman.get_ssh_opts()

        with pytest.raises(ErrorConnect):
            pman.run("true", intsh=False)
        with pytest.raises(ErrorConnect):
            pman.run("true", intsh=True)
        with pytest.raises(ErrorConnect):
            pman.read_file("/hello")
        with pytest.raises(ErrorConnect):
            pman.put(src, "/dst")
        with pytest.raises(ErrorConnect):
            pman.rsync(src, "/dst", remotedst=True)

        # Without arguments, 'reconnect()' retries the new route.
        with pytest.raises(ErrorConnect):
            pman.reconnect()

        pman.reconnect(port=server2.port)
        assert pman.is_connected()
        assert pman.read_file("/hello") == _FakeSSHServer.HELLO_DATA.decode()

def test_reconnect_failure_close(tmp_path: Path):
    """Test that 'close()' works after a failed 'reconnect()'."""

    with _FakeSSHServer.FakeSSHServer() as server:
        pman = _FakeSSHServer.get_ssh_pman(server, tmp_path)
        port = _get_closed_port()

        with pytest.raises(ErrorConnect):
            pman.reconnect(port=port)
        pman.close()

@pytest.mark.parametrize("frozen", ("peer", "jump host"))
def test_reconnect_frozen(tmp_path: Path, frozen: str):
    """
    Test that 'reconnect()' does not block when the old peer or the old jump host stops
    responding, and that it does not close the old or the new jump host process manager.
    """

    for name in ("jump1", "jump2", "peer"):
        (tmp_path / name).mkdir()

    with _FakeSSHServer.FakeSSHServer() as jump_server1, \
         _FakeSSHServer.FakeSSHServer() as jump_server2, \
         _FakeSSHServer.FakeSSHServer(hang_cmds=10, intsh=True) as server1, \
         _FakeSSHServer.FakeSSHServer() as server2, \
         _TestTCPRelay.TCPRelay(jump_server1.port) as jump_relay, \
         _TestTCPRelay.TCPRelay(server1.port) as relay, \
         _FakeSSHServer.get_ssh_pman(jump_server1, tmp_path / "jump1", port=jump_relay.port,
                                     timeout=_CONNECT_TIMEOUT) as jump_pman1, \
         _FakeSSHServer.get_ssh_pman(jump_server2, tmp_path / "jump2",
                                     timeout=_CONNECT_TIMEOUT) as jump_pman2, \
         _FakeSSHServer.get_ssh_pman(server1, tmp_path / "peer", port=relay.port,
                                     jump_pman=jump_pman1, timeout=_CONNECT_TIMEOUT) as pman:
        # Killing a command over the frozen connection would wait for the connection timeout.
        # Make it long, so that the test catches it.
        pman.connection_timeout = 5

        # Open an SFTP session, and start commands in a new SSH session and in the interactive
        # shell, so that 'reconnect()' drops them all.
        pman.read_file("/hello")
        procs = (pman.run_async("sleep 100", intsh=False), pman.run_async("sleep 100", intsh=True))

        if frozen == "peer":
            relay.stop_forwarding()
        else:
            jump_relay.stop_forwarding()

        start_time = time.monotonic()
        pman.reconnect(port=server2.port, jump_pman=jump_pman2)
        duration = time.monotonic() - start_time
        assert duration < 3, f"Reconnecting took {duration:.1f} seconds with a frozen {frozen}"

        for proc in procs:
            proc.close()

        pman.run("true", intsh=False)
        assert server2.exec_cmds, "The command did not reach the new server"
        assert f"Port={jump_server2.port}" in pman.get_ssh_opts()

        for jump_pman in (jump_pman1, jump_pman2):
            assert jump_pman.is_connected(), "'reconnect()' closed a jump host connection"
