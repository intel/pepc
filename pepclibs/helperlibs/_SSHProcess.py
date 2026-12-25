# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'SSHProcess', the process that 'SSHProcessManager' creates for a command run over SSH.

The module relies on the following paramiko internals, which are not public API and may change in
a new paramiko version. Each use is marked with the words "relies on paramiko internals".
    - The 'Channel.status_event' attribute, to wait for the exit status of a process.
    - Paramiko closing the channels of a lost connection before 'Transport.is_active()' returns
      'False', to tell a lost connection from a channel that the server closed.

Public classes overview.

    - 'SSHProcess': A process created by 'SSHProcessManager'.
"""

from __future__ import annotations

import random
import re
import time
import typing

from pepclibs.helperlibs import Trivial, _ProcessBase, _SSHCommon
from pepclibs.helperlibs.Exceptions import Error, ErrorConnect, ErrorNotSupported

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import IO, Final

    import paramiko

    from pepclibs.helperlibs.SSHProcessManager import SSHProcessManager

# How long to wait for paramiko to finish closing a lost SSH connection, in seconds.
_CONN_LOST_WAIT: Final = 1

class SSHProcess(_ProcessBase.ProcessBase):
    """
    A remote process created and managed by 'SSHProcessManager'.

    Refer to '_ProcessBase.ProcessBase' docstring for public methods overview.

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

        # Whether '_kill()' tried to kill the interactive shell command, meaning that
        # '_run_kill_cmd()' returned, even if the kill failed or did not finish.
        self._intsh_killed = False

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
        self._intsh_killed = False

        self._read_pid()

    def close(self):
        """Free allocated resources."""

        self._dbg("SSHProcess.close()")

        if self._marker:
            # Intsh process: do not call 'super().close()', the channel belongs to the interactive
            # shell.
            # pylint: disable=protected-access
            if self is not self.pman._intsh:
                # The interactive shell is closed already, but closing the shell does not kill the
                # command. Kill it unless '_kill()' already ran the kill command.
                if self.exitcode is None and self.pid != -1 and not self._intsh_killed:
                    self._kill()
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
            # Intsh process: kill the command PID, not the interactive shell. The command PID is a
            # shell, which may run the command as a child instead of replacing itself with the
            # command. For example, 'dash' does this. So kill the descendants of the command PID
            # too.
            if self.sudo:
                # Find the descendants with superuser privileges, because the user may not see the
                # processes of 'sudo'.
                cmd = self._format_kill_tree_cmd()

                self._dbg("SSHProcess._kill(): %s", cmd)
                self._run_kill_cmd(cmd, su=True)
                self._intsh_killed = True
                return

            # Get the descendants before the kill, because the children get a new parent once the
            # shell exits, and kill the command PID also when getting them is interrupted.
            descendants: list[int] = []
            try:
                descendants = self._get_descendants()
            finally:
                pids = " ".join(str(pid) for pid in (self.pid, *descendants))
                cmd = f"kill -9 {pids}"

                self._dbg("SSHProcess._kill(): %s", cmd)
                self._run_kill_cmd(cmd)
                self._intsh_killed = True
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

        conn_lost = _SSHCommon.is_send_eof(err) or \
                    (self.pobj.closed and self._is_conn_lost_on_close())
        if not conn_lost:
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
        #   stderr: '--- <hash>, <FAKE> ---'     <- stderr marker carrying _SSHCommon.FAKE_EXIT_CODE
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
                # 'exitcode[1]' is always '_SSHCommon.FAKE_EXIT_CODE' and is discarded.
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

                    # Wait for the exit status at the start of the loop, but only if the lines are
                    # not collected yet.
                    continue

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
