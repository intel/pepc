# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
A fake SSH server with an SFTP server, which runs in the test process. The SFTP server provides
test files, some of which freeze like a frozen host. The SSH server does not run commands, it
replies to every command with a fake PID and exit code 1, or with a fake PID and a signal. The
first commands can also hang, like on a frozen host. The server can also fake an interactive shell,
and forwards tunnels to ports of the loopback interface, like a jump host.

The module relies on the following paramiko internals, which are not public API and may change in
a new paramiko version. Each use is marked with the words "relies on paramiko internals".
    - The 'paramiko.common.cMSG_CHANNEL_REQUEST' constant and the 'Transport._send_user_message()'
      method, to build and send the 'exit-signal' request.
    - The 'Transport.packetizer' attribute, the private socket attribute of the packetizer, and
      the packetizer sending through the 'send()' method of the socket, to make the sends of a
      connection fail.

Public classes overview.

    - 'FakeSSHServer' - a fake SSH server with the test SFTP server.

Public functions overview.

    - 'get_ssh_pman()' - connect to the fake SSH server.
    - 'fail_sends()' - make the sends of an SSH connection fail like on a reset connection.

Public constants overview.

    - 'HELLO_DATA' - the contents of the '/hello' file of the test SFTP server.
    - 'LINES_DATA' - the contents of the '/lines' file of the test SFTP server.
    - 'SERVER_LOG_CHANNEL' - the paramiko log channel of the fake SSH server.
"""

from __future__ import annotations

import contextlib
import errno
import re
import socket
import threading
import typing

import paramiko
from paramiko import common, sftp

from pepclibs.helperlibs import ClassHelpers, SSHProcessManager

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final

HELLO_DATA: Final = b"hello"
LINES_DATA: Final = b"line 1\nline 2\nline 3\n"

# The paramiko log channel of the server side of the connections. The server channels log to it,
# and the SFTP server logs to its '.sftp' sub-channel. A child of the 'paramiko' logger, so that it
# has its log level.
SERVER_LOG_CHANNEL: Final = "paramiko.transport.fakeserver"

# The default stdout and stderr data of the fake commands.
_EXEC_OUTPUT: Final = (b"", b"The fake SSH server does not run commands\n")

# Matches the 'printf' commands printing the interactive shell markers. Group 1 is the exit code
# format, "%d" for stdout or the fake exit code for stderr, group 2 is the marker.
_MARKER_PRINTF_REGEX: Final = re.compile(rb'printf "%s, (%d|\d+) ---" "(--- [0-9a-f]+)"')

class _SFTPHandle(paramiko.SFTPHandle):
    """An SFTP file handle of the test SFTP server."""

    def __init__(self, data: bytes, unfreeze: threading.Event | None, fail: bool = False):
        """
        Initialize a class instance.

        Args:
            data: The contents of the file.
            unfreeze: If not 'None', 'read()' waits for this event, like a frozen host.
            fail: If 'True', 'read()' fails with the generic SFTP failure status.
        """

        super().__init__()

        self._data = data
        self._unfreeze = unfreeze
        self._fail = fail

    def read(self, offset: int, length: int) -> bytes | int:
        """Return 'length' bytes of the file contents at 'offset'."""

        if self._unfreeze:
            self._unfreeze.wait()
        if self._fail:
            return sftp.SFTP_FAILURE
        return self._data[offset:offset + length]

class _SFTPInterface(paramiko.SFTPServerInterface):
    """
    The test SFTP server interface. Provide the following files:
        - '/hello': A file with the 'HELLO_DATA' contents.
        - '/lines': A file with the 'LINES_DATA' contents.
        - '/frozen-read': A file that freezes on read.
        - '/frozen-open': A file that freezes on open.
        - '/missing': A file that does not exist.
        - '/failing': A file that exists, but reading it fails with the generic SFTP failure status.
        - '/vanishing': A file that can be opened, but reading it fails with the generic SFTP
          failure status, and 'lstat()' reports that it does not exist. Reading a '/proc/<pid>'
          file fails this way after the process exits.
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

    def open(self,
             path: str,
             flags: int,
             attr: paramiko.SFTPAttributes) -> paramiko.SFTPHandle | int:
        """Open one of the test files."""

        if path == "/missing":
            return sftp.SFTP_NO_SUCH_FILE
        if path == "/frozen-open":
            self._unfreeze.wait()
        if path == "/frozen-read":
            return _SFTPHandle(b"", self._unfreeze)
        if path == "/lines":
            return _SFTPHandle(LINES_DATA, None)
        if path in ("/failing", "/vanishing"):
            return _SFTPHandle(b"", None, fail=True)
        return _SFTPHandle(HELLO_DATA, None)

    def lstat(self, path: str) -> paramiko.SFTPAttributes | int:
        """Return the attributes of one of the test files."""

        if path in ("/missing", "/vanishing"):
            return sftp.SFTP_NO_SUCH_FILE
        return paramiko.SFTPAttributes()

