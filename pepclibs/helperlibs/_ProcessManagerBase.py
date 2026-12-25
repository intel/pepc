# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
The base class for process managers. Process managers provide an interface for executing commands
and managing files and processes. The idea is to have the same API for doing these regardless of
whether the command is executed on the local or remote system.

Process managers run commands through '/bin/sh' wrappers, such as "sh -c '<cmd>'". Watch out for
'dash', which is '/bin/sh' on Debian and Ubuntu: it can run '<cmd>' as a child instead of replacing
itself with '<cmd>', which 'bash' does for a simple command. So the PID of a process may be a shell,
and the command runs as its descendant. Test changes to the wrappers, and to the code that signals
or waits for processes, with 'dash' as '/bin/sh'.

Commands with superuser privileges run through the "sudo -n sh -c '<cmd>'" wrapper, and 'sudo'
normally stays as the parent of the shell.

Public classes overview.

    - 'ProcessManagerBase': The base class for process managers.

Public constants overview.

    - 'TIMEOUT': The default process timeout in seconds.
    - 'DEFAULT_RSYNC_OPTS': The default options for the 'rsync' command.
"""

from __future__ import annotations

import collections
import contextlib
import errno
import json
import operator
import re
import shlex
import signal
import typing
from abc import abstractmethod
from pathlib import Path

from pepclibs.helperlibs import (
    ClassHelpers,
    Human,
    Logging,
    ToolChecker,
    Trivial,
    _DetachedProcess,
    _SudoIO,
)
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorExists,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorTimeOut,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping, Sequence
    from typing import IO, Final, Literal

    from pepclibs.helperlibs._ProcessBase import ProcessBase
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
        - 'run_async()': Run a command without waiting for it to finish.
        - 'run()': Run a command and wait for it to finish.
        - 'run_verify()': Run a command, wait for it to finish, and verify its success.
        - 'run_detached()': Run a command detached from the process manager.
        - 'get_cmd_failure_msg()': Format a message describing that the command exited or failed.
    2. Copying files.
        - 'rsync()': Copy files with the 'rsync' tool.
        - 'get()': Copy a file or directory from the host.
        - 'put()': Copy a file or directory to the host.
    3. Reading and opening files.
        - 'open()': Open a file in text mode.
        - 'openb()': Open a file in binary mode.
        - 'read_file()': Read a file.
    4. Creating and removing files.
        - 'mkdir()': Create a directory.
        - 'mksocket()': Create a Unix socket file.
        - 'mkfifo()': Create a named pipe.
        - 'mkdtemp()': Create a temporary directory.
        - 'mkdtemp_ctx()': Create a temporary directory and remove it on context exit.
        - 'unlink()': Remove a file.
        - 'rmtree()': Recursively remove a file or directory.
    5. Querying paths.
        - 'lsdir()': Yield directory entries.
        - 'exists()': Check if a path exists.
        - 'is_file()': Check if a path is a regular file.
        - 'is_dir()': Check if a path is a directory.
        - 'is_exe()': Check if a path is an executable file.
        - 'is_socket()': Check if a path is a Unix socket file.
        - 'is_fifo()': Check if a path is a named pipe.
        - 'get_mtime()': Get the modification time of a file or directory.
        - 'abspath()': Resolve a path to an absolute real path.
        - 'which()': Find the full path of a program in 'PATH'.
        - 'which_or_none()': Same as 'which()', but return None if the program is not found.
    6. Miscellaneous.
        - 'get_default_timeout()': Return the default timeout.
        - 'set_default_timeout()': Set the default timeout.
        - 'has_passwdless_sudo()': Check if 'sudo' works without a password.
        - 'is_superuser()': Check if operations run as a superuser.
        - 'has_su()': Check if operations with 'su=True' can run with superuser privileges.
        - 'get_python_path()': Return the path to the Python interpreter.
        - 'time_time()': Return the current time in seconds since the epoch.
        - 'get_envar()': Return the value of an environment variable.
        - 'get_descendants()': Return the PIDs of all descendants of processes.
        - 'close()': Uninitialize the class instance.

    Attributes:
        hostmsg: The text appended to messages to name the host, starting with a space, for
                 example " on host node1". An empty string for the local host.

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
        - The default timeout is the timeout in seconds for every command that runs without an
          explicit timeout, including the commands that methods without a 'timeout' argument run,
          such as 'exists()'.
    """

    def __init__(self, default_timeout: float = TIMEOUT):
        """
        Initialize the class instance.

        Args:
            default_timeout: The initial default timeout, refer to 'set_default_timeout()'.

        Raises:
            ErrorBadFormat: 'default_timeout' is not a positive number.
        """

        # The timeout in seconds for commands that run without an explicit timeout.
        self._default_timeout: float = TIMEOUT
        self.set_default_timeout(default_timeout)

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

    def get_default_timeout(self) -> float:
        """
        Return the default timeout.

        Returns:
            The timeout in seconds for commands that run without an explicit timeout.
        """

        return self._default_timeout

    def set_default_timeout(self, timeout: float):
        """
        Set the default timeout.

        Args:
            timeout: The timeout in seconds for commands that run without an explicit timeout.

        Raises:
            ErrorBadFormat: 'timeout' is not a positive number.
        """

        if timeout <= 0:
            raise ErrorBadFormat(f"Bad default timeout {timeout}, must be greater than 0")

        self._default_timeout = timeout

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

    @abstractmethod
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

    def has_su(self) -> bool:
        """
        Check if operations with 'su=True' can run with superuser privileges, that is, the process
        manager operations run as a superuser or 'sudo' works without a password.

        Returns:
            True if operations with 'su=True' can run, False otherwise.

        Raises:
            ErrorTimeOut: Failed to determine the superuser status or whether passwordless 'sudo'
                          is available.
        """

        return self.is_superuser() or self.has_passwdless_sudo()

    @staticmethod
    def _check_env(env: Mapping[str, str] | None) -> None:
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
    def _format_env_exports(env: Mapping[str, str] | None) -> str:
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
                         env: Mapping[str, str] | None = None) -> str:
        """
        Modify the command so that it runs with superuser privileges.

        Args:
            cmd: The command to be executed.
            cwd: The working directory to switch to before executing the command.
            env: Environment variables to set before executing the command.

        Returns:
            Command that runs the original command with superuser privileges.

        Notes:
            - The command uses 'sudo -n', which fails instead of asking for a password, for
              example when the 'sudo' credentials expired.
        """

        prefix = ProcessManagerBase._format_env_exports(env)
        if cwd:
            prefix += f"cd {shlex.quote(str(cwd))} && "

        cmd = prefix + str(cmd)
        return "sudo -n sh -c " + shlex.quote(str(cmd))

    @abstractmethod
    def run_async(self,
                  cmd: str | Path,
                  cwd: str | Path | None = None,
                  intsh: bool = False,
                  stdin: IO | None = None,
                  stdout: IO | None = None,
                  stderr: IO | None = None,
                  env: Mapping[str, str] | None = None,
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
            stdin: The file object for the standard input of the process.
            stdout: The file object for the standard output of the process.
            stderr: The file object for the standard error of the process.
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

    @abstractmethod
    def _run(self,
             cmd: str | Path,
             timeout: float | None = None,
             capture_output: bool = True,
             mix_output: bool = False,
             join: bool = True,
             output_fobjs: Sequence[IO[str] | None] = (None, None),
             cwd: str | Path | None = None,
             intsh: bool = True,
             env: Mapping[str, str] | None = None,
             newgrp: bool = False,
             su: bool = False) -> ProcWaitResultType:
        """
        Implement 'run()'. Arguments, return value, and exceptions are the same as in 'run()'.
        """

        raise NotImplementedError("ProcessManagerBase._run()")

    @typing.overload
    def run(self,
            cmd: str | Path,
            timeout: float | None = ...,
            capture_output: bool = ...,
            mix_output: bool = ...,
            join: Literal[True] = ...,
            output_fobjs: Sequence[IO[str] | None] = ...,
            cwd: str | Path | None = ...,
            intsh: bool = ...,
            env: Mapping[str, str] | None = ...,
            newgrp: bool = ...,
            su: bool = ...) -> ProcWaitResultJoinType:
        ...

    @typing.overload
    def run(self,
            cmd: str | Path,
            timeout: float | None = ...,
            capture_output: bool = ...,
            mix_output: bool = ...,
            *,
            join: Literal[False],
            output_fobjs: Sequence[IO[str] | None] = ...,
            cwd: str | Path | None = ...,
            intsh: bool = ...,
            env: Mapping[str, str] | None = ...,
            newgrp: bool = ...,
            su: bool = ...) -> ProcWaitResultNoJoinType:
        ...

    @typing.overload
    def run(self,
            cmd: str | Path,
            timeout: float | None = ...,
            capture_output: bool = ...,
            mix_output: bool = ...,
            join: bool = ...,
            output_fobjs: Sequence[IO[str] | None] = ...,
            cwd: str | Path | None = ...,
            intsh: bool = ...,
            env: Mapping[str, str] | None = ...,
            newgrp: bool = ...,
            su: bool = ...) -> ProcWaitResultType:
        ...

    def run(self,
            cmd: str | Path,
            timeout: float | None = None,
            capture_output: bool = True,
            mix_output: bool = False,
            join: bool = True,
            output_fobjs: Sequence[IO[str] | None] = (None, None),
            cwd: str | Path | None = None,
            intsh: bool = True,
            env: Mapping[str, str] | None = None,
            newgrp: bool = False,
            su: bool = False) -> ProcWaitResultType:
        """
        Execute a command and wait for it to finish.

        Args:
            cmd: The command to execute. A string is a shell command line, and the caller quotes its
                 arguments. A 'pathlib.Path' is the file to execute.
            timeout: Maximum amount of seconds to wait for the command to complete. Raises
                     'ErrorTimeOut' if the command exceeds this time. If 'None', use the default
                     timeout, refer to 'set_default_timeout()'.
            capture_output: If True, capture and return the process stdout and stderr.
            mix_output: If True, combine standard output and error streams into stdout.
            join: Return captured output as a single string if True, or as a list of lines if False.
                  Trailing newlines are preserved.
            output_fobjs: A tuple of two file objects to echo stdout and stderr. If 'mix_output' is
                          True, the second object is ignored, and all output is echoed to the first.
                          Not affected by 'capture_output'.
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
            A 'ProcWaitResultJoinType' named tuple if 'join' is True, or a
            'ProcWaitResultNoJoinType' named tuple if 'join' is False. The named tuple contains:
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
            - If the process is killed by a signal, the exit code is the negative signal number,
              for example -9 for 'SIGKILL'. In the interactive shell of a remote host, the exit
              code is the shell '$?' value instead, typically 128 plus the signal number.
        """

        return self._run(cmd, timeout=timeout, capture_output=capture_output,
                         mix_output=mix_output, join=join, output_fobjs=output_fobjs, cwd=cwd,
                         intsh=intsh, env=env, newgrp=newgrp, su=su)

    @typing.overload
    def run_verify(self,
                   cmd: str | Path,
                   timeout: float | None = ...,
                   capture_output: bool = ...,
                   mix_output: bool = ...,
                   join: Literal[True] = ...,
                   output_fobjs: Sequence[IO[str] | None] = ...,
                   cwd: str | Path | None = ...,
                   intsh: bool = ...,
                   env: Mapping[str, str] | None = ...,
                   newgrp: bool = ...,
                   su: bool = ...) -> tuple[str, str]:
        ...

    @typing.overload
    def run_verify(self,
                   cmd: str | Path,
                   timeout: float | None = ...,
                   capture_output: bool = ...,
                   mix_output: bool = ...,
                   *,
                   join: Literal[False],
                   output_fobjs: Sequence[IO[str] | None] = ...,
                   cwd: str | Path | None = ...,
                   intsh: bool = ...,
                   env: Mapping[str, str] | None = ...,
                   newgrp: bool = ...,
                   su: bool = ...) -> tuple[list[str], list[str]]:
        ...

    @typing.overload
    def run_verify(self,
                   cmd: str | Path,
                   timeout: float | None = ...,
                   capture_output: bool = ...,
                   mix_output: bool = ...,
                   join: bool = ...,
                   output_fobjs: Sequence[IO[str] | None] = ...,
                   cwd: str | Path | None = ...,
                   intsh: bool = ...,
                   env: Mapping[str, str] | None = ...,
                   newgrp: bool = ...,
                   su: bool = ...) -> tuple[str, str] | tuple[list[str], list[str]]:
        ...

    def run_verify(self,
                   cmd: str | Path,
                   timeout: float | None = None,
                   capture_output: bool = True,
                   mix_output: bool = False,
                   join: bool = True,
                   output_fobjs: Sequence[IO[str] | None] = (None, None),
                   cwd: str | Path | None = None,
                   intsh: bool = True,
                   env: Mapping[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> tuple[str, str] | tuple[list[str], list[str]]:
        """
        Execute a command and wait for it to finish and verify its success. Similar to 'run()', but
        it with a verification step. Refer to the 'run()' method for a more verbose argument
        descriptions.

        Args:
            cmd: The command to execute. A string is a shell command line, and the caller quotes its
                 arguments. A 'pathlib.Path' is the file to execute.
            timeout: The maximum time to wait for the command to complete. If 'None', use the
                     default timeout.
            capture_output: Whether to capture the command output.
            mix_output: Whether to merge stdout and stderr into a single stream.
            join: Whether to join the output streams
            output_fobjs: File objects to write the command stdout and stderr to.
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

        result = self.run(cmd, timeout=timeout, capture_output=capture_output,
                          mix_output=mix_output, join=join, output_fobjs=output_fobjs, cwd=cwd,
                          intsh=intsh, env=env, newgrp=newgrp, su=su)
        if result.exitcode == 0:
            return result[:2]

        msg = self.get_cmd_failure_msg(cmd, result.stdout, result.stderr, result.exitcode,
                                       timeout=timeout)
        raise Error(msg)

    def run_detached(self,
                     cmd: str | Path,
                     stdout_path: str | Path,
                     stderr_path: str | Path = "",
                     exitcode_path: str | Path = "",
                     cwd: str | Path = "",
                     env: Mapping[str, str] | None = None,
                     su: bool = False) -> _DetachedProcess.DetachedProcess:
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
            - The default timeout limits starting the command, but not the detached process.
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

        env_exports = self._format_env_exports(env)
        start_cmd = _DetachedProcess.format_start_cmd(cmd, stdout_fpath, stderr_fpath,
                                                      exitcode_fpath, cwd, env_exports)

        with self.run_async(start_cmd, intsh=False, su=su) as proc:
            try:
                outlines, errlines, exitcode = proc.wait(lines=(2, 0), join=False)
                stats = [line.strip() for line in outlines if line.strip()]
                if len(stats) < 2:
                    if exitcode is None:
                        raise ErrorTimeOut(proc.get_cmd_failure_msg(outlines, errlines, exitcode))
                    if exitcode != 0:
                        raise Error(proc.get_cmd_failure_msg(outlines, errlines, exitcode))
                    errlog_fpath = stderr_fpath or stdout_fpath
                    raise Error(f"Failed to start the following command detached"
                                f"{self.hostmsg}:\n  {cmd}\nCheck '{errlog_fpath}'")

                what = "the detached process '/proc/<pid>/stat'"
                pid, _, pgid, start_time = _DetachedProcess.parse_proc_stat(stats[1], what)
                if pgid != pid:
                    raise Error(f"BUG: The detached process with PID {pid} is not the leader of "
                                f"its process group {pgid}")

                what = "the wrapper shell '/proc/<pid>/stat'"
                wrapper_stat = _DetachedProcess.parse_proc_stat(stats[0], what)
                wrapper_pid, _, _, wrapper_start_time = wrapper_stat

                dproc = _DetachedProcess.DetachedProcess(self, cmd, pid, start_time, wrapper_pid,
                                                         wrapper_start_time, stdout_fpath,
                                                         stderr_fpath, exitcode_fpath, su)
            except BaseException:
                # The "go" line was not sent. Close the standard input of the start command, so
                # that the detached process reads end of file and exits without running the
                # command.
                with contextlib.suppress(Error):
                    proc.close_stdin()
                raise

            try:
                # The detached process waits for the "go" line before running the command.
                proc.write_stdin(f"{_DetachedProcess.DETACH_GO}\n".encode())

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

    @abstractmethod
    def rsync(self,
              src: str | Path,
              dst: str | Path,
              opts: str = DEFAULT_RSYNC_OPTS,
              remotesrc: bool = False,
              remotedst: bool = False,
              exclude: Iterable[str] = (),
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              su: bool = False):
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
            output_fobjs: A tuple of two file objects to echo stdout and stderr of the underlying
                          'rsync' process. Passed as-is to 'run_verify()'.
            su: Run 'rsync' on the process manager host with superuser privileges. The 'rsync'
                side on the local host, if any, runs without them.

        Raises:
            ErrorPermissionDenied: 'su' is True, but there is no superuser access on the process
                                   manager host and 'sudo' cannot be used without a password.

        Notes:
            - Refer to the 'rsync' tool documentation for a detailed description of the options.
            - With 'su', the files copied to the process manager host are owned by the superuser.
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

    @abstractmethod
    def get(self, src: str | Path, dst: str | Path):
        """
        Copy a file or directory from the source path to the destination path. If the destination
        path is an existing directory, copy the file or directory into it. Overwrite existing
        files, but keep other files in existing directories. Follow symlinks.

        Args:
            src: The source path of the file or directory to copy.
            dst: The destination path where the file or directory will be copied.
        """

        raise NotImplementedError("ProcessManagerBase.get()")

    @abstractmethod
    def put(self, src: str | Path, dst: str | Path):
        """
        Copy a file or directory from the source path to the destination path. If the destination
        path is an existing directory, copy the file or directory into it. Overwrite existing
        files, but keep other files in existing directories. Follow symlinks.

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
            timeout: Timeout value for the command execution. If 'None', use the default timeout.
            startmsg: Optional starting message to include in the resulting message.
            failed: Whether the command failed or just exited.

        Returns:
            A string containing the formatted exit/failure message.
        """

        if timeout is None:
            timeout = self._default_timeout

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
            startmsg += f"Ran the following command{self.hostmsg}, but it {exitcode_msg}:"
        else:
            startmsg += f"The following command {exitcode_msg}:"

        cmd_str = Error(str(cmd)).indent(2)
        result = f"{startmsg}\n{cmd_str}"
        if msg:
            result += f"\n\n{msg.strip()}"

        return result

    @abstractmethod
    def _open(self, path: str | Path, mode: str) -> IO:
        """
        Open a file at the specified path and return its file object.

        Args:
            path: The path to the file to open.
            mode: The mode in which to open the file, same as for the built-in Python 'open()'
                  function. The mode already has the 'b' flag adjusted by the caller ('open()' or
                  'openb()').

        Returns:
            The file object of the opened file.
        """

        raise NotImplementedError("ProcessManagerBase._open()")

    @staticmethod
    def _get_open_error(err: Exception, errmsg: str) -> Error:
        """
        Create an exception object for a failure to open a file in '_open()'.

        Args:
            err: The exception raised when opening the file.
            errmsg: The error message to prepend to the message of 'err'.

        Returns:
            The error object:
                - 'ErrorPermissionDenied' for a 'PermissionError'.
                - 'ErrorNotFound' for a 'FileNotFoundError'.
                - 'ErrorNoSpace' for an 'OSError' with 'ENOSPC'.
                - 'Error' otherwise.
        """

        msg = f"{errmsg}\n{Error(str(err)).indent(2)}"

        if isinstance(err, PermissionError):
            return ErrorPermissionDenied(msg)
        if isinstance(err, FileNotFoundError):
            return ErrorNotFound(msg)
        if isinstance(err, OSError) and err.errno == errno.ENOSPC:
            return ErrorNoSpace(msg)
        return Error(msg)

    def _check_su(self, su: bool, action: str):
        """
        Check that an operation can run with superuser privileges if 'su' is 'True'.

        Args:
            su: Whether the operation runs with superuser privileges.
            action: The operation description for the error message, for example
                    "open file '/etc/shadow'".

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and 'sudo'
                                   cannot be used without a password.
        """

        if su and not self.has_su():
            raise ErrorPermissionDenied(f"Cannot {action} with superuser privileges: No superuser "
                                        f"access{self.hostmsg} and 'sudo' cannot be used without "
                                        f"a password")

    def _need_sudo(self, su: bool) -> bool:
        """
        Check whether an operation must use 'sudo' to run with superuser privileges.

        Args:
            su: Whether the operation runs with superuser privileges.

        Returns:
            'True' if 'su' is 'True' and the process manager is not a superuser, 'False' otherwise.
        """

        return su and not self.is_superuser()

    def open(self, path: str | Path, mode: str, su: bool = False) -> IO[str]:
        """
        Open a file at the specified path in text mode with "utf-8" encoding and return its file
        object.

        Args:
            path: The path to the file to open.
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function.
            su: Whether to open the file with superuser privileges.

        Returns:
            The file object of the opened file.

        Raises:
            ErrorPermissionDenied: Permission denied to open the file.
            ErrorNotFound: The file does not exist.
        """

        if "b" in mode:
            _LOG.warning("Incorrect usage of ProcessManagerBase.open(): The 'mode' argument "
                         "should not include 'b'")
            _LOG.print_stacktrace(level=Logging.WARNING)
            mode = mode.replace("b", "")

        self._check_su(su, f"open file '{path}'")

        if self._need_sudo(su):
            return _SudoIO.SudoFObj[str](self, path, mode)

        return self._open(path, mode)

    def openb(self, path: str | Path, mode: str, su: bool = False) -> IO[bytes]:
        """
        Open a file at the specified path in binary mode and return its file object.

        Args:
            path: The path to the file to open.
            mode: The mode in which to open the file, similar to the 'mode' argument of the built-in
                  Python 'open()' function. Must include the "b" character, for example "rb"
                  or "r+b".
            su: Whether to open the file with superuser privileges.

        Returns:
            The file object of the opened file, in binary mode.

        Raises:
            ErrorPermissionDenied: Permission denied to open the file.
            ErrorNotFound: The file does not exist.
        """

        if "b" not in mode:
            _LOG.warning("Incorrect usage of ProcessManagerBase.openb(): The 'mode' argument "
                         "should include 'b'")
            _LOG.print_stacktrace(level=Logging.WARNING)
            mode += "b"

        self._check_su(su, f"open file '{path}'")

        if self._need_sudo(su):
            return _SudoIO.SudoFObj[bytes](self, path, mode)

        return self._open(path, mode)

    def read_file(self, path: Path | str, su: bool = False) -> str:
        """
        Read a file.

        Args:
            path: The path to the file to read.
            su: Whether to read the file with superuser privileges.

        Returns:
            The contents of the file as a string

        Raises:
            ErrorNotFound: The file does not exist.
            ErrorPermissionDenied: Permission denied to read the file.
        """

        try:
            with self.open(path, "r", su=su) as fobj:
                val = fobj.read()
        except ErrorNotFound as err:
            raise err.copy(f"File '{path}' does not exist{self.hostmsg}") from err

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

    @abstractmethod
    def time_time(self) -> float:
        """
        Get the current time in seconds since the epoch as a floating-point number (similar to the
        standard Python 'time.time()' function).

        Returns:
            The current time in seconds since the epoch as a floating-point number with sub-second
            precision.
        """

        raise NotImplementedError("ProcessManagerBase.time_time()")

    def _shell_test_cmdl(self,
                         path: str | Path,
                         opt: str | Sequence[str],
                         su: bool = False) -> bool:
        """
        Execute the shell 'test' command to check properties of a file or directory.

        Args:
            path: The path to the file or directory to test.
            opt: The option to pass to the 'test' command, or several options to run one 'test'
                 command for each. For example:
                 '-f' check if the path exists and is a regular file,
                 '-d' check if the path exists and is a directory.
            su: Whether to run the 'test' command with superuser privileges.

        Returns:
            True if the 'test' command succeeds (exit code 0) for at least one option, False
            otherwise.
        """

        opts = (opt,) if isinstance(opt, str) else opt
        qpath = shlex.quote(str(path))
        test_cmd = " || ".join(f"test {test_opt} {qpath}" for test_opt in opts)
        cmd = f"sh -c {shlex.quote(test_cmd)}"
        try:
            stdout, stderr, exitcode = self.run(cmd, su=su)
        except ErrorNotFound:
            # For some reason the 'test' command was not recognized as a built-in shell command and
            # the external 'test' program was not found in '$PATH'. Let's try running 'sh' with
            # '-l', which will make it read '/etc/profile' and possibly ensure that 'test' is in
            # '$PATH'.
            cmd = f"sh -c -l {shlex.quote(test_cmd)}"
            stdout, stderr, exitcode = self.run(cmd, su=su)

        if stdout or stderr or exitcode not in (0, 1):
            raise Error(self.get_cmd_failure_msg(cmd, stdout, stderr, exitcode))

        return exitcode == 0

    def _is_exe_cmdl(self, path: str | Path, su: bool = False) -> bool:
        """
        Implement 'is_exe()' by running the shell 'test' command.

        Args:
            path: The path to check.
            su: Whether to run the 'test' command with superuser privileges.

        Returns:
            True if the path exists and is an executable file, False otherwise.
        """

        # The 'test -x' command accepts directories too, so check for a regular file first.
        return self._shell_test_cmdl(path, "-f", su=su) and \
               self._shell_test_cmdl(path, "-x", su=su)

    def _mkdir_cmdl(self,
                    dirpath: str | Path,
                    parents: bool = False,
                    exist_ok: bool = False,
                    su: bool = False) -> None:
        """
        Implement 'mkdir()' by running shell commands.

        Args:
            dirpath: The path where the directory should be created.
            parents: Create parent directories as needed if True.
            exist_ok: Do not raise an exception if the directory already exists when True.
            su: Whether to run the commands with superuser privileges.

        Raises:
            ErrorExists: The directory already exists and 'exist_ok' is 'False', or the path exists
                         and is not a directory.
        """

        # The '-e' option follows symlinks, so add '-L' for dangling symlinks.
        if self._shell_test_cmdl(dirpath, ("-e", "-L"), su=su):
            if not exist_ok:
                raise ErrorExists(f"Path '{dirpath}' already exists{self.hostmsg}")
            if not self._shell_test_cmdl(dirpath, "-d", su=su):
                raise ErrorExists(f"Path '{dirpath}' already exists{self.hostmsg} and it is not a "
                                  f"directory")
            return

        cmd = "mkdir"
        if parents:
            cmd += " -p"
        cmd += f" -- {shlex.quote(str(dirpath))}"
        self.run_verify(cmd, su=su)

    @abstractmethod
    def mkdir(self,
              dirpath: str | Path,
              parents: bool = False,
              exist_ok: bool = False,
              su: bool = False):
        """
        Create a directory.

        Args:
            dirpath: The path where the directory should be created.
            parents: Create parent directories as needed if True. Otherwise, raise an exception if
                     a parent directory does not exist.
            exist_ok: Do not raise an exception if the directory already exists when True. A path
                      that exists and is not a directory still raises an exception.
            su: Whether to create the directory with superuser privileges.

        Raises:
            ErrorExists: The directory already exists and 'exist_ok' is 'False', or the path exists
                         and is not a directory.
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and 'sudo'
                                   cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.mkdir()")

    @abstractmethod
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

    @abstractmethod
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

        stdout, stderr, exitcode = self.run(cmd, su=su)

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

    @abstractmethod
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
        self._check_su(su, f"list directory '{path}'")

        if self._need_sudo(su):
            yield from self._lsdir_cmdl(path, sort_by, reverse, su=True)
        else:
            yield from self._lsdir(path, sort_by, reverse)

    @abstractmethod
    def exists(self, path: str | Path, su: bool = False) -> bool:
        """
        Check if the specified path exists.

        Args:
            path: The path to check.
            su: Whether to check the path with superuser privileges.

        Returns:
            True if the path exists, False otherwise.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and
                                   'sudo' cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.exists()")

    @abstractmethod
    def is_file(self, path: str | Path, su: bool = False) -> bool:
        """
        Check if the given path exists and is a regular file.

        Args:
            path: The path to check.
            su: Whether to check the path with superuser privileges.

        Returns:
            True if the path exists and is a regular file, False otherwise.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and
                                   'sudo' cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.is_file()")

    @abstractmethod
    def is_dir(self, path: str | Path, su: bool = False) -> bool:
        """
        Check if the given path exists and is a directory.

        Args:
            path: The path to check.
            su: Whether to check the path with superuser privileges.

        Returns:
            True if the path exists and is a directory, False otherwise.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and
                                   'sudo' cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.is_dir()")

    @abstractmethod
    def is_exe(self, path: str | Path, su: bool = False) -> bool:
        """
        Check if the given path exists and is an executable file.

        Args:
            path: The path to check.
            su: Whether to check the path with superuser privileges.

        Returns:
            True if the path exists and is an executable file, False otherwise.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and
                                   'sudo' cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.is_exe()")

    @abstractmethod
    def is_socket(self, path: str | Path, su: bool = False) -> bool:
        """
        Check if the given path exists and is a Unix socket file.

        Args:
            path: The path to check.
            su: Whether to check the path with superuser privileges.

        Returns:
            True if the path exists and is a Unix socket file, False otherwise.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and
                                   'sudo' cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.is_socket()")

    @abstractmethod
    def is_fifo(self, path: str | Path, su: bool = False) -> bool:
        """
        Check if the given path exists and is a named pipe.

        Args:
            path: The path to check.
            su: Whether to check the path with superuser privileges.

        Returns:
            True if the path exists and is a named pipe, False otherwise.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and
                                   'sudo' cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.is_fifo()")

    @abstractmethod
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

    def _unlink_cmdl(self, path: str | Path, su: bool = False):
        """
        Implement 'unlink()' by running a shell command.

        Args:
            path: The path to the file to remove.
            su: Whether to run the command with superuser privileges.
        """

        self.run_verify(f"unlink -- {shlex.quote(str(path))}", su=su)

    def _rmtree_cmdl(self, path: str | Path, su: bool = False):
        """
        Implement 'rmtree()' by running a shell command.

        Args:
            path: The file or directory path to remove.
            su: Whether to run the command with superuser privileges.
        """

        self.run_verify(f"rm -rf -- {shlex.quote(str(path))}", su=su)

    @abstractmethod
    def unlink(self, path: str | Path, su: bool = False):
        """
        Remove a file.

        Args:
            path: The path to the file to remove.
            su: Whether to remove the file with superuser privileges.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and 'sudo'
                                   cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.unlink()")

    @abstractmethod
    def rmtree(self, path: str | Path, su: bool = False):
        """
        Recursively remove a file or directory at the specified path. If the path is a symlink,
        remove only the symlink without affecting the target it points to. Do nothing if the path
        does not exist.

        Args:
            path: The file or directory path to remove.
            su: Whether to remove the path with superuser privileges.

        Raises:
            ErrorPermissionDenied: 'su' is 'True', but there is no superuser access and 'sudo'
                                   cannot be used without a password.
        """

        raise NotImplementedError("ProcessManagerBase.rmtree()")

    @abstractmethod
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

    @abstractmethod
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

    @abstractmethod
    def get_envar(self, envar: str) -> str | None:
        """
        Get the value of an environment variable.

        Args:
            envar: The name of the environment variable to retrieve.

        Returns:
            The value of the environment variable as a string, or None if the variable is not set.
        """

        raise NotImplementedError("ProcessManagerBase.get_envar()")

    def _get_children(self) -> dict[int, list[int]]:
        """
        Return the direct children of all processes.

        Returns:
            A dictionary mapping PIDs to the PIDs of their direct children, for example:
              1234: [1240, 1241]
        """

        # Do not use the interactive shell, so that the method does not start one, and does not warn
        # when it is busy.
        cmd = "ps -e -o pid=,ppid="
        lines, _ = self.run_verify(cmd, join=False, intsh=False, env={"LC_ALL": "C"})

        children: dict[int, list[int]] = {}
        for line in lines:
            split = line.split()
            if len(split) != 2 or not Trivial.is_int(split[0]) or not Trivial.is_int(split[1]):
                raise Error(f"Unexpected output of the '{cmd}' command{self.hostmsg}: "
                            f"'{line.strip()}'")
            children.setdefault(int(split[1]), []).append(int(split[0]))

        return children

    def get_descendants(self, pids: Iterable[int]) -> list[int]:
        """
        Return the PIDs of all descendants of processes: children, grandchildren, and so on.

        Args:
            pids: The PIDs of the processes to get the descendants of.

        Returns:
            The PIDs of the descendants, parents before their children. The PIDs in 'pids' are not
            included, even if one is a descendant of another. A process that does not exist has no
            descendants.
        """

        children = self._get_children()

        seen: set[int] = set(pids)
        queue = collections.deque(seen)
        descendants: list[int] = []

        while queue:
            for child in children.get(queue.popleft(), ()):
                if child in seen:
                    continue
                seen.add(child)
                queue.append(child)
                descendants.append(child)

        return descendants

    @abstractmethod
    def which(self, program: str | Path) -> Path:
        """
        Locate the full path of a program by searching in PATH. If the program name contains a
        slash, do not search, but check the path itself.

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
