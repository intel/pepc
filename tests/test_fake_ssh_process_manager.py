# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'SSHProcessManager' internals. The tests use fake 'ssh' and 'scp' tools, fake
paramiko objects, and the fake SSH server, and do not need a host.

The module relies on the following paramiko internals, which are not public API and may change in
a new paramiko version. Each use is marked with the words "relies on paramiko internals".
    - The 'Channel._unlink()' method, which closes the channels of a lost connection, to delay
      marking the transport inactive.
"""

from __future__ import annotations

import io
import json
import logging
import os
import shlex
import signal
import socket
import sys
import threading
import time
import types
import typing
from pathlib import Path

import paramiko
import pytest

from pepclibs.helperlibs import (
    ClassHelpers,
    LocalProcessManager,
    SSHProcessManager,
    _ProcessManagerBase,
    _SSHFObj,
)
from pepclibs.helperlibs._ProcessManagerTypes import ProcWaitResultJoinType
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorConnect,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorTimeOut,
)
from tests import _TestFakeSSHServer

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any, Final

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

# The SSH options disabling prompts and host key verification.
_NONINTERACTIVE_OPTS: Final = ("-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                               "-o", "UserKnownHostsFile=/dev/null",
                               "-o", "GlobalKnownHostsFile=/dev/null")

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
    pman.set_default_timeout(_ProcessManagerBase.TIMEOUT)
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

def test_ssh_jump_opts(tmp_path: Path):
    """Test 'SSHProcessManager' SSH options for connecting through a jump host."""

    jump = _get_fake_ssh_pman(tmp_path, hostname="jumphost")
    jump.ipaddr = "10.0.0.1"
    guest = _get_fake_ssh_pman(tmp_path, hostname="guest1", jump_pman=jump)

    args = shlex.split(guest.get_ssh_opts())
    jump_args = shlex.split(jump.get_ssh_opts())
    assert _get_proxy_cmd(args) == ["ssh", *jump_args, "-W", "[127.0.0.1]:7000", "jumphost"]
    assert args[2:14] == [*_NONINTERACTIVE_OPTS, "-o", "Port=7000", "-o", "User=testuser"]

    # A chain of two jump hosts: the inner 'ProxyCommand' is nested in the outer one.
    guest2 = _get_fake_ssh_pman(tmp_path, hostname="guest2", jump_pman=guest)
    proxy_cmd = _get_proxy_cmd(shlex.split(guest2.get_ssh_opts()))
    assert proxy_cmd == ["ssh", *args, "-W", "[127.0.0.1]:7000", "guest1"]

    # The 'ssh' tool expands '%' tokens in 'ProxyCommand', so they must be escaped.
    jump.privkeypaths = ["/key %h"]
    proxy_cmd = _get_proxy_cmd(shlex.split(guest.get_ssh_opts()))
    assert "/key %%h" in proxy_cmd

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

    # The object is not connected, but the copy methods require a connection.
    monkeypatch.setattr(SSHProcessManager.SSHProcessManager, "is_connected", lambda _: True)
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
    assert args[:14] == [*_NONINTERACTIVE_OPTS, "-o", "Port=22", "-o", "User=testuser", "-i",
                         pman.privkeypaths[0]]

    # With 'ipaddr', 'ssh' must connect to it rather than to whatever 'hostname' resolves to.
    pman.ipaddr = "127.0.0.1"
    pman.rsync(str(src) + "/", dst, remotedst=True)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[8:12] == ["-o", "HostName=127.0.0.1", "-o", "Port=22"]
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

def test_ssh_rsync_locale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that 'SSHProcessManager' runs the local 'rsync' in the C locale."""

    envs: list[dict[str, str] | None] = []

    def _run(_: LocalProcessManager.LocalProcessManager,
             cmd: str,
             env: dict[str, str] | None = None,
             **__: Any) -> ProcWaitResultJoinType:
        """
        Record the 'env' argument value instead of running 'cmd'.

        Args:
            cmd: The command to run.
            env: The 'env' argument value to record.

        Returns:
            Empty standard output and standard error, and exit code 0.
        """

        assert cmd.startswith("rsync ")
        envs.append(env)
        return ProcWaitResultJoinType("", "", 0)

    monkeypatch.setattr(LocalProcessManager.LocalProcessManager, "run", _run)

    # The object is not connected, but the copy methods require a connection.
    monkeypatch.setattr(SSHProcessManager.SSHProcessManager, "is_connected", lambda _: True)
    pman = _get_fake_ssh_pman(tmp_path)

    pman.rsync(tmp_path / "src", tmp_path / "dst", remotedst=True)
    pman.rsync(tmp_path / "src", tmp_path / "dst", remotesrc=True)
    assert envs == [{"LC_ALL": "C"}, {"LC_ALL": "C"}]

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

    # The object is not connected, but the copy methods require a connection.
    monkeypatch.setattr(SSHProcessManager.SSHProcessManager, "is_connected", lambda _: True)
    pman = _get_fake_ssh_pman(tmp_path)
    pman._scp_has_sftp = None  # pylint: disable=protected-access

    src = "/source ' $(printf changed) path"
    dst = "/destination ' $(printf changed) path"

    pman.put(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[:16] == ["-r", "-s", *_NONINTERACTIVE_OPTS, "-o", "Port=22", "-o", "User=testuser",
                         "-i", pman.privkeypaths[0]]
    assert args[-2:] == [src, f"testhost:{dst}"]
    pman.get(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[-2:] == [f"testhost:{src}", dst]

    # With 'ipaddr', 'scp' must connect to it rather than to whatever 'hostname' resolves to.
    pman.ipaddr = "127.0.0.1"
    pman.get(src, dst)
    args = json.loads(args_path.read_text(encoding="utf-8"))
    assert args[10:14] == ["-o", "HostName=127.0.0.1", "-o", "Port=22"]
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

def test_scp_locale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that 'SSHProcessManager' checks for the 'scp -s' option in the C locale."""

    cmds: list[tuple[str, dict[str, str] | None]] = []

    def _run(_: LocalProcessManager.LocalProcessManager,
             cmd: str,
             env: dict[str, str] | None = None,
             **__: Any) -> ProcWaitResultJoinType:
        """
        Record 'cmd' and 'env' instead of running 'cmd'.

        Args:
            cmd: The command to record.
            env: The 'env' argument value to record.

        Returns:
            Empty standard output and standard error, and exit code 0.
        """

        cmds.append((cmd, env))
        return ProcWaitResultJoinType("", "", 0)

    monkeypatch.setattr(LocalProcessManager.LocalProcessManager, "run", _run)

    # The object is not connected, but the copy methods require a connection.
    monkeypatch.setattr(SSHProcessManager.SSHProcessManager, "is_connected", lambda _: True)
    pman = _get_fake_ssh_pman(tmp_path)
    pman._scp_has_sftp = None  # pylint: disable=protected-access

    pman.put(tmp_path / "src", tmp_path / "dst")
    assert len(cmds) == 1
    assert cmds[0][0].startswith("scp -r -s ")
    assert cmds[0][1] == {"LC_ALL": "C"}

def test_ssh_copy_default_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that the local 'rsync' and 'scp' of 'SSHProcessManager' honor the default timeout."""

    # Fake 'ssh' and 'scp' tools that hang, like when the remote host freezes.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("ssh", "scp"):
        path = bindir / tool
        path.write_text("#!/bin/sh\nexec sleep 10\n", encoding="utf-8")
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    # The object is not connected, but the copy methods require a connection.
    monkeypatch.setattr(SSHProcessManager.SSHProcessManager, "is_connected", lambda _: True)
    pman = _get_fake_ssh_pman(tmp_path)
    pman._scp_has_sftp = None  # pylint: disable=protected-access
    pman.set_default_timeout(1)

    src = tmp_path / "src"
    src.mkdir()

    start_time = time.monotonic()
    with pytest.raises(ErrorTimeOut):
        pman.rsync(str(src) + "/", tmp_path / "dst", remotedst=True)
    with pytest.raises(ErrorTimeOut):
        pman.put(src, tmp_path / "dst")
    assert time.monotonic() - start_time < 8

class _HangingChannel:
    """A fake paramiko channel that does not reply to requests until it is closed."""

    def __init__(self):
        """Initialize a class instance."""

        self.closed = threading.Event()

    def exec_command(self, _: str):
        """Wait for the channel to close, like paramiko does when the remote host freezes."""

        self.closed.wait()
        raise EOFError("Channel closed")

    def close(self):
        """Close the channel."""

        self.closed.set()

class _HangingTransport:
    """A fake paramiko transport that opens '_HangingChannel' channels."""

    def __init__(self):
        """Initialize a class instance."""

        self.chan = _HangingChannel()

    def open_session(self, timeout: float) -> _HangingChannel:
        """Return the hanging channel."""

        assert timeout > 0
        return self.chan

    def is_active(self) -> bool:
        """Return True, the connection is active."""

        return True

def test_ssh_exec_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that 'SSHProcessManager' does not wait forever for a reply to a command request."""

    pman = _get_fake_ssh_pman(tmp_path)
    pman.hostmsg = " on host testhost"
    pman.connection_timeout = 1

    transport = _HangingTransport()
    monkeypatch.setattr(pman, "ssh", types.SimpleNamespace(get_transport=lambda: transport),
                        raising=False)

    start_time = time.monotonic()
    with pytest.raises(ErrorTimeOut) as excinfo:
        pman.run("true", intsh=False)
    assert time.monotonic() - start_time < 8
    assert transport.chan.closed.is_set()
    assert "testhost" in str(excinfo.value)

def test_ssh_fobj_lines(tmp_path: Path):
    """Test reading lines from a file over SFTP, in text and binary mode."""

    blines = _TestFakeSSHServer.LINES_DATA.splitlines(keepends=True)
    lines = [bline.decode() for bline in blines]

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with pman.open("/lines", "r") as fobj:
            assert fobj.readline() == lines[0]
            assert fobj.readlines() == lines[1:]
        with pman.open("/lines", "r") as fobj:
            assert list(fobj) == lines

        with pman.openb("/lines", "rb") as fobjb:
            assert fobjb.readline() == blines[0]
            assert fobjb.readlines() == blines[1:]
        with pman.openb("/lines", "rb") as fobjb:
            assert list(fobjb) == blines

def test_ssh_exit_signal(tmp_path: Path):
    """
    Test that the exit code of a remote command killed by a signal is the negative signal number,
    like in 'LocalProcessManager'.
    """

    with _TestFakeSSHServer.FakeSSHServer(exit_signal="KILL") as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        exitcode = pman.run("true", intsh=False).exitcode
        assert exitcode == -signal.SIGKILL, \
               f"Bad exit code {exitcode} of a command killed by SIGKILL, expected " \
               f"{-signal.SIGKILL}"

    # Paramiko ignores an unknown signal name, and the exit code is -1, like without 'exit-signal'
    # support.
    with _TestFakeSSHServer.FakeSSHServer(exit_signal="NOSUCHSIGNAL") as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        exitcode = pman.run("true", intsh=False).exitcode
        assert exitcode == -1, \
               f"Bad exit code {exitcode} of a command killed by an unknown signal, expected -1"

def test_ssh_hung_kill(tmp_path: Path):
    """
    Test that a hung command and a hung kill command of the command do not make 'SSHProcessManager'
    run kill commands without end.
    """

    # The command and its kill command hang. Without the fix, the kill command of the hung kill
    # command, and so on, would hang too, until the server runs out of hanging commands.
    with _TestFakeSSHServer.FakeSSHServer(hang_cmds=10) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with pytest.raises(ErrorTimeOut):
            pman.run("sleep 100", intsh=False)

        cmds = "\n".join(server.exec_cmds)
        assert len(server.exec_cmds) == 2, \
               f"Expected the command and one kill command, the server got:\n{cmds}"
        assert "kill" in server.exec_cmds[1], f"Not a kill command: {server.exec_cmds[1]}"

def test_ssh_process_own_connection(tmp_path: Path):
    """
    Test that an 'SSHProcess' object checks its own SSH connection, not the current connection of
    the process manager, and does not kill its process over another connection.
    """

    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()

    with _TestFakeSSHServer.FakeSSHServer(hang_cmds=2) as old_server, \
         _TestFakeSSHServer.FakeSSHServer() as new_server, \
         _TestFakeSSHServer.get_ssh_pman(old_server, tmp_path / "old") as pman, \
         _TestFakeSSHServer.get_ssh_pman(new_server, tmp_path / "new") as new_pman:
        waited_proc = pman.run_async("sleep 100", intsh=False)
        closed_proc = pman.run_async("sleep 200", intsh=False)

        # Move the process manager to the SSH connection of 'new_pman'.
        ClassHelpers.close(pman, close_attrs=("ssh",))
        pman.ssh = new_pman.ssh

        with pytest.raises(ErrorConnect):
            waited_proc.wait(timeout=1)
        waited_proc.close()

        # The exit code of 'closed_proc' is not known, so 'close()' would kill the process.
        closed_proc.close()

        cmds = "\n".join(new_server.exec_cmds)
        assert not new_server.exec_cmds, \
               f"The process was killed over another SSH connection, the server got:\n{cmds}"

def test_ssh_read_vanished_file(tmp_path: Path):
    """
    Test that a failed read over SFTP raises 'ErrorNotFound' if the file no longer exists, and a
    plain 'Error' if it exists.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with pytest.raises(ErrorNotFound):
            pman.read_file("/vanishing")

        with pytest.raises(Error) as excinfo:
            pman.read_file("/failing")
        assert not isinstance(excinfo.value, ErrorNotFound), \
               f"A failed read of an existing file raised 'ErrorNotFound':\n{excinfo.value}"

def _drop_ssh_connection(server: _TestFakeSSHServer.FakeSSHServer,
                         pman: SSHProcessManager.SSHProcessManager):
    """
    Close the SSH connection on the fake SSH server side, and wait until the client transport
    becomes inactive.

    Args:
        server: The fake SSH server.
        pman: The SSH process manager connected to 'server'.
    """

    transport = pman.ssh.get_transport()
    assert transport is not None

    server.drop_connection()

    deadline = time.monotonic() + 10
    while transport.is_active():
        assert time.monotonic() < deadline, "The client did not notice the lost SSH connection"
        time.sleep(0.01)

@pytest.mark.parametrize("op", ("read", "write", "open"))
def test_ssh_sftp_conn_lost(tmp_path: Path, op: str):
    """
    Test that SFTP file object methods and 'open()' with an established SFTP session raise
    'ErrorConnect' after the SSH connection is lost, and that SFTP failures on a working
    connection do not.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with pytest.raises(Error) as excinfo:
            pman.read_file("/failing")
        assert not isinstance(excinfo.value, ErrorConnect), \
               f"A failed read on a working connection raised 'ErrorConnect':\n{excinfo.value}"

        with pman.openb("/lines", "rb") as rfobj, pman.openb("/hello", "wb") as wfobj:
            _drop_ssh_connection(server, pman)

            with pytest.raises(ErrorConnect):
                if op == "read":
                    rfobj.read()
                elif op == "write":
                    wfobj.write(b"data")
                else:
                    pman.read_file("/lines")

            # pylint: disable-next=protected-access
            assert pman._sftp is None, "The lost SFTP session was not dropped"

def test_ssh_sftp_send_fails(tmp_path: Path):
    """
    Test that an SFTP file object method raises 'ErrorConnect' when sends fail, but paramiko still
    considers the SSH connection active, as right after the connection is lost.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.openb("/hello", "wb") as fobj:
        _TestFakeSSHServer.fail_sends(pman)

        with pytest.raises(ErrorConnect):
            fobj.write(b"data")

        transport = pman.ssh.get_transport()
        assert transport is not None and transport.is_active(), \
               "The SSH connection became inactive, the test did not check the intended case"

@pytest.mark.parametrize("op", ("read", "read_rest", "readline", "readlines", "iter"))
def test_ssh_sftp_read_send_fails(tmp_path: Path, op: str):
    """
    Test that the SFTP file object read methods raise 'ErrorConnect' instead of returning short
    data when sends fail, but paramiko still considers the SSH connection active, as right after
    the connection is lost. The 'read_rest' case reads the rest of the file after a part of it is
    already read.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.openb("/hello", "rb") as fobj:
        if op == "read_rest":
            fobj.read(1)

        _TestFakeSSHServer.fail_sends(pman)

        with pytest.raises(ErrorConnect):
            if op in ("read", "read_rest"):
                fobj.read()
            elif op == "readline":
                fobj.readline()
            elif op == "readlines":
                fobj.readlines()
            else:
                next(fobj)

        transport = pman.ssh.get_transport()
        assert transport is not None and transport.is_active(), \
               "The SSH connection became inactive, the test did not check the intended case"

def test_ssh_sftp_dropped_session(tmp_path: Path):
    """
    Test that an SFTP file object raises 'ErrorConnect' after a timeout of another file object of
    the same SFTP session dropped the session, while the SSH connection still works.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.openb("/lines", "rb") as fobj, \
         pman.openb("/frozen-read", "rb") as frozen_fobj:
        with pytest.raises(ErrorTimeOut):
            frozen_fobj.read()

        with pytest.raises(ErrorConnect):
            fobj.read()

        transport = pman.ssh.get_transport()
        assert transport is not None and transport.is_active(), \
               "The SSH connection became inactive, the test did not check the intended case"

def test_ssh_sftp_eof_status(tmp_path: Path):
    """
    Test that an 'EOFError' with the SFTP end of file status text does not count as a lost SSH
    connection, and an 'EOFError' without arguments does.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        pman.read_file("/hello")

        # pylint: disable-next=protected-access
        chan = pman._sftp_chan
        assert chan is not None

        assert not _SSHFObj.is_sftp_lost(chan, EOFError("End of file"))
        assert not _SSHFObj.is_sftp_lost(chan, EOFError(""))
        assert _SSHFObj.is_sftp_lost(chan, EOFError())

@pytest.mark.parametrize("intsh", (True, False))
def test_ssh_wait_conn_lost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, intsh: bool):
    """
    Test that 'wait()' raises 'ErrorConnect' when the SSH connection is lost, also when the channel
    of the process is closed, but paramiko did not mark the transport inactive yet.
    """

    if intsh:
        server_kwargs: dict[str, Any] = {"intsh": True}
    else:
        server_kwargs = {"hang_cmds": 10}

    with _TestFakeSSHServer.FakeSSHServer(**server_kwargs) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        transport = pman.ssh.get_transport()
        assert transport is not None

        orig_unlink = getattr(paramiko.Channel, "_unlink")  # noqa: B009

        def _slow_unlink(chan: paramiko.Channel):
            """Close the channel, then delay the client transport thread."""

            orig_unlink(chan)
            # Delay less than 'SSHProcessManager' waits for the transport thread to exit.
            if threading.current_thread() is transport:
                time.sleep(0.2)

        # This relies on paramiko internals: the transport thread closes the channels of a lost
        # connection with the '_unlink()' method of 'paramiko.Channel', before it marks the
        # transport inactive. Delay it to keep the transport active after the channels closed.
        monkeypatch.setattr(paramiko.Channel, "_unlink", _slow_unlink)

        with pman.run_async("sleep 100", intsh=intsh) as proc:
            server.drop_connection()
            with pytest.raises(ErrorConnect):
                proc.wait(timeout=5)

def test_ssh_intsh_closed(tmp_path: Path):
    """
    Test that 'wait()' raises a plain 'Error', not 'ErrorConnect', when the server closes the
    channel of the interactive shell on a working SSH connection.
    """

    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.run_async("sleep 100", intsh=True) as proc:
        # The first command is the interactive shell.
        server.exec_chans[0].close()

        with pytest.raises(Error) as excinfo:
            proc.wait(timeout=5)
        assert not isinstance(excinfo.value, ErrorConnect), \
               f"A closed interactive shell on a working connection raised 'ErrorConnect':\n" \
               f"{excinfo.value}"

        # The traceback of the exception keeps the 'wait()' frames, and so the stdin file object
        # of the interactive shell, alive in a reference cycle with this frame. When the garbage
        # collector frees the cycle, it may finalize the write buffer of the file object first,
        # and then the paramiko 'close()' raises 'ValueError' from 'flush()'.
        del excinfo

def test_ssh_stdin(tmp_path: Path):
    """
    Test that 'write_stdin()' writes to the SSH channel, that 'close_stdin()' sends end of file to
    the command, and that 'write_stdin()' raises 'Error', with the command in the message, after
    'close_stdin()'.
    """

    with _TestFakeSSHServer.FakeSSHServer(hang_cmds=1) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.run_async("sleep 100", intsh=False) as proc:
        proc.write_stdin(b"line 1\n")
        proc.close_stdin()

        chan = server.exec_chans[0]
        deadline = time.monotonic() + 5
        while not chan.eof_received and time.monotonic() < deadline:
            time.sleep(0.01)
        assert chan.eof_received, "The server got no end of file after 'close_stdin()'"

        # Closing again does nothing.
        proc.close_stdin()

        with pytest.raises(Error) as excinfo:
            proc.write_stdin(b"line 2\n")
        errmsg = str(excinfo.value)
        assert "standard input" in errmsg and "sleep 100" in errmsg, \
               f"The error message does not name the standard input and the command:\n{errmsg}"

        # The traceback of the exception keeps the failed paramiko 'write()' frame, and so the
        # stdin file object, alive in a reference cycle with this frame. When the garbage
        # collector frees the cycle, it may finalize the write buffer of the file object first,
        # and then the paramiko 'close()' raises 'ValueError' from 'flush()'.
        del excinfo

@pytest.mark.parametrize("op", ("write", "close"))
def test_ssh_stdin_send_fails(tmp_path: Path, op: str):
    """
    Test that 'write_stdin()' and 'close_stdin()' raise 'ErrorConnect' when sends fail, but
    paramiko still considers the SSH connection active, as right after the connection is lost.
    """

    with _TestFakeSSHServer.FakeSSHServer(hang_cmds=1) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.run_async("cat", intsh=False) as proc:
        _TestFakeSSHServer.fail_sends(pman)

        with pytest.raises(ErrorConnect):
            if op == "write":
                proc.write_stdin(b"data")
            else:
                proc.close_stdin()

def test_ssh_stdin_conn_lost(tmp_path: Path):
    """
    Test that 'write_stdin()' raises 'ErrorConnect' after the SSH connection is lost, and a plain
    'Error' after the server closed the channel of the process on a working connection.
    """

    with _TestFakeSSHServer.FakeSSHServer(hang_cmds=2) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.run_async("cat", intsh=False) as closed_proc, \
         pman.run_async("cat", intsh=False) as proc:
        server.exec_chans[0].close()

        deadline = time.monotonic() + 10
        while not closed_proc.pobj.closed:
            assert time.monotonic() < deadline, "The client did not notice the closed channel"
            time.sleep(0.01)

        with pytest.raises(Error) as excinfo:
            closed_proc.write_stdin(b"data")
        assert not isinstance(excinfo.value, ErrorConnect), \
               f"Writing to a closed channel on a working connection raised 'ErrorConnect':\n" \
               f"{excinfo.value}"

        # The traceback of the exception keeps the failed paramiko 'write()' frame, and so the
        # stdin file object, alive in a reference cycle with this frame. When the garbage
        # collector frees the cycle, it may finalize the write buffer of the file object first,
        # and then the paramiko 'close()' raises 'ValueError' from 'flush()'.
        del excinfo

        _drop_ssh_connection(server, pman)

        with pytest.raises(ErrorConnect):
            proc.write_stdin(b"data")

def test_ssh_close_stdin_send_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'close()' closes the standard input of the process without errors when sends fail,
    but paramiko still considers the SSH connection active, as right after the connection is lost.
    The garbage collector must not have to close the standard input file object and print the
    error of closing it.
    """

    with _TestFakeSSHServer.FakeSSHServer(hang_cmds=1) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        proc = pman.run_async("cat", intsh=False)
        _TestFakeSSHServer.fail_sends(pman)

        with pytest.raises(ErrorConnect):
            proc.write_stdin(b"data")

        unraisables: list[Any] = []
        monkeypatch.setattr(sys, "unraisablehook", unraisables.append)
        proc.close()

        assert not unraisables, \
               f"Closing the standard input file object failed in the garbage collector:\n" \
               f"{unraisables[0].exc_value!r}"

@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
def test_fake_server_client_disconnects():
    """
    Test that the fake SSH server does not fail when a client disconnects during the SSH
    handshake.
    """

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         socket.create_connection(("127.0.0.1", server.port), timeout=10) as sock:
        # Wait for the SSH banner of the server, so that the server is in the handshake when the
        # socket closes.
        sock.recv(256)

def test_fake_server_keeps_channels(tmp_path: Path):
    """Test that the fake SSH server does not close an idle session channel."""

    with _TestFakeSSHServer.FakeSSHServer() as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        transport = pman.ssh.get_transport()
        assert transport, "The SSH connection has no transport"

        with transport.open_session(timeout=1) as chan:
            # Wait longer than the 0.5 seconds of the accept loop of the fake SSH server.
            time.sleep(1)
            assert not chan.closed, "The fake SSH server closed an idle session channel"

def test_ssh_intsh_start_fails(tmp_path: Path,
                               monkeypatch: pytest.MonkeyPatch,
                               caplog: pytest.LogCaptureFixture):
    """
    Test that a failure to start the interactive shell does not disable it: the command runs in a
    new SSH session, and the next interactive shell command starts a new shell.
    """

    orig_exec_command = paramiko.Channel.exec_command

    def _exec_command(chan: paramiko.Channel, command: str | bytes):
        """Fail to start the interactive shell, run other commands as usual."""

        if str(command).endswith("'sh -s'"):
            raise paramiko.SSHException("Fake failure to start the interactive shell")
        orig_exec_command(chan, command)

    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        with monkeypatch.context() as mpatch:
            mpatch.setattr(paramiko.Channel, "exec_command", _exec_command)
            with pman.run_async("sleep 100", intsh=True):
                pass

        caplog.clear()
        ncmds = len(server.exec_cmds)
        with caplog.at_level(logging.WARNING), pman.run_async("sleep 100", intsh=True):
            pass

        assert not caplog.records, f"Unexpected warnings:\n{caplog.text}"

        cmds = server.exec_cmds[ncmds:]
        assert any(cmd.endswith("'sh -s'") for cmd in cmds), \
               "No new interactive shell, the commands were:\n" + "\n".join(cmds)

def test_ssh_intsh_drop_stdin(tmp_path: Path):
    """
    Test that dropping the interactive shell closes its stdin file object and releases it, even
    though the process object of the shell stays alive.
    """

    # pylint: disable=protected-access
    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        proc = pman.run_async("sleep 100", intsh=True)
        stdin = proc._stdin

        # The command did not finish, so 'close()' drops the shell.
        proc.close()

        assert stdin.closed, "The stdin file object of the dropped interactive shell is not closed"
        assert proc._stdin is None, \
               "The process object of the dropped interactive shell still refers to its stdin " \
               "file object"

def test_ssh_intsh_stdin(tmp_path: Path):
    """
    Test that 'write_stdin()' and 'close_stdin()' raise 'ErrorNotSupported' for an interactive shell
    command, because its standard input is the input of the interactive shell.
    """

    with _TestFakeSSHServer.FakeSSHServer(intsh=True) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman, \
         pman.run_async("sleep 100", intsh=True) as proc:
        with pytest.raises(ErrorNotSupported):
            proc.write_stdin(b"line 1\n")
        with pytest.raises(ErrorNotSupported):
            proc.close_stdin()

def _check_partial_line_output(pman: ProcessManagerType,
                               cmd: str,
                               expected: tuple[str, str],
                               intsh: bool = False):
    """
    Run a command whose stdout and stderr output do not end with a newline, and check that the
    output file objects get all the output, and that the captured output is the same.

    Args:
        pman: The process manager to run the command with.
        cmd: The command to run.
        expected: The expected stdout and stderr output of the command.
        intsh: Whether to run the command in the interactive shell.
    """

    for capture_output in (False, True):
        fobjs = (io.StringIO(), io.StringIO())
        stdout, stderr, _ = pman.run(cmd, capture_output=capture_output, output_fobjs=fobjs,
                                     intsh=intsh)

        written = (fobjs[0].getvalue(), fobjs[1].getvalue())
        assert written == expected, \
               f"Bad output written with capture_output={capture_output}: {written}"

        if capture_output:
            assert (stdout, stderr) == expected, f"Bad captured output: {(stdout, stderr)}"
        else:
            assert (stdout, stderr) == ("", ""), \
                   f"Output returned with capture_output=False: {(stdout, stderr)}"

def test_local_output_fobjs_partial_line():
    """
    Test that 'LocalProcessManager' writes the last output line without the newline to the output
    file objects.
    """

    cmd = "printf 'out1\\nout2'; printf 'err1\\nerr2' >&2"
    with LocalProcessManager.LocalProcessManager() as pman:
        _check_partial_line_output(pman, cmd, ("out1\nout2", "err1\nerr2"))

def test_ssh_output_fobjs_partial_line(tmp_path: Path):
    """
    Test that 'SSHProcessManager' writes all the output to the output file objects, including the
    lines read together with the PID line and the last line without the newline.
    """

    # The fake server sends the output together with the PID line.
    exec_output = (b"out1\nout2", b"err1\nerr2")
    with _TestFakeSSHServer.FakeSSHServer(exec_output=exec_output) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        _check_partial_line_output(pman, "true", ("out1\nout2", "err1\nerr2"))

def test_ssh_intsh_partial_line(tmp_path: Path):
    """
    Test that an interactive shell command succeeds and returns all the output when the PID line,
    the output without a newline, and the marker arrive in one chunk.
    """

    intsh_output = (b"out", b"err")
    with _TestFakeSSHServer.FakeSSHServer(intsh=True, intsh_output=intsh_output) as server, \
         _TestFakeSSHServer.get_ssh_pman(server, tmp_path) as pman:
        _check_partial_line_output(pman, "true", ("out", "err"), intsh=True)
