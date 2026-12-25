# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Detached processes, which keep running after the process manager that started them is closed.

The start command nests three 'sh -c' shells and relies on when a shell forks and when it replaces
itself with a command, so test changes to it with both 'bash' and 'dash' as '/bin/sh'. Refer to the
'_ProcessManagerBase' module docstring for the 'dash' pitfalls.

Public classes overview.

    - 'DetachedProcess': A detached process started by 'run_detached()'.

Public functions overview.

    - 'parse_proc_stat()': Parse the contents of a '/proc/<pid>/stat' file.
    - 'format_start_cmd()': Format the command that starts a detached process.

Public constants overview.

    - 'DETACH_GO': The line that tells a detached process to run the command.
"""

from __future__ import annotations

import shlex
import signal
import time
import typing

from pepclibs.helperlibs import Human, Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat, ErrorNotFound, ErrorTimeOut

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from pepclibs.helperlibs._ProcessManagerTypes import ProcessManagerProtocol

# The line that tells the child shell of a detached process to run the command.
DETACH_GO: Final = "go"

# The first and the longest interval in seconds between exit code checks in 'wait_exitcode()'.
_WAIT_EXITCODE_MIN_INTERVAL: Final = 0.1
_WAIT_EXITCODE_MAX_INTERVAL: Final = 2.0

def parse_proc_stat(stat: str, what: str) -> tuple[int, str, int, int]:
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
    exit code file, because 'wait()' is not available. The detached process leads its own process
    group, and the processes it starts are in that group too, but the wrapper shell is not.

    Public methods overview.

    1. Process state.
        - 'is_running()': Check whether the process is running.
        - 'signal()': Send a signal to the process and its process group.
        - 'get_exitcode()': Return the exit code of the process.
        - 'wait_exitcode()': Wait for the process to finish and return its exit code.
    2. Process output.
        - 'read_stdout()': Return the standard output of the process.
        - 'read_stderr()': Return the standard error of the process.

    Notes:
        - The 'pman' attribute is the process manager used for operations on the process. After
          'SSHProcessManager.reconnect()', the object keeps working with the same process manager.
          Replace 'pman' only to use a different process manager object.
        - After a process exits, the kernel may give its PID to a new, unrelated process. To tell
          them apart, the object also stores the process start time. The methods compare it with
          the start time of the process that currently has the PID. If they differ, the detached
          process has exited, and the methods do not touch the new process.
    """

    def __init__(self,
                 pman: ProcessManagerProtocol,
                 cmd: str,
                 pid: int,
                 start_time: int,
                 wrapper_pid: int,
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
            pid: The PID of the process. The process leads its own process group, so the process
                 group ID is also 'pid'.
            start_time: The process start time in clock ticks since boot, from field 22 of
                        '/proc/<pid>/stat'. Must be read when the process is known to run,
                        because a later read may find a different process with the same PID.
            wrapper_pid: The PID of the wrapper shell that waits for the process.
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
        self.pgid = pid
        self.start_time = start_time
        self.wrapper_pid = wrapper_pid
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

        _, state, _, cur_start_time = parse_proc_stat(stat, f"'{stat_path}'{self.pman.hostmsg}")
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

        Notes:
            - The signal does not reach the wrapper shell, so the wrapper shell writes the exit code
              even if the signal kills the process, including SIGKILL.
            - The signal does not reach processes that left the process group, for example by
              calling 'setsid()'.
        """

        if not self.is_running():
            return False

        # Do not use '--', as in 'kill -9 -- 1234', because 'dash' does not support it.
        cmd = f"kill -{int(sig)} -{self.pgid}"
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
            - The wrapper shell does not write the exit code if it is killed.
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
              pointless. For example, the wrapper shell was killed.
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

            if not self._is_pid_running(self.wrapper_pid, self.wrapper_start_time):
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
                            f"writing the exit code, for example because it was killed. The "
                            f"command is:\n  {self.cmd}")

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

def format_start_cmd(cmd: str,
                     stdout_path: Path,
                     stderr_path: Path | None,
                     exitcode_path: Path | None,
                     cwd: str | Path,
                     env_exports: str) -> str:
    """
    Format the start command that runs 'cmd' as a detached process.

    Args:
        cmd: The command to run.
        stdout_path: Path to the file for the command standard output, and for the standard error
                     if 'stderr_path' is 'None'.
        stderr_path: Path to the file for the command standard error, or 'None'.
        exitcode_path: Path to the file for the command exit code, or 'None'.
        cwd: The working directory for the command, or an empty string.
        env_exports: Shell 'export' statements for the command environment, or an empty string.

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

    # This function returns the start command, which runs 'cmd' as a detached process. In this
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
    #   - 'setsid' runs the wrapper shell in a new session. The new session prevents terminal
    #     signals, such as SIGINT from Ctrl-C or SIGHUP, from reaching the wrapper shell and the
    #     detached process.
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
    #   cat /proc/$$/stat >&3; setsid sh -c '<child shell command>' & exec 3>&- 4<&-;
    #   wait $![; echo $? > 'exitcode_path']
    #
    #   - 'cat /proc/$$/stat >&3' prints the wrapper shell '/proc/<pid>/stat' line to the
    #     caller. The caller uses its start time to check later whether the wrapper shell still
    #     runs. The wrapper shell prints the line before starting the child shell, so the line
    #     comes before the child shell line.
    #   - 'setsid sh -c ... &' starts the child shell in the background, in a new session and
    #     process group. The child shell inherits file descriptors 3 and 4.
    #   - 'exec 3>&- 4<&-' closes the wrapper shell copies of file descriptors 3 and 4 right
    #     away, so that only the child shell holds them.
    #   - 'wait $!' waits for the child shell. With 'exitcode_path', 'echo $?' then writes the
    #     child shell exit code, which is the exit code of 'cmd'. The wrapper shell can do this
    #     only because it stays after 'cmd' exits.
    #
    # The child shell gets its own process group, so that 'DetachedProcess.signal()' reaches the
    # detached process and the processes it starts, but not the wrapper shell. This way, the
    # wrapper shell writes the exit code even if a signal kills the detached process. The shell
    # forks before running 'setsid', so 'setsid' is not a process group leader. In this case,
    # 'setsid' does not fork again, and the child shell keeps the PID from '$!'. The child shell
    # becomes the leader of the new process group, so the process group ID is its PID.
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
    handshake_part += f'read go <&4 && [ "$go" = {DETACH_GO} ] || exit 1; '
    handshake_part += "exec 3>&- 4<&-; "

    setup_part = env_exports
    if cwd:
        setup_part += f"cd {shlex.quote(str(cwd))} && "

    run_part = f"exec env --default-signal sh -c {shlex.quote(cmd)}"

    child_cmd_q = shlex.quote(handshake_part + setup_part + run_part)
    wrapper_cmd = f"cat /proc/$$/stat >&3; setsid sh -c {child_cmd_q} & exec 3>&- 4<&-; wait $!"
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
