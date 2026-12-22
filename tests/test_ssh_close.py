# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for closing 'SSHProcessManager'. The tests use an SSH server that runs in the test process
and do not need a host.
"""

from __future__ import annotations

import errno
import logging
import socket
import time
import typing
from pathlib import Path

import pytest

from tests import _FakeSSHServer, _TestTCPRelay

if typing.TYPE_CHECKING:
    from typing import Any


def test_close_sftp(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Test that closing an SSH process manager closes its SFTP session without warnings."""

    with _FakeSSHServer.FakeSSHServer() as server:
        pman = _FakeSSHServer.get_ssh_pman(server, tmp_path)
        assert pman.read_file("/hello") == _FakeSSHServer.HELLO_DATA.decode()

        # pylint: disable-next=protected-access
        sftp_chan = pman._sftp_chan
        assert sftp_chan is not None

        with caplog.at_level(logging.WARNING):
            pman.close()

        assert not caplog.records, f"Unexpected warnings:\n{caplog.text}"
        assert sftp_chan.closed

class _SendFailingSocket:
    """A socket wrapper that fails every send like a reset connection, and keeps receiving."""

    def __init__(self, sock: socket.socket):
        """
        Initialize a class instance.

        Args:
            sock: The socket to wrap.
        """

        self._sock = sock

    def send(self, _: bytes) -> int:
        """Fail like a send over a reset connection."""

        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    def __getattr__(self, name: str) -> Any:
        """Return the attributes of the wrapped socket."""

        return getattr(self._sock, name)

def test_close_send_fails(tmp_path: Path):
    """
    Test that closing an SSH process manager with an SFTP session closes the SSH connection when
    sends fail, but paramiko still considers the connection active, as right after the
    connection is lost.
    """

    with _FakeSSHServer.FakeSSHServer() as server:
        pman = _FakeSSHServer.get_ssh_pman(server, tmp_path)
        pman.read_file("/hello")

        transport = pman.ssh.get_transport()
        assert transport is not None

        # Paramiko keeps the socket of the transport in a private attribute of the packetizer.
        packetizer = transport.packetizer
        sock = getattr(packetizer, "_Packetizer__socket")  # noqa: B009
        setattr(packetizer, "_Packetizer__socket", _SendFailingSocket(sock))  # noqa: B010

        pman.close()

        assert not transport.is_active(), "Closing the SSH process manager left the connection open"

@pytest.mark.parametrize("frozen", ("peer", "jump host"))
def test_close_frozen(tmp_path: Path, frozen: str):
    """
    Test that closing an SSH process manager does not block when the peer or the jump host stops
    responding, and that the jump host process manager stays open.
    """

    (tmp_path / "jump").mkdir()
    (tmp_path / "peer").mkdir()

    with _FakeSSHServer.FakeSSHServer() as jump_server, \
         _FakeSSHServer.FakeSSHServer(hang_cmds=10, intsh=True) as server, \
         _TestTCPRelay.TCPRelay(jump_server.port) as jump_relay, \
         _TestTCPRelay.TCPRelay(server.port) as relay, \
         _FakeSSHServer.get_ssh_pman(jump_server, tmp_path / "jump",
                                     port=jump_relay.port) as jump_pman:
        pman = _FakeSSHServer.get_ssh_pman(server, tmp_path / "peer", port=relay.port,
                                           jump_pman=jump_pman)
        pman.connection_timeout = 1

        # Open an SFTP session, and start commands in a new SSH session and in the interactive
        # shell, so that 'close()' closes them all.
        pman.read_file("/hello")
        with pman.run_async("sleep 100", intsh=False), pman.run_async("sleep 100", intsh=True):
            if frozen == "peer":
                relay.stop_forwarding()
            else:
                jump_relay.stop_forwarding()

            start_time = time.monotonic()
            pman.close()
            duration = time.monotonic() - start_time

        # Killing the interactive shell command waits for the connection timeout, which is 1
        # second.
        assert duration < 4, f"Closing took {duration:.1f} seconds with a frozen {frozen}"

        transport = jump_pman.ssh.get_transport()
        assert transport and transport.is_active(), \
               "Closing the SSH process manager closed the jump host connection"