class _ServerInterface(paramiko.ServerInterface):
    """
    The fake SSH server interface, which accepts any password, allows SFTP, and fakes command
    execution.
    """

    def __init__(self,
                 unfreeze: threading.Event | None,
                 exec_cmds: list[str],
                 exec_chans: list[paramiko.Channel],
                 exit_signal: str = "",
                 hang_cmds: int = 0,
                 intsh: bool = False,
                 exec_output: tuple[bytes, bytes] = _EXEC_OUTPUT,
                 intsh_output: tuple[bytes, ...] = ()):
        """
        Initialize a class instance.

        Args:
            unfreeze: If not 'None', SFTP subsystem requests wait for this event, like a frozen
                      host.
            exec_cmds: The list to append the commands of the exec requests to.
            exec_chans: The list to append the channels of the exec requests to.
            exit_signal: Same as in 'FakeSSHServer.__init__()'.
            hang_cmds: Same as in 'FakeSSHServer.__init__()'.
            intsh: Same as in 'FakeSSHServer.__init__()'.
            exec_output: Same as in 'FakeSSHServer.__init__()'.
            intsh_output: Same as in 'FakeSSHServer.__init__()'.
        """

        self._unfreeze = unfreeze
        self._exec_cmds = exec_cmds
        self._exec_chans = exec_chans
        self._exit_signal = exit_signal
        self._hang_cmds = hang_cmds
        self._intsh = intsh
        self._exec_output = exec_output
        self._intsh_output = intsh_output

        # The sockets of the tunnels to the loopback interface, by channel ID.
        self.tunnel_socks: dict[int, socket.socket] = {}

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

    def check_channel_direct_tcpip_request(self,
                                           chanid: int,
                                           origin: tuple[str, int],
                                           destination: tuple[str, int]) -> int:
        """Allow tunnels to ports of the loopback interface, like a jump host."""

        host, port = destination
        if host != "127.0.0.1":
            return common.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        try:
            sock = socket.create_connection((host, port), timeout=10)
        except OSError:
            return common.OPEN_FAILED_CONNECT_FAILED

        sock.settimeout(None)
        self.tunnel_socks[chanid] = sock
        return common.OPEN_SUCCEEDED

    @staticmethod
    def _send_exit_signal(channel: paramiko.Channel, signame: str):
        """
        Send the 'exit-signal' request, which tells the client that a signal killed the command.

        Args:
            channel: The channel of the command.
            signame: The signal name without the "SIG" prefix, for example "KILL".

        Notes:
            - Paramiko has no method for sending 'exit-signal', so build the request the same way
              as 'paramiko.Channel.send_exit_status()' does. This relies on paramiko internals:
              the 'cMSG_CHANNEL_REQUEST' constant of 'paramiko.common', and the
              '_send_user_message()' method of 'paramiko.Transport'.
        """

        msg = paramiko.Message()
        msg.add_byte(common.cMSG_CHANNEL_REQUEST)
        msg.add_int(channel.remote_chanid)
        msg.add_string("exit-signal")
        # The "want reply" flag.
        msg.add_boolean(False)
        msg.add_string(signame)
        # The "core dumped" flag, the error message, and the language tag.
        msg.add_boolean(False)
        msg.add_string("")
        msg.add_string("")
        send_user_message = getattr(channel.transport, "_send_user_message")  # noqa: B009
        send_user_message(msg)

    def _run_intsh(self, channel: paramiko.Channel) -> None:
        """
        Fake an interactive shell. If 'intsh_output' is empty, print a fake PID for every command
        line and never finish the commands. Otherwise, finish every command: send the fake PID
        line, the 'intsh_output' stdout data and the stdout marker in one chunk, and the
        'intsh_output' stderr data and the stderr marker in another.

        Args:
            channel: The channel of the interactive shell.
        """

        buf = b""
        try:
            while True:
                data = channel.recv(65536)
                if not data:
                    return

                if not self._intsh_output:
                    for _ in range(data.count(b"\n")):
                        channel.sendall(b"1\n")
                    continue

                # A command may span several lines, it ends with the line printing the markers.
                buf += data
                while True:
                    matches = list(_MARKER_PRINTF_REGEX.finditer(buf))
                    if len(matches) < 2:
                        break
                    end = buf.find(b"\n", matches[1].end())
                    if end < 0:
                        break
                    buf = buf[end + 1:]

                    stdout, stderr = self._intsh_output
                    marker = matches[0].group(2)
                    fake_exitcode = matches[1].group(1)
                    channel.sendall(b"1\n" + stdout + marker + b", 0 ---")
                    channel.sendall_stderr(stderr + marker + b", " + fake_exitcode + b" ---")
        except (OSError, EOFError):
            return

    def check_channel_exec_request(self, channel: paramiko.Channel, command: bytes) -> bool:
        """
        Fake running a command: print a fake PID and the 'exec_output' data, and exit with code 1.
        If 'exit_signal' was given, report that the signal killed the command instead. The first
        'hang_cmds' commands print only the fake PID and never exit.

        Notes:
            - Send the output, the exit status, and EOF before accepting the request, but do not
              close the channel. The client buffers them until it gets the reply. If the channel
              closed before the reply, the client would fail the request.
            - With 'exit_signal', close the channel shortly after accepting the request, like an
              SSH server closes the channel after a signal kills the command. Paramiko clients
              without 'exit-signal' support learn that the command ended only when the channel
              closes.
        """

        self._exec_cmds.append(command.decode())
        self._exec_chans.append(channel)
        channel.sendall(b"1\n")

        if self._intsh and command.endswith(b"'sh -s'"):
            thread = threading.Thread(target=self._run_intsh, args=(channel,), daemon=True)
            thread.start()
            return True

        if len(self._exec_cmds) <= self._hang_cmds:
            return True

        stdout, stderr = self._exec_output
        if stdout:
            channel.sendall(stdout)
        if stderr:
            channel.sendall_stderr(stderr)

        if self._exit_signal:
            self._send_exit_signal(channel, self._exit_signal)
            timer = threading.Timer(0.2, channel.close)
            timer.daemon = True
            timer.start()
        else:
            channel.send_exit_status(1)

        channel.shutdown_write()
        return True

    def check_channel_subsystem_request(self, channel: paramiko.Channel, name: str) -> bool:
        """Start the SFTP subsystem."""

        if self._unfreeze:
            self._unfreeze.wait()
        return super().check_channel_subsystem_request(channel, name)

