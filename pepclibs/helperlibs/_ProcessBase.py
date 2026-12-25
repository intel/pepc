# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'ProcessBase', the base class for the processes that process managers create.

Public classes overview.

    - 'ProcessBase': The base class for processes created by a process manager.
"""

from __future__ import annotations

import codecs
import contextlib
import queue
import threading
import time
import typing
from abc import abstractmethod

from pepclibs.helperlibs import (
    ClassHelpers,
    Logging,
    Trivial,
    _ProcessManagerBase,
    _ProcessManagerTypes,
)
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported

if typing.TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import IO, Any, Literal

    from pepclibs.helperlibs._ProcessManagerBase import ProcessManagerBase
    from pepclibs.helperlibs._ProcessManagerTypes import (
        ProcWaitResultJoinType,
        ProcWaitResultNoJoinType,
        ProcWaitResultType,
    )

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class ProcessBase(ClassHelpers.SimpleCloseContext):
    """
    The base class for representing a process created and managed by a process manager.

    Subclasses must satisfy the 'ProcessProtocol' protocol defined in '_ProcessManagerTypes'.

    Public methods overview.

    1. Waiting for the process.
        - 'poll()': Check if the process is still running.
        - 'wait()': Wait for the process to exit or produce output.
    2. Writing to the standard input of the process.
        - 'write_stdin()': Write data to the standard input of the process and flush it.
        - 'close_stdin()': Close the standard input of the process.
    3. Miscellaneous.
        - 'get_cmd_failure_msg()': Format a message describing that the command exited or failed.
        - 'close()': Uninitialize the class instance.
    """

    def __init__(self,
                 pman: ProcessManagerBase,
                 pobj: Any,
                 cmd: str,
                 real_cmd: str,
                 streams: tuple[Any, Any, Any]):
        """
        Initialize a class instance.

        Args:
            pman: The process manager object responsible for managing this process.
            pobj: Low-level object representing the local or remote process corresponding to this
                  instance (e.g., a 'subprocess.Popen' object in case of a local process).
            cmd: The command that was executed to start the process.
            real_cmd: Actual (full) command that was executed, which may differ slightly from the
                      original command (e.g., prefixed with a PID print statement).
            streams: A Tuple containing objects that can be used for writing to process' stdin and
                     reading from process' stdout, and stderr. Value 'None' means that the stream is
                     not available.
        """

        self.pman = pman
        self.pobj = pobj
        self.cmd = cmd
        self.real_cmd = real_cmd

        self.timeout: int | float = _ProcessManagerBase.TIMEOUT
        self.hostname = pman.hostname
        self.hostmsg = pman.hostmsg

        # ID of the running process. Should be set by the child class. Set to -1 if unknown.
        self.pid: int = -1

        # Exit code of the process ('None' if it is still running).
        self.exitcode: int | None = None

        # Kill the process in 'close()' if it is still running.
        self.kill_on_close = True

        # The stdin stream, 'None' if not available.
        self._stdin = streams[0]
        # The stdout and stderr streams.
        self._streams = [streams[1], streams[2]]

        # Count of lines the process printed to stdout and stderr.
        self._lines_cnt = [0, 0]

        # Print debugging messages if 'True'.
        self.debug = False

        # Prefix debugging messages with this string. Can be useful to distinguish between debugging
        # message related to different processes.
        self.debug_id = ""

        # The stream fetcher threads have to exit if the '_threads_exit' flag becomes 'True'.
        self._threads_exit = False

        # The output for the process that was read from 'self._queue', but not yet sent to the user
        # (separate for 'stdout' and 'stderr').
        self._output: list[list[str]] = [[], []]

        # The last partial lines of the stdout and stderr streams of the process.
        self._partial = ["", ""]

        # The lines in 'self._output' that were not written to output file objects yet. The next
        # 'wait()' call writes them to the output file objects it gets.
        self._unechoed: list[list[str]] = [[], []]

        # The threads fetching data from the stdout/stderr streams of the process.
        self._threads: list[threading.Thread | None] = [None, None]

        # The queue for passing process output from stream fetcher threads.
        self._queue: queue.Queue | None = None
        # Whether all the stream fetcher threads were started.
        self._threads_started = False

        # Whether 'close()' finished.
        self._closed = False

    def _reinit(self, cmd: str, real_cmd: str):
        """
        Reinitialize the process object for a new command execution.

        Reset the internal state of the process object to allow reusing it for running new command.

        Args:
            cmd: The new command that was executed to start the process.
            real_cmd: Actual (full) new command that was executed, which may differ slightly from
                      the original command (e.g., prefixed with a PID print statement).
        """

        self.cmd = cmd
        self.real_cmd = real_cmd

        self.pid = -1
        self.exitcode = None

        self._threads_exit = False
        self._output = [[], []]
        self._partial = ["", ""]
        self._unechoed = [[], []]

    def close(self):
        """
        Free allocated resources and close the standard input of the process.

        If the process is still running and 'kill_on_close' is 'True', kill it before freeing
        resources. Delegates to 'self._kill()', which must be implemented by the subclass.
        """

        self._dbg("ProcessBase.close()")

        if self._closed:
            return

        if hasattr(self, "_threads_exit"):
            # Make sure the threads exit before killing the process.
            self._threads_exit = True

        if self.exitcode is None and self.pid != -1 and self.kill_on_close:
            self._kill()

        if self._stdin:
            # Do not leave the standard input file object to the garbage collector. It would close
            # the file object at an unknown time and print the errors of closing it.
            with contextlib.suppress(Exception):
                self._stdin.close()

        unref_attrs = ("pman", "pobj", "_streams", "_stdin", "_threads")
        ClassHelpers.close(self, unref_attrs=unref_attrs)

        self._closed = True

    def _get_descendants(self) -> list[int]:
        """
        Return the PIDs of the descendants of the process.

        Returns:
            The PIDs of the descendants, parents before their children, or an empty list if getting
            them fails.
        """

        try:
            return self.pman.get_descendants([self.pid])
        except Error as err:
            self._dbg("ProcessBase._get_descendants(): Failed to get descendants of PID %d:\n%s",
                      self.pid, err.indent(2))
            return []

    def _format_kill_tree_cmd(self) -> str:
        """
        Format a shell command that kills the process and all its descendants.

        Returns:
            The kill command.

        Notes:
            - The command finds the descendants itself, so run it with the privileges needed to see
              them. For example, the user may not see the processes of other users when '/proc' is
              mounted with 'hidepid'.
        """

        # Collect the PIDs one tree level at a time, for example "1234,1240,1250", then kill them
        # all at once, because the children get a new parent once their parent exits.
        return f"all={self.pid}; pids={self.pid}; " \
               f"while pids=$(pgrep -d, -P \"$pids\"); do all=\"$all,$pids\"; done; " \
               f"IFS=,; kill -9 $all"

    @abstractmethod
    def _kill(self):
        """
        Kill the process.

        Subclasses must implement this method. The implementation should kill 'self.pid' using
        whatever strategy is appropriate for the process type.
        """

        raise NotImplementedError("ProcessBase._kill()")

    def _run_kill_cmd(self, cmd: str, su: bool = False) -> None:
        """
        Run a command that kills the process and wait for the command to finish. Do not kill the
        command if it does not finish, because killing it would run another kill command, which can
        hang the same way.

        Args:
            cmd: The command that kills the process.
            su: If 'True', run the command with superuser privileges.
        """

        try:
            with self.pman.run_async(cmd, intsh=False, su=su) as kproc:
                kproc.kill_on_close = False
                result = kproc.wait()
        except Error as err:
            self._dbg("ProcessBase._run_kill_cmd(): Failed to kill PID %d: %s", self.pid, err)
            return

        if result.exitcode is None:
            self._dbg("ProcessBase._run_kill_cmd(): The kill command for PID %d did not finish",
                      self.pid)

    @abstractmethod
    def _fetch_stream_data(self, streamid: int, size: int) -> bytes:
        """
        Fetch up to the specified number of bytes from the given stream.

        Args:
            streamid: Identifier of the stream to fetch data from.
            size: Maximum number of bytes to retrieve.

        Returns:
            The retrieved data as bytes (empty bytes object no data are available).
        """

        raise NotImplementedError("ProcessBase._fetch_stream_data()")

    def _stream_fetcher(self, streamid: int):
        """
        Fetch data from a stream in a separate thread.

        Continuously read data from one of the output streams (stdout or stderr) of the executed
        program and place the data into a queue. Stop when the stream is closed, no more data are
        available, an error occurs, or the thread is signaled to exit via 'self._threads_exit'.

        Args:
            streamid: Identifier of the stream to fetch data from (0 for stdout, 1 for stderr).
        """

        assert self._queue is not None

        try:
            decoder = codecs.getincrementaldecoder('utf8')(errors="surrogateescape")
            while not self._threads_exit:
                if not self._streams[streamid]:
                    self._dbg("ProcessBase._stream_fetcher(): streamid %d: Stream is closed",
                              streamid)
                    break

                bytes_data = b""
                try:
                    bytes_data = self._fetch_stream_data(streamid, 4096)
                except Error as err:
                    _LOG.error("Failed to read from streamid %d of PID %s: %s\n"
                               "The command of the process: %s",
                               streamid, str(self.pid), err, self.cmd)
                    break

                if not bytes_data:
                    self._dbg("ProcessBase._stream_fetcher(): streamid %d: No more data", streamid)
                    break

                data = decoder.decode(bytes_data)
                if not data:
                    self._dbg("ProcessBase._stream_fetcher(): streamid %d: Will read more data",
                              streamid)
                    continue

                self._dbg("ProcessBase._stream_fetcher(): streamid %d: Read data:\n%s",
                          streamid, repr(data))
                self._queue.put((streamid, data))
        except BaseException as err: # pylint: disable=broad-except
            errmsg = Error(str(err)).indent(2)
            _LOG.error("Exception in stream fetcher for PID %s, streamid %d:\n%s",
                       str(self.pid), streamid, errmsg)

        # Place the end of stream indicator to the queue.
        self._queue.put((streamid, None))
        self._dbg("ProcessBase._stream_fetcher(): streamid %d: Thread exits", streamid)

    def _get_next_queue_item(self, timeout: float = 0) -> tuple[int, str | None]:
        """
        Retrieve a data item from the stream fetcher queue.

        Args:
            timeout: Maximum amount of seconds to wait for an item. If 0, do not wait.

        Returns:
            The data item as a tuple in the format (streamid, data):
              - streamid: 0 for stdout, 1 for stderr.
              - data: Stream data, which may be a partial line.
            Return '(-1, None)' if the operation times out.
        """

        assert self._queue is not None

        try:
            if timeout:
                return self._queue.get(timeout=timeout)
            return self._queue.get(block=False)
        except queue.Empty:
            return (-1, None)

    @staticmethod
    def _get_wait_time(timeout: float, start_time: float) -> float:
        """
        Return how long to wait so that a wait which started at 'start_time' stays within
        'timeout'.

        Args:
            timeout: The timeout in seconds.
            start_time: The 'time.monotonic()' value at the start of the wait.

        Returns:
            The wait time in seconds, or 0 if the timeout already expired.
        """

        return max(timeout - (time.monotonic() - start_time), 0)

    def _handle_queue_item(self,
                           streamid: int,
                           data: str,
                           capture_output: bool = True,
                           output_fobjs: Sequence[IO[str] | None] = (None, None)):
        """
        Handle a queue item returned by '_get_next_queue_item()'.

        Extract full lines from a stream output data (taking into account the partial line from the
        previous invocation) and write them to the given file objects. Update the internal state
        (partial line, line counters, etc).

        Args:
            streamid: The stream ID the data belongs to.
            data: The stream output data to handle.
            capture_output: Whether to store the processed lines in the internal output buffer.
            output_fobjs: Tuple of file objects for writing the full lines, one for each stream (do
                          not write if 'None').
        """

        self._dbg("ProcessBase._handle_queue_item(): Got data from stream %d:\n%s",
                  streamid, repr(data))

        lines, self._partial[streamid] = Trivial.extract_full_lines(self._partial[streamid] + data)
        if lines and self._partial[streamid]:
            self._dbg("ProcessBase._handle_queue_item(): stream %d: full lines:\n%s\n"
                      "partial line: %s", streamid, repr(lines), repr(self._partial[streamid]))

        self._lines_cnt[streamid] += len(lines)
        self._emit_lines(streamid, lines, capture_output, output_fobjs)

    def _emit_lines(self,
                    streamid: int,
                    lines: list[str],
                    capture_output: bool,
                    output_fobjs: Sequence[IO[str] | None]) -> None:
        """
        Store process output lines in the output buffer and write them to the output file objects.

        Args:
            streamid: The stream ID the lines belong to.
            lines: The lines to emit.
            capture_output: Whether to store the lines in the output buffer.
            output_fobjs: Tuple of file objects for writing the lines, one for each stream (do not
                          write if 'None').
        """

        if capture_output:
            self._output[streamid] += lines

        fobj = output_fobjs[streamid]
        if fobj is not None:
            for line in lines:
                fobj.write(line)
            fobj.flush()

    def _have_enough_lines(self, lines: tuple[int, int] = (0, 0)) -> bool:
        """
        Check if there are enough lines in the output buffer.

        Args:
            lines: A tuple of two integers specifying the minimum number of lines required in the
                   stdout and stderr output buffers. A value of 0 means no requirement for that
                   stream.

        Returns:
            True if every stream has the required number of lines, False otherwise. False if
            neither stream has a requirement.
        """

        any_amount = [False, False]
        result = [False, False]

        for streamid in (0, 1):
            if lines[streamid] <= 0:
                any_amount[streamid] = True
            if len(self._output[streamid]) >= lines[streamid]:
                result[streamid] = True

        if all(any_amount):
            # Neither stream has a limit set, so no amount of lines is "enough".
            return False

        return all(result)

    def _flush_partial_line(self,
                            streamid: int,
                            capture_output: bool,
                            output_fobjs: Sequence[IO[str] | None]) -> None:
        """
        Emit the partial last line (output without a trailing newline) of a stream that ended.

        Args:
            streamid: The stream ID that ended.
            capture_output: Whether to store the partial line in the output buffer.
            output_fobjs: Tuple of file objects for writing the partial line, one for each stream
                          (do not write if 'None').
        """

        partial = self._partial[streamid]
        if partial:
            self._partial[streamid] = ""
            self._emit_lines(streamid, [partial], capture_output, output_fobjs)

    def _get_lines_to_return(self, lines: tuple[int, int]) -> list[list[str]]:
        """
        Fetch the portion of captured output to return to the user, and which portion should stay in
        'self._output'. The decision is based on the user-provided 'lines' argument, which specifies
        the desired number of lines for each output stream (stdout and stderr).

        Args:
            lines: A tuple where each element specifies the maximum number of lines to return for
                   the corresponding output stream. The first element corresponds to stdout, and the
                   second element corresponds to stderr. Zero means that all available lines should
                   be returned.

        Returns:
            A list of two lists, where each inner list contains the lines to be returned for the
            corresponding output stream (stdout and stderr).
        """

        self._dbg("ProcessBase._get_lines_to_return(): Requested lines:\n%s", str(lines))

        output: list[list[str]] = [[], []]

        for streamid in (0, 1):
            limit = lines[streamid]
            if limit == -1:
                continue

            if not limit or len(self._output[streamid]) <= limit:
                output[streamid] = self._output[streamid]
                self._output[streamid] = []
            else:
                output[streamid] = self._output[streamid][:limit]
                self._output[streamid] = self._output[streamid][limit:]

        self._dbg("ProcessBase._get_lines_to_return(): Returning the following lines:\nstdout:\n%s"
                  "\nstderr:\n%s", repr(output[0]), repr(output[1]))
        return output

    def _process_is_done(self) -> bool:
        """
        Check if the process has finished and all the process output has been consumed.

        Returns:
            True if the process has exited and all the process output lines have been consumed.
            False otherwise.
        """

        return self.exitcode is not None and \
               not self._output[0] and \
               not self._output[1] and \
               (not self._queue or self._queue.empty())

    @abstractmethod
    def poll(self) -> int | None:
        """
        Check if the process is still running.

        Returns:
            The exit status of the process, or 'None' if the process is still running.
        """

        raise NotImplementedError("ProcessBase.poll()")

    @abstractmethod
    def _wait(self,
              timeout: float = 0,
              capture_output: bool = True,
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              lines: tuple[int, int] = (0, 0)) -> list[list[str]]:
        """
        Wait for the process to complete and optionally capture its output.

        Implement the 'wait()' method, the matching arguments are similar. Once a stream ended,
        include its partial last line with '_flush_partial_line()'.

        Args:
            timeout: Maximum time to wait for the process to complete. If 0, wait indefinitely.
            capture_output: If True, capture and return the process stdout and stderr.
            output_fobjs: A tuple of file objects to write stdout and stderr to, respectively. Not
                          affected by 'capture_output'.
            lines: A tuple specifying the maximum number of lines to capture from stdout and stderr.

        Returns:
            A list containing two lists: the captured stdout lines and stderr lines.
        """

        raise NotImplementedError("ProcessBase._wait()")

    @typing.overload
    def wait(self,
             timeout: float | None = ...,
             capture_output: bool = ...,
             output_fobjs: Sequence[IO[str] | None] = ...,
             lines: tuple[int, int] = ...,
             join: Literal[True] = ...) -> ProcWaitResultJoinType:
        ...

    @typing.overload
    def wait(self,
             timeout: float | None = ...,
             capture_output: bool = ...,
             output_fobjs: Sequence[IO[str] | None] = ...,
             lines: tuple[int, int] = ...,
             *,
             join: Literal[False]) -> ProcWaitResultNoJoinType:
        ...

    @typing.overload
    def wait(self,
             timeout: float | None = ...,
             capture_output: bool = ...,
             output_fobjs: Sequence[IO[str] | None] = ...,
             lines: tuple[int, int] = ...,
             join: bool = ...) -> ProcWaitResultType:
        ...

    def wait(self,
             timeout: float | None = None,
             capture_output: bool = True,
             output_fobjs: Sequence[IO[str] | None] = (None, None),
             lines: tuple[int, int] = (0, 0),
             join: bool = True) -> ProcWaitResultType:
        """
        Wait for the process to exit or produce output on stdout or stderr.

        Args:
            timeout: The maximum time in seconds to wait for the process to exit. If the process
                     does not exit within the timeout, return 'None' as the exit code. Must be a
                     positive floating-point number. If 'None', use the process manager default
                     timeout. If 0, check the process status, possibly grab the available output,
                     and return immediately. Save the used timeout in 'self.timeout'.
            capture_output: Determine whether to capture the process output. If False, discard the
                            output and return empty strings for stdout and stderr.
            output_fobjs: A tuple of two file objects to echo the process stdout and stderr output
                          to. If not specified, do not echo the output. This argument is independent
                          of 'capture_output'.
            lines: The number of lines from stdout and stderr to wait for. A tuple where the first
                   element is the stdout line limit and the second is the stderr line limit. For
                   example, 'lines=(1, 5)' will wait for one line in stdout or five lines in stderr
                   (or wait until timeout, whatever happens first). The last line of a stream
                   without a trailing newline counts once the stream ends. Value 0 means
                   "whatever is available". For example 'lines=(1, 0)' will wait for one line in
                   stdout any number of lines in stderr. Value -1 means "nothing". For example,
                   'lines=(-1, 2)' will wait for 2 lines in stderr and will collect all the
                   available stdout lines, but won't return them. They will be returned if/when they
                   are requested by a next 'wait()' call. The default value is (0, 0), which means
                   wait for 'timeout' amount of seconds or until the process exits, whichever
                   happens first, and return all the available lines.
            join: Whether to join captured output lines into a single string or return them as a
                  list of strings (trailing newlines are preserved in this case).

        Returns:
            A 'ProcWaitResultJoinType' named tuple if 'join' is True, or a
            'ProcWaitResultNoJoinType' named tuple if 'join' is False. The named tuple contains:
                - stdout: Captured stdout output as a string or list of strings (depending on
                  'join'). Empty if 'capture_output' is 'False'.
                - stderr: Captured stderr output as a string or list of strings (depending on
                  'join'). Empty if 'capture_output' is 'False'.
                - exitcode: Exit code of the process, or 'None' if the process did not exit.

        Notes:
            - If the process is killed by a signal, the exit code is the negative signal number,
              for example -9 for 'SIGKILL'. In the interactive shell of a remote host, the exit
              code is the shell '$?' value instead, typically 128 plus the signal number.
        """

        if timeout is None:
            timeout = self.pman.get_default_timeout()

        if timeout < 0:
            raise Error(f"Bad timeout value {timeout}, must be greater than or equal to 0")

        for streamid in (0, 1):
            if not Trivial.is_int(lines[streamid]):
                raise Error("The 'lines' argument can only include integers")
            if lines[streamid] < 0 and lines[streamid] != -1:
                raise Error("The 'lines' argument cannot include negative values, except for -1")

        self.timeout = timeout

        self._dbg("ProcessBase.wait(): timeout %s, capture_output %s, lines: %s, join: %s, "
                  "real command:\n  %s", str(timeout), str(capture_output), str(lines), str(join),
                  self.real_cmd)

        if self._threads_exit:
            raise Error(f"The process (PID {self.pid}) has 'threads_exit' flag set and cannot "
                        f"be used")

        if self._process_is_done():
            if join:
                return _ProcessManagerTypes.ProcWaitResultJoinType(stdout="", stderr="",
                                                                   exitcode=self.exitcode)
            return _ProcessManagerTypes.ProcWaitResultNoJoinType(stdout=[], stderr=[],
                                                                 exitcode=self.exitcode)

        if not self._threads_started:
            if not self._queue:
                self._queue = queue.Queue()

            # Start only the missing threads, because starting a thread may fail or be interrupted,
            # and then the next call starts the rest.
            for streamid in (0, 1):
                if self._streams[streamid] and not self._threads[streamid]:
                    try:
                        thread = threading.Thread(target=self._stream_fetcher,
                                                  name='stream-fetcher',
                                                  args=(streamid,), daemon=True)
                        thread.start()
                    except Exception as err:
                        errmsg = Error(str(err)).indent(2)
                        raise Error(f"Failed to start the stream fetcher thread:\n{errmsg}\n"
                                    f"PID: {self.pid}\nCommand: {self.cmd}") from err
                    self._threads[streamid] = thread

            self._threads_started = True
        else:
            assert self._queue is not None
            self._dbg("ProcessBase.wait(): Queue is empty: %s", self._queue.empty())

        for streamid in (0, 1):
            fobj = output_fobjs[streamid]
            if fobj is not None and self._unechoed[streamid]:
                fobj.write("".join(self._unechoed[streamid]))
                fobj.flush()
            self._unechoed[streamid] = []

        output = self._wait(timeout=timeout, capture_output=capture_output,
                            output_fobjs=output_fobjs, lines=lines)

        if self.exitcode == 127 and self._lines_cnt[0] == 0 and self._lines_cnt[1] == 1:
            # Exit code 127 is a typical shell exit code for the "command not found" case. We expect
            # a single output line in stderr in this case.
            if len(output[1]) > 0:
                errmsg = "".join(output[1]).strip()
            else:
                errmsg = ""
            # pylint: disable=protected-access
            raise self.pman._command_not_found(self.cmd, errmsg=errmsg)

        if not capture_output:
            # '_wait()' returns the lines buffered by earlier calls regardless of 'capture_output'.
            output = [[], []]

        if self._process_is_done():
            exitcode = self.exitcode
        else:
            exitcode = None

        if self.debug:
            sout = "".join(output[0])
            serr = "".join(output[1])
            self._dbg("ProcessBase.wait(): Returning: exitcode %s, stdout:\n%s\nstderr:\n%s",
                      str(exitcode), repr(sout), repr(serr))

        if join:
            return _ProcessManagerTypes.ProcWaitResultJoinType(stdout="".join(output[0]),
                                                               stderr="".join(output[1]),
                                                               exitcode=exitcode)
        return _ProcessManagerTypes.ProcWaitResultNoJoinType(stdout=output[0], stderr=output[1],
                                                             exitcode=exitcode)

    def _get_stdin_error(self, action: str, err: Exception) -> Error:
        """
        Return an 'Error' object for a failed operation on the standard input of the process.

        Args:
            action: The failed operation, for example 'write to'.
            err: The exception raised by the standard input stream.

        Returns:
            The 'Error' object with the command and the host in the message.
        """

        errmsg = Error(str(err)).indent(2)
        return Error(f"Failed to {action} the standard input of the following command"
                     f"{self.hostmsg}:\n  {self.cmd}\nThe error is:\n{errmsg}")

    def write_stdin(self, data: bytes):
        """
        Write data to the standard input of the process and flush it.

        Args:
            data: The data to write.

        Raises:
            ErrorNotSupported: The process has no standard input stream.
        """

        if not self._stdin:
            raise ErrorNotSupported(f"No standard input stream for the following command"
                                    f"{self.hostmsg}:\n  {self.cmd}")

        try:
            self._stdin.write(data)
            self._stdin.flush()
        except Error:
            raise
        except Exception as err:
            raise self._get_stdin_error("write to", err) from err

    def close_stdin(self):
        """
        Close the standard input of the process. Do nothing if the process has no standard input
        stream or if it is already closed.
        """

        if not self._stdin:
            return

        try:
            self._stdin.close()
        except Error:
            raise
        except Exception as err:
            raise self._get_stdin_error("close", err) from err

    def get_cmd_failure_msg(self,
                            stdout: str | list[str],
                            stderr: str | list[str],
                            exitcode: int | None,
                            timeout: float | None = None,
                            startmsg: str = "",
                            failed: bool = True) -> str:
        """
        Return a formatted message describing that the command has exited or failed.

        Args:
            stdout: Standard output of the command.
            stderr: Standard error of the command.
            exitcode: Exit code of the command.
            timeout: Timeout value for the command execution. Defaults to the timeout value used
                     in 'wait()', or 'TIMEOUT' if 'wait()' was never called.
            startmsg: Optional starting message to include in the resulting message.
            failed: Whether the command failed or just exited.

        Returns:
            A string containing the formatted exit/failure message.
        """

        if timeout is None:
            timeout = self.timeout
            if timeout is None:
                timeout = _ProcessManagerBase.TIMEOUT

        cmd = self.cmd
        if _LOG.getEffectiveLevel() == Logging.DEBUG and self.cmd != self.real_cmd:
            cmd += f"\nReal (full) command:\n  {self.real_cmd}"

        return self.pman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode, timeout=timeout,
                                             startmsg=startmsg, failed=failed)

    def _dbg(self, fmt: str, *args: Any):
        """Print a debugging message."""

        if self.debug:
            pfx = ""
            if self.debug_id:
                pfx += f"{self.debug_id}: "
            if self.pid != -1:
                pfx += f"PID {self.pid}: "
            _LOG.debug(pfx + fmt, *args)

    def _dbg_log_buffered_output(self, pfx: str) -> None:
        """
        Log buffered output contents for debugging purposes.

        Args:
            pfx: A prefix string to include in the log message.

        Returns:
            None
        """

        if not self.debug:
            return

        if self._partial[0]:
            partial_stdout = "Partial stdout line: " + repr(self._partial[0])
        else:
            partial_stdout = "No partial stdout line"

        if self._partial[1]:
            partial_stderr = "Partial stderr line: " + repr(self._partial[1])
        else:
            partial_stderr = "No partial stderr line"

        if self._output[0]:
            stdout = self._output[0][0]
            if len(self._output[0]) > 1:
                stdout += " ... strip ...\n"
                stdout += self._output[0][-1]
            stdout = "First and last lines of stdout:\n" + repr(stdout)
        else:
            stdout = "No buffered stdout"

        if self._output[1]:
            stderr = repr(self._output[1][0])
            if len(self._output[1]) > 1:
                stderr += " ... strip ...\n"
                stderr += repr(self._output[1][-1])
            stderr = "First and last lines of stderr:\n" + repr(stderr)
        else:
            stderr = "No buffered stderr"

        self._dbg("%s: Buffered output:\n%s\n%s\n%s\n%s",
                  pfx, partial_stdout, partial_stderr, stdout, stderr)
