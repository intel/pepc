# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the process manager default timeout that do not need a host. The tests use local process
managers and an SSH server that runs in the test process.
"""

from __future__ import annotations

import socket
import subprocess
import threading
import time
import typing
from pathlib import Path

import paramiko
import pytest
from paramiko import common

from pepclibs.helperlibs import (
    ClassHelpers,
    Dmesg,
    LocalProcessManager,
    SSHProcessManager,
    _DetachedProcess,
)
from pepclibs.helperlibs.Exceptions import ErrorBadFormat, ErrorTimeOut

if typing.TYPE_CHECKING:
    from typing import IO, Final

# The contents of the '/hello' file of the test SFTP server.
_HELLO: Final = b"hello"

def test_default_timeout_init():
    """Test the 'default_timeout' argument of the process manager constructor."""

    with LocalProcessManager.LocalProcessManager(default_timeout=1) as pman, \
         pytest.raises(ErrorTimeOut):
        pman.run("sleep 10")

    with pytest.raises(ErrorBadFormat):
        LocalProcessManager.LocalProcessManager(default_timeout=0)

class _SlowLocalProcessManager(LocalProcessManager.LocalProcessManager):
    """A local process manager that runs 'sleep 10' instead of every command."""

    def _run_async(self,
                   command: str | Path,
                   cwd: str | Path | None = None,
                   stdin: IO | int = subprocess.PIPE,
                   stdout: IO | int = subprocess.PIPE,
                   stderr: IO | int = subprocess.PIPE,
                   env: dict[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> LocalProcessManager.LocalProcess:
        """Run 'sleep 10' instead of 'command'."""

        return super()._run_async("sleep 10", cwd=cwd, stdin=stdin, stdout=stdout, stderr=stderr,
                                  env=env, newgrp=newgrp, su=su)

def test_default_timeout_users():
    """Test that process manager users that do not pass a timeout honor the default timeout."""

    with _SlowLocalProcessManager(default_timeout=1) as pman, Dmesg.Dmesg(pman=pman) as dmesg:
        with pytest.raises(ErrorTimeOut):
            dmesg.run()
        with pytest.raises(ErrorTimeOut):
            dmesg.get_new_messages()

        # Use a process in a new session as the detached process, so that 'signal()' cannot reach
        # the test process even if the process manager runs the real 'kill' command.
        with subprocess.Popen(["sleep", "30"], start_new_session=True) as sleep_proc:
            try:
                stat_line = pman.read_file(f"/proc/{sleep_proc.pid}/stat")
                what = "'sleep' stat"
                pid, _, _, start_time = _DetachedProcess.parse_proc_stat(stat_line, what)
                dproc = _DetachedProcess.DetachedProcess(pman, "sleep 30", pid, start_time, pid,
                                                         start_time, Path("/dev/null"), None,
                                                         None, False)
                with pytest.raises(ErrorTimeOut):
                    dproc.signal()
            finally:
                sleep_proc.kill()

class _SFTPHandle(paramiko.SFTPHandle):
    """An SFTP file handle of the test SFTP server."""

    def __init__(self, data: bytes, unfreeze: threading.Event | None):
        """
        Initialize a class instance.

        Args:
            data: The contents of the file.
            unfreeze: If not 'None', 'read()' waits for this event, like a frozen host.
        """

        super().__init__()

        self._data = data
        self._unfreeze = unfreeze

    def read(self, offset: int, length: int) -> bytes:
        """Return 'length' bytes of the file contents at 'offset'."""

        if self._unfreeze:
            self._unfreeze.wait()
        return self._data[offset:offset + length]

class _SFTPInterface(paramiko.SFTPServerInterface):
    """
    The test SFTP server interface. Provide the following files:
        - '/hello': A file with the '_HELLO' contents.
        - '/frozen-read': A file that freezes on read.
        - '/frozen-open': A file that freezes on open.
    """

    def __init__(self, server: paramiko.ServerInterface, unfreeze: threading.Event):
        """
        Initialize a class instance.

        Args:
            server: The SSH server interface.
            unfreeze: The event that ends the freezes.
        """

        super().__init__(server)

        self._unfreeze = unfreeze

    def open(self, path: str, flags: int, attr: paramiko.SFTPAttributes) -> paramiko.SFTPHandle:
        """Open one of the test files."""

        if path == "/frozen-open":
            self._unfreeze.wait()
        if path == "/frozen-read":
            return _SFTPHandle(b"", self._unfreeze)
        return _SFTPHandle(_HELLO, None)

class _ServerInterface(paramiko.ServerInterface):
    """The test SSH server interface, which accepts any password and allows SFTP."""

    def __init__(self, unfreeze: threading.Event | None):
        """
        Initialize a class instance.

        Args:
            unfreeze: If not 'None', SFTP subsystem requests wait for this event, like a frozen
                      host.
        """

        self._unfreeze = unfreeze

    def get_allowed_auths(self, username: str) -> str:
        """Allow only password authentication."""

        return "password"

    def check_auth_password(self, username: str, password: str) -> int:
        """Accept any password."""

        return common.AUTH_SUCCESSFUL

    def check_channel_request(self, kind: str, chanid: int) -> int:
        """Allow session channels."""

        if kind == "session":
            return common.OPEN_SUCCEEDED
        return common.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_subsystem_request(self, channel: paramiko.Channel, name: str) -> bool:
        """Start the SFTP subsystem."""

        if self._unfreeze:
            self._unfreeze.wait()
        return super().check_channel_subsystem_request(channel, name)

class _SSHServer(ClassHelpers.SimpleCloseContext):
    """An SSH server with the test SFTP server, which runs in the test process."""

    def __init__(self, freeze_subsystem: bool = False):
        """
        Initialize a class instance and start the server on a free port of the loopback interface.

        Args:
            freeze_subsystem: If True, SFTP subsystem requests freeze.
        """

        # The event that ends all freezes.
        self.unfreeze = threading.Event()

        self._freeze_subsystem = freeze_subsystem
        self._transport: paramiko.Transport | None = None
        self._key = paramiko.RSAKey.generate(2048)

        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(30)
        self.port: int = self._listener.getsockname()[1]

        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self):
        """End the freezes and stop the server."""

        self.unfreeze.set()
        if self._transport:
            self._transport.close()
        self._listener.close()
        self._thread.join(timeout=10)

    def _serve(self):
        """Accept one connection and serve it."""

        sock, _ = self._listener.accept()

        transport = paramiko.Transport(sock)
        transport.add_server_key(self._key)
        transport.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTPInterface,
                                        self.unfreeze)
        self._transport = transport

        unfreeze = self.unfreeze if self._freeze_subsystem else None
        transport.start_server(server=_ServerInterface(unfreeze))

def _get_ssh_pman(server: _SSHServer, tmp_path: Path) -> SSHProcessManager.SSHProcessManager:
    """
    Connect to the test SSH server with a 1 second connection timeout and default timeout.

    Args:
        server: The test SSH server.
        tmp_path: The temporary directory for the private key file.

    Returns:
        The SSH process manager.
    """

    # Provide a private key, so that the process manager does not look up the user keys. The
    # server rejects the key and accepts the password.
    keypath = tmp_path / "id_rsa"
    paramiko.RSAKey.generate(2048).write_private_key_file(str(keypath))
    keypath.chmod(0o600)

    return SSHProcessManager.SSHProcessManager("127.0.0.1", port=server.port, username="test",
                                               password="test", privkeypath=keypath, timeout=1,
                                               default_timeout=1)

def test_sftp_default_timeout(tmp_path: Path):
    """Test that SFTP file operations honor the default timeout."""

    with _SSHServer() as server, _get_ssh_pman(server, tmp_path) as pman:
        assert pman.read_file("/hello") == _HELLO.decode()

        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut) as excinfo:
            pman.read_file("/frozen-read")
        assert "127.0.0.1" in str(excinfo.value)
        with pytest.raises(ErrorTimeOut):
            pman.read_file("/frozen-open")

        dproc = _DetachedProcess.DetachedProcess(pman, "true", 1, 1, 1, 1, Path("/frozen-read"),
                                                 None, None, False)
        with pytest.raises(ErrorTimeOut):
            dproc.read_stdout()
        assert time.monotonic() - start_time < 10

        # A new SFTP session replaces the one that timed out.
        assert pman.read_file("/hello") == _HELLO.decode()

def test_sftp_session_timeout(tmp_path: Path):
    """Test that establishing an SFTP session does not wait forever for a frozen host."""

    with _SSHServer(freeze_subsystem=True) as server, _get_ssh_pman(server, tmp_path) as pman:
        start_time = time.monotonic()
        with pytest.raises(ErrorTimeOut):
            pman.read_file("/hello")
        assert time.monotonic() - start_time < 8
