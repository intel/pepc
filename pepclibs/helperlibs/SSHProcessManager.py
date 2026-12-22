# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide API for executing commands and managing files and processes on a remote host via SSH.
Implement the 'ProcessManagerBase' API, with the idea of having a unified API for executing commands
locally and remotely.

SECURITY NOTICE: this module and any part of it should only be used for debugging and development
purposes. No security audit had been done. Not for production use.

The module relies on the following paramiko internals, which are not public API and may change in
a new paramiko version. Each use is marked with the words "relies on paramiko internals".
    - The 'Transport._channel_handler_table' attribute, its message number keys, and the call
      signature of its handlers, to handle the 'exit-signal' requests of one connection.
    - The 'Message.packet' attribute, to save and restore the read position of a channel request
      message.
    - The 'Channel.exit_status' and 'Channel.status_event' attributes, to set and to wait for the
      exit status of a process.
    - The 'EOFError' that operations raise on a lost connection before 'Transport.is_active()'
      returns 'False', and its arguments, to detect a lost connection early and to tell it from the
      SFTP end of file status.
    - The 'SFTPFile._read()' method, which the paramiko read methods call and whose 'EOFError'
      they take for the end of file, to report a send failure on reading as a lost connection.
    - A pending channel request failing when the channel is closed, and paramiko waiting for the
      reply without a timeout, to add a timeout to channel requests.
    - Paramiko closing the channels of a lost connection before 'Transport.is_active()' returns
      'False', to tell a lost connection from a channel that the server closed.

Public classes overview.

    - 'SSHProcess' - a process created by 'SSHProcessManager'.
    - 'SSHFObj' - a file object of a remote file, opened via SFTP by 'SSHProcessManager'.
    - 'SSHProcessManager' - the process manager for a remote host, using SSH.