class FakeSSHServer(ClassHelpers.SimpleCloseContext):
    """A fake SSH server with the test SFTP server, which runs in the test process."""

    def __init__(self,
                 freeze_subsystem: bool = False,
                 exit_signal: str = "",
                 hang_cmds: int = 0,
                 intsh: bool = False,
                 exec_output: tuple[bytes, bytes] = _EXEC_OUTPUT,
                 intsh_output: tuple[bytes, ...] = ()):
        """
        Initialize a class instance and start the server on a free port of the loopback interface.

        Args:
            freeze_subsystem: If True, SFTP subsystem requests freeze.
            exit_signal: If not empty, report that this signal killed every command, instead of
                         exit code 1. The signal name has no "SIG" prefix, for example "KILL".
            hang_cmds: The number of first commands that hang, never sending an exit status.
            intsh: If True, run the 'sh -s' command as a fake interactive shell, which prints a
                   fake PID for every command and never finishes the commands, unless
                   'intsh_output' is given.
            exec_output: The stdout and stderr data every command prints after the fake PID. By
                         default, an error message on stderr.
            intsh_output: If not empty, the stdout and stderr data the fake interactive shell
                          prints for every command, then it finishes the command with exit code 0.
        """

        # The event that ends all freezes.
        self.unfreeze = threading.Event()
        # The commands of the exec requests, in the order the server got them.
        self.exec_cmds: list[str] = []
        # The channels of the exec requests, in the same order.
        self.exec_chans: list[paramiko.Channel] = []

        self._freeze_subsystem = freeze_subsystem
        self._exit_signal = exit_signal
        self._hang_cmds = hang_cmds
        self._intsh = intsh
        self._exec_output = exec_output
        self._intsh_output = intsh_output
        self._transport: paramiko.Transport | None = None
        self._key = paramiko.RSAKey.generate(2048)

        # The sockets of the tunnels the server forwards, closed when the server closes.
        self._tunnel_socks: list[socket.socket] = []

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

        for sock in self._tunnel_socks:
            with contextlib.suppress(OSError):
                sock.close()

    def drop_connection(self):
        """Close the SSH connection of the client, like a host that went down."""

        assert self._transport is not None, "No client connected to the fake SSH server"
        self._transport.close()

    @staticmethod
    def _pump(src: socket.socket | paramiko.Channel, dst: socket.socket | paramiko.Channel):
        """
        Forward data from 'src' to 'dst' until 'src' closes, then close both.

        Args:
            src: The socket or channel to read from.
            dst: The socket or channel to write to.
        """

        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except (OSError, EOFError):
            pass

        for obj in (src, dst):
            with contextlib.suppress(OSError, EOFError):
                obj.close()

    def _start_tunnel(self, chan: paramiko.Channel, sock: socket.socket):
        """
        Forward data between a tunnel channel and its socket.

        Args:
            chan: The 'direct-tcpip' channel.
            sock: The socket connected to the tunnel destination.
        """

        self._tunnel_socks.append(sock)
        for src, dst in ((chan, sock), (sock, chan)):
            thread = threading.Thread(target=self._pump, args=(src, dst), daemon=True)
            thread.start()

    def _serve(self):
        """Accept one connection and serve it."""

        sock, _ = self._listener.accept()

        transport = paramiko.Transport(sock)

        # The server runs in the test process, so keep its log messages apart from the client ones.
        transport.set_log_channel(SERVER_LOG_CHANNEL)
        transport.add_server_key(self._key)
        transport.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTPInterface,
                                        self.unfreeze)
        self._transport = transport

        unfreeze = self.unfreeze if self._freeze_subsystem else None
        server = _ServerInterface(unfreeze, self.exec_cmds, self.exec_chans,
                                  exit_signal=self._exit_signal, hang_cmds=self._hang_cmds,
                                  intsh=self._intsh, exec_output=self._exec_output,
                                  intsh_output=self._intsh_output)
        try:
            transport.start_server(server=server)
        except (paramiko.SSHException, EOFError, OSError):
            # The client disconnected during the SSH handshake, like a client interrupted by a
            # Ctrl-C.
            return

        # Keep the accepted channels, because paramiko references channels weakly, and the garbage
        # collector would close a channel that nothing else references.
        chans: list[paramiko.Channel] = []
        while transport.is_active():
            chan = transport.accept(timeout=0.5)
            if not chan:
                continue

            chans.append(chan)

            chanid = chan.get_id()
            if chanid in server.tunnel_socks:
                sock = server.tunnel_socks.pop(chanid)
                self._start_tunnel(chan, sock)

