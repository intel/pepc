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

import socket
import typing

import paramiko
import pytest

from pepclibs.helperlibs import SSHProcessManager
from pepclibs.helperlibs.Exceptions import Error, ErrorConnect, ErrorNotFound
from tests import _SSHServer

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_HOSTMSG: Final = " in guest 'td0' on host 'node1'"

def test_hostmsg_default(tmp_path: Path):
    """Test that the default 'hostmsg' names the host."""

    with _SSHServer.SSHServer() as server, _SSHServer.get_ssh_pman(server, tmp_path) as pman:
        assert pman.hostmsg == " on host '127.0.0.1'"

def test_hostmsg_connect(tmp_path: Path):
    """Test that a custom 'hostmsg' and the address are used in the errors about connecting."""

    # Pick a free port, nothing listens on it after the socket is closed.
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]

    # Provide a private key, so that the process manager does not look up the user keys.
    keypath = tmp_path / "id_rsa"
    paramiko.RSAKey.generate(2048).write_private_key_file(str(keypath))
    keypath.chmod(0o600)

    with pytest.raises(ErrorConnect) as excinfo:
        SSHProcessManager.SSHProcessManager("node1-td0", ipaddr="127.0.0.1", port=port,
                                            username="test", password="test", privkeypath=keypath,
                                            timeout=1, hostmsg=_HOSTMSG)

    errmsg = str(excinfo.value)
    assert f"Cannot establish TCP connection to the SSH server{_HOSTMSG} (127.0.0.1)" in errmsg
    assert "node1-td0" not in errmsg

def test_hostmsg_read_file(tmp_path: Path):
    """Test that a custom 'hostmsg' is used in the error for reading a missing file."""

    with _SSHServer.SSHServer() as server, \
         _SSHServer.get_ssh_pman(server, tmp_path, hostmsg=_HOSTMSG) as pman:
        assert pman.hostmsg == _HOSTMSG

        with pytest.raises(ErrorNotFound) as excinfo:
            pman.read_file("/missing")
        assert f"File '/missing' does not exist{_HOSTMSG}" in str(excinfo.value)

def test_hostmsg_cmd_failure(tmp_path: Path):
    """Test that a custom 'hostmsg' is used in the failure message of a command."""

    with _SSHServer.SSHServer() as server, \
         _SSHServer.get_ssh_pman(server, tmp_path, hostmsg=_HOSTMSG) as pman:
        with pytest.raises(Error) as excinfo:
            pman.run_verify("false", intsh=False)

        errmsg = str(excinfo.value)
        assert f"Ran the following command{_HOSTMSG}, but it failed with exit code 1" in errmsg
        assert "127.0.0.1" not in errmsg

def test_hostmsg_lost_connection(tmp_path: Path):
    """Test that a custom 'hostmsg' is used in the errors about a lost SSH connection."""

    with _SSHServer.SSHServer() as server, \
         _SSHServer.get_ssh_pman(server, tmp_path, hostmsg=_HOSTMSG) as pman:
        server.close()

        with pytest.raises(ErrorConnect) as excinfo:
            pman.run_verify("false", intsh=False)
        assert f"Lost SSH connection{_HOSTMSG}, cannot run" in str(excinfo.value)

        with pytest.raises(ErrorConnect) as excinfo:
            pman.read_file("/hello")
        assert f"Lost SSH connection{_HOSTMSG}, cannot establish" in str(excinfo.value)
