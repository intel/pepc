# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'hostmsg' argument of 'SSHProcessManager'. The tests use an SSH server that runs in
the test process and do not need a host.
"""

from __future__ import annotations

import logging
import socket
import typing

import paramiko
import pytest

from pepclibs.helperlibs import Logging, SSHProcessManager
from pepclibs.helperlibs.Exceptions import Error, ErrorConnect, ErrorNotFound
from tests import _TestFakeSSHServer

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_HOSTMSG: Final = " in guest td0 on host node1"

def test_hostmsg_default(tmp_path: Path):
    """Test that the default 'hostmsg' names the host."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        assert pman.hostmsg == " on host 127.0.0.1"

def _write_privkey(tmp_path: Path) -> Path:
    """
    Write a private key file, so that the process manager does not look up the user keys.

    Args:
        tmp_path: The temporary directory for the private key file.

    Returns:
        The path to the private key file.
    """

    keypath = tmp_path / "hostmsg_id_rsa"
    paramiko.RSAKey.generate(2048).write_private_key_file(str(keypath))
    keypath.chmod(0o600)
    return keypath

def test_hostmsg_connect(tmp_path: Path):
    """Test that a custom 'hostmsg' and the address are used in the errors about connecting."""

    # Pick a free port, nothing listens on it after the socket is closed.
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]

    keypath = _write_privkey(tmp_path)
    with pytest.raises(ErrorConnect) as excinfo:
        SSHProcessManager.SSHProcessManager("node1-td0", ipaddr="127.0.0.1", port=port,
                                            username="test", password="test", privkeypath=keypath,
                                            connection_timeout=1, hostmsg=_HOSTMSG)

    errmsg = str(excinfo.value)
    assert f"Cannot establish TCP connection to the SSH server{_HOSTMSG} (127.0.0.1)" in errmsg
    assert "node1-td0" not in errmsg

def test_password_not_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Test that connecting does not log the password."""

    password = "secret-password-42"

    # Pick a free port, nothing listens on it after the socket is closed.
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]

    keypath = _write_privkey(tmp_path)
    # The pytest configuration sets the level of the pepc logger, so lower the level of that logger.
    pepc_logger_name = f"{Logging.MAIN_LOGGER_NAME}.pepc"
    with caplog.at_level(logging.DEBUG, logger=pepc_logger_name), pytest.raises(ErrorConnect):
        SSHProcessManager.SSHProcessManager("node1-td0", ipaddr="127.0.0.1", port=port,
                                            username="test", password=password,
                                            privkeypath=keypath, connection_timeout=1)

    assert "Establishing SSH connection" in caplog.text
    assert password not in caplog.text

def test_hostmsg_jump_host(tmp_path: Path):
    """Test that the default 'hostmsg' names the jump host."""

    keypath = _write_privkey(tmp_path)

    # The fake SSH server refuses tunnel channels, so opening the tunnel fails.
    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as jump_pman, \
         pytest.raises(ErrorConnect) as excinfo:
        SSHProcessManager.SSHProcessManager("node1-td0", ipaddr="127.0.0.2", username="test",
                                            password="test", privkeypath=keypath,
                                            connection_timeout=1, jump_pman=jump_pman)

    errmsg = str(excinfo.value)
    assert "Cannot open a tunnel to the SSH server on host node1-td0 via 127.0.0.1 " \
           "(127.0.0.2): The jump host reported" in errmsg

def test_hostmsg_read_file(tmp_path: Path):
    """Test that a custom 'hostmsg' is used in the error for reading a missing file."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path, hostmsg=_HOSTMSG) as pman:
        assert pman.hostmsg == _HOSTMSG

        with pytest.raises(ErrorNotFound) as excinfo:
            pman.read_file("/missing")
        assert f"File '/missing' does not exist{_HOSTMSG}" in str(excinfo.value)

def test_hostmsg_cmd_failure(tmp_path: Path):
    """Test that a custom 'hostmsg' is used in the failure message of a command."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path, hostmsg=_HOSTMSG) as pman:
        with pytest.raises(Error) as excinfo:
            pman.run_verify("false", intsh=False)

        errmsg = str(excinfo.value)
        assert f"Ran the following command{_HOSTMSG}, but it failed with exit code 1" in errmsg
        assert "127.0.0.1" not in errmsg

def test_hostmsg_lost_connection(tmp_path: Path):
    """Test that a custom 'hostmsg' is used in the errors about a lost SSH connection."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path, hostmsg=_HOSTMSG) as pman:
        server.close()

        with pytest.raises(ErrorConnect) as excinfo:
            pman.run_verify("false", intsh=False)
        assert f"Lost SSH connection{_HOSTMSG}, cannot run" in str(excinfo.value)

        with pytest.raises(ErrorConnect) as excinfo:
            pman.read_file("/hello")
        assert f"Lost SSH connection{_HOSTMSG}, cannot establish" in str(excinfo.value)