def get_ssh_pman(server: FakeSSHServer,
                 tmp_path: Path,
                 hostmsg: str = "",
                 port: int = -1,
                 jump_pman: SSHProcessManager.SSHProcessManager | None = None,
                 connection_timeout: float = 4) -> SSHProcessManager.SSHProcessManager:
    """
    Connect to the fake SSH server with a 1 second default timeout.

    Args:
        server: The fake SSH server.
        tmp_path: The temporary directory for the private key file.
        hostmsg: Same as in 'SSHProcessManager.SSHProcessManager()'.
        port: The port to connect to, for example the port of a 'TCPRelay' to the server. Defaults
              to the port of 'server'.
        jump_pman: Same as in 'SSHProcessManager.SSHProcessManager()'.
        connection_timeout: Same as in 'SSHProcessManager.SSHProcessManager()'. Defaults to 4
                            seconds, because the SSH handshake may take over 1 second.

    Returns:
        The SSH process manager.
    """

    # Provide a private key, so that the process manager does not look up the user keys. The
    # server rejects the key and accepts the password.
    keypath = tmp_path / "id_rsa"
    paramiko.RSAKey.generate(2048).write_private_key_file(str(keypath))
    keypath.chmod(0o600)

    if port <= 0:
        port = server.port

    return SSHProcessManager.SSHProcessManager("127.0.0.1", port=port, username="test",
                                               password="test", privkeypath=keypath,
                                               connection_timeout=connection_timeout,
                                               jump_pman=jump_pman, default_timeout=1,
                                               hostmsg=hostmsg)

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

def fail_sends(pman: SSHProcessManager.SSHProcessManager):
    """
    Make the socket sends of the SSH connection of 'pman' fail like on a reset connection.

    Args:
        pman: The SSH process manager connected to the fake SSH server.

    Notes:
        - Receiving keeps working, and paramiko still considers the connection active, as right
          after the connection is lost.
    """

    transport = pman.ssh.get_transport()
    assert transport is not None

    # This relies on paramiko internals: the 'packetizer' attribute of 'paramiko.Transport', the
    # private attribute of the packetizer that keeps the socket of the transport, and the
    # packetizer sending through the 'send()' method of the socket.
    packetizer = transport.packetizer
    sock = getattr(packetizer, "_Packetizer__socket")  # noqa: B009
    setattr(packetizer, "_Packetizer__socket", _SendFailingSocket(sock))  # noqa: B010