"""

from __future__ import annotations

import contextlib
import functools
import glob
import logging
import os
import random
import re
import shlex
import signal
import socket
import stat
import threading
import time
import typing
from pathlib import Path
from typing import AnyStr

try:
    import paramiko
except ImportError:
    from pepclibs.helperlibs import DummyParamiko as paramiko  # type: ignore[no-redef]
from pepclibs.helperlibs import (
    ClassHelpers,
    DummyParamiko,
    Logging,
    Trivial,
    _ProcessManagerBase,
    _ProcessManagerFObjBase,
)
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorConnect,
    ErrorExists,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorTimeOut,
)

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Sequence
    from typing import IO, Any, Final, cast

    from pepclibs.helperlibs._ProcessManagerTypes import (
        LsdirSortbyType,
        LsdirTypedDict,
        ProcWaitResultType,
    )

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# Paramiko is a bit too noisy, lower its log level.
logging.getLogger("paramiko").setLevel(logging.WARNING)

_FAKE_EXIT_CODE: Final = 69696969

# The number of the SSH channel request message, from RFC 4254.
_MSG_CHANNEL_REQUEST: Final = 98

# How long to wait for paramiko to finish closing a lost SSH connection, in seconds.
_CONN_LOST_WAIT: Final = 1

def _handle_chan_request(orig_handler: Callable[[paramiko.Channel, paramiko.Message], None],
                         chan: paramiko.Channel,
                         msg: paramiko.Message) -> None:
    """
    Handle an SSH channel request message from the server, adding support for the 'exit-signal'
    request, which paramiko ignores.

    When a signal kills a remote process, the SSH server sends the 'exit-signal' request instead
    of the 'exit-status' request. Paramiko ignores 'exit-signal', so the exit status of the process
    stays -1. The signal number is lost, and the exit status is the same as when the connection is
    lost. Set the exit status to the negative signal number instead, like 'subprocess.Popen' does.
    Pass the other requests to 'orig_handler'.

    Args:
        orig_handler: The paramiko channel request handler.
        chan: The channel the request is for.
        msg: The request message.

    Notes:
        - The code relies on paramiko internals: the 'packet' attribute of 'paramiko.Message', and
          the 'exit_status' and 'status_event' attributes of 'paramiko.Channel'.
    """

    pos = msg.packet.tell()

    if msg.get_text() == "exit-signal":
        # Skip the "want reply" flag, the server does not want a reply to 'exit-signal'.
        msg.get_boolean()
        signame = msg.get_text()
        try:
            signum = signal.Signals[f"SIG{signame}"].value
        except KeyError:
            _LOG.debug("Unknown signal name '%s' in an SSH 'exit-signal' request", signame)
        else:
            # Same as paramiko does for the 'exit-status' request.
            chan.exit_status = -signum
            chan.status_event.set()
            return

    msg.packet.seek(pos)
    orig_handler(chan, msg)

def _is_send_eof(err: BaseException) -> bool:
    """
    Check whether an exception is the 'EOFError' that paramiko raises when a send fails on a lost
    SSH connection.

    Args:
        err: The exception to check.

    Returns:
        True if 'err' is that 'EOFError', False otherwise.

    Notes:
        - The code relies on paramiko internals: paramiko raises 'EOFError' without arguments when
          a send fails on a lost connection, and 'EOFError' with the status text for the SFTP end
          of file status. The transport may stay active for a while after the send failed.
    """

    return isinstance(err, EOFError) and not err.args

class _SFTPSendFailed(Exception):
    """A send failure on reading an SFTP file object, replacing the send 'EOFError' of paramiko."""

class _SFTPFile(paramiko.SFTPFile): # pyright: ignore[reportGeneralTypeIssues]
    """
    A paramiko SFTP file object that raises '_SFTPSendFailed' when a send fails on reading.

    Notes:
        - The code relies on paramiko internals: the paramiko read methods call '_read()' and take
          any 'EOFError' for the end of file, so they would return short data after a send failure.
    """

    def _read(self, size: int) -> bytes:
        """Read up to 'size' bytes from the remote file."""

        try:
            # pylint: disable-next=no-member
            return super()._read(size)  # type: ignore[misc]
        except EOFError as err:
            if _is_send_eof(err):
                raise _SFTPSendFailed() from err
            raise

def _is_sftp_lost(chan: paramiko.Channel, err: BaseException) -> bool:
    """
    Check whether an SFTP operation failed because the SSH connection or the SFTP session is lost.

    Args:
        chan: The channel of the SFTP session.
        err: The exception the SFTP operation raised.

    Returns:
        True if the SSH connection or the SFTP session is lost, False otherwise. False for
        exceptions that are not failures, such as 'KeyboardInterrupt'.
    """

    if not isinstance(err, Exception):
        return False
    if _is_send_eof(err) or isinstance(err, _SFTPSendFailed):
        return True
    if chan.closed:
        return True

    transport = chan.get_transport()
    return transport is None or not transport.is_active()

def _get_sftp_lost_msg(err: BaseException) -> str:
    """
    Return the message about a lost SSH connection or SFTP session.

    Args:
        err: The exception the SFTP operation raised.

    Returns:
        The message, followed by the message of 'err' if it is not empty.
    """

    msg = "Lost the SSH connection or the SFTP session"
    if str(err):
        msg += f":\n{Error(str(err)).indent(2)}"
    return msg

class SSHProcess(_ProcessManagerBase.ProcessBase):
    """
    A remote process created and managed by 'SSHProcessManager'.

    Refer to '_ProcessManagerBase.ProcessBase' docstring for public methods overview.

    Notes about 'intsh' argument in the "run" methods.
        * There are two ways run commands remotely over SSH: in a new paramiko SSH session, and in
          the existing interactive shell session.
        * Running in a new SSH session is straight-forward, but takes time to establish a new SSH
          session.
        * Running in the interactive shell is faster, because it does not require establishing a new
          SSH session. But the implementation is more complicated.
        * The interactive shell implementation:
            - Run 'sh -s' process run in a new paramiko session.
            - Run commands in this shell. One command can run at a time. This means that one cannot
              run an asynchronous command ('run_async()') in the interactive shell and then run
              another command in the same interactive shell.
            - No need to create a new SSH session between the commands
            - The complication with this method is to detect when command has finished.
            - This is solved by making each command print a unique random hash to 'stdout' when it
              finishes.
            - The exit code comes from the shell '$?' variable, which is typically 128 plus the
              signal number for a command killed by a signal. The shell does not tell such a
              command from a command that exited with the same code, so the exit code is not
              converted to the negative signal number.
    """

    def __init__(self,
                 pman: SSHProcessManager,
                 pobj: paramiko.Channel,
                 cmd: str,
                 real_cmd: str,
                 streams: tuple[paramiko.ChannelFile,
                                Callable[[int], bytes],
                                Callable[[int], bytes]]):
        """Refer to 'ProcessBase.__init__()'."""

        super().__init__(pman, pobj, cmd, real_cmd, streams)

        self.pman: SSHProcessManager
        self.pobj: paramiko.Channel
        self._stdin: paramiko.ChannelFile
        self._streams: list[Callable[[int], bytes]]

        # The SSH transport of the channel, the SSH connection the process runs over.
        self._transport = pobj.get_transport()

        # The below attributes are used when the process runs in an interactive shell.
        #
        # The marker indicating that the command has finished.
        self._marker = ""

        # The regular expression the last line of the command output should match.
        self._marker_regex = re.compile("")

        # The incomplete last line of stdout/stderr: text after the last newline. Never contains a
        # newline character. The marker always occupies a single line, so it can only appear here.
        # Prior complete lines were already checked and flushed.
        self._ll = ["", ""]

        # Whether the process was started with a 'sudo' prefix.
        self.sudo = False

        self._read_pid()

    def _reinit_marker(self):
        """
        Reinitialize the marker that indicates the completion of a command in the interactive shell.
        """

        # Generate a random string which will be used as the marker, which indicates that the
        # interactive shell command has finished.
        randbits = random.getrandbits(256)
        self._marker = f"--- {randbits:064x}"
        self._marker_regex = re.compile(rf"^{self._marker}, \d+ ---$")

    def _reinit(self, cmd: str, real_cmd: str):
        """Refer to 'ProcessBase._reinit()'."""

        super()._reinit(cmd, real_cmd)

        self._ll = ["", ""]
        self._lines_cnt = [0, 0]

        self._read_pid()

    def close(self):
        """Free allocated resources."""

        self._dbg("SSHProcess.close()")

        if self._marker:
            # Intsh process: do not call 'super().close()', the channel belongs to the interactive
            # shell.
            # pylint: disable=protected-access
            if self is not self.pman._intsh:
                # The interactive shell is closed already.
                return

            if self.exitcode is None:
                # The rest of the command output and the marker would be read as the output of the
                # next interactive shell command, so close the shell instead of reusing it.
                self.pman._drop_intsh()
            else:
                self.pman._mark_intsh_idle(command=self.cmd)
        else:
            super().close()

    def _is_connected(self) -> bool:
        """Return 'True' if the SSH connection of the process is active, 'False' otherwise."""

        return self._transport is not None and self._transport.is_active()

    def _is_conn_lost_on_close(self) -> bool:
        """
        Check whether the SSH connection of the process is lost. Use it when the channel of the
        process closed before the command finished.

        Returns:
            True if the SSH connection is lost, False otherwise.

        Notes:
            - The code relies on paramiko internals: on a lost connection, paramiko closes the
              channels first, then marks the transport inactive. If the transport is still active,
              wait up to '_CONN_LOST_WAIT' seconds for its thread to exit.
        """

        if self._transport is None:
            return True

        if self._transport.is_active():
            self._transport.join(timeout=_CONN_LOST_WAIT)
        return not self._transport.is_active()

    def _kill(self):
        """
        Refer to 'ProcessBase._kill()'.

        Notes:
            - Do nothing if the SSH connection of the process is not active. The process dies with
              the connection, and the kernel may already have given its PID to another process.
        """

        if not self._is_connected():
            self._dbg("SSHProcess._kill(): The SSH connection is not active, not killing PID %d",
                      self.pid)
            return

        if self._marker:
            # Intsh process: kill only the command PID, not the interactive shell.
            cmd = f"kill -9 {self.pid}"
        else:
            # Non-intsh process: kill the entire process group.
            cmd = f"pkill -9 -g $(ps -o pgid= -p {self.pid})"

        self._dbg("SSHProcess._kill(): %s", cmd)
        self._run_kill_cmd(cmd, su=self.sudo)

    def _check_stdin_supported(self):
        """
        Check that the process has its own standard input.

        Raises:
            ErrorNotSupported: The process is an interactive shell command. Its standard input is
                               the input of the interactive shell, which reads the commands from
                               it.
        """

        if self._marker:
            raise ErrorNotSupported(f"No standard input stream for the following interactive "
                                    f"shell command{self.hostmsg}:\n  {self.cmd}")

    def _get_stdin_error(self, action: str, err: Exception) -> Error:
        """
        Refer to 'ProcessBase._get_stdin_error()'. Return an 'ErrorConnect' object if the SSH
        connection is lost.
        """

        if not _is_send_eof(err) and not (self.pobj.closed and self._is_conn_lost_on_close()):
            return super()._get_stdin_error(action, err)

        errmsg = f"Lost SSH connection{self.hostmsg}, cannot {action} the standard input of the " \
                 f"following command:\n  {self.cmd}"
        if str(err):
            errmsg += f"\nThe error is:\n{Error(str(err)).indent(2)}"
        return ErrorConnect(errmsg)

    def write_stdin(self, data: bytes):
        """
        Refer to 'ProcessBase.write_stdin()'. Raise 'ErrorNotSupported' for an interactive shell
        command.
        """

        self._check_stdin_supported()
        super().write_stdin(data)

    def close_stdin(self):
        """
        Refer to 'ProcessBase.close_stdin()'. Raise 'ErrorNotSupported' for an interactive shell
        command.
        """

        self._check_stdin_supported()
        super().close_stdin()

    def _fetch_stream_data(self, streamid: int, size: int) -> bytes:
        """Fetch up to 'size' bytes from stdout or stderr of the process."""

        try:
            return self._streams[streamid](size)
        except BaseException as err:
            raise Error(str(err)) from err

    def _recv_exit_status_timeout(self, timeout: float) -> int | None:
        """
        Wait for the exit status of a remote process with a timeout.

        Args:
            timeout: Maximum time in seconds to wait for the exit status.

        Returns:
            The exit status of the remote process, -1 if the channel closed without an exit status,
            or None if the timeout expires.
        """

        chan = self.pobj
        self._dbg("SSHProcess._recv_exit_status_timeout(): Waiting for exit status, timeout %s sec",
                  timeout)

        # Wait on the 'status_event' attribute of the channel instead of polling
        # 'exit_status_ready()'. This relies on paramiko internals: the 'status_event' attribute of
        # 'paramiko.Channel'.
        if not chan.status_event.wait(timeout=timeout):
            self._dbg("SSHProcess._recv_exit_status_timeout(): Exit status not ready for %s "
                      "seconds", timeout)
            return None

        # Does not block, because 'status_event' is set.
        exitcode = chan.recv_exit_status()
        self._dbg("SSHProcess._recv_exit_status_timeout(): Exit status %d", exitcode)
        return exitcode

    def _wait_exitcode(self, timeout: float):
        """
        Wait for the exit status of the remote process and store it in 'self.exitcode'. If the
        timeout expires, the process did not exit yet, so keep 'self.exitcode' as 'None'.

        Args:
            timeout: Maximum time in seconds to wait for the exit status.

        Raises:
            ErrorConnect: The SSH connection to the remote host is lost.
        """

        self.exitcode = self._recv_exit_status_timeout(timeout)

        if self.exitcode is None:
            lost = not self._is_connected()
        elif self.exitcode == -1:
            # Exit status -1 does not come from the process, because exit codes are 0-255 and
            # 'exit(-1)' gives 255. Paramiko returns -1 when the channel closed without an exit
            # status, for example because the connection was lost.
            lost = self._is_conn_lost_on_close()
        else:
            lost = False

        if lost:
            raise ErrorConnect(f"Lost SSH connection{self.hostmsg} while running the following "
                               f"command:\n{self.cmd}")

    def _process_is_done(self) -> bool:
        """Refer to 'ProcessBase._process_is_done()'."""

        return not self._ll[0] and not self._ll[1] and super()._process_is_done()

    def _watch_for_marker(self, data: str, streamid: int) -> tuple[str, int | None]:
        """
        Check for the marker in the stdout or stderr data of the interactive shell to determine if
        process has exited.

        Args:
            data: A piece of stdout or stderr data from the process.
            streamid: The stream ID (0 for stdout, 1 for stderr) from which the data was received.

        Returns:
            A tuple ('cdata', 'exitcode').
                - 'cdata': The captured output from the stream, with the marker stripped out. If the
                           marker was not found, 'cdata' contains everything up to and including the
                           last newline. The partial last line (text after the last newline) is
                           saved in 'self._ll[streamid]' and prepended on the next call.
                - 'exitcode': The exit code extracted from the marker, or 'None' if the marker was
                              not found.
        """

        exitcode: int | None = None
        cdata: str = ""
        ll = self._ll[streamid]

        self._dbg("SSHProcess._watch_for_marker(): Starting with: streamid: %d\nll: %s\ndata:\n%s",
                  streamid, repr(ll), repr(data))

        # 'll' on entry is the incomplete last line from prior calls. Append the newly received
        # 'data' so the marker is detected even if it arrives split across two chunks (e.g. chunk
        # 1 ends with '--- <hash>' and chunk 2 starts with ', 0 ---').
        ll += data

        # The marker always ends with ' ---'. Use that as a cheap pre-check before running the
        # regex.
        if ll.endswith(" ---"):
            # 'self._marker' is the hash prefix only (e.g. '--- <hash>'). The full marker also
            # includes the exit code and the trailing ' ---' (e.g. '--- <hash>, 0 ---'). Find the
            # last occurrence of the prefix in 'll'. 'idx' is the character position within 'll'
            # where the marker starts (i.e., 'll[idx:]' is the marker, 'll[:idx]' is any output
            # on the same line that preceded it).
            idx = ll.rfind(self._marker)
            if idx >= 0 and re.match(self._marker_regex, ll[idx:]):
                # Extract the exit code. The marker format is: --- hash, <exitcode> ---
                status = ll[idx:].rsplit(", ", 1)[1].removesuffix(" ---")
                if not Trivial.is_int(status):
                    raise Error(f"The process was running{self.hostmsg} under the interactive "
                                f"shell and finished with a correct marker, but an unexpected exit "
                                f"code '{status}'.\nThe command was: {self.cmd}")
                cdata = ll[:idx]
                exitcode = int(status)
                ll = ""

        if exitcode is None:
            # No marker yet. Extract everything up to and including the last newline as captured
            # output, and restore the invariant: keep only the text after the last '\n' in 'll',
            # so 'self._ll[streamid]' remains newline-free on the next call.
            idx = ll.rfind("\n")
            if idx >= 0:
                cdata = ll[:idx + 1]
                ll = ll[idx + 1:]

        self._ll[streamid] = ll

        self._dbg("SSHProcess._watch_for_marker(): Ending with: streamid %d, exitcode %s\n"
                  "ll: %s\ncdata:\n%s", streamid, str(exitcode), repr(ll), repr(cdata))

        return (cdata, exitcode)

    def poll(self) -> int | None:
        """Refer to 'ProcessBase.poll()'."""

        if self.exitcode is not None:
            return self.exitcode

        chan = self.pobj
        if chan.exit_status_ready():
            return chan.recv_exit_status()
        return None

    def _wait_intsh(self,
                    timeout: float = 0,
                    capture_output: bool = True,
                    output_fobjs: Sequence[IO[str] | None] = (None, None),
                    lines: tuple[int, int] = (0, 0)) -> list[list[str]]:
        """
        Implement '_wait()' for the interactive shell case. Refer to 'ProcessBase._wait()'.

        Raises:
            ErrorConnect: The SSH connection to the remote host is lost.
        """

        start_time = time.monotonic()

        self._dbg("SSHProcess._wait_intsh(): Starting with(): self._ll: %s", str(self._ll))
        self._dbg_log_buffered_output("SSHProcess._wait_intsh(): Starting with")

        exitcode: list[int | None] = [None, None]

        # If both markers were already consumed by a prior 'wait()' call (e.g. '_read_pid()' called
        # 'wait()' with 'lines=(1,-1)' and drained the entire queue including the markers), the
        # process is already done. Return the buffered output immediately. Entering the loop would
        # block indefinitely on '_get_next_queue_item()'.
        if self.exitcode is not None:
            self._dbg("SSHProcess._wait_intsh(): Process already exited with status %d, "
                      "returning buffered output", self.exitcode)
            result = self._get_lines_to_return(lines)
            if self._process_is_done():
                # pylint: disable=protected-access
                self.pman._mark_intsh_idle(command=self.cmd)
            return result

        # The interactive shell ('sh -s') is started once and reused across multiple commands. Each
        # command is sent to the shell's stdin. The shell runs one command at a time.
        #
        # The challenge is detecting when a command finishes, since the shell itself keeps running.
        # The solution: each command is wrapped to print a unique marker to both stdout and stderr
        # upon completion.
        #
        # Both markers must be seen before concluding the command has finished. Seeing only the
        # stdout marker is not enough: stderr data may still be in flight. Stopping early would
        # leave the stderr marker in the stream, where the next command, running in the same
        # interactive shell on the same streams, would see it as its own output.
        #
        # Example: command "printf 'out1\nout2\n'; printf 'err1\nerr2\n' >&2"
        # Stream data in arrival order (interleaving is arbitrary):
        #   stdout: 'out1\nout2\n'
        #   stderr: 'err1\nerr2\n'
        #   stdout: '--- <hash>, 0 ---'          <- stdout marker carrying the real exit code
        #   stderr: '--- <hash>, <FAKE> ---'     <- stderr marker carrying _FAKE_EXIT_CODE
        #
        # Example iteration trace (stderr chunk arrived first):
        #   Iter 1: (1, 'err1\nerr2\n')           -> 'cdata'='err1\nerr2\n', 'exitcode[1]'=None
        #   Iter 2: (0, 'out1\nout2\n')           -> 'cdata'='out1\nout2\n', 'exitcode[0]'=None
        #   Iter 3: (0, '--- <hash>, 0 ---')      -> 'cdata'='',             'exitcode[0]'=0
        #   Iter 4: (1, '--- <hash>, <FAKE> ---') -> 'cdata'='',             'exitcode[1]'=<FAKE>
        #
        # The loop below drains the queue, watching for both markers before concluding.
        while True:
            assert self._queue is not None

            self._dbg("SSHProcess._wait_intsh(): New iteration, exitcode[0] %s, exitcode[1], %s",
                      str(exitcode[0]), str(exitcode[1]))

            # The caller might have requested only a limited number of output lines (e.g.
            # 'lines=(1,-1)', which means one stdout line and any number of stderr lines). Check if
            # enough lines were captured.
            if self._have_enough_lines(lines=lines):
                # Enough lines were captured. Return early only if no markers have been seen yet.
                # Once the first marker is observed, the process has already exited and the second
                # marker is in flight. Stopping here would leave the second marker in the stream,
                # where the next command, running in the same interactive shell on the same streams,
                # would see it as its own output.
                if exitcode[0] is None and exitcode[1] is None:
                    self._dbg("SSHProcess._wait_intsh(): Enough lines were captured, stop looping")
                    break

                self._dbg("SSHProcess._wait_intsh(): Enough lines were captured, but waiting "
                          "for the second marker")

            if exitcode[0] is not None and exitcode[1] is not None:
                # Both markers seen. The real exit code is in 'exitcode[0]' (stdout marker).
                # 'exitcode[1]' is always '_FAKE_EXIT_CODE' and is discarded.
                self.exitcode = exitcode[0]
                if self._queue.empty():
                    self._dbg("SSHProcess._wait_intsh(): Process exited with status %d",
                              self.exitcode)
                    break

                # The queue is not empty, which is an error/bug condition, because the process has
                # received both markers. Keep draining the queue, the code below will handle it.

            wait_time = self._get_wait_time(timeout, start_time)
            streamid, data = self._get_next_queue_item(timeout=wait_time)
            if streamid == -1:
                # Timeout: nothing arrived in the queue within the timeout period. 'data' is 'None'
                # in this case.
                self._dbg("SSHProcess._wait_intsh(): Nothing in the queue for %d seconds", timeout)
            elif data is None:
                # The stream was closed, meaning the interactive shell itself exited (e.g., crashed
                # or was killed) before printing the markers.
                if self._is_conn_lost_on_close():
                    raise ErrorConnect(f"Lost SSH connection{self.hostmsg} while running the "
                                       f"following command:\n{self.cmd}")
                raise Error(f"The interactive shell process{self.hostmsg} closed stream {streamid} "
                            f"while running the following command:\n{self.cmd}")
            else:
                if exitcode[streamid] is not None:
                    raise Error(f"The marker for an interactive shell process{self.hostmsg} "
                                f"stream {streamid} was already observed, but new data were "
                                f"received, the data:\n{data}")

                # Normal situation: got some output from a stream. Check it for the marker.
                # '_watch_for_marker()' returns ('cdata', 'exitcode'):
                #   - No marker:            'cdata' = captured output,  'exitcode' = None
                #   - Marker only:          'cdata' = '',               'exitcode' = <int>
                #   - Output before marker: 'cdata' = captured output,  'exitcode' = <int>
                data, exitcode[streamid] = self._watch_for_marker(data, streamid)

            if data is not None:
                self._handle_queue_item(streamid, data, capture_output=capture_output,
                                        output_fobjs=output_fobjs)
                if exitcode[streamid] is not None:
                    # The marker ends the output of the command in this stream.
                    self._flush_partial_line(streamid, capture_output, output_fobjs)

            if not timeout:
                self._dbg(f"SSHProcess._wait_intsh(): Timeout is {timeout}, exit immediately")
                break
            if time.monotonic() - start_time > timeout:
                self._dbg("SSHProcess._wait_intsh(): Stop waiting for the process: Timeout")
                break

        result = self._get_lines_to_return(lines)

        if self._process_is_done():
            # Mark the interactive shell process as vacant.
            # pylint: disable=protected-access
            self.pman._mark_intsh_idle(command=self.cmd)

        return result

    def _wait_nointsh(self,
                      timeout: float = 0,
                      capture_output: bool = True,
                      output_fobjs: Sequence[IO[str] | None] = (None, None),
                      lines: tuple[int, int] = (0, 0)) -> list[list[str]]:
        """
        Implement '_wait()' for the new SSH session case. Refer to 'ProcessBase._wait()'.

        Raises:
            ErrorConnect: The SSH connection to the remote host is lost.
        """

        start_time = time.monotonic()

        self._dbg_log_buffered_output("SSHProcess._wait_nointsh(): Starting with")

        while not self._have_enough_lines(lines=lines):
            if self.exitcode is not None:
                self._dbg("SSHProcess._wait_nointsh(): Process exited with status %d",
                          self.exitcode)
                break

            wait_time = self._get_wait_time(timeout, start_time)

            if not self._threads[0] and not self._threads[1]:
                # Both streams closed in an earlier call, before the exit status arrived.
                self._wait_exitcode(wait_time)
                break

            streamid, data = self._get_next_queue_item(timeout=wait_time)
            self._dbg("SSHProcess._wait_nointsh(): _get_next_queue_item() returned: stream %d, "
                      "data:\n%s", streamid, repr(data))
            if streamid == -1:
                self._dbg("SSHProcess._wait_nointsh(): Nothing in the queue for %d secs", timeout)
            elif data is not None:
                self._handle_queue_item(streamid, data, capture_output=capture_output,
                                        output_fobjs=output_fobjs)
            else:
                self._dbg("SSHProcess._wait_nointsh(): Stream %d closed", streamid)
                self._flush_partial_line(streamid, capture_output, output_fobjs)

                thread = self._threads[streamid]
                self._threads[streamid] = None

                assert thread is not None
                thread.join()

                if not self._threads[0] and not self._threads[1]:
                    self._dbg("SSHProcess._wait_nointsh(): Both streams closed")
                    wait_time = self._get_wait_time(timeout, start_time)
                    self._wait_exitcode(wait_time)
                    break

            if not timeout:
                self._dbg(f"SSHProcess._wait_nointsh(): Timeout is {timeout}, exit immediately")
                break
            if time.monotonic() - start_time > timeout:
                self._dbg("SSHProcess._wait_nointsh(): Stop waiting for the process: Timeout")
                break

        return self._get_lines_to_return(lines)

    def _wait(self,
              timeout: float = 0,
              capture_output: bool = True,
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              lines: tuple[int, int] = (0, 0)) -> list[list[str]]:
        """Refer to 'ProcessBase._wait()'."""

        # pylint: disable=protected-access
        if self.pman._intsh and self.pobj == self.pman._intsh.pobj:
            method = self._wait_intsh
        else:
            method = self._wait_nointsh

        return method(timeout=timeout, capture_output=capture_output, output_fobjs=output_fobjs,
                      lines=lines)

    def _read_pid(self):
        """
        Read the process ID (PID) of the executed command and store it in 'self.pid'.

        Notes:
            - The reason this method exists is that paramiko does not have a mechanism to get PID.
              So this is a workaround.
        """

        self._dbg("SSHProcess._read_pid(): Reading PID for the following command: %s", self.cmd)

        stdout, stderr, _ = self.wait(timeout=32, lines=(1, -1), join=False)

        msg = f"\nThe command{self.hostmsg} was:\n{self.cmd}" \
              f"\nThe actual (real) command was:\n{self.real_cmd}"

        if len(stdout) != 1:
            raise Error(f"Expected only one line with PID in stdout, got {len(stdout)} lines "
                        f"instead.{msg}")
        if stderr:
            raise Error(f"Expected only one line with PID in stdout and no lines in stderr, got "
                        f"{len(stderr)} lines in stderr instead.{msg}")

        pid = stdout[0].strip()

        # The 'PID' line does not belong to the process output, it was printed by the shell. So
        # decrement the lines counter.
        self._lines_cnt[0] -= 1

        # The process output read together with the PID line was not written to the output file
        # objects, which the user passes only to the next 'wait()' call.
        self._unechoed = [list(self._output[0]), list(self._output[1])]

        if len(pid) > 128:
            raise Error(f"Received too long and probably bogus PID: {pid}{msg}")
        if not Trivial.is_int(pid):
            raise Error(f"Received a bogus non-integer PID: {pid}{msg}")

        self._dbg("SSHProcess._read_pid(): PID is %s for the following command: %s", pid, self.cmd)
        self.pid = int(pid)

# pylint: disable-next=inherit-non-class
class SSHFObj(_ProcessManagerFObjBase.ProcessManagerFObjBase[AnyStr]):
    """
    A file object of a remote file, opened via SFTP by 'SSHProcessManager'.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.

    Notes:
        - Every method waits for the remote host at most for the default timeout of the process
          manager, and raises 'ErrorTimeOut' after that.
        - Every method raises 'ErrorConnect' when the SSH connection or the SFTP session is lost.
        - Paramiko SFTP file objects are binary. In text mode, 'read()' decodes and 'write()'
          encodes the data as UTF-8. Paramiko 'readline()' decodes the lines itself.
    """

    def __init__(self,
                 fobj: paramiko.SFTPFile | IO[bytes],
                 path: str,
                 mode: str,
                 hostmsg: str,
                 sftp: paramiko.SFTPClient | DummyParamiko.SFTPClient,
                 chan: paramiko.Channel,
                 get_timeout: Callable[[], float],
                 drop_sftp: Callable[[], None]):
        """
        Initialize a class instance.

        Args:
            fobj: The paramiko SFTP file object to wrap.
            path: Same as in 'ProcessManagerFObjBase.__init__()'.
            mode: Same as in 'ProcessManagerFObjBase.__init__()'.
            hostmsg: Same as in 'ProcessManagerFObjBase.__init__()'.
            sftp: The SFTP session of the file object.
            chan: The channel of the SFTP session of the file.
            get_timeout: A callable returning the timeout for the remote host replies, in seconds.
            drop_sftp: A callable closing the SFTP session of the file.
        """

        super().__init__(fobj, path, mode, hostmsg)

        self._sftp = sftp
        self._chan = chan
        self._get_timeout = get_timeout
        self._drop_sftp = drop_sftp

    def _is_gone(self) -> bool:
        """
        Check whether the file no longer exists, using 'lstat()' over the SFTP session.

        Returns:
            'True' if the file no longer exists, 'False' if it exists or if 'lstat()' fails for
            another reason.
        """

        try:
            self._sftp.lstat(self._path)
        except FileNotFoundError:
            return True
        except socket.timeout:
            # The remote host may reply later, and the late reply would break the SFTP session.
            self._drop_sftp()
            return False
        # pylint: disable-next=broad-except
        except Exception:
            return False
        return False

    def _translate_error(self, err: Exception, method: str) -> Error:
        """
        Translate an exception raised by the underlying file object into an 'Error' exception.

        Args:
            err: The exception raised by the underlying file object.
            method: The name of the method that raised the exception.

        Returns:
            An 'ErrorTimeOut' object for a 'socket.timeout', an 'ErrorConnect' object for a lost SSH
            connection or SFTP session, otherwise the same as in the base class.
        """

        if isinstance(err, socket.timeout):
            return ErrorTimeOut(f"{self._get_err_prefix(method)}: No reply within "
                                f"{self._get_timeout():g} seconds")
        if _is_sftp_lost(self._chan, err):
            lostmsg = _get_sftp_lost_msg(err)
            return ErrorConnect(f"{self._get_err_prefix(method)}: {lostmsg}")
        return super()._translate_error(err, method)

    def _call(self, method: str, func: Callable[..., Any], *args: Any) -> Any:
        """
        Call a method of the underlying file object with a timeout and translate its exceptions.

        Args:
            method: Same as in 'ProcessManagerFObjBase._call()'.
            func: Same as in 'ProcessManagerFObjBase._call()'.
            *args: Same as in 'ProcessManagerFObjBase._call()'.

        Returns:
            The value 'func' returns.

        Raises:
            ErrorTimeOut: The remote host did not reply in time.
            ErrorConnect: The SSH connection or the SFTP session is lost.
        """

        self._chan.settimeout(self._get_timeout())
        try:
            return super()._call(method, func, *args)
        except ErrorTimeOut:
            # The remote host may reply later, and the late reply would break the SFTP session.
            self._drop_sftp()
            raise
        except ErrorConnect:
            # The SFTP session does not work anymore.
            self._drop_sftp()
            raise

    def read(self, size: int = -1) -> AnyStr:
        """Read and return up to 'size' bytes, or until the end of the file."""

        data = self._call("read", self._fobj.read, size)
        if "b" in self.mode:
            return data

        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as err:
            msg = Error(str(err)).indent(2)
            errmsg = self._get_err_prefix("read")
            raise Error(f"{errmsg}: Failed to decode data after reading:\n{msg}") from err

    def readlines(self, hint: int = -1) -> list[AnyStr]:
        """Read and return the lines, stop after 'hint' bytes."""

        # Paramiko stops after the first line for a negative hint, and it takes 'None' for no limit.
        sizehint = hint if hint > 0 else None
        return self._call("readlines", self._fobj.readlines, sizehint)

    def write(self, data: AnyStr) -> int:
        """Write 'data' and return the number of bytes or characters written."""

        if "b" not in self.mode:
            if not isinstance(data, str):
                errmsg = self._get_err_prefix("write")
                raise Error(f"{errmsg}: The data to write must be a string, but not "
                            f"{type(data).__name__}")

            try:
                bdata = data.encode("utf-8")
            except UnicodeEncodeError as err:
                msg = Error(str(err)).indent(2)
                errmsg = self._get_err_prefix("write")
                raise Error(f"{errmsg}:\nFailed to encode data before writing:\n{msg}") from err

            self._call("write", self._fobj.write, bdata)
        else:
            self._call("write", self._fobj.write, data)

        # Paramiko 'write()' returns 'None'. It writes all the data or raises an exception.
        return len(data)

    def seek(self, offset: int, whence: int = 0) -> int:
        """Change the file position to 'offset', relative to 'whence', and return the position."""

        # Paramiko 'seek()' returns 'None'.
        self._call("seek", self._fobj.seek, offset, whence)
        return self.tell()

    def truncate(self, size: int | None = None) -> int:
        """Truncate the file to at most 'size' bytes, the current position by default."""

        # Paramiko 'truncate()' requires the size and returns 'None'. With 'None', it silently
        # leaves the file unchanged.
        if size is None:
            size = self.tell()

        # Paramiko 'truncate()' does not flush the buffered data, which could extend the file after
        # truncating it.
        self.flush()
        self._call("truncate", self._fobj.truncate, size)
        return size

class SSHProcessManager(_ProcessManagerBase.ProcessManagerBase):
    """
    Provide API for executing commands and managing files and processes on a remote host via SSH.
    Implement the 'ProcessManagerBase' API, with the idea of having a unified API for executing
    commands locally and remotely.

    Refer to '_ProcessManagerBase.ProcessManagerBase' docstring for public methods overview. In
    addition to the base class methods, provide the following public methods.

    - 'is_connected()' - check whether the SSH connection is active.
    - 'reconnect()' - drop the SSH connection and connect to the same host over a new route.
    - 'get_ssh_opts()' - return the options for the 'ssh' tool, quoted for use in a shell command.

    Attributes:
        hostmsg: The text appended to messages to name the host, starting with a space, for
                 example " on host node1".
    """

    def __init__(self,
                 hostname: str,
                 ipaddr: str = "",
                 port: int = -1,
                 username: str = "",
                 password: str | None = None,
                 privkeypath: str | Path = "",
                 connection_timeout: float = -1,
                 keepalive: int = -1,
                 jump_pman: SSHProcessManager | None = None,
                 default_timeout: float = _ProcessManagerBase.TIMEOUT,
                 hostmsg: str = ""):
        """
        Initialize a class instance and establish SSH connection to a remote host.

        Args:
            hostname: The name of the host to connect to.
            ipaddr: IP address of the host. If provided, it is used instead of 'hostname' for
                    establishing the TCP connection. 'hostname' is still used for looking up SSH
                    config file options ('User', 'IdentityFile', etc.) and for logging.
            port: The port number to connect to. Defaults to 22.
            username: Username for authentication. By default, try to search for the user name in
                      SSH configuration files, in case it is defined for 'hostname' in a "Host"
                      section. If not found, use the current user name from the 'USER' environment
                      variable. If 'USER' is not set, use the current user name from the system.
            password: Password for the specified username. Defaults to None (no password).
            privkeypath: Optional path to the private key for authentication. If no private key path
                         is provided, the method attempts to locate all configured paths from SSH
                         configuration files.
            connection_timeout: The timeout for establishing the SSH connection in seconds. Defaults
                                to 60 seconds.
            keepalive: Interval in seconds between SSH keepalive messages, 0 disables them. By
                       default, use 'ServerAliveInterval' from SSH configuration files if it is
                       defined for 'hostname', otherwise do not send keepalive messages.
            jump_pman: An SSH process manager for the jump host to connect through. If provided,
                       the connection to the host is established from the jump host.
            default_timeout: The initial default timeout, refer to
                             'ProcessManagerBase.set_default_timeout()'.
            hostmsg: The text appended to messages to name the host. Must start with a space, for
                     example " in guest td0 on host node1". Defaults to " on host <hostname>",
                     with " via <jump host name>" appended if 'jump_pman' is provided.

        Raises:
            ErrorBadFormat: 'default_timeout' is not a positive number.
            ErrorConnect: The SSH connection cannot be established (e.g., authentication fails or
                          the 'paramiko' module is not available).

        Notes:
            - With 'jump_pman', SSH config files are looked up the same way as without it, but the
              jump host resolves the resulting host name, not the local host. This matches the
              'ssh -J' behavior.
            - The caller owns 'jump_pman' and must keep it open while this object is in use.
              'close()' does not close 'jump_pman'.
            - Host keys are not verified, neither for the SSH connection nor for local 'ssh',
              'scp', and 'rsync' commands.
        """

        super().__init__(default_timeout=default_timeout)

        self.is_remote = True
        self.hostname = hostname
        self.ipaddr = ipaddr
        if hostmsg:
            self.hostmsg = hostmsg
        else:
            self.hostmsg = f" on host {hostname}"
            if jump_pman:
                self.hostmsg += f" via {jump_pman.hostname}"

        if paramiko is DummyParamiko:
            raise ErrorConnect(f"Cannot connect to the SSH server{self.hostmsg}: The 'paramiko' "
                               f"Python module is not available")

        self._jump_pman = jump_pman
        self._jump_chan: paramiko.Channel | None = None

        if connection_timeout <= 0:
            connection_timeout = 60
        self.connection_timeout = float(connection_timeout)

        if port <= 0:
            port = 22
        self.port = port

        if not username:
            username = self._get_ssh_cfg_host_opt(hostname, "User")
            if not username:
                username = os.getenv("USER") or Trivial.get_username()
        self.username = username

        if keepalive < 0:
            keepalive = 0
            cfg_keepalive = self._get_ssh_cfg_host_opt(hostname, "ServerAliveInterval")
            if Trivial.is_int(cfg_keepalive):
                keepalive = Trivial.str_to_int(cfg_keepalive)

        # The interval in seconds between SSH keepalive messages, 0 if they are disabled.
        self._keepalive = keepalive

        self.password = password
        self.privkeypaths: list[str] = [str(privkeypath)] if privkeypath else []

        # The command to use for figuring out full paths in the 'which()' method.
        self._which_cmd: str | None = None

        self._sftp: paramiko.SFTPClient | DummyParamiko.SFTPClient | None = None
        # The channel of the '_sftp' SFTP session.
        self._sftp_chan: paramiko.Channel | None = None

        # Whether the local 'scp' supports the '-s' option ('None' if not checked yet).
        self._scp_has_sftp: bool | None = None

        # The interactive shell session.
        self._intsh: SSHProcess | None = None

        # True while a command is running in the interactive shell, False when the shell is idle.
        # Protected by '_intsh_lock': callers must hold the lock when reading or writing this flag.
        # The lock is released immediately after the flag is updated, so it is never held during
        # the actual command execution.
        self._intsh_busy = False

        # A short-lived mutex protecting '_intsh_busy'. It is held only for the brief moment of
        # reading and writing the flag, never for the duration of a running command.
        self._intsh_lock = threading.Lock()

        # The host name or IP address the connection is opened to, see '_connect()'.
        self._connhost = ""
        # The text appended to connection messages to name '_connhost', empty if it is 'hostname'.
        self._connhostmsg = ""
        self._set_connhost()

        if not self.privkeypaths:
            try:
                self.privkeypaths = self._lookup_privkeys(hostname, self.username)
            except Exception as err: # pylint: disable=broad-except
                msg = Error(str(err)).indent(2)
                _LOG.debug(f"Private key lookup failed:\n{msg}")

        for path in self.privkeypaths:
            # Private SSH key sanity checks.
            try:
                mode = Path(path).stat().st_mode
            except OSError as err:
                msg = Error(str(err)).indent(2)
                raise Error(f"'stat()' failed for private SSH key at '{path}':\n"
                            f"{msg}") from err

            if not stat.S_ISREG(mode):
                raise Error(f"Private SSH key at '{path}' is not a regular file")

            if mode & (stat.S_IROTH | stat.S_IWOTH | stat.S_IXOTH):
                raise Error(f"Private SSH key at '{path}' permissions are too wide: "
                            f"Make sure 'others' cannot read/write/execute it")

        self._connect(self._connhost)

    def _set_connhost(self):
        """
        Set '_connhost' and '_connhostmsg' for the current host name and IP address. Use the IP
        address if there is one, otherwise the 'HostName' option of the SSH configuration files.
        """

        if self.ipaddr:
            connhost = self.ipaddr
        else:
            connhost = self._get_ssh_cfg_host_opt(self.hostname, "HostName") or self.hostname

        self._connhost = connhost
        self._connhostmsg = f" ({connhost})" if connhost != self.hostname else ""

    def _open_jump_chan(self, connhost: str) -> paramiko.Channel:
        """
        Open a jump host channel tunnelling a TCP connection to the target.

        Args:
            connhost: Same as in '_connect()'.

        Returns:
            The opened channel.

        Raises:
            ErrorConnect: The jump host connection is closed, or the channel cannot be opened (e.g.,
                          nothing listens on the target port).
        """

        assert self._jump_pman is not None

        transport = self._jump_pman.ssh.get_transport()
        if not transport or not transport.is_active():
            raise ErrorConnect(f"Cannot connect to the SSH server{self.hostmsg}"
                               f"{self._connhostmsg}: The jump host connection is closed")

        dest_addr = (connhost, self.port)
        src_addr = ("127.0.0.1", 0)

        try:
            return transport.open_channel("direct-tcpip", dest_addr=dest_addr, src_addr=src_addr,
                                          timeout=self.connection_timeout)
        except paramiko.ChannelException as err:
            raise ErrorConnect(f"Cannot open a tunnel to the SSH server{self.hostmsg}"
                               f"{self._connhostmsg}: The jump host reported: {err.text}") from err
        except BaseException as err:
            msg = Error(str(err)).indent(2)
            raise ErrorConnect(f"Cannot open a tunnel to the SSH server{self.hostmsg}"
                               f"{self._connhostmsg} with {self.connection_timeout:g} secs "
                               f"time-out:\n{msg}") from err

    def _close_jump_chan(self):
        """Close the jump host channel, if any. The jump host process manager stays open."""

        if self._jump_chan:
            with contextlib.suppress(BaseException):
                self._jump_chan.close()
            self._jump_chan = None

    def _connect(self, connhost: str):
        """
        Establish the SSH connection and configure keepalive messages.

        Args:
            connhost: The host name or IP address to open the connection to. Unlike
                      'self.hostname', 'connhost' is never an SSH config alias.

        Raises:
            ErrorConnect: The SSH connection cannot be established (e.g., authentication fails).
        """

        look_for_keys = not self.privkeypaths

        # Do not log the password, only whether there is one.
        password_set = self.password is not None
        _LOG.debug("Establishing SSH connection to '%s' (%s), port %d, username '%s', timeout "
                   "'%s', password set '%s', priv. keys '%s', look_for_keys '%s'",
                   self.hostname, self._connhost, self.port, self.username,
                   self.connection_timeout, password_set, self.privkeypaths, look_for_keys)

        if self._jump_pman:
            self._jump_chan = self._open_jump_chan(connhost)

        try:
            self.ssh = paramiko.SSHClient()
            auto_add_policy = paramiko.AutoAddPolicy()
            if not isinstance(auto_add_policy, DummyParamiko.AutoAddPolicy):
                self.ssh.set_missing_host_key_policy(auto_add_policy)

            # Paramiko accepts a list of private key paths via 'key_filename' argument. But mypy
            # does not know about this, here is a workaround.
            if self.privkeypaths:
                if typing.TYPE_CHECKING:
                    key_filename = cast(str, self.privkeypaths)
                else:
                    key_filename = self.privkeypaths
            else:
                key_filename = None

            # Paramiko requires password='' (empty string) to attempt "none" authentication.
            # If password is None, paramiko will not try "none" auth and will fail on servers
            # that use it (e.g., some lab systems with passwordless root).
            password = self.password if self.password is not None else ''
            self.ssh.connect(username=self.username, hostname=connhost, port=self.port,
                             key_filename=key_filename, timeout=self.connection_timeout,
                             password=password, allow_agent=True, look_for_keys=look_for_keys,
                             sock=self._jump_chan)
        except BaseException as err:
            # Paramiko keeps the connection open after a failed authentication, close it.
            with contextlib.suppress(BaseException):
                self.ssh.close()
            self._close_jump_chan()

            msg = Error(str(err)).indent(2)
            if isinstance(err, paramiko.AuthenticationException):
                raise ErrorConnect(f"SSH authentication as '{self.username}' failed for the SSH "
                                   f"server{self.hostmsg}{self._connhostmsg}:\n{msg}") from err

            conntype = "SSH" if self._jump_pman else "TCP"
            raise ErrorConnect(f"Cannot establish {conntype} connection to the SSH "
                               f"server{self.hostmsg}{self._connhostmsg} with "
                               f"{self.connection_timeout:g} secs time-out:\n{msg}") from err

        transport = self.ssh.get_transport()
        if transport and self._keepalive > 0:
            _LOG.debug("Setting SSH keepalive interval to %d seconds", self._keepalive)
            transport.set_keepalive(self._keepalive)

        if transport:
            # Handle the 'exit-signal' requests of this connection, but not of other paramiko
            # connections in the process. This relies on paramiko internals: the
            # '_channel_handler_table' attribute of 'paramiko.Transport', its message number keys,
            # and the call signature of its handlers.
            handlers = dict(getattr(transport, "_channel_handler_table"))  # noqa: B009
            orig_handler = handlers[_MSG_CHANNEL_REQUEST]
            handlers[_MSG_CHANNEL_REQUEST] = functools.partial(_handle_chan_request, orig_handler)
            setattr(transport, "_channel_handler_table", handlers)  # noqa: B010

    def _drop_intsh(self):
        """
        Close the interactive shell and kill the command that runs in it, if any. The next
        interactive shell command starts a new shell.
        """

        intsh = self._intsh
        if not intsh:
            return

        self._intsh = None

        # pylint: disable=protected-access
        if intsh.exitcode is None and intsh.pid != -1:
            intsh._kill()

        # Closing the channel also makes the stream fetcher threads exit.
        with contextlib.suppress(BaseException):
            intsh.pobj.close()

        self._mark_intsh_idle()

    def close(self):
        """Close the SSH connection."""

        _LOG.debug("Closing SSH connection to '%s' (%s), port %d, username '%s', priv. keys '%s'",
                   self.hostname, self._connhost, self.port, self.username, self.privkeypaths)

        self._drop_intsh()
        if self._sftp_chan:
            self._drop_sftp(self._sftp_chan)

        ClassHelpers.close(self, close_attrs=("ssh",), unref_attrs=("_jump_pman",))
        self._close_jump_chan()

        super().close()

    def is_connected(self) -> bool:
        """
        Check whether the SSH connection is active.

        Returns:
            'True' if the SSH connection is active, 'False' otherwise.

        Notes:
            - After the connection is lost, paramiko may take some time to notice it. Until then,
              the method returns 'True'.
        """

        try:
            transport = self.ssh.get_transport()
            return transport is not None and transport.is_active()
        except BaseException: # pylint: disable=broad-except
            return False

    def _check_connected(self):
        """
        Check that the SSH connection is active.

        Raises:
            ErrorConnect: The SSH connection is not active.
        """

        if not self.is_connected():
            raise ErrorConnect(f"Not connected to the SSH server{self.hostmsg}"
                               f"{self._connhostmsg}")

    def _disconnect(self):
        """
        Close the SSH connection, the interactive shell, the SFTP session, and the jump host
        channel without sending anything to the host. The jump host process manager stays open.
        """

        # Close the connection first, so that closing the rest sends nothing over it.
        with contextlib.suppress(BaseException):
            self.ssh.close()

        self._drop_intsh()
        if self._sftp_chan:
            self._drop_sftp(self._sftp_chan)
        self._close_jump_chan()

    def reconnect(self,
                  hostname: str = "",
                  ipaddr: str = "",
                  port: int = -1,
                  jump_pman: SSHProcessManager | None = None,
                  hostmsg: str = ""):
        """
        Drop the SSH connection and connect to the same host over a new route, for example after a
        virtual machine migrated to another host. The object stays the same, so the objects that
        refer to it keep working.

        Args:
            hostname: The new host name. Same as in '__init__()', but used only for looking up the
                      'HostName' SSH configuration option.
            ipaddr: The new IP address of the host.
            port: The new port number to connect to.
            jump_pman: The new SSH process manager for the jump host to connect through.
            hostmsg: The new text appended to messages to name the host.

        Raises:
            ErrorConnect: The new SSH connection cannot be established.

        Notes:
            - The host must be the same system as before, the caller is responsible for this. The
              object keeps the facts it learned about the host, such as whether the user is
              'root'. The jump host may be a different system.
            - An omitted argument keeps the current value. An IP address and a jump host cannot be
              removed. A default 'hostmsg' keeps naming the old jump host, pass 'hostmsg' to
              change it.
            - The user name, the password, the private keys, the timeouts, and the keepalive
              interval do not change. The SSH configuration files are not looked up for them
              again.
            - Dropping the old connection sends nothing over it, so the old host or jump host may
              be gone.
            - Commands started with 'run_async()' and the interactive shell command die with the
              old connection. Their 'wait()' raises 'ErrorConnect', and their 'close()' does not
              try to kill them. Processes started with 'run_detached()' survive, and their
              'DetachedProcess' objects keep working.
            - File objects that 'open()' returned before stop working.
            - If the new connection fails, the object keeps the new route values and is not
              connected. 'is_connected()' returns 'False', and the methods that use the host raise
              'ErrorConnect', except for 'get_ssh_opts()', which returns the options for the new
              route. Call 'reconnect()' to retry, or 'close()'.
            - The caller owns 'jump_pman'. The method does not close the old or the new jump host
              process manager.
            - The method is not thread-safe. The caller must not use the object in other threads
              during the call.
        """

        if hostname:
            self.hostname = hostname
        if ipaddr:
            self.ipaddr = ipaddr
        if port > 0:
            self.port = port
        if jump_pman:
            self._jump_pman = jump_pman
        if hostmsg:
            self.hostmsg = hostmsg
        self._set_connhost()

        _LOG.debug("Reconnecting to '%s' (%s), port %d", self.hostname, self._connhost, self.port)

        self._disconnect()
        self._connect(self._connhost)

    def _is_conn_lost(self, err: BaseException) -> bool:
        """
        Check whether an SSH operation failed because the SSH connection is lost.

        Args:
            err: The exception the SSH operation raised.

        Returns:
            True if the SSH connection is lost, False otherwise.

        Notes:
            - Checking only 'is_connected()' is not enough. It returns the paramiko
              'Transport.is_active()' flag, which a paramiko background thread clears only after
              it notices that the connection is closed. Until then, the flag says the connection is
              active, but operations on the connection already fail with 'EOFError'. So treat
              'EOFError' as a lost connection too. The code relies on paramiko internals: paramiko
              does not document this 'EOFError'.
        """

        return isinstance(err, EOFError) or not self.is_connected()

    def _get_ssh_cfg_host_opts(self,
                               hostalias: str,
                               optname: str,
                               cfgfiles: Sequence[str] = ()) -> Generator[str, None, None]:
        """
        Yield all values of a 'Host' block option from SSH config files.

        SSH config files (e.g. '~/.ssh/config') contain 'Host' blocks that map host aliases to
        connection parameters. Read those blocks and yield values of the requested option (e.g.
        'HostName', 'User', 'IdentityFile') for the given hostname alias. For multi-value options
        (e.g. 'IdentityFile'), yield each configured value individually.

        Args:
            hostalias: The alias to look up in SSH config 'Host' blocks (e.g. 'Host <hostalias>').
            optname: The SSH config option name to look up (e.g. 'User', 'HostName',
                     'IdentityFile'). Case-insensitive.
            cfgfiles: The SSH configuration file paths to search in. Use standard paths by default.

        Yields:
            Option values found across all SSH configuration files.

        Examples:
            Given the following SSH config snippet:

                Host myserver
                    User alice
                    IdentityFile ~/.ssh/alice_rsa
                    IdentityFile ~/.ssh/alice_ed25519

            list(_get_ssh_cfg_host_opts("myserver", "IdentityFile")) -> ["~/.ssh/alice_rsa",
                                                                          "~/.ssh/alice_ed25519"]
            list(_get_ssh_cfg_host_opts("myserver", "User"))         -> ["alice"]
            list(_get_ssh_cfg_host_opts("myserver", "Port"))         -> []
        """

        optname = optname.lower()

        _LOG.debug("Looking up SSH config option '%s' for host '%s' in files: %s",
                   optname, hostalias, cfgfiles)

        if not cfgfiles:
            cfgfiles = []
            for cfgpath in (Path("/etc/ssh/ssh_config"), Path("~/.ssh/config").expanduser()):
                if cfgpath.exists():
                    cfgfiles.append(str(cfgpath))

        for cfgfile in cfgfiles:
            try:
                config = paramiko.SSHConfig().from_path(cfgfile)
            except paramiko.ConfigParseError as err:
                errmsg = Error(str(err)).indent(2)
                _LOG.debug("Cannot parse SSH config file '%s':\n%s", cfgfile, errmsg)
                continue

            # 'lookup()' returns a dict of all options that apply to 'hostalias', e.g.:
            # {'hostname': '10.54.97.143', 'user': 'labuser', 'serveraliveinterval': '60'}
            # Option names are lowercased. Values are strings or lists (for multi-value options).
            cfg = config.lookup(hostalias)
            if optname in cfg:
                vals = cfg[optname]
                vals_list: list[str]
                if isinstance(vals, list):
                    vals_list = vals
                else:
                    vals_list = [vals]
                for val in vals_list:
                    # Paramiko's 'lookup()' always injects 'hostname' into the result dict, using
                    # the input alias as the default value. This happens even when no 'Host' block
                    # in the file matched the alias at all. As a result, '"hostname" in cfg' is
                    # always 'True', making it impossible to tell from the key alone whether an
                    # explicit 'HostName' directive was found. A real 'HostName' directive would
                    # produce a value different from the alias (e.g. '10.54.97.143'), while the
                    # paramiko default produces the alias itself (e.g. 'wcl'). Skip the latter and
                    # continue to the next file in 'cfgfiles', which may have the real directive.
                    if optname != "hostname" or val != hostalias:
                        yield val

            if "include" in cfg:
                # The include directive may contain wildcards. Expand them. Sort the resulting
                # list to have a deterministic order.
                include_cfgfiles = sorted(glob.glob(cfg["include"]))
                if include_cfgfiles:
                    yield from self._get_ssh_cfg_host_opts(hostalias, optname,
                                                           cfgfiles=include_cfgfiles)

    def _get_ssh_cfg_host_opt(self,
                              hostalias: str,
                              optname: str,
                              cfgfiles: Sequence[str] = ()) -> str:
        """Return the first value yielded by '_get_ssh_cfg_host_opts()', or an empty string."""

        for val in self._get_ssh_cfg_host_opts(hostalias, optname, cfgfiles=cfgfiles):
            return val
        return ""

    def _lookup_privkeys(self,
                         hostalias: str,
                         username: str,
                         cfgfiles: Sequence[str] = ()) -> list[str]:
        """
        Look up all private SSH keys for a given host alias and user in SSH config files.

        Args:
            hostalias: The alias to look up in SSH config 'Host' blocks (e.g. 'Host <hostalias>').
            username: The username for '%u' token expansion in 'IdentityFile' paths.
            cfgfiles: The SSH configuration files to search in. Use standard files by default.

        Returns:
            A list of private key paths. Returns an empty list if no keys are found.

        Notes:
            SSH config files support the '%u' token in 'IdentityFile' paths (e.g.
            'IdentityFile ~/.ssh/%u_rsa' expands to '~/.ssh/bob_rsa' for user 'bob'). Paramiko
            resolves '%u' by reading the 'USER' environment variable, so temporarily set 'USER' to
            'username' during the lookup to ensure correct path expansion.
        """

        saved_user = os.getenv("USER")
        try:
            os.environ["USER"] = username or saved_user or Trivial.get_username()
            privkeypaths = list(self._get_ssh_cfg_host_opts(hostalias, "IdentityFile",
                                                            cfgfiles=cfgfiles))
        finally:
            if saved_user:
                os.environ["USER"] = saved_user
            else:
                os.environ.pop("USER", None)

        return privkeypaths

    @staticmethod
    def _format_cmd(cmd: str,
                    cwd: str | Path | None = None,
                    env: dict[str, str] | None = None) -> str:
        """
        Modify the command so that it prints own PID.

        Problem: paramiko does not provide a way of getting PID of the executed command.
        Solution: start shell first, print its PID, then exec the command in the shell. The command
                  will inherit the PID of the shell.

        Args:
            cmd: The command to be executed.
            cwd: The working directory to switch to before executing the command.
            env: Environment variables to set before executing the command.

        Returns:
            Command that prints the PID before executing the original command.
        """

        prefix = SSHProcessManager._format_env_exports(env)
        prefix += r'printf "%s\n" "$$";'
        if cwd:
            prefix += f" cd {shlex.quote(str(cwd))} &&"
        return prefix + " exec sh -c " + shlex.quote(cmd)

    def _send_chan_request(self, chan: paramiko.Channel, request: Callable[[], None]):
        """
        Send a channel request, such as 'exec_command()', and wait for the reply with a timeout.

        Paramiko waits for the reply to a channel request without a timeout. Close the channel if
        the reply does not arrive within the connection timeout, which makes the request fail.

        Args:
            chan: The channel to send the request on.
            request: A callable that sends the request on 'chan' and waits for the reply.

        Raises:
            ErrorTimeOut: The reply did not arrive within the connection timeout.

        Notes:
            - The code relies on paramiko internals: paramiko does not document that closing the
              channel makes a pending request fail, or that it waits for the reply without a
              timeout.
        """

        expired = threading.Event()

        def _expire():
            """Mark the request as timed out and close the channel."""

            expired.set()
            chan.close()

        timer = threading.Timer(self.connection_timeout, _expire)
        timer.daemon = True
        timer.start()

        msg = f"No reply{self.hostmsg} within {self.connection_timeout:g} seconds"
        try:
            try:
                request()
            finally:
                timer.cancel()
                # Wait for '_expire()' if it already started, so that 'expired' is final.
                timer.join()
        except BaseException as err:
            if expired.is_set():
                raise ErrorTimeOut(msg) from err
            raise

        if expired.is_set():
            # The timer closed the channel right after the request succeeded.
            raise ErrorTimeOut(msg)

    def _run_in_new_session(self,
                            command: str,
                            cwd: str | Path | None = None,
                            env: dict[str, str] | None = None,
                            mix_output: bool = False) -> SSHProcess:
        """
        Run a command in a new SSH session.

        Args:
            command: The command to execute on the remote host.
            cwd: The working directory to set for the command.
            env: Environment variables for the process.
            mix_output: If True, combine standard output and error streams into stdout.

        Returns:
            An 'SSHProcess' object representing the process running the command.

        Raises:
            ErrorConnect: The SSH connection to the remote host is lost.
            ErrorTimeOut: The remote host did not reply to the command execution request within
                          the connection timeout.
        """

        cmd = self._format_cmd(command, cwd=cwd, env=env)

        try:
            transport = self.ssh.get_transport()
            if not transport:
                raise Error(f"SSH transport is not available{self.hostmsg}")
            chan = transport.open_session(timeout=self.connection_timeout)
        except BaseException as err:
            msg = Error(str(err)).indent(2)
            if self._is_conn_lost(err):
                raise ErrorConnect(f"Lost SSH connection{self.hostmsg}, cannot run the following "
                                   f"command:\n  {cmd}\nThe error is:\n{msg}") from err
            raise Error(f"Cannot create a new SSH session for running the following "
                        f"command{self.hostmsg}:\n  {cmd}\nThe error is:\n{msg}") from err

        try:
            self._send_chan_request(chan, lambda: chan.exec_command(cmd))
        except BaseException as err:
            msg = Error(str(err)).indent(2)
            if isinstance(err, ErrorTimeOut):
                raise ErrorTimeOut(f"Cannot execute the following command in a new SSH session"
                                   f"{self.hostmsg}:\n  {cmd}\nThe error is:\n{msg}") from err
            if self._is_conn_lost(err):
                raise ErrorConnect(f"Lost SSH connection{self.hostmsg}, cannot run the following "
                                   f"command:\n  {cmd}\nThe error is:\n{msg}") from err
            raise Error(f"Cannot execute the following command in a new SSH session"
                        f"{self.hostmsg}:\n  {cmd}\nThe error is:\n{msg}") from err

        try:
            stdin = chan.makefile_stdin("wb")
        except BaseException as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to create the stdin file object for the following "
                        f"command{self.hostmsg}:\n  {cmd}\nThe Error is:\n{msg}") from err

        if mix_output:
            try:
                chan.set_combine_stderr(True)
            except BaseException as err:
                msg = Error(str(err)).indent(2)
                raise Error(f"Failed to combine stdout and stderr for the following "
                            f"command{self.hostmsg}:\n  {cmd}\nThe Error is:\n{msg}") from err

        streams = (stdin, chan.recv, chan.recv_stderr)
        return SSHProcess(self, chan, command, cmd, streams)

    def _run_in_intsh(self,
                      command: str,
                      cwd: str | Path | None = None,
                      env: dict[str, str] | None = None,
                      mix_output: bool = False) -> SSHProcess:
        """
        Execute a command in an interactive shell session.

        Args:
            command: The command to execute in the interactive shell.
            cwd: The current working directory for the command.
            env: Environment variables to set for the command.
            mix_output: If True, combine standard output and error streams into stdout.

        Returns:
            An SSHProcess object representing the interactive shell process running the command.
        """

        if not self._intsh:
            cmd = "sh -s"
            _LOG.debug("Starting interactive shell%s: %s", self.hostmsg, cmd)
            self._intsh = self._run_in_new_session(cmd)

        proc = self._intsh
        cmd = self._format_cmd(command, cwd=cwd, env=env)

        if mix_output:
            cmd += " 2>&1"

        cmd = "sh -c " + shlex.quote(cmd)

        # Pick a new marker for the new interactive shell command.
        # pylint: disable=protected-access
        proc._reinit_marker()

        # Print the marker as soon as the command is finished.
        cmd += f'; printf "%s, %d ---" "{proc._marker}" "$?"'
        cmd += f'; printf "%s, {_FAKE_EXIT_CODE} ---" "{proc._marker}" 1>&2\n'

        # Run the command. Use 'sendall()' instead of 'send()' to ensure the full command is
        # delivered. 'send()' may return without sending all bytes when the SSH send window is
        # full, silently dropping the rest of the command (including the terminating newline).
        # The remote shell then hangs waiting for more input, and 'wait()' times out.
        # 'sendall()' has no timeout on purpose: it blocks only while the 2 MiB SSH send window
        # is full.
        proc.pobj.sendall(cmd.encode())

        # Re-initialize the interactive shell process object to match the new command.
        proc._reinit(command, cmd)

        return proc

    def _acquire_intsh_lock(self, command: str | None = None) -> bool:
        """
        Acquire the interactive shell lock.

        Args:
            command: Optional command string for which the lock is being acquired. Used for logging
                     purposes.

        Returns:
            True if the lock was successfully acquired, False otherwise.
        """

        timeout = 10
        acquired = self._intsh_lock.acquire(timeout=timeout) # pylint: disable=consider-using-with
        if not acquired:
            msg = "Failed to acquire the interactive shell lock"
            if command:
                msg += f" for the following command:\n{command}\n"
            else:
                msg += "."
            msg += f"Waited for {timeout} seconds."
            _LOG.warning(msg)

        return acquired

    def _mark_intsh_idle(self, command: str | None = None):
        """
        Mark the interactive shell as idle and available for the next command.

        Args:
            command: Optional command string. Used for logging purposes if the lock cannot be
                     acquired.
        """

        acquired = self._acquire_intsh_lock(command=command)
        if not acquired:
            _LOG.warning("Failed to mark the interactive shell process as free")
        else:
            self._intsh_busy = False
            self._intsh_lock.release()

    def _do_run_async(self,
                      command: str | Path,
                      cwd: str | Path | None = None,
                      intsh: bool = False,
                      env: dict[str, str] | None = None,
                      mix_output: bool = False) -> SSHProcess:
        """
        Run a command asynchronously. Implement 'run_async()' without the 'su' argument.

        Args:
            command: The command to execute. Can be a string or a 'pathlib.Path' pointing to the
                     file to execute.
            cwd: The working directory for the process.
            intsh: Use an existing interactive shell if True, or a new shell if False. The former
                   requires less time to start a new process, as it does not require creating a new
                   shell.
            env: Environment variables for the process.
            mix_output: If True, combine standard output and error streams into stdout.

        Returns:
            A 'SSHProcess' object representing the executed remote asynchronous process.
        """

        command = str(command)

        if _LOG.getEffectiveLevel() == Logging.DEBUG:
            if cwd:
                cwd_msg = f"\nWorking directory: {cwd}"
            else:
                cwd_msg = ""
            _LOG.debug("Running the following command asynchronously%s (intsh %s):\n%s%s",
                       self.hostmsg, str(intsh), command, cwd_msg)

        if not intsh:
            return self._run_in_new_session(command, cwd=cwd, env=env, mix_output=mix_output)

        acquired = False
        try:
            acquired = self._acquire_intsh_lock(command=command)
            if not acquired or self._intsh_busy:
                intsh = False

            if intsh:
                self._intsh_busy = True
        finally:
            # Release the interactive shell lock if we acquired it.
            if acquired:
                self._intsh_lock.release()

        if not intsh:
            _LOG.warning("The interactive shell is busy, running the following command in a new "
                         "SSH session:\n%s", command)
            return self._run_in_new_session(command, cwd=cwd, env=env, mix_output=mix_output)

        try:
            return self._run_in_intsh(command, cwd=cwd, env=env, mix_output=mix_output)
        except BaseException as err: # pylint: disable=broad-except
            msg = Error(str(err)).indent(2)
            _LOG.warning("Failed to run the following command in an interactive shell: %s\n"
                         "The error was:\n%s", command, msg)

            self._drop_intsh()
            return self._run_in_new_session(command, cwd=cwd, env=env, mix_output=mix_output)

    def _check_is_root(self) -> bool:
        """Refer to 'ProcessManagerBase._check_is_root()'."""

        timeout = 32
        with self._do_run_async("id -u", intsh=True) as proc:
            result = proc.wait(timeout=timeout, capture_output=True)

        if result.exitcode is None:
            msg = self.get_cmd_failure_msg("id -u", result.stdout, result.stderr,
                                           result.exitcode, timeout=timeout)
            raise ErrorTimeOut(f"Failed to check if the user is root{self.hostmsg}:\n{msg}")

        if result.exitcode != 0:
            msg = self.get_cmd_failure_msg("id -u", result.stdout, result.stderr,
                                           result.exitcode, timeout=timeout)
            raise Error(f"Failed to check if the user is root{self.hostmsg}:\n{msg}")

        return result.stdout.strip() == "0"

    def _run_async(self,
                   command: str | Path,
                   cwd: str | Path | None = None,
                   intsh: bool = False,
                   env: dict[str, str] | None = None,
                   mix_output: bool = False,
                   su: bool = False) -> SSHProcess:
        """
        Run a command asynchronously. Implement 'run_async()'.

        Args:
            command: The command to execute. Can be a string or a 'pathlib.Path' pointing to the
                     file to execute.
            cwd: The working directory for the process.
            intsh: Use an existing interactive shell if True, or a new shell if False. The former
                   requires less time to start a new process, as it does not require creating a new
                   shell.
            env: Environment variables for the process.
            mix_output: If True, combine standard output and error streams into stdout.
            su: If True, execute the command with superuser privileges.

        Returns:
            A 'SSHProcess' object representing the executed remote asynchronous process.
        """

        command = self._cmd_to_str(command)
        self._check_env(env)

        if not su or self.is_superuser():
            proc = self._do_run_async(command, cwd=cwd, intsh=intsh, env=env, mix_output=mix_output)
            proc.sudo = False
            return proc

        if self.has_passwdless_sudo():
            sudo_cmd = self._format_sudo_cmd(command, cwd=cwd, env=env)
            proc = self._do_run_async(sudo_cmd, intsh=intsh, mix_output=mix_output)
            proc.sudo = True
            return proc

        raise ErrorPermissionDenied(f"Cannot run a command with superuser privileges without root "
                                    f"access or passwordless sudo{self.hostmsg}. The command is:\n"
                                    f"{command}\n")

    def run_async(self,
                  cmd: str | Path,
                  cwd: str | Path | None = None,
                  intsh: bool = False,
                  stdin: IO | None = None,
                  stdout: IO | None = None,
                  stderr: IO | None = None,
                  env: dict[str, str] | None = None,
                  newgrp: bool = False,
                  su: bool = False) -> SSHProcess:
        """Refer to 'ProcessManagerBase.run_async()'."""

        # The 'newgrp' argument is ignored, because it makes no sense in a remote host case.
        # The 'stdin', 'stdout', and 'stderr' arguments are not supported.
        for arg, val in (("stdin", None), ("stdout", None), ("stderr", None)):
            if locals()[arg] != val:
                raise Error(f"'SSHProcessManager.run_async()' doesn't support the '{arg}' argument")

        return self._run_async(cmd, cwd=cwd, intsh=intsh, env=env, su=su)

    def _run(self,
             cmd: str | Path,
             timeout: float | None = None,
             capture_output: bool = True,
             mix_output: bool = False,
             join: bool = True,
             output_fobjs: Sequence[IO[str] | None] = (None, None),
             cwd: str | Path | None = None,
             intsh: bool = True,
             env: dict[str, str] | None = None,
             newgrp: bool = False,
             su: bool = False) -> ProcWaitResultType:
        """Refer to 'ProcessManagerBase._run()'."""

        # Execute the command on the remote host.
        with self._run_async(cmd, cwd=cwd, intsh=intsh, env=env, mix_output=mix_output,
                             su=su) as proc:
            # Wait for the command to finish and handle the time-out situation.
            result = proc.wait(timeout=timeout, capture_output=capture_output,
                               output_fobjs=output_fobjs, join=join)

        if result.exitcode is None:
            msg = self.get_cmd_failure_msg(cmd, result.stdout, result.stderr, result.exitcode,
                                           timeout=timeout)
            raise ErrorTimeOut(msg)

        return result

    def _get_ssh_args(self) -> list[str]:
        """Same as 'get_ssh_opts()', but return the options as a list of individual arguments."""

        ssh_args: list[str] = []

        jump_pman = self._jump_pman
        if jump_pman:
            jump_opts = jump_pman.get_ssh_opts()
            dest = shlex.quote(f"[{self._connhost}]:{self.port}")
            jump_cmd = f"ssh {jump_opts} -W {dest} {shlex.quote(jump_pman.hostname)}"

            # The 'ssh' tool expands '%' tokens in 'ProxyCommand', escape them.
            proxy_cmd = jump_cmd.replace("%", "%%")

            ssh_args += ["-o", f"ProxyCommand={proxy_cmd}"]

        # Fail instead of asking for a password or a passphrase, and do not verify host keys.
        ssh_args += ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                     "-o", "UserKnownHostsFile=/dev/null", "-o", "GlobalKnownHostsFile=/dev/null"]

        if self.ipaddr:
            ssh_args += ["-o", f"HostName={self.ipaddr}"]
        ssh_args += ["-o", f"Port={self.port}", "-o", f"User={self.username}"]
        for privkeypath in self.privkeypaths:
            ssh_args += ["-i", privkeypath]
        return ssh_args

    def get_ssh_opts(self) -> str:
        """
        Return the options for the 'ssh' command-line tool, quoted for use in a shell command, for
        example 'ssh {self.get_ssh_opts()} {self.hostname}'.

        If 'self.ipaddr' is set, the options include 'HostName=self.ipaddr', so that 'ssh' connects
        to 'self.ipaddr', not to 'self.hostname'. With a jump host, the options include a
        'ProxyCommand' that connects through the jump host.

        The options disable host key verification and make 'ssh' fail instead of asking for a
        password or a passphrase ('BatchMode=yes').

        Returns:
            The 'ssh' options string.
        """

        return shlex.join(self._get_ssh_args())

    def rsync(self,
              src: str | Path,
              dst: str | Path,
              opts: str = _ProcessManagerBase.DEFAULT_RSYNC_OPTS,
              remotesrc: bool = False,
              remotedst: bool = False,
              exclude: Iterable[str] = (),
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              su: bool = False) -> None:
        """Refer to 'ProcessManagerBase.rsync()'."""

        self._check_su(su, f"copy files '{src}' to '{dst}'")

        opts = self._rsync_add_debug_opts(opts)
        exclude_opts = "".join(f" --exclude={shlex.quote(p)}" for p in exclude)

        if remotesrc and remotedst:
            cmd = f"rsync {opts}{exclude_opts} -- {shlex.quote(str(src))} {shlex.quote(str(dst))}"
            result = self.run(cmd, output_fobjs=output_fobjs, su=su)
            is_local = False
        else:
            from pepclibs.helperlibs import LocalProcessManager  # pylint: disable=import-outside-toplevel

            # The local 'rsync' opens its own SSH connection. Do not let it use a route that this
            # object is not connected over.
            self._check_connected()

            if remotesrc:
                src = f"{self.hostname}:{src}"
            else:
                src = str(src)
            if remotedst:
                dst = f"{self.hostname}:{dst}"
            else:
                dst = str(dst)

            # The remote shell runs the '--rsync-path' command. Use 'sudo -n' to fail instead of
            # waiting for a password.
            if self._need_sudo(su):
                opts += " --rsync-path='sudo -n rsync'"

            ssh_args = ["ssh", *self._get_ssh_args()]
            ssh_cmd = " ".join('"' + arg.replace('"', '""') + '"' for arg in ssh_args)
            cmd = (f"rsync {opts}{exclude_opts} --protect-args -e {shlex.quote(ssh_cmd)} -- "
                   f"{shlex.quote(src)} {shlex.quote(dst)}")
            # The error check below matches the English "command not found" message of the remote
            # shell. 'ssh' may pass the locale variables to the remote shell, so force the C
            # locale.
            env = {"LC_ALL": "C"}
            lpman = LocalProcessManager.LocalProcessManager(default_timeout=self._default_timeout)
            with lpman:
                result = lpman.run(cmd, output_fobjs=output_fobjs, env=env)
            is_local = True

        if result.exitcode == 0:
            self._rsync_debug_log(result.stdout)
            return

        if is_local and result.exitcode == 12 and "command not found" in result.stderr:
            # This is special case. We ran 'rsync' on the local system in order to copy files
            # to/from the remote system. The 'rsync' is available on the local system, but it is not
            # installed on the remote system.
            errmsg = str(result.stderr)
            raise self._command_not_found(cmd, errmsg=errmsg, toolname="rsync")

        msg = self.get_cmd_failure_msg(cmd, result.stdout, result.stderr, result.exitcode)
        raise Error(msg)

    def _scp(self, src: str, dst: str, remotesrc: bool) -> None:
        """
        Copy a file or directory from 'src' to 'dst' using 'scp'.

        Args:
            src: The source file or directory path.
            dst: The destination file or directory path.
            remotesrc: If True, 'src' is on the remote host, otherwise 'dst' is on the remote host.

        Raises:
            ErrorConnect: The SSH connection is not active.

        Notes:
            Use the SFTP protocol ('scp -s', OpenSSH 8.7+), which does not pass remote paths to the
            remote shell. Fall back to the legacy SCP protocol for older clients, in which case
            quote the remote path for the remote shell.
        """

        from pepclibs.helperlibs import LocalProcessManager  # pylint: disable=import-outside-toplevel

        # The local 'scp' opens its own SSH connection. Do not let it use a route that this object
        # is not connected over.
        self._check_connected()

        def _format_cmd(sftp: bool) -> str:
            """Format the 'scp' command for the SFTP or the legacy SCP protocol."""

            rpath = src if remotesrc else dst
            if not sftp:
                rpath = shlex.quote(rpath)
            rpath = f"{self.hostname}:{rpath}"
            paths = (rpath, dst) if remotesrc else (src, rpath)
            sftp_opt = " -s" if sftp else ""
            return f"scp -r{sftp_opt} {self.get_ssh_opts()} -- {shlex.join(paths)}"

        lpman = LocalProcessManager.LocalProcessManager(default_timeout=self._default_timeout)
        with lpman:
            if self._scp_has_sftp is not False:
                # The error check below matches the English 'scp' message about an unknown option,
                # so force the C locale.
                cmd = _format_cmd(True)
                stdout, stderr, exitcode = lpman.run(cmd, env={"LC_ALL": "C"})
                if exitcode == 0:
                    self._scp_has_sftp = True
                    return

                if self._scp_has_sftp is not None or \
                   not re.search(r"(unknown|illegal|invalid) option -- '?s'?", stderr):
                    msg = lpman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode)
                    raise Error(f"Failed to copy files '{src}' to '{dst}':\n"
                                f"{Error(msg).indent(2)}")

                _LOG.debug("'scp' does not support '-s', using the legacy SCP protocol")
                self._scp_has_sftp = False

            cmd = _format_cmd(False)
            try:
                lpman.run_verify(cmd)
            except Error as err:
                raise err.wrap(f"Failed to copy files '{src}' to '{dst}'") from err

    def get(self, src: str | Path, dst: str | Path):
        """
        Copy a file or directory from remote source path to local destination path. The rest is
        the same as in 'ProcessManagerBase.get()'.

        Args:
            src: The remote source path of the file or directory to copy.
            dst: The local destination path where the file or directory will be copied.
        """

        self._scp(str(src), str(dst), True)

    def put(self, src: str | Path, dst: str | Path):
        """
        Copy a file or directory from a local source path to remote destination path. The rest is
        the same as in 'ProcessManagerBase.put()'.

        Args:
            src: The local source path of the file or directory to copy.
            dst: The remote destination path where the file or directory will be copied.
        """

        self._scp(str(src), str(dst), False)

    def _get_sftp(self) -> tuple[paramiko.SFTPClient | DummyParamiko.SFTPClient, paramiko.Channel]:
        """
        Get an SFTP server object. If an SFTP session is already established, return the existing
        session. Otherwise, create a new SFTP session using the SSH connection.

        Returns:
            A tuple of the 'SFTPClient' object representing the SFTP session and the channel of the
            session. The channel timeout is the default timeout, so that no SFTP operation waits
            for the remote host longer than that.

        Raises:
            ErrorConnect: The SSH connection to the remote host is lost.
            ErrorTimeOut: The remote host did not reply while establishing the SFTP session.
        """

        if self._sftp and self._sftp_chan:
            self._sftp_chan.settimeout(self._default_timeout)
            return self._sftp, self._sftp_chan

        chan: paramiko.Channel | None = None
        try:
            transport = self.ssh.get_transport()
            if not transport:
                raise Error(f"SSH transport is not available{self.hostmsg}")

            # Do not use 'open_sftp()', because it waits for the remote host without a timeout.
            chan = transport.open_session(timeout=self.connection_timeout)
            sftp_chan = chan
            self._send_chan_request(sftp_chan, lambda: sftp_chan.invoke_subsystem("sftp"))

            sftp_chan.settimeout(self._default_timeout)
            sftp = paramiko.SFTPClient(sftp_chan)
        except BaseException as err:
            if chan:
                with contextlib.suppress(BaseException):
                    chan.close()

            msg = Error(str(err)).indent(2)
            if isinstance(err, (ErrorTimeOut, socket.timeout)):
                raise ErrorTimeOut(f"Failed to establish SFTP session{self.hostmsg}:\n"
                                   f"{msg}") from err
            if self._is_conn_lost(err):
                raise ErrorConnect(f"Lost SSH connection{self.hostmsg}, cannot establish SFTP "
                                   f"session:\n{msg}") from err
            raise Error(f"Failed to establish SFTP session{self.hostmsg}:\n{msg}") from err

        self._sftp = sftp
        self._sftp_chan = sftp_chan
        return sftp, sftp_chan

    def _drop_sftp(self, chan: paramiko.Channel):
        """
        Close an SFTP session, so that the next '_get_sftp()' call establishes a new one.

        Args:
            chan: The channel of the SFTP session to close.
        """

        with contextlib.suppress(BaseException):
            chan.close()

        if chan is self._sftp_chan:
            self._sftp = None
            self._sftp_chan = None

    def _open(self, path: str | Path, mode: str) -> IO:
        """Refer to 'ProcessManagerBase._open()'."""

        path = str(path)
        sftp, chan = self._get_sftp()

        errmsg = f"Failed to open file '{path}' with mode '{mode}'{self.hostmsg} via SFTP: "
        try:
            fobj = sftp.file(path, mode)
        except socket.timeout as err:
            self._drop_sftp(chan)
            raise ErrorTimeOut(f"{errmsg}No reply within {self._default_timeout:g} seconds") \
                  from err
        except BaseException as err:
            if _is_sftp_lost(chan, err):
                self._drop_sftp(chan)
                lostmsg = _get_sftp_lost_msg(err)
                raise ErrorConnect(errmsg + lostmsg) from err
            raise self._get_open_error(err, errmsg) from err

        # Paramiko creates the SFTP file object, so replace its class to override '_read()'. This
        # relies on paramiko internals, see '_SFTPFile'.
        fobj.__class__ = _SFTPFile

        drop_sftp = functools.partial(self._drop_sftp, chan)
        return SSHFObj(fobj, path, mode, self.hostmsg, sftp, chan, self.get_default_timeout,
                       drop_sftp)

    def time_time(self) -> float:
        """Refer to 'ProcessManagerBase.time_time()'."""

        # Note, '%N' requires GNU 'date'. Some implementations, such as older busybox versions,
        # print a literal 'N', and parsing fails with an error.
        cmd = "date +%s.%N"
        stdout, _ = self.run_verify(cmd)
        what = f"current time{self.hostmsg} acquired via SSH using '{cmd}'"
        return Trivial.str_to_float(stdout, what=what)

    def mkdir(self,
              dirpath: str | Path,
              parents: bool = False,
              exist_ok: bool = False,
              su: bool = False) -> None:
        """Refer to 'ProcessManagerBase.mkdir()'."""

        self._check_su(su, f"create directory '{dirpath}'")
        self._mkdir_cmdl(dirpath, parents=parents, exist_ok=exist_ok, su=su)

    def mksocket(self, path: str | Path, exist_ok: bool = False) -> None:
        """Refer to 'ProcessManagerBase.mksocket()'."""

        python_path = self.get_python_path()

        script = f"""import socket
