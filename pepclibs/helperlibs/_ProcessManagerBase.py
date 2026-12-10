# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Base classes for process managers. Process managers provide an interface for executing commands and
managing files and processes. The idea is to have the same API for doing these regardless of whether
the command is executed on the local or remote system.

Public classes overview.

    - 'ProcessBase' - the base class for processes created by a process manager.
    - 'DetachedProcess' - a detached process started by 'run_detached()'.
    - 'ProcessManagerBase' - the base class for process managers.

Public functions overview.

    - 'get_err_prefix()' - generate an exception message prefix for a file-like object.

Public constants overview.

    - 'TIMEOUT' - the default process timeout in seconds.
    - 'DEFAULT_RSYNC_OPTS' - the default options for the 'rsync' command.
"""

from __future__ import annotations

import codecs
import contextlib
import json
import operator
import queue
import re
import shlex
import signal
import threading
import time
import typing
from pathlib import Path

from pepclibs.helperlibs import (
    ClassHelpers,
    Human,
    Logging,
    ToolChecker,
    Trivial,
    _ProcessManagerTypes,
    _SudoIO,
)
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorTimeOut,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence
    from typing import IO, Any, Final, cast

    from pepclibs.helperlibs._ProcessManagerTypes import (
        LsdirSortbyType,
        LsdirTypedDict,
        ProcessManagerProtocol,
        ProcWaitResultJoinType,
        ProcWaitResultNoJoinType,
        ProcWaitResultType,
    )

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# The default process timeout in seconds.
TIMEOUT: Final = 24 * 60 * 60

# Default options for the 'rsync' command.
DEFAULT_RSYNC_OPTS: Final = "-rlD"

# The line that tells the child shell of a detached process to run the command.
_DETACH_GO: Final = "go"

# The first and the longest interval in seconds between exit code checks in 'wait_exitcode()'.
_WAIT_EXITCODE_MIN_INTERVAL: Final = 0.1
_WAIT_EXITCODE_MAX_INTERVAL: Final = 2.0

def get_err_prefix(fobj: IO, method_name: str) -> str:
    """
    Generate an exception message prefix for a file-like object that will be wrapped by
    'ClassHelpers.WrapExceptions'.

    Args:
        fobj: The file-like object to generate the prefix for.
        method_name: The name of the method that raised the exception.

    Returns:
        The exception message prefix string.
    """

    return f"Method '{method_name}()' failed for '{fobj.name}'"

class ProcessBase(ClassHelpers.SimpleCloseContext):
    """
    The base class for representing a process created and managed by a process manager.

    Subclasses must satisfy the 'ProcessProtocol' protocol defined in '_ProcessManagerTypes'.

    Public methods overview.

    1. Waiting for the process.
        - 'poll()' - check if the process is still running.
        - 'wait()' - wait for the process to exit or produce output.
        - 'wait_join()' - same as 'wait(join=True)'.
        - 'wait_nojoin()' - same as 'wait(join=False)'.
    2. Miscellaneous.
        - 'get_cmd_failure_msg()' - format a message describing that the command exited or failed.
        - 'close()' - uninitialize the class instance.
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
        self.stdin = streams[0]

        self.timeout: int | float = TIMEOUT
        self.hostname = pman.hostname
        self.hostmsg = pman.hostmsg

        # ID of the running process. Should be set by the child class. Set to -1 if unknown.
        self.pid: int = -1

        # Exit code of the process ('None' if it is still running).
        self.exitcode: int | None = None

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

        # The threads fetching data from the stdout/stderr streams of the process.
        self._threads: list[threading.Thread | None] = [None, None]

        # The queue for passing process output from stream fetcher threads.
        self._queue: queue.Queue | None = None

        if self.stdin:
            if not getattr(self.stdin, "name", None):
                self.stdin.name = "stdin"
            wrapped = ClassHelpers.WrapExceptions(self.stdin, get_err_prefix=get_err_prefix)
            if typing.TYPE_CHECKING:
                self.stdin = cast(IO[bytes], wrapped)
            else:
                self.stdin = wrapped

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

    def close(self):
        """
        Free allocated resources.

        If the process is still running, kill it before freeing resources. Delegates to
        'self._kill()', which must be implemented by the subclass.
        """

        self._dbg("ProcessBase.close()")

        if hasattr(self, "_threads_exit"):
            # Make sure the threads exit before killing the process.
            self._threads_exit = True

        if self.exitcode is None and self.pid != -1:
            self._kill()

        unref_attrs = ("pman", "pobj", "_streams", "stdin", "_threads")
        ClassHelpers.close(self, unref_attrs=unref_attrs)

    def _kill(self):
        """
        Kill the process.

        Subclasses must implement this method. The implementation should kill 'self.pid' using
        whatever strategy is appropriate for the process type.
        """

        raise NotImplementedError("ProcessBase._kill()")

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
            timeout: Maximum amount of seconds to wait for an item. If 0, wait indefinitely.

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

    def _handle_queue_item(self,
                           streamid: int,
                           data: str,
                           capture_output: bool = True,
                           output_fobjs: Sequence[IO[str] | None] = (None, None)):
        """
        Handle a queue item returned by '_get_next_queue_item()'.

        Extract full lines from a stream output data (taking into account the partial line from the
        previous invocation) and write them to the given file-like objects. Update the internal
        state (partial line, line counters, etc).

        Args:
            streamid: The stream ID the data belongs to.
            data: The stream output data to handle.
            capture_output: Whether to store the processed lines in the internal output buffer.
            output_fobjs: Tuple of file-like objects for writing the full lines, one for each stream
                          (do not write if 'None').
        """

        self._dbg("ProcessBase._handle_queue_item(): Got data from stream %d:\n%s",
                  streamid, repr(data))

        lines, self._partial[streamid] = Trivial.extract_full_lines(self._partial[streamid] + data)
        if lines and self._partial[streamid]:
            self._dbg("ProcessBase._handle_queue_item(): stream %d: full lines:\n%s\n"
                      "partial line: %s", streamid, repr(lines), repr(self._partial[streamid]))

        self._lines_cnt[streamid] += len(lines)

        if capture_output:
            for line in lines:
                self._output[streamid].append(line)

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

    def poll(self) -> int | None:
        """
        Check if the process is still running.

        Returns:
            The exit status of the process, or 'None' if the process is still running.
        """

        raise NotImplementedError("ProcessBase.poll()")

    def _wait(self,
              timeout: float = 0,
              capture_output: bool = True,
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              lines: tuple[int, int] = (0, 0)) -> list[list[str]]:
        """
        Wait for the process to complete and optionally capture its output.

        Implement the 'wait()' method, the matching arguments are similar.

        Args:
            timeout: Maximum time to wait for the process to complete. If 0, wait indefinitely.
            capture_output: If True, capture and return the process stdout and stderr.
            output_fobjs: A tuple of file-like objects to write stdout and stderr to, respectively.
                          Not affected by 'capture_output'.
            lines: A tuple specifying the maximum number of lines to capture from stdout and stderr.

        Returns:
            A list containing two lists: the captured stdout lines and stderr lines.
        """

        raise NotImplementedError("ProcessBase._wait()")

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
                     positive floating-point number. Defaults to 'TIMEOUT'. If 0, check the process
                     status, possibly grab the available output, and return immediately. Save the
                     used timeout in 'self.timeout'.
            capture_output: Determine whether to capture the process output. If False, discard the
                            output and return empty strings for stdout and stderr.
            output_fobjs: A tuple of two file-like objects to echo the process stdout and stderr
                          output to. If not specified, do not echo the output. This argument is
                          independent of 'capture_output'.
            lines: The number of lines from stdout and stderr to wait for. A tuple where the first
                   element is the stdout line limit and the second is the stderr line limit. For
                   example, 'lines=(1, 5)' will wait for one full line in stdout or five full lines
                   in stderr (or wait until timeout, whatever happens first). Value 0 means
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
            A 'ProcWaitResultType' named tuple containing:
                - stdout: Captured stdout output as a string or list of strings (depending on
                  'join'). Empty list of strings if 'capture_output' is 'False'.
                - stderr: Captured stderr output as a string or list of strings (depending on
                  'join'). Empty list of strings if 'capture_output' is 'False'.
                - exitcode: Exit code of the process, or 'None' if the process did not exit.
        """

        if timeout is None:
            timeout = TIMEOUT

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

        stdout: str | list[str]
        stderr: str | list[str]
        if join:
            stdout = stderr = ""
        else:
            stdout = stderr = []

        if self._process_is_done():
            return _ProcessManagerTypes.ProcWaitResultType(stdout=stdout, stderr=stderr,
                                                           exitcode=self.exitcode)

        if not self._queue:
            self._queue = queue.Queue()
            for streamid in (0, 1):
                if self._streams[streamid]:
                    assert self._threads[streamid] is None
                    try:
                        thread = threading.Thread(target=self._stream_fetcher,
                                                  name='stream-fetcher',
                                                  args=(streamid,), daemon=True)
                        thread.start()
                    except BaseException as err:
                        errmsg = Error(str(err)).indent(2)
                        raise Error(f"Failed to start the stream fetcher thread:\n{errmsg}\n"
                                    f"PID: {self.pid}\nCommand: {self.cmd}") from err
                    self._threads[streamid] = thread
        else:
            self._dbg("ProcessBase.wait(): Queue is empty: %s", self._queue.empty())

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

        if self._process_is_done():
            exitcode = self.exitcode
            if self._partial[0]:
                output[0].append(self._partial[0])
                self._partial[0] = ""
            if self._partial[1]:
                output[1].append(self._partial[1])
                self._partial[1] = ""
        else:
            exitcode = None

        if output[0]:
            stdout = output[0]
            if join:
                stdout = "".join(stdout)
        if output[1]:
            stderr = output[1]
            if join:
                stderr = "".join(stderr)

        if self.debug:
            sout = "".join(output[0])
            serr = "".join(output[1])
            self._dbg("ProcessBase.wait(): Returning: exitcode %s, stdout:\n%s\nstderr:\n%s",
                      str(exitcode), repr(sout), repr(serr))

        return _ProcessManagerTypes.ProcWaitResultType(stdout=stdout, stderr=stderr,
                                                       exitcode=exitcode)

    def wait_join(self,
                  timeout: float | None = None,
                  capture_output: bool = True,
                  output_fobjs: Sequence[IO[str] | None] = (None, None),
                  lines: tuple[int, int] = (0, 0)) -> ProcWaitResultJoinType:
        """
        Same as 'wait(join=True)', provided for convenience and more deterministic return type.
        """

        res = self.wait(timeout=timeout, capture_output=capture_output, output_fobjs=output_fobjs,
                        lines=lines, join=True)

        if typing.TYPE_CHECKING:
            stdout = cast(str, res.stdout)
            stderr = cast(str, res.stderr)
        else:
            stdout = res.stdout
            stderr = res.stderr

        return _ProcessManagerTypes.ProcWaitResultJoinType(stdout=stdout, stderr=stderr,
                                                           exitcode=res.exitcode)

    def wait_nojoin(self,
                    timeout: float | None = None,
                    capture_output: bool = True,
                    output_fobjs: Sequence[IO[str] | None] = (None, None),
                    lines: tuple[int, int] = (0, 0)) -> ProcWaitResultNoJoinType:
        """
        Same as 'wait(join=False)', provided for convenience and more deterministic return type.
        """

        res = self.wait(timeout=timeout, capture_output=capture_output, output_fobjs=output_fobjs,
                        lines=lines, join=False)

        if typing.TYPE_CHECKING:
            stdout = cast(list[str], res.stdout)
            stderr = cast(list[str], res.stderr)
        else:
            stdout = res.stdout
            stderr = res.stderr

        return _ProcessManagerTypes.ProcWaitResultNoJoinType(stdout=stdout, stderr=stderr,
                                                             exitcode=res.exitcode)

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
                timeout = TIMEOUT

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

def _parse_proc_stat(stat: str, what: str) -> tuple[int, str, int, int]:
    """
    Parse the contents of a '/proc/<pid>/stat' file.

    Args:
        stat: The contents of the '/proc/<pid>/stat' file.
        what: A description of the file for error messages.

    Returns:
        A tuple of the PID, the process state, the process group ID, and the process start time in
        clock ticks since boot.

    Raises:
        ErrorBadFormat: 'stat' is not in the '/proc/<pid>/stat' format.
    """

    # The process name is in parentheses and may contain spaces and parentheses, so split the
    # fields after the last closing parenthesis.
    pid_and_name, sep, rest = stat.rpartition(")")
    fields = rest.split()
    if not sep or len(fields) < 20:
        raise ErrorBadFormat(f"Bad contents of {what}:\n{stat}")

    pid = Trivial.str_to_int(pid_and_name.split("(")[0].strip(), base=10, what=f"PID in {what}")
    pgid = Trivial.str_to_int(fields[2], base=10, what=f"process group ID in {what}")
    start_time = Trivial.str_to_int(fields[19], base=10, what=f"start time in {what}")
    return pid, fields[0], pgid, start_time

class DetachedProcess:
    """
    Represent a detached process and provide methods to check, signal, and collect its results.

    In Unix terms, a detached process runs in its own session and process group, with no
    controlling terminal and no standard streams connected to the process that started it. It is
    not a child of that process, so the hangup of the starting process or its SSH session does not
    reach it, and its exit code cannot be collected with 'wait()'.

    In process manager terms, the detached process has its standard input from '/dev/null', its
    standard output goes to a file, and its standard error goes to the same file or to a separate
    file. A wrapper shell waits for the detached process, and optionally writes its exit code to an
    exit code file, because 'wait()' is not available.

    Public methods overview.

    1. Process state.
        - 'is_running()' - check whether the process is running.
        - 'signal()' - send a signal to the process and its process group.
        - 'get_exitcode()' - return the exit code of the process.
        - 'wait_exitcode()' - wait for the process to finish and return its exit code.
    2. Process output.
        - 'read_stdout()' - return the standard output of the process.
        - 'read_stderr()' - return the standard error of the process.

    Notes:
        - The 'pman' attribute is the process manager used for operations on the process. Replace
          it to use a different process manager, for example after an SSH connection to the host
          breaks and a new one is opened.
        - After a process exits, the kernel may give its PID to a new, unrelated process. To tell
          them apart, the object also stores the process start time. The methods compare it with
          the start time of the process that currently has the PID. If they differ, the detached
          process has exited, and the methods do not touch the new process.
    """

    def __init__(self,
                 pman: ProcessManagerProtocol,
                 cmd: str,
                 pid: int,
                 pgid: int,
                 start_time: int,
                 wrapper_start_time: int,
                 stdout_path: Path,
                 stderr_path: Path | None,
                 exitcode_path: Path | None,
                 su: bool):
        """
        Initialize a class instance. Use 'ProcessManagerBase.run_detached()' to start a detached
        process and create the instance.

        Args:
            pman: The process manager to use for operations on the process.
            cmd: The command that the process runs.
            pid: The PID of the process.
            pgid: The ID of the process group of the process, which is the PID of the wrapper
                  shell that waits for the process. The process group also includes the processes
                  that the process starts.
            start_time: The process start time in clock ticks since boot, from field 22 of
                        '/proc/<pid>/stat'. Must be read when the process is known to run,
                        because a later read may find a different process with the same PID.
            wrapper_start_time: The start time of the wrapper shell, the same way as 'start_time'.
            stdout_path: Path to the file with the process standard output, and with the standard
                         error if 'stderr_path' is 'None'.
            stderr_path: Path to the file with the process standard error, or 'None' if the
                         standard error goes to 'stdout_path'.
            exitcode_path: Path to the file the process writes its exit code to when it finishes,
                           or 'None' if the process does not write the exit code.
            su: Whether the process runs with superuser privileges.
        """

        self.pman = pman
        self.cmd = cmd
        self.pid = pid
        self.pgid = pgid
        self.start_time = start_time
        self.wrapper_start_time = wrapper_start_time
        self.stdout_path = stdout_path
        self.stderr_path = stderr_path
        self.exitcode_path = exitcode_path
        self.su = su

    def _is_pid_running(self, pid: int, start_time: int) -> bool:
        """
        Check whether a process with a known start time is running.

        Args:
            pid: The PID of the process.
            start_time: The start time of the process, the same way as 'self.start_time'.

        Returns:
            True if the process is running, False if it exited or the PID belongs to a different
            process.
        """

        stat_path = f"/proc/{pid}/stat"
        try:
            stat = self.pman.read_file(stat_path)
        except ErrorNotFound:
            return False
        except Error:
            # The process may exit after the file is opened but before it is read, and then the
            # read fails.
            if not self.pman.exists(stat_path):
                return False
            raise

        _, state, _, cur_start_time = _parse_proc_stat(stat, f"'{stat_path}'{self.pman.hostmsg}")
        if cur_start_time != start_time:
            return False

        # A zombie process has exited and waits for its parent to collect its exit status.
        return state != "Z"

    def is_running(self) -> bool:
        """
        Check whether the process is running.

        Returns:
            True if the process is running, False if it exited.

        Notes:
            - Only the process itself is checked, not the processes it started. They may keep
              running after the process exits.
        """

        return self._is_pid_running(self.pid, self.start_time)

    def signal(self, sig: signal.Signals = signal.SIGTERM) -> bool:
        """
        Send a signal to the process and to all processes in its process group.

        Args:
            sig: The signal to send.

        Returns:
            True if the signal was sent, False if the process is not running.
        """

        if not self.is_running():
            return False

        cmd = f"kill -{int(sig)} -- -{self.pgid}"
        try:
            self.pman.run_verify(cmd, intsh=False, su=self.su)
        except Error:
            # The process and its process group may exit after the 'is_running()' check and before
            # 'kill' runs.
            if not self.is_running():
                return False
            raise

        return True

    def get_exitcode(self) -> int | None:
        """
        Return the exit code of the process.

        Returns:
            The exit code of the process, or 'None' if the wrapper shell has not written it yet.

        Raises:
            ErrorBadFormat: The exit code file does not contain an integer.

        Notes:
            - The wrapper shell writes the exit code right after the process exits, so this method
              may return 'None' for a short time after 'is_running()' returns False.
            - The wrapper shell does not write the exit code if a signal from 'signal()' kills it.
            - Use 'wait_exitcode()' to wait for the exit code.
        """

        if not self.exitcode_path:
            raise Error(f"The exit code of the detached process is not available, because it was "
                        f"started without an exit code file. The command is:\n  {self.cmd}")

        try:
            text = self.pman.read_file(self.exitcode_path).strip()
        except ErrorNotFound:
            return None

        # The process may be in the middle of writing the file.
        if not text:
            return None

        what = f"exit code in '{self.exitcode_path}'{self.pman.hostmsg}"
        return Trivial.str_to_int(text, base=10, what=what)

    def wait_exitcode(self, timeout: float) -> int:
        """
        Wait for the process to finish and return its exit code.

        Args:
            timeout: The maximum time to wait in seconds. If 0, check once, and raise
                     'ErrorTimeOut' if the process has not finished.

        Returns:
            The exit code of the process.

        Raises:
            ErrorTimeOut: The process did not finish, or the wrapper shell did not write the exit
                          code, within 'timeout'.
            ErrorBadFormat: The exit code file does not contain an integer.

        Notes:
            - If the wrapper shell exited without writing the exit code, raise 'Error' right away.
              The exit code will never be written in this case, so waiting for 'timeout' is
              pointless. For example, 'signal()' kills the wrapper shell.
            - Poll the exit code file, starting at 0.1 seconds between checks and doubling the
              interval up to 2 seconds. So the method may return up to 2 seconds after the process
              finishes.
            - Use the 'pman' attribute for every check, so the method keeps working even if 'pman'
              is replaced.
        """

        if timeout < 0:
            raise Error(f"Bad timeout value {timeout}, must be greater than or equal to 0")

        deadline = time.monotonic() + timeout
        interval = _WAIT_EXITCODE_MIN_INTERVAL

        while True:
            exitcode = self.get_exitcode()
            if exitcode is not None:
                return exitcode

            if not self._is_pid_running(self.pgid, self.wrapper_start_time):
                # The wrapper shell may have written the exit code and exited after the read.
                exitcode = self.get_exitcode()
                if exitcode is not None:
                    return exitcode

                if self.is_running():
                    status = "The process runs, but the wrapper shell that waits for it exited"
                else:
                    status = "The process and the wrapper shell that waited for it exited"
                raise Error(f"The exit code of the detached process with PID {self.pid}"
                            f"{self.pman.hostmsg} will never be available:\n{status} without "
                            f"writing the exit code, for example because 'signal()' killed the "
                            f"wrapper shell. The command is:\n  {self.cmd}")

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            time.sleep(min(interval, remaining))
            interval = min(interval * 2, _WAIT_EXITCODE_MAX_INTERVAL)

        if self.is_running():
            status = "is still running"
        else:
            status = "exited, but the wrapper shell has not written its exit code yet"
        raise ErrorTimeOut(f"The detached process with PID {self.pid}{self.pman.hostmsg} "
                           f"{status} after {Human.duration(timeout)}. The command is:\n"
                           f"  {self.cmd}")

    def read_stdout(self) -> str:
        """
        Return the contents of the file with the process standard output, and with the standard
        error if there is no separate standard error file.

        Returns:
            The contents of the standard output file.
        """

        return self.pman.read_file(self.stdout_path)

    def read_stderr(self) -> str:
        """
        Return the contents of the file with the process standard error.

        Returns:
            The contents of the standard error file.
        """

        if not self.stderr_path:
            raise Error(f"The detached process has no separate standard error file, its standard "
                        f"error goes to the standard output file. The command is:\n  {self.cmd}")

        return self.pman.read_file(self.stderr_path)

class ProcessManagerBase(ClassHelpers.SimpleCloseContext):
    """
    Base class for process managers.

    Process managers provide an interface for executing commands and managing files and processes.
    The idea is to have the same API for doing these regardless of whether the command is executed
    on the local or remote system.

    Subclasses must satisfy the 'ProcessManagerProtocol' protocol defined in
    '_ProcessManagerTypes'.

    Public methods overview.

    1. Running commands.
        - 'run_async()' - run a command without waiting for it to finish.
        - 'run()' - run a command and wait for it to finish.
        - 'run_join()' - same as 'run(join=True)'.
        - 'run_nojoin()' - same as 'run(join=False)'.
        - 'run_verify()' - run a command, wait for it to finish, and verify its success.
        - 'run_verify_join()' - same as 'run_verify(join=True)'.
        - 'run_verify_nojoin()' - same as 'run_verify(join=False)'.
        - 'run_detached()' - run a command detached from the process manager.
        - 'get_cmd_failure_msg()' - format a message describing that the command exited or failed.
    2. Copying files.
        - 'rsync()' - copy files with the 'rsync' tool.
        - 'get()' - copy a file or directory from the host.
        - 'put()' - copy a file or directory to the host.
    3. Reading and opening files.
        - 'open()' - open a file in text mode.
        - 'openb()' - open a file in binary mode.
        - 'read_file()' - read a file.
    4. Creating and removing files.
        - 'mkdir()' - create a directory.
        - 'mksocket()' - create a Unix socket file.
        - 'mkfifo()' - create a named pipe.
        - 'mkdtemp()' - create a temporary directory.
        - 'mkdtemp_ctx()' - create a temporary directory and remove it on context exit.
        - 'unlink()' - remove a file.
        - 'rmtree()' - recursively remove a file or directory.
    5. Querying paths.
        - 'lsdir()' - yield directory entries.
        - 'exists()' - check if a path exists.
        - 'is_file()' - check if a path is a regular file.
        - 'is_dir()' - check if a path is a directory.
        - 'is_exe()' - check if a path is an executable file.
        - 'is_socket()' - check if a path is a Unix socket file.
        - 'is_fifo()' - check if a path is a named pipe.
        - 'get_mtime()' - get the modification time of a file or directory.
        - 'abspath()' - resolve a path to an absolute real path.
        - 'which()' - find the full path of a program in 'PATH'.
        - 'which_or_none()' - same as 'which()', but return None if the program is not found.
    6. Miscellaneous.
        - 'has_passwdless_sudo()' - check if 'sudo' works without a password.
        - 'is_superuser()' - check if operations run as a superuser.
        - 'get_python_path()' - return the path to the Python interpreter.
        - 'time_time()' - return the current time in seconds since the epoch.
        - 'get_envar()' - return the value of an environment variable.
        - 'close()' - uninitialize the class instance.

    Notes:
        - The run methods pass a string command to a shell, which interprets it once, as if it were
          typed in a shell. Shell syntax, such as pipes, ';', and '$VAR', works. The caller must
          quote the command arguments that may contain spaces or shell metacharacters, for
          example with 'shlex.quote()'.
        - A 'pathlib.Path' command is the file to execute. The run methods quote it, so it cannot
          include arguments.
        - The run methods quote what they add to the command, such as the 'cwd' path and the
          'env' values. They do not change the command itself.
        - The 'env' variables are added to the environment of the process and do not replace it.
          The 'env' names must be valid shell variable names.
    """

    def __init__(self):
        """Initialize the class instance."""

        # Whether the process manager is managing a remote host.
        self.is_remote = False

        # Whether the process manager is managing an emulated host.
        self.is_emulated = False

        # The hostname of the host.
        self.hostname = "localhost"

        # The message referring to the host to add to error messages.
        self.hostmsg = ""

        # Path to Python interpreter.
        self._python_path: Path | None = None

        # If True, the process manager has root access to the host.
        self._is_root: bool | None = None

        # If True, the process manager can execute commands with 'sudo' without a password.
        self._passwdless_sudo: bool | None = None

        # If True, the 'env' tool supports the '--default-signal' option.
        self._env_default_signal: bool | None = None

    def _check_passwdless_sudo(self) -> bool:
        """
        Check if the process manager can execute commands with 'sudo' without a password.

        Returns:
            True if the process manager can execute commands with 'sudo' without a password, False
            otherwise.
        """

        _, _, exitcode = self.run("sudo -n true", timeout=32)
        return exitcode == 0

    def has_passwdless_sudo(self) -> bool:
        """
        Check if the process manager can execute commands with 'sudo' without a password.

        Returns:
            True if the process manager can execute commands with 'sudo' without a password, False
            otherwise.

        Raises:
            ErrorTimeOut: Failed to determine whether passwordless 'sudo' is available.
        """

        if self._passwdless_sudo is None:
            self._passwdless_sudo = self._check_passwdless_sudo()
        return self._passwdless_sudo

    def _check_env_default_signal(self):
        """
        Check that the 'env' tool supports the '--default-signal' option.

        Raises:
            ErrorNotSupported: The 'env' tool does not support the '--default-signal' option.
        """

        # The '--default-signal' option needs GNU coreutils 8.31 or newer. A shell cannot reset
        # signals ignored at its start. If older hosts have to be supported, use Python 3.8+:
        #
        #   exec python3 -c 'import os, signal, sys; [signal.signal(s, signal.SIG_DFL) for s in
        #   signal.valid_signals() - {signal.SIGKILL, signal.SIGSTOP}];
        #   os.execvp("sh", ["sh", "-c", sys.argv[1]])' '<cmd>'
        #
        # Resetting all signals matters, because Python ignores SIGPIPE and SIGXFSZ at start.
        if self._env_default_signal is None:
            _, _, exitcode = self.run("env --default-signal true", timeout=32)
            self._env_default_signal = exitcode == 0

        if not self._env_default_signal:
            raise ErrorNotSupported(f"The 'env' tool{self.hostmsg} does not support the "
                                    f"'--default-signal' option, which needs GNU coreutils 8.31 "
                                    f"or newer")

    def _check_is_root(self) -> bool:
        """
        Check if the process manager has root access to the host.

        Returns:
            True if the process manager has root access, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase._check_is_root()")

    def is_superuser(self) -> bool:
        """
        Check if the process manager operations run as a superuser.

        Returns:
            True if the process manager has superuser access, False otherwise.

        Raises:
            ErrorTimeOut: Failed to determine the superuser status.
        """

        if self._is_root is None:
            self._is_root = self._check_is_root()
        return self._is_root

    @staticmethod
    def _check_env(env: dict[str, str] | None):
        """
        Check that the environment variable names are valid shell variable names.

        Args:
            env: The environment variables to check.

        Raises:
            ErrorBadFormat: An environment variable name is not a valid shell variable name.
        """

        if not env:
            return

        for key in env:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ErrorBadFormat(f"Bad environment variable name '{key}': Use only letters, "
                                     f"digits, and underscores, and do not start with a digit")

    @staticmethod
    def _format_env_exports(env: dict[str, str] | None) -> str:
        """
        Format shell commands that export environment variables.

        Args:
            env: The environment variables to export.

        Returns:
            The 'export' commands, each followed by '; ', or an empty string if 'env' is empty.
        """

        if not env:
            return ""
        return "".join(f"export {key}={shlex.quote(str(value))}; " for key, value in env.items())

    @staticmethod
    def _cmd_to_str(cmd: str | Path) -> str:
        """
        Convert a command to a shell command line.

        Args:
            cmd: The command. A string is a shell command line. A 'pathlib.Path' is the file to
                 execute.

        Returns:
            The shell command line. A 'pathlib.Path' is quoted, so that it is executed as one
            file even if it contains spaces or shell metacharacters.
        """

        if isinstance(cmd, Path):
            return shlex.quote(str(cmd))
        return cmd

    @staticmethod
    def _format_sudo_cmd(cmd: str | Path,
                         cwd: str | Path | None = None,
                         env: dict[str, str] | None = None) -> str:
        """
        Modify the command so that it runs with superuser privileges.

        Args:
            cmd: The command to be executed.
            cwd: The working directory to switch to before executing the command.
            env: Environment variables to set before executing the command.

        Returns:
            Command that runs the original command with superuser privileges.
        """

        prefix = ProcessManagerBase._format_env_exports(env)
        if cwd:
            prefix += f"cd {shlex.quote(str(cwd))} && "

        cmd = prefix + str(cmd)
        return "sudo sh -c " + shlex.quote(str(cmd))

    def run_async(self,
                  cmd: str | Path,
                  cwd: str | Path | None = None,
                  intsh: bool = False,
                  stdin: IO | None = None,
                  stdout: IO | None = None,
                  stderr: IO | None = None,
                  env: dict[str, str] | None = None,
                  newgrp: bool = False,
                  su: bool = False) -> ProcessBase:
        """
        Execute a command asynchronously without waiting for it to complete.

        Args:
            cmd: The command to execute. A string is a shell command line, and the caller quotes its
                 arguments. A 'pathlib.Path' is the file to execute.
            cwd: The working directory for the process.
            intsh: If True, use an existing interactive shell or create a new one. Only one
                   asynchronous process can run in an interactive shell at a time. It takes less
                   time to start a new process in an existing interactive shell, because it does not
                   require creating a new shell.
            stdin: Standard input stream for the process (file-like object).
            stdout: Standard output stream for the process (file-like object).
            stderr: Standard error stream for the process (file-like object).
            env: Environment variables to add to the environment of the process. The names must be
                 valid shell variable names.
            newgrp: Create a new group for the process, as opposed to using the parent process
                    group.
            su: If True, execute the command with superuser privileges.

        Returns:
            A process object (subclass of 'ProcessBase') representing the asynchronous process.

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: Failed to determine the superuser status.
        """

        raise NotImplementedError("ProcessManagerBase.run_async()")

    def run(self,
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
        """
        Execute a command and wait for it to finish.

        Args:
            cmd: The command to execute. A string is a shell command line, and the caller quotes its
                 arguments. A 'pathlib.Path' is the file to execute.
            timeout: Maximum amount of seconds to wait for the command to complete. Raises
                     'ErrorTimeOut' if the command exceeds this time. Defaults to 'TIMEOUT'.
            capture_output: If True, capture and return the process stdout and stderr.
            mix_output: If True, combine standard output and error streams into stdout.
            join: Return captured output as a single string if True, or as a list of lines if False.
                  Trailing newlines are preserved.
            output_fobjs: A tuple of two file-like objects to echo stdout and stderr. If
                         'mix_output' is True, the second object is ignored, and all output is
                         echoed to the first. Not affected by 'capture_output'.
            cwd: The working directory for the process.
            intsh: Use an existing interactive shell if True, or a new shell if False. The former
                   requires less time to start a new process, as it does not require creating a new
                   shell.
            env: Environment variables to add to the environment of the process. The names must be
                 valid shell variable names.
            newgrp: Create a new group for the process, as opposed to using the parent process
                    group.
            su: If True, execute the command with superuser privileges.

        Returns:
            A 'ProcWaitResultType' named tuple with the following elements:
                - exitcode: The exit code of the executed command.
                - stdout: The standard output of the executed command (either a string or a list of
                          line, depending on 'join').
                - stderr: The standard error of the executed command (either a string or a list of
                          line, depending on 'join').

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: The timeout expired before the command completed.

        Notes:
            - If 'mix_output' is True, the 'stderr' part of the returned tuple will be an empty
              string or list.
            - If 'capture_output' is False, both 'stdout' and 'stderr' in the returned tuple will be
              empty strings or lists.
        """

        raise NotImplementedError("ProcessManagerBase.run()")

    def run_join(self,
                 cmd: str | Path,
                 timeout: float | None = None,
                 capture_output: bool = True,
                 mix_output: bool = False,
                 output_fobjs: Sequence[IO[str] | None] = (None, None),
                 cwd: str | Path | None = None,
                 intsh: bool = True,
                 env: dict[str, str] | None = None,
                 newgrp: bool = False,
                 su: bool = False) -> ProcWaitResultJoinType:
        """
        Same as 'run(join=True)', provided for convenience and more deterministic return type.

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: The timeout expired before the command completed.
        """

        res = self.run(cmd, timeout=timeout, capture_output=capture_output,
                       mix_output=mix_output, join=True, output_fobjs=output_fobjs, cwd=cwd,
                       intsh=intsh, env=env, newgrp=newgrp, su=su)

        if typing.TYPE_CHECKING:
            stdout = cast(str, res.stdout)
            stderr = cast(str, res.stderr)
        else:
            stdout = res.stdout
            stderr = res.stderr

        return _ProcessManagerTypes.ProcWaitResultJoinType(stdout=stdout, stderr=stderr,
                                                           exitcode=res.exitcode)

    def run_nojoin(self,
                   cmd: str | Path,
                   timeout: float | None = None,
                   capture_output: bool = True,
                   mix_output: bool = False,
                   output_fobjs: Sequence[IO[str] | None] = (None, None),
                   cwd: str | Path | None = None,
                   intsh: bool = True,
                   env: dict[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> ProcWaitResultNoJoinType:
        """
        Same as 'run(join=False)', provided for convenience and more deterministic return type.

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: The timeout expired before the command completed.
        """

        res = self.run(cmd, timeout=timeout, capture_output=capture_output,
                       mix_output=mix_output, join=False, output_fobjs=output_fobjs, cwd=cwd,
                       intsh=intsh, env=env, newgrp=newgrp, su=su)

        if typing.TYPE_CHECKING:
            stdout = cast(list[str], res.stdout)
            stderr = cast(list[str], res.stderr)
        else:
            stdout = res.stdout
            stderr = res.stderr

        return _ProcessManagerTypes.ProcWaitResultNoJoinType(stdout=stdout, stderr=stderr,
                                                             exitcode=res.exitcode)

    def run_verify(self,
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
                   su: bool = False) -> tuple[str | list[str], str | list[str]]:
        """
        Execute a command and wait for it to finish and verify its success. Similar to 'run()', but
        it with a verification step. Refer to the 'run()' method for a more verbose argument
        descriptions.

        Args:
            cmd: The command to execute. A string is a shell command line, and the caller quotes its
                 arguments. A 'pathlib.Path' is the file to execute.
            timeout: The maximum time to wait for the command to complete.
            capture_output: Whether to capture the command output.
            mix_output: Whether to merge stdout and stderr into a single stream.
            join: Whether to join the output streams
            output_fobjs: File-like objects to write the command stdout and stderr to.
            cwd: The working directory to execute the command in.
            intsh: Use an existing interactive shell if True, or a new shell if False. The former
                   requires less time to start a new process, as it does not require creating a new
                   shell.
            env: Environment variables to add to the environment of the process. The names must be
                 valid shell variable names.
            newgrp: Create a new group for the process, as opposed to using the parent process
                    group.
            su: If True, execute the command with superuser privileges.

        Returns:
            A tuple of:
                - stdout: The standard output of the executed command (either a string or a list of
                          line, depending on 'join').
                - stderr: The standard error of the executed command (either a string or a list of
                          line, depending on 'join').

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: The timeout expired before the command completed.
        """

        raise NotImplementedError("ProcessManagerBase.run_verify()")

    def run_verify_join(self,
                        cmd: str | Path,
                        timeout: float | None = None,
                        capture_output: bool = True,
                        mix_output: bool = False,
                        output_fobjs: Sequence[IO[str] | None] = (None, None),
                        cwd: str | Path | None = None,
                        intsh: bool = True,
                        env: dict[str, str] | None = None,
                        newgrp: bool = False,
                        su: bool = False) -> tuple[str, str]:
        """
        Same as 'run_verify(join=True)', provided for convenience and more deterministic return
        type.

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: The timeout expired before the command completed.
        """

        res = self.run_verify(cmd, timeout=timeout, capture_output=capture_output,
                              mix_output=mix_output, join=True, output_fobjs=output_fobjs,
                              cwd=cwd, intsh=intsh, env=env, newgrp=newgrp, su=su)
        if typing.TYPE_CHECKING:
            return cast(tuple[str, str], res)
        return res

    def run_verify_nojoin(self,
                          cmd: str | Path,
                          timeout: float | None = None,
                          capture_output: bool = True,
                          mix_output: bool = False,
                          output_fobjs: Sequence[IO[str] | None] = (None, None),
                          cwd: str | Path | None = None,
                          intsh: bool = True,
                          env: dict[str, str] | None = None,
                          newgrp: bool = False,
                          su: bool = False) -> tuple[list[str], list[str]]:
        """
        Same as 'run_verify(join=False)', provided for convenience and more deterministic return
        type.

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorTimeOut: The timeout expired before the command completed.
        """

        res = self.run_verify(cmd, timeout=timeout, capture_output=capture_output,
                              mix_output=mix_output, join=False, output_fobjs=output_fobjs,
                              cwd=cwd, intsh=intsh, env=env, newgrp=newgrp, su=su)
        if typing.TYPE_CHECKING:
            return cast(tuple[list[str], list[str]], res)
        return res

    @staticmethod
    def _format_detached_cmd(cmd: str,
                             stdout_path: Path,
                             stderr_path: Path | None,
                             exitcode_path: Path | None,
                             cwd: str | Path,
                             env: dict[str, str] | None) -> str:
        """
        Format the start command that runs 'cmd' as a detached process. The arguments are the same
        as in 'run_detached()'.

        The caller runs the start command and has to follow a contract:

        1. Read two lines from the standard output of the start command. The first line is the
           '/proc/<pid>/stat' line of the wrapper shell that waits for the detached process, and
           the second line is the '/proc/<pid>/stat' line of the detached process.
        2. Write a "go" line to the standard input of the start command. Only then does the
           detached process start. On end of file or any other line, the detached process does not
           start.
        3. Wait for the start command to exit.

        This way, the caller has the PID before the detached process starts, and the detached
        process does not start if the caller is interrupted or loses the connection before sending
        "go". If an output or exit code file cannot be created, the start command fails without
        printing the '/proc/<pid>/stat' lines.

        Returns:
            The start command.
        """

        # This method returns the start command, which runs 'cmd' as a detached process. In this
        # comment, "the detached process" is the process that runs 'cmd'. The start command has two
        # parts:
        #
        #   <files part> <setsid part>
        #
        # The files part creates and truncates the standard output, standard error, and exit code
        # files, so that a bad path fails the start command right away. The standard error and exit
        # code files are only there if 'stderr_path' and 'exitcode_path' are provided:
        #
        #   true > 'stdout_path' && [true > 'stderr_path' &&] [true > 'exitcode_path' &&]
        #
        # The setsid part has the following structure:
        #
        #   { setsid sh -c 'wrapper_cmd' 3>&1 </dev/null >'stdout_path' 2>&1 & } 4<&0 | cat
        #
        # With 'stderr_path', '2>&1' is "2>'stderr_path'" instead.
        #
        # The caller runs the start command and has to follow a contract. The wrapper shell and the
        # detached process first print their '/proc/<pid>/stat' lines to the standard output of the
        # start command, so that the caller learns their PIDs and start times. Then the detached
        # process waits for a "go" line on the standard input of the start command. Only after
        # reading "go" does it run 'cmd'. On end of file or any other line, it exits without running
        # 'cmd'. This way, the caller has the PIDs before 'cmd' runs, and 'cmd' does not run if the
        # caller is interrupted or loses the connection before sending "go".
        #
        # The setsid part runs the wrapper shell (described below) as follows:
        #   - '&' runs the wrapper shell in the background, so the start command does not wait for
        #     the detached process to finish.
        #   - The '{ ... }' braces limit '&' to the 'setsid' command. Without them, '&' would put
        #     the whole '&&' list in the background, including the files part, and a bad path
        #     would not fail the start command.
        #   - 'setsid' runs the wrapper shell in a new session and process group. The process group
        #     lets 'DetachedProcess.signal()' reach the detached process and its children, and the
        #     new session prevents terminal signals, such as SIGINT from Ctrl-C or SIGHUP, from
        #     reaching them.
        #   - '| cat' keeps the start command running until the child shell (described below) reads
        #     "go". An SSH server closes the standard input of a command when the command exits.
        #     Without 'cat', the start command would exit right after starting the wrapper shell,
        #     and "go" could not arrive. 'cat' copies the '/proc/<pid>/stat' lines to the standard
        #     output of the start command, and exits when the child shell closes file descriptor 3
        #     after reading "go".
        #
        # The wrapper shell runs with '</dev/null' and ">'stdout_path'", so it cannot talk to the
        # caller through its standard input and output. Instead, the start command gives it copies
        # of the standard input and output of the start command:
        #   - '3>&1' duplicates the standard output of the curly braces to file descriptor 3
        #     before ">'stdout_path'" redirects it. So file descriptor 3 points to the pipe to
        #     'cat', which copies it to the standard output of the start command.
        #   - '4<&0' duplicates the standard input of the start command to file descriptor 4, for
        #     the "go" line. It is outside the curly braces, because the shell gives a background
        #     command '/dev/null' as standard input before applying its own redirections. Inside
        #     the braces, '4<&0' would duplicate '/dev/null'.
        #
        # There are two shells. The wrapper shell starts the child shell and stays until the child
        # shell exits. The child shell talks to the caller and then becomes the detached process.
        # The wrapper shell command is:
        #
        #   cat /proc/$$/stat >&3; sh -c '<child shell command>' & exec 3>&- 4<&-;
        #   wait $![; echo $? > 'exitcode_path']
        #
        #   - 'cat /proc/$$/stat >&3' prints the wrapper shell '/proc/<pid>/stat' line to the
        #     caller. The caller uses its start time to check later whether the wrapper shell still
        #     runs. The wrapper shell prints the line before starting the child shell, so the line
        #     comes before the child shell line.
        #   - 'sh -c ... &' starts the child shell in the background. The child shell inherits
        #     file descriptors 3 and 4.
        #   - 'exec 3>&- 4<&-' closes the wrapper shell copies of file descriptors 3 and 4 right
        #     away, so that only the child shell holds them.
        #   - 'wait $!' waits for the child shell. With 'exitcode_path', 'echo $?' then writes the
        #     child shell exit code, which is the exit code of 'cmd'. The wrapper shell can do this
        #     only because it stays after 'cmd' exits.
        #
        # 'setsid' makes the wrapper shell the leader of a new process group, so the process group
        # ID is the wrapper shell PID. The child shell inherits the process group, but has its own
        # PID, so the detached process PID always differs from the process group ID.
        #
        # The child shell uses file descriptors 3 and 4 for communicating with the caller. The
        # child shell command has three parts:
        #
        #   <handshake part> <setup part> <run part>
        #
        # The handshake part talks to the caller:
        #
        #   cat /proc/$$/stat >&3; read go <&4 && [ "$go" = go ] || exit 1; exec 3>&- 4<&-;
        #
        #   - 'cat /proc/$$/stat >&3' prints the child shell '/proc/<pid>/stat' line to the
        #     caller. The caller uses it to find the PID of the detached process, see below.
        #   - 'read go <&4' waits for the "go" line from the caller. On end of file or any other
        #     line, 'exit 1' exits without running 'cmd'.
        #   - 'exec 3>&- 4<&-' closes file descriptors 3 and 4, which disconnects the child shell
        #     from the caller, so the detached process does not inherit them. The child shell
        #     closes them only after reading "go", because closing file descriptor 3 ends 'cat' and
        #     the start command, see the setsid part.
        #
        # The setup part prepares the environment of the detached process, and each element is
        # optional:
        #
        #   [export <name>=<value>; ...] [cd <cwd> &&]
        #
        # The run part runs 'cmd':
        #
        #   exec env --default-signal sh -c '<cmd>'
        #
        # 'exec' replaces the child shell with 'cmd' in the same process, so the child shell
        # becomes the detached process. The detached process keeps the PID and the start time, so
        # the '/proc/<pid>/stat' line from the handshake part identifies the detached process.
        #
        # 'env --default-signal' makes 'cmd' handle signals the same way as a command started
        # normally, so that, for example, SIGINT from 'DetachedProcess.signal()' stops it. Terminal
        # signals, such as SIGINT from Ctrl-C, still do not reach 'cmd', because it runs in a new
        # session without a controlling terminal.
        #
        # Without 'env --default-signal', 'cmd' would ignore SIGINT and SIGQUIT: a shell without job
        # control starts background commands with these signals ignored, both shells are background
        # commands, and ignored signals are inherited. 'env --default-signal' resets all signals to
        # the default action before 'cmd' starts, and 'cmd' may then set up its own signal handling.

        stdout_path_q = shlex.quote(str(stdout_path))
        stderr_path_q = shlex.quote(str(stderr_path)) if stderr_path else ""
        exitcode_path_q = shlex.quote(str(exitcode_path)) if exitcode_path else ""

        # Format the child shell command first, because the wrapper shell command embeds it, and
        # the setsid part embeds the wrapper shell command.
        handshake_part = "cat /proc/$$/stat >&3; "
        handshake_part += f'read go <&4 && [ "$go" = {_DETACH_GO} ] || exit 1; '
        handshake_part += "exec 3>&- 4<&-; "

        setup_part = ProcessManagerBase._format_env_exports(env)
        if cwd:
            setup_part += f"cd {shlex.quote(str(cwd))} && "

        run_part = f"exec env --default-signal sh -c {shlex.quote(cmd)}"

        child_cmd_q = shlex.quote(handshake_part + setup_part + run_part)
        wrapper_cmd = f"cat /proc/$$/stat >&3; sh -c {child_cmd_q} & exec 3>&- 4<&-; wait $!"
        if exitcode_path:
            wrapper_cmd += f"; echo $? > {exitcode_path_q}"

        # Format the start command.
        files_part = f"true > {stdout_path_q} && "
        if stderr_path:
            files_part += f"true > {stderr_path_q} && "
        if exitcode_path:
            files_part += f"true > {exitcode_path_q} && "

        wrapper_cmd_q = shlex.quote(wrapper_cmd)
        stderr_redirect = f"2>{stderr_path_q}" if stderr_path else "2>&1"
        redirects = f"3>&1 </dev/null >{stdout_path_q} {stderr_redirect}"
        setsid_part = f"{{ setsid sh -c {wrapper_cmd_q} {redirects} & }} 4<&0 | cat"

        return files_part + setsid_part

    def run_detached(self,
                     cmd: str | Path,
                     stdout_path: str | Path,
                     stderr_path: str | Path = "",
                     exitcode_path: str | Path = "",
                     cwd: str | Path = "",
                     env: dict[str, str] | None = None,
                     su: bool = False) -> DetachedProcess:
        """
        Run a command detached from the process manager.

        The command keeps running after the process manager is closed, and after the SSH connection
        to the host breaks. The command standard input is '/dev/null', its standard output goes to
        'stdout_path', and its standard error goes to 'stderr_path' or to 'stdout_path'.

        Starting the command is all or nothing. Either this method returns the 'DetachedProcess'
        object, or it raises an exception and the command does not keep running. This includes
        Ctrl-C during the start and a broken SSH connection before the command starts. If the
        command already started and cannot be killed, for example because the SSH connection broke,
        a warning with the PID is logged.

        Args:
            cmd: The command to execute. A string is a shell command line, and the caller quotes its
                 arguments. A 'pathlib.Path' is the file to execute.
            stdout_path: Path to the file for the command standard output, and for the standard
                         error if 'stderr_path' is empty. The file is truncated.
            stderr_path: Path to the file for the command standard error. The file is truncated.
                         The standard error goes to 'stdout_path' if empty.
            exitcode_path: Path to the file to write the command exit code to when the command
                           finishes. The file is truncated before the command starts. Do not write
                           the exit code if empty.
            cwd: The working directory for the command.
            env: Environment variables to add to the environment of the command. The names must be
                 valid shell variable names.
            su: If True, execute the command with superuser privileges.

        Returns:
            A 'DetachedProcess' object representing the detached process.

        Raises:
            ErrorBadFormat: An 'env' variable name is not a valid shell variable name.
            ErrorPermissionDenied: The command cannot be executed with superuser privileges.
            ErrorNotFound: The 'setsid' tool is not installed.
            ErrorNotSupported: The 'env' tool does not support the '--default-signal' option.
            ErrorTimeOut: Starting the command timed out.

        Notes:
            - The detached process is the command. A wrapper shell waits for the command, and with
              'exitcode_path' writes its exit code.
            - The command starts with the default action for all signals, as a command started
              normally, even though the detached process starts in the background.
        """

        cmd = self._cmd_to_str(cmd)
        self._check_env(env)
        stdout_fpath = Path(stdout_path)
        stderr_fpath = Path(stderr_path) if stderr_path else None
        exitcode_fpath = Path(exitcode_path) if exitcode_path else None

        # The start command reports a missing 'setsid' only to the standard error file of the
        # detached process, so check for it here to give a clear error. The same applies to
        # 'env --default-signal'.
        self.which("setsid")
        self._check_env_default_signal()

        start_cmd = self._format_detached_cmd(cmd, stdout_fpath, stderr_fpath, exitcode_fpath,
                                              cwd, env)

        with self.run_async(start_cmd, intsh=False, su=su) as proc:
            try:
                stdout, stderr, exitcode = proc.wait(lines=(2, 0), join=False)
                stats = [line.strip() for line in stdout if line.strip()]
                if len(stats) < 2:
                    if exitcode is None:
                        raise ErrorTimeOut(proc.get_cmd_failure_msg(stdout, stderr, exitcode))
                    if exitcode != 0:
                        raise Error(proc.get_cmd_failure_msg(stdout, stderr, exitcode))
                    errlog_fpath = stderr_fpath or stdout_fpath
                    raise Error(f"Failed to start the following command detached"
                                f"{self.hostmsg}:\n  {cmd}\nCheck '{errlog_fpath}'")

                what = "the detached process '/proc/<pid>/stat'"
                pid, _, pgid, start_time = _parse_proc_stat(stats[1], what)

                what = "the wrapper shell '/proc/<pid>/stat'"
                wrapper_pid, _, _, wrapper_start_time = _parse_proc_stat(stats[0], what)
                if wrapper_pid != pgid:
                    raise Error(f"BUG: The wrapper shell PID {wrapper_pid} is not the process "
                                f"group ID {pgid} of the detached process")

                dproc = DetachedProcess(self, cmd, pid, pgid, start_time, wrapper_start_time,
                                        stdout_fpath, stderr_fpath, exitcode_fpath, su)
            except BaseException:
                # The "go" line was not sent. Close the standard input of the start command, so
                # that the detached process reads end of file and exits without running the
                # command.
                with contextlib.suppress(Exception):
                    proc.stdin.close()
                raise

            try:
                # The detached process waits for the "go" line before running the command.
                proc.stdin.write(f"{_DETACH_GO}\n".encode())
                proc.stdin.flush()

                stdout, stderr, exitcode = proc.wait()
                if exitcode != 0:
                    msg = proc.get_cmd_failure_msg(stdout, stderr, exitcode)
                    if exitcode is None:
                        raise ErrorTimeOut(msg)
                    raise Error(msg)
            except BaseException:
                # The "go" line may have reached the detached process, so it may run the command.
                # Kill it, so that the caller either gets the detached process object or nothing
                # keeps running.
                try:
                    dproc.signal(signal.SIGKILL)
                except Error as err:
                    _LOG.warning("Failed to kill the detached process with PID %d%s:\n%s",
                                 pid, self.hostmsg, err.indent(2))
                raise

        _LOG.debug("Started detached process with PID %d%s:\n  %s", pid, self.hostmsg, cmd)

        return dproc

    @staticmethod
    def _rsync_add_debug_opts(opts: str) -> str:
        """
        Add the '-v' option to the rsync options if debug-level logging is enabled.

        Args:
            opts: A string containing the current rsync options.

        Returns:
            A string with the updated rsync options, including the '-v' option if debug-level
            logging is enabled.
        """

        if _LOG.getEffectiveLevel() == Logging.DEBUG:
            if opts:
                opts = f"{opts} -v"
            else:
                opts = "-v"

        return opts

    @staticmethod
    def _rsync_debug_log(stdout: str | list[str]) -> None:
        """
        Log the 'stdout' output of the 'rsync' command if debug-level logging is enabled.

        Args:
            stdout: The standard output of the 'rsync' command to be logged.
        """

        if stdout and _LOG.getEffectiveLevel() != Logging.DEBUG:
            return

        if isinstance(stdout, list):
            stdout = "".join(stdout)
        _LOG.debug("The 'rsync' output:\n%s", stdout)

    def rsync(self,
              src: str | Path,
              dst: str | Path,
              opts: str = DEFAULT_RSYNC_OPTS,
              remotesrc: bool = False,
              remotedst: bool = False,
              exclude: Iterable[str] = (),
              output_fobjs: Sequence[IO[str] | None] = (None, None)):
        """
        Copy data from the source path to the destination path using the 'rsync' tool.

        Args:
            src: Source path.
            dst: Destination path.
            opts: Options for the 'rsync' tool. Defaults to "-rlD".
            remotesrc: Set to True if the source path is on the remote host.
            remotedst: Set to True if the destination path is on the remote host.
            exclude: Rsync exclude patterns. Each pattern is passed as a separate '--exclude'
                     option to 'rsync'. Refer to the 'Exclude patterns' note below for details.
            output_fobjs: A tuple of two file-like objects to echo stdout and stderr of the
                          underlying 'rsync' process. Passed as-is to 'run_verify()'.

        Notes:
            - Refer to the 'rsync' tool documentation for a detailed description of the options.
            - Remote paths are not interpreted by the remote shell, so '~' and '$VAR' are not
              expanded.
            - Pay attention to the trailing slash at the end of paths, as it affects behavior. If
              there is a trailing slash in the end of the source path, the contents of the source
              directory will be copied to the destination directory. If there is no trailing slash,
              the source directory itself will be copied to the destination directory.
            - Default options:
                * r: Recursive copy.
                * l: Copy symlinks as symlinks.
                * D: Preserve device nodes and other special files.
            - Exclude patterns: a pattern without '/' or '**' matches only the final path
              component, otherwise the full transfer path is matched. Wildcards: '?' matches any
              non-slash character, '*' matches any non-slash characters, '**' matches any
              characters including '/'. See 'rsync(1)' for details.

        Examples:
            - Exclude all '.pyc' files:
                pman.rsync(src, dst, exclude=("*.pyc",))
            - Exclude the '.git' directory at the top of the source tree (use a leading '/' to
              anchor the pattern to the root of the transfer):
                pman.rsync(src_path + "/", dst, exclude=("/.git",))
        """

        raise NotImplementedError("ProcessManagerBase.rsync()")

    def get(self, src: str | Path, dst: str | Path):
        """
        Copy a file or directory from the source path to the destination path.

        Args:
            src: The source path of the file or directory to copy.
            dst: The destination path where the file or directory will be copied.
        """

        raise NotImplementedError("ProcessManagerBase.get()")

    def put(self, src: str | Path, dst: str | Path):
        """
        Copy a file or directory from the source path to the destination path.

        Args:
            src: The source path of the file or directory to copy.
            dst: The destination path where the file or directory will be copied.
        """

        raise NotImplementedError("ProcessManagerBase.put()")

    def _command_not_found(self, cmd: str, errmsg: str = "", toolname: str = "") -> ErrorNotFound:
        """
        Handle the case when a command cannot be executed because the executable file was not found.

        Format a helpful error message and return an exception object. Attempt to resolve the tool
        name to its corresponding OS package name for a more informative suggestion.

        Args:
            cmd: The command that could not be executed.
            errmsg: An optional error message describing the failure.
            toolname: An optional name of the tool for which the command was not found. If not
                      provided, it will be extracted from the command.

        Returns:
            An ErrorNotFound exception object with a detailed error message.
        """

        pkgname: str = ""
        if not toolname:
            # Get the tool (program) name.
            toolname = cmd.split()[0].split("/")[-1]

        try:
            # Try to resolve tool name to the OS package name.
            with ToolChecker.ToolChecker(self) as tchk:
                pkgname = tchk.tool_to_pkg(toolname)
        except Exception as err: # pylint: disable=broad-except
            _LOG.debug("Failed to format the command package suggestion: %s", err)

        if pkgname:
            what = f"'{pkgname}' OS package"
        else:
            what = f"'{toolname}' program"

        msg = f"Cannot execute the following command{self.hostmsg}:\n  {cmd}\n"
        if errmsg:
            msg += f"The error is:\n{Error(errmsg).indent(2)}\n"
        else:
            msg += "Command not found\n"
        msg += f"Try to install the {what}{self.hostmsg}"

        return ErrorNotFound(msg)

    def get_cmd_failure_msg(self,
                            cmd: str | Path,
                            stdout: str | list[str],
                            stderr: str | list[str],
                            exitcode: int | None,
                            timeout: float | None = None,
                            startmsg: str = "",
                            failed: bool = True) -> str:
        """
        Return a formatted message describing that the command has exited or failed.

        Args:
            cmd: The command that exited or failed. Can be a string or a 'pathlib.Path' pointing to
                 the file to execute.
            stdout: Standard output of the command.
            stderr: Standard error of the command.
            exitcode: Exit code of the command.
            timeout: Timeout value for the command execution. Defaults to 'TIMEOUT'.
            startmsg: Optional starting message to include in the resulting message.
            failed: Whether the command failed or just exited.

        Returns:
            A string containing the formatted exit/failure message.
        """

        if timeout is None:
            timeout = TIMEOUT

        if exitcode is None:
            human_tout = Human.duration(timeout)
            exitcode_msg = f"did not finish within {timeout} seconds ({human_tout})"
        else:
            if failed:
                verb = "failed"
            else:
                verb = "finished"
            exitcode_msg = f"{verb} with exit code {exitcode}"

        msg = ""
        for stream in (stdout, stderr):
            if not stream:
                continue
            if isinstance(stream, list):
                stream = "".join(stream)
            msg += f"{stream.strip()}\n"

        if startmsg:
            startmsg += "\n"

        if self.is_remote:
            startmsg += f"Ran the following command on host '{self.hostname}', but it " \
                        f"{exitcode_msg}:"
        else:
            startmsg += f"The following command {exitcode_msg}:"

        cmd_str = Error(str(cmd)).indent(2)
        result = f"{startmsg}\n{cmd_str}"
        if msg:
            result += f"\n\n{msg.strip()}"

        return result

    def _open(self, path: str | Path, mode: str) -> IO:
        """
        Open a file at the specified path and return a file-like object.

        Args:
            path: The path to the file to open.
            mode: The mode in which to open the file, same as for the built-in Python 'open()'
                  function. The mode already has the 'b' flag adjusted by the caller ('open()' or
                  'openb()').

        Returns:
            A file-like object for the opened file.
        """

        raise NotImplementedError("ProcessManagerBase._open()")

    @staticmethod
    def _get_open_error(err: BaseException, errmsg: str) -> Error:
        """
        Create an exception object for a failure to open a file in '_open()'.

        Args:
            err: The exception raised when opening the file.
            errmsg: The error message to prepend to the message of 'err'.

        Returns:
            An 'ErrorPermissionDenied' object if 'err' is a 'PermissionError', an 'ErrorNotFound'
            object if 'err' is a 'FileNotFoundError', and an 'Error' object otherwise.
        """

        msg = f"{errmsg}\n{Error(str(err)).indent(2)}"

        if isinstance(err, PermissionError):
            return ErrorPermissionDenied(msg)
        if isinstance(err, FileNotFoundError):
            return ErrorNotFound(msg)
        return Error(msg)

    def _check_su(self, path: str | Path, su: bool):
        """
        Check if the file can be opened with superuser privileges.

        Args:
            path: The path to the file to check.
            su: Whether to open the file with superuser privileges.
        """

        if su and not self.is_superuser() and not self.has_passwdless_sudo():
            raise ErrorPermissionDenied(f"Cannot open file '{path}' with superuser privileges: "
                                        f"No superuser access{self.hostmsg} and 'sudo' cannot be "
                                        f"used without a password")

    def open(self, path: str | Path, mode: str, su: bool = False) -> IO[str]:
        """
        Open a file at the specified path and return the file-like object in text mode with "utf-8"
        encoding.

        Args:
            path: The path to the file to open.
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function.
            su: Whether to open the file with superuser privileges.

        Returns:
            A file-like object corresponding to the opened file.

        Raises:
            ErrorPermissionDenied: Permission denied to open the file.
            ErrorNotFound: The file does not exist.
        """

        if "b" in mode:
            _LOG.warning("Incorrect usage of ProcessManagerBase.open(): The 'mode' argument "
                         "should not include 'b'")
            _LOG.print_stacktrace(level=Logging.WARNING)
            mode = mode.replace("b", "")

        self._check_su(path, su)

        if su and not self.is_superuser():
            sudo_io = _SudoIO.SudoFile(self, path, mode)
            if typing.TYPE_CHECKING:
                return cast(IO[str], sudo_io)
            return sudo_io

        return self._open(path, mode)

    def openb(self, path: str | Path, mode: str, su: bool = False) -> IO[bytes]:
        """
        Open a file at the specified path in binary mode and return the file-like object.

        Args:
            path: The path to the file to open.
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function. The "b" character is implied in the mode for this
                  method, so it does not have to be included in the 'mode' argument.
            su: Whether to open the file with superuser privileges.

        Returns:
            A file-like object corresponding to the opened file in binary mode.

        Raises:
            ErrorPermissionDenied: Permission denied to open the file.
            ErrorNotFound: The file does not exist.
        """

        if "b" not in mode:
            _LOG.warning("Incorrect usage of ProcessManagerBase.openb(): The 'mode' argument "
                         "should include 'b'")
            _LOG.print_stacktrace(level=Logging.WARNING)
            mode += "b"

        self._check_su(path, su)

        if su and not self.is_superuser():
            sudo_io = _SudoIO.SudoFile(self, path, mode)
            if typing.TYPE_CHECKING:
                return cast(IO[bytes], sudo_io)
            return sudo_io

        return self._open(path, mode)

    def read_file(self, path: Path | str) -> str:
        """
        Read a file.

        Args:
            path: The path to the file to read.

        Returns:
            The contents of the file as a string

        Raises:
            ErrorNotFound: The file does not exist.
        """

        try:
            with self.open(path, "r") as fobj:
                val = fobj.read()
        except ErrorNotFound as err:
            raise type(err)(f"File '{path}' does not exist{self.hostmsg}") from err

        return val

    def get_python_path(self) -> Path:
        """
        Locate and return the path to the Python interpreter.

        Returns:
            The path to the Python interpreter.

        Raises:
            ErrorNotFound: No valid Python interpreter is found in the predefined paths.
        """

        if self._python_path:
            return self._python_path

        # The paths to try.
        paths = ("python3", "/usr/bin/python3", "/usr/local/bin/python3",
                 "python", "/usr/bin/python", "/usr/local/bin/python")
        for path in paths:
            try:
                self.run_verify(f"{path} --version")
            except Error:
                continue

            if not path.startswith("/"):
                self._python_path = self.which(path)
            else:
                self._python_path = Path(path)
            return self._python_path

        paths_descr = "\n * " + "\n * ".join(paths)
        raise ErrorNotFound(f"Failed to find python interpreter{self.hostmsg}.\n"
                            f"Checked the following paths:{paths_descr}")

    def time_time(self) -> float:
        """
        Get the current time in seconds since the epoch as a floating-point number (similar to the
        standard Python 'time.time()' function).

        Returns:
            The current time in seconds since the epoch as a floating-point number with sub-second
            precision.
        """

        raise NotImplementedError("ProcessManagerBase.time_time()")

    def mkdir(self, dirpath: str | Path, parents: bool = False, exist_ok: bool = False):
        """
        Create a directory.

        Args:
            dirpath: The path where the directory should be created.
            parents: Create parent directories as needed if True. Otherwise, raise an exception if
                     a parent directory does not exist.
            exist_ok: Do not raise an exception if the directory already exists when True.

        Raises:
            ErrorExists: The directory already exists and 'exist_ok' is 'False'.
        """

        raise NotImplementedError("ProcessManagerBase.mkdir()")

    def mksocket(self, path: str | Path, exist_ok: bool = False):
        """
        Create a Unix socket file.

        Args:
            path: The path where the Unix socket file should be created.
            exist_ok: Do not raise an exception if the unix socket file already exists when True.

        Raises:
            ErrorExists: The socket file already exists and 'exist_ok' is 'False'.
        """

        raise NotImplementedError("ProcessManagerBase.mksocket()")

    def mkfifo(self, path: str | Path, exist_ok: bool = False):
        """
        Create a named pipe.

        Args:
            path: The path where the named pipe should be created.
            exist_ok: Do not raise an exception if the named pipe already exists when True.

        Raises:
            ErrorExists: The named pipe already exists and 'exist_ok' is 'False'.
        """

        raise NotImplementedError("ProcessManagerBase.mkfifo()")

    def _sort_lsdir_result(self,
                           info: dict[str, LsdirTypedDict],
                           sort_by: LsdirSortbyType,
                           reverse: bool) -> Generator[LsdirTypedDict, None, None]:
        """
        Sort and yield directory entries according to 'sort_by' and 'reverse' parameters.

        Args:
            info: Dictionary of directory entries to sort.
            sort_by: Sorting method for directory entries.
            reverse: If True, reverse the sort order.

        Yields:
            Sorted directory entries as 'LsdirTypedDict' dictionaries.
        """

        if sort_by == "ctime":
            yield from sorted(info.values(), key=operator.itemgetter("ctime"), reverse=reverse)
        elif sort_by == "alphabetic":
            yield from sorted(info.values(), key=operator.itemgetter("name"), reverse=reverse)
        elif sort_by == "natural":
            yield from sorted(info.values(),
                              key=lambda x: Trivial.natural_sort_key(x["name"]),
                              reverse=reverse)
        elif sort_by == "none":
            yield from info.values()
        else:
            raise Error(f"Invalid sort_by value: '{sort_by}'. Supported values: "
                        f"'ctime', 'alphabetic', 'natural', 'none'")

    def _lsdir_cmdl(self,
                    path: Path,
                    sort_by: LsdirSortbyType,
                    reverse: bool,
                    su: bool = False) -> Generator[LsdirTypedDict, None, None]:
        """Implement 'lsdir()' by running a Python command in shell and parsing its output."""

        python_path = self.get_python_path()
        script = f"""import json
import os
import sys
path = {str(path)!r}
try:
    entries = os.listdir(path)
except FileNotFoundError as err:
    raise SystemExit(2)
except OSError as err:
    print(str(err), file=sys.stderr)
    raise SystemExit(1)
result = []
for ent in entries:
    try:
        stinfo = os.lstat(os.path.join(path, ent))
    except OSError as err:
        print(str(err), file=sys.stderr)
        raise SystemExit(1)
    result.append((ent, stinfo.st_mode, stinfo.st_ctime))
print(json.dumps(result))"""
        cmd = f"{python_path} -c {shlex.quote(script)}"

        stdout, stderr, exitcode = self.run_join(cmd, su=su)

        if exitcode == 2:
            raise ErrorNotFound(f"Directory '{path}' does not exist{self.hostmsg}") from None
        if exitcode != 0:
            raise Error(self.get_cmd_failure_msg(cmd, stdout, stderr, exitcode))

        try:
            entries = json.loads(stdout)
        except ValueError as err:
            raise Error(f"Failed to list directory '{path}'{self.hostmsg}: Bad JSON output:\n"
                        f"{stdout}") from err

        info: dict[str, LsdirTypedDict] = {}

        for name, mode, ctime in entries:
            info[name] = {"name": name,
                          "path": path / name,
                          "ctime": float(ctime),
                          "mode": int(mode)}

        yield from self._sort_lsdir_result(info, sort_by, reverse)

    def _lsdir(self,
               path: Path,
               sort_by: LsdirSortbyType,
               reverse: bool) -> Generator[LsdirTypedDict, None, None]:
        """Implement 'lsdir()'."""

        raise NotImplementedError("ProcessManagerBase._lsdir()")

    def lsdir(self,
              path: str | Path,
              sort_by: LsdirSortbyType = "none",
              reverse: bool = False,
              su: bool = False) -> Generator[LsdirTypedDict, None, None]:
        """
        Yield directory entries in the specified path as 'LsdirTypedDict' dictionaries.

        Args:
            path: The directory path to list entries from.
            sort_by: Sorting method for directory entries. Supported values:
                     - "none": No sorting (order is system-dependent).
                     - "ctime": Sort by creation time.
                     - "alphabetic": Sort by entry name alphabetically.
                     - "natural": Sort by entry name with natural ordering (handles numeric parts
                       correctly, e.g., "state2" < "state10").
            reverse: If True, reverse the sort order. Ignored when sort_by is "none".
            su: If True, list the directory with superuser privileges.

        Yields:
            'LsdirTypedDict' dictionaries for the directory entries.

        Raises:
            ErrorNotFound: The path does not exist or is not a directory.
            ErrorPermissionDenied: Permission denied to access the directory.

        Examples:
            Example 1: Sorting C-state directories (single numeric suffix).
                Input: state10, state2, state1, state20, state0, state3

                Alphabetic ascending (reverse=False):
                    state0, state1, state10, state2, state20, state3
                Natural ascending (reverse=False):
                    state0, state1, state2, state3, state10, state20
                Natural descending (reverse=True):
                    state20, state10, state3, state2, state1, state0

            Example 2: Sorting multi-numeric names.
                Input: row5col7, z, row52col7, row5col0, row5col10, row
                Alphabetic ascending (reverse=False):
                    row, row52col7, row5col0, row5col10, row5col7, z
                Natural ascending (reverse=False):
                    row, row5col0, row5col7, row5col10, row52col7, z
        """

        path = Path(path)
        if su and not self.is_superuser():
            yield from self._lsdir_cmdl(path, sort_by, reverse, su=True)
        else:
            yield from self._lsdir(path, sort_by, reverse)

    def exists(self, path: str | Path) -> bool:
        """
        Check if the specified path exists.

        Args:
            path: The path to check.

        Returns:
            True if the path exists, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase.exists()")

    def is_file(self, path: str | Path) -> bool:
        """
        Check if the given path exists and is a regular file.

        Args:
            path: The path to check.

        Returns:
            True if the path exists and is a regular file, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase.is_file()")

    def is_dir(self, path: str | Path) -> bool:
        """
        Check if the given path exists and is a directory.

        Args:
            path: The path to check.

        Returns:
            True if the path exists and is a directory, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase.is_dir()")

    def is_exe(self, path: str | Path) -> bool:
        """
        Check if the given path exists and is an executable file.

        Args:
            path: The path to check.

        Returns:
            True if the path exists and is an executable file, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase.is_exe()")

    def is_socket(self, path: str | Path) -> bool:
        """
        Check if the given path exists and is a Unix socket file.

        Args:
            path: The path to check.

        Returns:
            True if the path exists and is a Unix socket file, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase.is_socket()")

    def is_fifo(self, path: str | Path) -> bool:
        """
        Check if the given path exists and is a named pipe.

        Args:
            path: The path to check.

        Returns:
            True if the path exists and is a named pipe, False otherwise.
        """

        raise NotImplementedError("ProcessManagerBase.is_fifo()")

    def get_mtime(self, path: str | Path) -> float:
        """
        Get the modification time of a file or directory.

        Args:
            path: The path to the file or directory.

        Returns:
            The modification time as a floating-point number representing seconds since the epoch.

        Raises:
            ErrorNotFound: The path does not exist.
        """

        raise NotImplementedError("ProcessManagerBase.get_mtime()")

    def unlink(self, path: str | Path):
        """
        Remove a file.

        Args:
            path: The path to the file to remove.
        """

        raise NotImplementedError("ProcessManagerBase.unlink()")

    def rmtree(self, path: str | Path):
        """
        Recursively remove a file or directory at the specified path. If the path is a symlink,
        remove only the symlink without affecting the target it points to.

        Args:
            path: The file or directory path to remove.
        """

        raise NotImplementedError("ProcessManagerBase.rmtree()")

    def abspath(self, path: str | Path) -> Path:
        """
        Resolve the given path to an absolute real path.

        Args:
            path: The path to resolve into an absolute real path.

        Returns:
            The absolute real path.

        Raises:
            ErrorNotFound: The path does not exist.
        """

        raise NotImplementedError("ProcessManagerBase.abspath()")

    def mkdtemp(self, prefix: str = "", basedir: str | Path | None = None) -> Path:
        """
        Create a temporary directory and return its path.

        Args:
            prefix: A prefix for the temporary directory name.
            basedir: The base directory where the temporary directory should be created.

        Returns:
            The path to the created temporary directory.
        """

        raise NotImplementedError("ProcessManagerBase.mkdtemp()")

    @contextlib.contextmanager
    def mkdtemp_ctx(self,
                    prefix: str = "",
                    basedir: str | Path | None = None) -> Generator[Path, None, None]:
        """
        Create a temporary directory and yield its path. Remove the directory recursively on
        context exit.

        Args:
            prefix: A prefix for the temporary directory name.
            basedir: The base directory where the temporary directory should be created.

        Yields:
            The path to the created temporary directory.
        """

        tmpdir = self.mkdtemp(prefix=prefix, basedir=basedir)
        try:
            yield tmpdir
        finally:
            self.rmtree(tmpdir)

    def get_envar(self, envar: str) -> str | None:
        """
        Get the value of an environment variable.

        Args:
            envar: The name of the environment variable to retrieve.

        Returns:
            The value of the environment variable as a string, or None if the variable is not set.
        """

        raise NotImplementedError("ProcessManagerBase.get_envar()")

    def which(self, program: str | Path) -> Path:
        """
        Locate the full path of a program by searching in PATH.

        Args:
            program: Name of the program to locate.

        Returns:
            The full path to the program.

        Raises:
            ErrorNotFound: The program is not found in the search path.
        """

        raise NotImplementedError("ProcessManagerBase.which()")

    def which_or_none(self, program: str | Path) -> Path | None:
        """
        Same as 'which()', but return None instead of raising an exception when the program is not
        found.

        Args:
            program: Name of the program to locate.

        Returns:
            The full path to the program, or None if not found.
        """

        try:
            return self.which(program)
        except ErrorNotFound:
            return None