import sys
try:
    with socket.socket(socket.AF_UNIX) as s:
        s.bind({str(path)!r})
except OSError as err:
    import errno
    if err.errno != errno.EADDRINUSE:
        print(str(err), file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(2)"""
        cmd = f"{python_path} -c {shlex.quote(script)}"

        stdout, stderr, exitcode = self.run(cmd)

        if exitcode == 0:
            return

        if exitcode == 2:
            if not exist_ok:
                raise ErrorExists(f"Path '{path}' already exists{self.hostmsg}") from None
            return

        raise Error(self.get_cmd_failure_msg(cmd, stdout, stderr, exitcode))

    def mkfifo(self, path: str | Path, exist_ok: bool = False) -> None:
        """Refer to 'ProcessManagerBase.mkfifo()'."""

        # The '-e' option follows symlinks, so add '-L' for dangling symlinks.
        if self._shell_test_cmdl(path, ("-e", "-L")):
            if exist_ok:
                return
            raise ErrorExists(f"Path '{path}' already exists{self.hostmsg}")

        cmd = f"mkfifo -- {shlex.quote(str(path))}"
        self.run_verify(cmd)

    def _lsdir(self,
               path: Path,
               sort_by: LsdirSortbyType,
               reverse: bool) -> Generator[LsdirTypedDict, None, None]:
        """Refer to 'ProcessManagerBase._lsdir()'."""

        yield from self._lsdir_cmdl(path, sort_by, reverse)

    def exists(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.exists()'."""

        self._check_su(su, f"check if '{path}' exists")
        return self._shell_test_cmdl(path, "-e", su=su)

    def is_file(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_file()'."""

        self._check_su(su, f"check if '{path}' is a regular file")
        return self._shell_test_cmdl(path, "-f", su=su)

    def is_dir(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_dir()'."""

        self._check_su(su, f"check if '{path}' is a directory")
        return self._shell_test_cmdl(path, "-d", su=su)

    def is_exe(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_exe()'."""

        self._check_su(su, f"check if '{path}' is an executable file")
        return self._is_exe_cmdl(path, su=su)

    def is_socket(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_socket()'."""

        self._check_su(su, f"check if '{path}' is a Unix socket file")
        return self._shell_test_cmdl(path, "-S", su=su)

    def is_fifo(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_fifo()'."""

        self._check_su(su, f"check if '{path}' is a named pipe")
        return self._shell_test_cmdl(path, "-p", su=su)

    def get_mtime(self, path: str | Path) -> float:
        """Refer to 'ProcessManagerBase.get_mtime()'."""

        python_path = self.get_python_path()
        script = f"import os; print(os.stat({str(path)!r}).st_mtime)"
        cmd = f"{python_path} -c {shlex.quote(script)}"
        try:
            stdout, _ = self.run_verify(cmd)
        except Error as err:
            if "FileNotFoundError" in str(err):
                raise err.copy_as(ErrorNotFound, f"'{path}' does not exist{self.hostmsg}") from err
            raise

        mtime = stdout.strip()
        if not Trivial.is_float(mtime):
            raise Error(f"Got erroneous modification time of '{path}'{self.hostmsg}:\n{mtime}")
        return float(mtime)

    def unlink(self, path: str | Path, su: bool = False):
        """Refer to 'ProcessManagerBase.unlink()'."""

        self._check_su(su, f"remove '{path}'")
        self._unlink_cmdl(path, su=su)

    def rmtree(self, path: str | Path, su: bool = False):
        """Refer to 'ProcessManagerBase.rmtree()'."""

        self._check_su(su, f"remove '{path}'")
        self._rmtree_cmdl(path, su=su)

    def abspath(self, path: str | Path) -> Path:
        """Refer to 'ProcessManagerBase.abspath()'."""

        python_path = self.get_python_path()
        script = f"import os; print(os.path.realpath({str(path)!r}))"
        cmd = f"{python_path} -c {shlex.quote(script)}"
        stdout, _ = self.run_verify(cmd)

        rpath = stdout.strip()

        if not self.exists(rpath):
            raise ErrorNotFound(f"Path '{rpath}' does not exist")

        return Path(rpath)

    def mkdtemp(self, prefix: str = "", basedir: str | Path | None = None) -> Path:
        """Refer to 'ProcessManagerBase.mkdtemp()'."""

        cmd = f"mktemp -d -t {shlex.quote(prefix + 'XXXXXX')}"
        if basedir:
            cmd += f" -p {shlex.quote(str(basedir))}"

        stdout, _ = self.run_verify(cmd)
        path = stdout.strip()
        if not path:
            raise Error(f"Cannot create a temporary directory{self.hostmsg}, the following command "
                        f"returned an empty string:\n{cmd}")

        _LOG.debug("Created a temporary directory '%s'%s", path, self.hostmsg)
        return Path(path)

    def get_envar(self, envar: str) -> str | None:
        """Refer to 'ProcessManagerBase.get_envar()'."""

        try:
            stdout, _ = self.run_verify(f"echo ${envar}")
        except ErrorNotFound:
            # See commentaries in '_shell_test_cmdl()', this is a similar case.
            stdout, _ = self.run_verify(f"sh -c -l \"echo ${envar}\"")

        result = stdout.strip()
        if result:
            return result
        return None

    def which(self, program: str | Path) -> Path:
        """Refer to 'ProcessManagerBase.which()'."""

        # Use 'command which' to run the 'which' program, not a shell function or alias of the same
        # name. For example, CentOS Stream 9 defines a 'which' shell function that does not quote
        # its arguments, so the shell splits a program name with spaces or quotes into several
        # names.
        which_cmds: tuple[str, ...]
        if self._which_cmd is None:
            which_cmds = ("command which", "command -v")
        else:
            which_cmds = (self._which_cmd,)

        for which_cmd in which_cmds:
            cmd = f"{which_cmd} -- {shlex.quote(str(program))}"
            try:
                res = self.run(cmd, join=False)
            except ErrorNotFound:
                if which_cmd != which_cmds[-1]:
                    # We have more commands to try.
                    continue
                raise

            self._which_cmd = which_cmd
            break
        else:
            raise ErrorNotFound(f"Program '{program}' was not found in $PATH{self.hostmsg}")

        if not res.exitcode:
            # Which could return several paths. They may contain aliases.
            for line in res.stdout:
                line = line.strip()
                if not line.startswith("alias"):
                    return Path(line)
            raise ErrorNotFound(f"Program '{program}' was not found in $PATH{self.hostmsg}")

        # The 'which' tool exits with status 1 when the program is not found. Any other error code
        # is a real failure.
        if res.exitcode != 1:
            raise Error(self.get_cmd_failure_msg(cmd, res.stdout, res.stderr, res.exitcode))

        raise ErrorNotFound(f"Program '{program}' was not found in $PATH{self.hostmsg}")
