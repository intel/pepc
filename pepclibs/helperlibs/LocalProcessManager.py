# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide API for executing commands and managing files and processes on the local host. Implement
the 'ProcessManagerBase' API, with the idea of having a unified API for executing commands locally
and remotely.

Public classes overview.

    - 'LocalFObj': A file object of a local file, opened by 'LocalProcessManager'.
    - 'LocalProcess': A process created by 'LocalProcessManager'.
    - 'LocalProcessManager': The process manager for the local host.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import typing
from pathlib import Path
from typing import AnyStr

from pepclibs.helperlibs import (
    Logging,
    Trivial,
    _ProcessBase,
    _ProcessManagerBase,
    _ProcessManagerFObjBase,
)
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorExists,
    ErrorNotFound,
    ErrorPermissionDenied,
    ErrorTimeOut,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping, Sequence
    from typing import IO, Final

    from pepclibs.helperlibs._ProcessManagerTypes import (
        LsdirSortbyType,
        LsdirTypedDict,
        ProcWaitResultType,
    )

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# How long 'LocalProcess.close()' waits for a killed process to exit, and for the stream fetcher
# threads to exit after that, in seconds.
_CLOSE_TIMEOUT: Final = 1

# pylint: disable-next=inherit-non-class
class LocalFObj(_ProcessManagerFObjBase.ProcessManagerFObjBase[AnyStr]):
    """
    A file object of a local file, opened by 'LocalProcessManager'.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview. Unlike in the base class, 'isatty()' and 'fileno()' call the same methods of the
    underlying file object.
    """

    def _is_gone(self) -> bool:
        """
        Check whether the file no longer exists.

        Returns:
            'True' if the file no longer exists, 'False' if it exists or if 'lstat()' fails for
            another reason.
        """

        try:
            Path(self._path).lstat()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return False

    def isatty(self) -> bool:
        """Whether the file is interactive."""
        return self._call("isatty", self._fobj.isatty)

    def fileno(self) -> int:
        """Return the underlying file descriptor."""
        return self._call("fileno", self._fobj.fileno)

class LocalProcess(_ProcessBase.ProcessBase):
    """
    A local process created and managed by 'LocalProcessManager'.

    Refer to '_ProcessBase.ProcessBase' docstring for public methods overview.
    """

    def __init__(self,
                 pman: LocalProcessManager,
                 pobj: subprocess.Popen,
                 cmd: str,
                 real_cmd: str,
                 streams: tuple[IO[bytes] | None, IO[bytes] | None, IO[bytes] | None]):
        """Refer to 'ProcessBase.__init__()'."""

        super().__init__(pman, pobj, cmd, real_cmd, streams)

        self.pman: LocalProcessManager
        self.pobj: subprocess.Popen
        self._stdin: IO[bytes] | None
        self._streams: list[IO[bytes] | None]

        # Whether the process was started in a new process group.
        self.newgrp = False

        # Whether the process was started with a 'sudo' prefix.
        self.sudo = False

    def close(self):
        """
        Refer to 'ProcessBase.close()'. In addition, reap the process and close its output pipes,
        unless the process keeps running.
        """

        pobj = self.pobj

        # A second 'close()' call finds 'self._threads' already unreferenced.
        threads = [thread for thread in self._threads or () if thread]

        super().close()

        if pobj:
            self._close_pobj(pobj, threads, self.kill_on_close)

    @staticmethod
    def _close_pobj(pobj: subprocess.Popen,
                    threads: list[threading.Thread],
                    kill_on_close: bool) -> None:
        """
        Reap a process and close its output pipes, unless the process keeps running.

        Args:
            pobj: The 'Popen' object of the process.
            threads: The stream fetcher threads that read the output pipes.
            kill_on_close: Whether 'close()' killed the process if it was running, so that it exits
                           soon.
        """

        try:
            # Reaping also prevents the 'ResourceWarning' of 'Popen' about a running process.
            pobj.wait(timeout=_CLOSE_TIMEOUT if kill_on_close else 0)
        except subprocess.TimeoutExpired:
            return

        # A child of the process may inherit the output pipes and keep them open after the process
        # exits. A stream fetcher thread then stays blocked reading a pipe. Closing the pipe under
        # the blocked thread is unsafe, because the read does not wake up, and the file descriptor
        # number may be reused for another file, which the thread would then read.
        #
        # So give the threads time to exit, and do not close the pipes if a thread still reads.
        # The pipes close when the thread drops its last reference to them.
        deadline = time.monotonic() + _CLOSE_TIMEOUT
        for thread in threads:
            thread.join(timeout=max(deadline - time.monotonic(), 0))
            if thread.is_alive():
                return

        for stream in (pobj.stdout, pobj.stderr):
            if stream:
                with contextlib.suppress(Exception):
                    stream.close()

    def _fetch_stream_data(self, streamid: int, size: int) -> bytes:
        """Refer to 'ProcessBase._fetch_stream_data()'."""

        stream = self._streams[streamid]
        if not stream:
            # The stream is closed or was never a pipe, no data.
            return b""

        retries = 0
        max_retries = 16

        while retries < max_retries:
            retries += 1

            try:
                return stream.read(size)
            except BaseException as err:
                if getattr(err, "errno", None) == errno.EAGAIN:
                    continue
                raise

        raise Error(f"Received 'EAGAIN' error {retries} times")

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
            self._dbg("LocalProcess._get_descendants(): Failed to get descendants of PID %d:\n%s",
                      self.pid, err.indent(2))
            return []

    def _kill(self):
        """Refer to 'ProcessBase._kill()'."""

        if not self.sudo:
            # Enough permissions to signal the process directly.
            if self.newgrp:
                self._dbg("LocalProcess._kill(): Killing process group of PID %d", self.pid)

                try:
                    # Signal the entire process group to also kill process children.
                    os.killpg(os.getpgid(self.pid), signal.SIGKILL)
                except OSError as err:
                    self._dbg("LocalProcess._kill(): Failed to kill process group of PID %d: %s",
                              self.pid, err)
            else:
                # The process is a shell, which may run the command as a child instead of
                # replacing itself with the command. For example, 'dash' does this. So kill the
                # descendants of the process too. Get them before killing the process, because
                # its children get a new parent once it exits.
                #
                # Kill the process before the descendants, so that the shell does not start the
                # next command of a command list when a descendant exits. Kill the process also
                # when getting the descendants fails or is interrupted, for example by Ctrl-C.
                descendants: list[int] = []
                try:
                    descendants = self._get_descendants()
                finally:
                    self._dbg("LocalProcess._kill(): Killing PID %d and its descendants %s",
                              self.pid, descendants)

                    try:
                        self.pobj.kill()
                    except OSError as err:
                        self._dbg("LocalProcess._kill(): Failed to kill PID %d: %s", self.pid, err)

                    for pid in descendants:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except OSError as err:
                            self._dbg("LocalProcess._kill(): Failed to kill PID %d: %s", pid, err)
        else:
            # The process runs as root and no permission to signal it directly. Run an external
            # command with superuser privileges to kill the process.
            if self.newgrp:
                # Signal the entire process group to also kill process children.
                cmd = f"pkill -9 -g $(ps -o pgid= -p {self.pid})"

                self._dbg("LocalProcess._kill(): sudo: %s", cmd)
                self._run_kill_cmd(cmd, su=True)
            else:
                # Signalling the process group would be a suicide. The process is a shell that
                # runs 'sudo', and 'sudo' runs the command as its child, so kill the descendants
                # of the process too, same as without 'sudo'.
                descendants = []
                try:
                    descendants = self._get_descendants()
                finally:
                    pids = " ".join(str(pid) for pid in (self.pid, *descendants))
                    cmd = f"kill -9 {pids}"

                    self._dbg("LocalProcess._kill(): sudo: %s", cmd)
                    self._run_kill_cmd(cmd, su=True)

    def _wait_timeout(self, timeout: float) -> int | None:
        """
        Wait for the process to finish within a specified timeout.

        Args:
            timeout: The maximum time to wait for the process to finish, in seconds.

        Returns:
            The exit code of the process if it finishes within the timeout, or None if the timeout
            expires.
        """

        self._dbg("LocalProcess._wait_timeout(): Waiting for exit status, timeout %s sec", timeout)

        try:
            exitcode = self.pobj.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._dbg("LocalProcess._wait_timeout(): Did not exit for %s secs", timeout)
            return None

        self._dbg("LocalProcess._wait_timeout: Exit status %d", exitcode)
        return exitcode

    def poll(self) -> int | None:
        """Refer to 'ProcessBase.poll()'."""

        return self.pobj.poll()

    def _wait(self,
              timeout: float = 0,
              capture_output: bool = True,
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              lines: tuple[int, int] = (0, 0)) -> list[list[str]]:
        """Refer to 'ProcessBase._wait()'."""

        if not self.pobj.stdout and not self.pobj.stderr:
            self.exitcode = self._wait_timeout(timeout)
            return [[], []]

        self._dbg_log_buffered_output("LocalProcess._wait()")

        start_time = time.monotonic()

        while not self._have_enough_lines(lines=lines):
            if self.exitcode is not None:
                self._dbg("LocalProcess._wait(): Process exited with status %d", self.exitcode)
                break

            wait_time = self._get_wait_time(timeout, start_time)

            if not self._threads[0] and not self._threads[1]:
                # Both streams closed in an earlier call, before the process exited.
                self.exitcode = self._wait_timeout(wait_time)
                break

            streamid, data = self._get_next_queue_item(timeout=wait_time)
            if streamid == -1:
                self._dbg("LocalProcess._wait(): Nothing in the queue for %d seconds", timeout)
                break

            if data is not None:
                self._handle_queue_item(streamid, data, capture_output=capture_output,
                                        output_fobjs=output_fobjs)
            else:
                # One of the output streams closed.
                self._dbg("LocalProcess._wait(): Stream %d closed", streamid)
                self._flush_partial_line(streamid, capture_output, output_fobjs)

                thread = self._threads[streamid]
                self._threads[streamid] = None
                self._streams[streamid] = None

                assert thread is not None
                thread.join()

                if not self._threads[0] and not self._threads[1]:
                    self._dbg("LocalProcess._wait(): Both streams closed")

                    # Wait for the exit code at the start of the loop, but only if the lines are
                    # not collected yet.
                    continue

            if not timeout:
                self._dbg(f"LocalProcess._wait(): Timeout is {timeout}, exit immediately")
                break

            if time.monotonic() - start_time >= timeout:
                self._dbg("LocalProcess._wait(): Stop waiting for the process: Timeout")
                break

        return self._get_lines_to_return(lines)

class LocalProcessManager(_ProcessManagerBase.ProcessManagerBase):
    """
    Provide API for executing commands and managing files and processes on the local host.
    Implements the 'ProcessManagerBase' API, with the idea of having a unified API for executing
    commands locally and remotely.

    Refer to '_ProcessManagerBase.ProcessManagerBase' docstring for public methods overview.
    """

    def _check_is_root(self) -> bool:
        """Refer to 'ProcessManagerBase._check_is_root()'."""
        return Trivial.is_root()

    def _run_async(self,
                   command: str | Path,
                   cwd: str | Path | None = None,
                   stdin: IO | int = subprocess.PIPE,
                   stdout: IO | int = subprocess.PIPE,
                   stderr: IO | int = subprocess.PIPE,
                   env: Mapping[str, str] | None = None,
                   newgrp: bool = False,
                   su: bool = False) -> LocalProcess:
        """
        Run a command asynchronously. Implement 'run_async()' using 'subprocess.Popen()'.

        Args:
            command: The command to execute. Can be a string or a 'pathlib.Path' pointing to the
                     file to execute.
            cwd: The working directory for the process.
            stdin: The standard input stream to use. Defaults to a pipe.
            stdout: The standard output stream to use. Defaults to a pipe.
            stderr: The standard error stream to use. Defaults to a pipe.
            env: Environment variables for the process.
            newgrp: Create a new group for the process, as opposed to using the parent process
                    group.
            su: If True, execute the command with superuser privileges.

        Returns:
            A 'LocalProcess' object representing the executed asynchronous process.
        """

        command = self._cmd_to_str(command)
        self._check_env(env)

        if su and not self.is_superuser():
            if not self.has_passwdless_sudo():
                raise ErrorPermissionDenied(f"Cannot run a command with superuser privileges "
                                            f"without root access or passwordless sudo"
                                            f"{self.hostmsg}. The command is:\n{command}\n")
            cmd = self._format_sudo_cmd(command, cwd=cwd, env=env)
            cwd = env = None
        else:
            cmd = f"exec sh -c {shlex.quote(command)}"
            if env:
                # 'subprocess.Popen()' replaces the whole environment with 'env', so add 'env' to
                # the current environment instead.
                env = os.environ | env
        if _LOG.getEffectiveLevel() == Logging.DEBUG:
            if cwd:
                cwd_msg = f"\nWorking directory: {cwd}"
            else:
                cwd_msg = ""
            _LOG.debug("Running the following local command (newgrp %s):\n%s%s",
                       str(newgrp), cmd, cwd_msg)

        try:
            # pylint: disable=consider-using-with
            pobj = subprocess.Popen(cmd, stdin=stdin, stdout=stdout, stderr=stderr, cwd=cwd,
                                    bufsize=0, env=env, shell=True, start_new_session=newgrp)
        except FileNotFoundError as err:
            raise self._command_not_found(command, errmsg=str(err))
        except OSError as err:
            raise Error(f"Cannot execute the following command{self.hostmsg}:\n{cmd}\n"
                        f"The error is: {err}") from err

        streams = (pobj.stdin, pobj.stdout, pobj.stderr)

        proc = LocalProcess(self, pobj, command, cmd, streams)
        proc.pid = pobj.pid
        proc.newgrp = newgrp
        proc.sudo = su and not self.is_superuser()

        return proc

    def run_async(self,
                  cmd: str | Path,
                  cwd: str | Path | None = None,
                  intsh: bool = False,
                  stdin: IO | None = None,
                  stdout: IO | None = None,
                  stderr: IO | None = None,
                  env: Mapping[str, str] | None = None,
                  newgrp: bool = False,
                  su: bool = False) -> LocalProcess:
        """Refer to 'ProcessManagerBase.run_async()'."""

        command = self._cmd_to_str(cmd)

        if _LOG.getEffectiveLevel() == Logging.DEBUG:
            if cwd:
                cwd_msg = f"\nWorking directory: {cwd}"
            else:
                cwd_msg = ""
            _LOG.debug("Running the following local command asynchronously (newgrp %s):\n"
                       "%s%s", str(newgrp), command, cwd_msg)

        popen_stdin: IO | int = stdin if stdin is not None else subprocess.PIPE
        popen_stdout: IO | int = stdout if stdout is not None else subprocess.PIPE
        popen_stderr: IO | int = stderr if stderr is not None else subprocess.PIPE

        return self._run_async(command, cwd=cwd, stdin=popen_stdin, stdout=popen_stdout,
                               stderr=popen_stderr, env=env, newgrp=newgrp, su=su)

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
        """Refer to 'ProcessManagerBase._run()'."""

        cmd = self._cmd_to_str(cmd)

        stdout = subprocess.PIPE
        if mix_output:
            stderr = subprocess.STDOUT
        else:
            stderr = subprocess.PIPE

        with self._run_async(cmd, stdout=stdout, stderr=stderr, cwd=cwd, env=env,
                             newgrp=newgrp, su=su) as proc:
            # Wait for the command to finish and handle the time-out situation.
            result = proc.wait(timeout=timeout, capture_output=capture_output,
                               output_fobjs=output_fobjs, join=join)

        if result.exitcode is None:
            msg = self.get_cmd_failure_msg(cmd, result.stdout, result.stderr, result.exitcode,
                                           timeout=timeout)
            raise ErrorTimeOut(msg)

        return result

    def rsync(self,
              src: str | Path,
              dst: str | Path,
              opts: str = _ProcessManagerBase.DEFAULT_RSYNC_OPTS,
              remotesrc: bool = False,
              remotedst: bool = False,
              exclude: Iterable[str] = (),
              output_fobjs: Sequence[IO[str] | None] = (None, None),
              su: bool = False):
        """Refer to 'ProcessManagerBase.rsync()'."""

        for arg in ("remotesrc", "remotedst"):
            if locals()[arg]:
                raise Error(f"The 'LocalProcessManager' class does not support 'rsync' "
                            f"from/to a remote host: The {arg} argument must be 'False'")

        self._check_su(su, f"copy files '{src}' to '{dst}'")

        opts = self._rsync_add_debug_opts(opts)
        exclude_opts = "".join(f" --exclude={shlex.quote(p)}" for p in exclude)

        cmd = f"rsync {opts}{exclude_opts} -- {shlex.quote(str(src))} {shlex.quote(str(dst))}"
        try:
            stdout, _ = self.run_verify(cmd, output_fobjs=output_fobjs, su=su)
        except Error as err:
            msg = Error(str(err)).indent(2)
            raise err.copy(f"Failed to copy files '{src}' to '{dst}':\n{msg}") from err

        assert isinstance(stdout, str)

        self._rsync_debug_log(stdout)

    def get(self, src: str | Path, dst: str | Path):
        """Refer to 'ProcessManagerBase.get()'."""

        # Follow symlinks ('-L') to copy the files they point to. Do not preserve the timestamps
        # and do not change the existing directories.
        cmd = f"cp -R -L -- {shlex.quote(str(src))} {shlex.quote(str(dst))}"
        try:
            self.run_verify(cmd)
        except Error as err:
            raise err.wrap(f"Failed to copy files '{src}' to '{dst}'") from err

    def put(self, src: str | Path, dst: str | Path):
        """Refer to 'ProcessManagerBase.put()'."""

        self.get(src, dst)

    def _open(self, path: str | Path, mode: str) -> IO:
        """Refer to 'ProcessManagerBase._open()'."""

        # pylint: disable=consider-using-with

        errmsg = f"Failed to open file '{path}' with mode '{mode}': "
        try:
            # Binary mode doesn't take an encoding argument.
            if "b" in mode:
                fobj = open(path, mode)
            else:
                fobj = open(path, mode, encoding="utf-8")
        except Exception as err:
            raise self._get_open_error(err, errmsg) from err

        return LocalFObj(fobj, str(path), mode, self.hostmsg)

    def time_time(self) -> float:
        """Refer to 'ProcessManagerBase.time_time()'."""

        try:
            return time.time()
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to get the current time:\n{msg}") from err

    def mkdir(self,
              dirpath: str | Path,
              parents: bool = False,
              exist_ok: bool = False,
              su: bool = False) -> None:
        """Refer to 'ProcessManagerBase.mkdir()'."""

        self._check_su(su, f"create directory '{dirpath}'")
        if self._need_sudo(su):
            self._mkdir_cmdl(dirpath, parents=parents, exist_ok=exist_ok, su=True)
            return

        try:
            Path(dirpath).mkdir(parents=parents, exist_ok=exist_ok)
        except FileExistsError as err:
            if not exist_ok:
                raise ErrorExists(f"Path '{dirpath}' already exists") from err
            raise ErrorExists(f"Path '{dirpath}' already exists and it is not a directory") \
                              from err
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to create directory '{dirpath}':\n{msg}") from err

    def mksocket(self, path: str | Path, exist_ok: bool = False):
        """Refer to 'ProcessManagerBase.mksocket()'."""

        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(str(path))
        except OSError as err:
            if err.errno != errno.EADDRINUSE:
                msg = Error(str(err)).indent(2)
                raise Error(f"Failed to create socket '{path}':\n{msg}") from err
            if not exist_ok:
                raise ErrorExists(f"Path '{path}' already exists") from err

    def mkfifo(self, path: str | Path, exist_ok: bool = False):
        """Refer to 'ProcessManagerBase.mkfifo()'."""

        try:
            os.mkfifo(path)
        except FileExistsError as err:
            if not exist_ok:
                raise ErrorExists(f"Path '{path}' already exists") from err
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to create named pipe '{path}':\n{msg}") from err

    def _lsdir(self,
               path: Path,
               sort_by: LsdirSortbyType,
               reverse: bool) -> Generator[LsdirTypedDict, None, None]:
        """Refer to 'ProcessManagerBase._lsdir()'."""

        try:
            entries = list(os.listdir(path))
        except FileNotFoundError as err:
            raise ErrorNotFound(f"Directory '{path}' does not exist") from err
        except PermissionError as err:
            raise ErrorPermissionDenied(f"Permission denied to access directory '{path}'") from err
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to get list of files in '{path}':\n{msg}") from err

        info: dict[str, LsdirTypedDict] = {}

        # For each directory entry, get its file type and ctime. Fill the entry dictionary value.
        for entry in entries:
            try:
                stinfo = path.joinpath(entry).lstat()
            except OSError as err:
                msg = Error(str(err)).indent(2)
                raise Error(f"'lstat()' failed for '{entry}':\n{msg}") from err

            info[entry] = {"name": entry,
                           "path": path / entry,
                           "ctime": stinfo.st_ctime,
                           "mode": stinfo.st_mode}

        yield from self._sort_lsdir_result(info, sort_by, reverse)

    def exists(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.exists()'."""

        self._check_su(su, f"check if '{path}' exists")
        if self._need_sudo(su):
            return self._shell_test_cmdl(path, "-e", su=True)

        try:
            return Path(path).exists()
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to check if '{path}' exists:\n{msg}") from err

    def is_file(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_file()'."""

        self._check_su(su, f"check if '{path}' is a regular file")
        if self._need_sudo(su):
            return self._shell_test_cmdl(path, "-f", su=True)

        try:
            return Path(path).is_file()
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to check if '{path}' exists and it is a regular file:\n{msg}") \
                        from err

    def is_dir(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_dir()'."""

        self._check_su(su, f"check if '{path}' is a directory")
        if self._need_sudo(su):
            return self._shell_test_cmdl(path, "-d", su=True)

        try:
            return Path(path).is_dir()
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to check if '{path}' exists and it is a directory:\n{msg}") \
                        from err

    def is_exe(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_exe()'."""

        self._check_su(su, f"check if '{path}' is an executable file")
        if self._need_sudo(su):
            return self._is_exe_cmdl(path, su=True)

        try:
            return Path(path).is_file() and os.access(path, os.X_OK)
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to check if '{path}' exists and it is an executable file:\n"
                        f"{msg}") from err

    def is_socket(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_socket()'."""

        self._check_su(su, f"check if '{path}' is a Unix socket file")
        if self._need_sudo(su):
            return self._shell_test_cmdl(path, "-S", su=True)

        try:
            return Path(path).is_socket()
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to check if '{path}' exists and it is a Unix socket file:\n"
                        f"{msg}") from err

    def is_fifo(self, path: str | Path, su: bool = False) -> bool:
        """Refer to 'ProcessManagerBase.is_fifo()'."""

        self._check_su(su, f"check if '{path}' is a named pipe")
        if self._need_sudo(su):
            return self._shell_test_cmdl(path, "-p", su=True)

        try:
            return Path(path).is_fifo()
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to check if '{path}' exists and it is a named pipe (FIFO):\n"
                        f"{msg}") from err

    def get_mtime(self, path: str | Path) -> float:
        """Refer to 'ProcessManagerBase.get_mtime()'."""

        try:
            return Path(path).stat().st_mtime
        except FileNotFoundError as err:
            raise ErrorNotFound(f"'{path}' does not exist") from err
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"'stat()' failed for '{path}':\n{msg}") from err

    def unlink(self, path: str | Path, su: bool = False) -> None:
        """Refer to 'ProcessManagerBase.unlink()'."""

        self._check_su(su, f"remove '{path}'")
        if self._need_sudo(su):
            self._unlink_cmdl(path, su=True)
            return

        try:
            os.unlink(Path(path))
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to remove '{path}':\n{msg}") from err

    def rmtree(self, path: str | Path, su: bool = False) -> None:
        """Refer to 'ProcessManagerBase.rmtree()'."""

        self._check_su(su, f"remove '{path}'")
        if self._need_sudo(su):
            self._rmtree_cmdl(path, su=True)
            return

        path = Path(path)

        # Sometimes 'shutil.rmtree()' fails to remove non empty directory, in such case, retry few
        # times.
        retry = 3
        while True:
            try:
                # Remove a symlink to a directory, not the directory.
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except FileNotFoundError:
                pass
            except (OSError, shutil.Error) as err:
                if retry:
                    retry -= 1
                    continue
                msg = Error(str(err)).indent(2)
                raise Error(f"Failed to remove {path}:\n{msg}") from err
            break

    def abspath(self, path: str | Path) -> Path:
        """Refer to 'ProcessManagerBase.abspath()'."""

        try:
            rpath = Trivial.realpath(path)
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to get real path for '{path}':\n{msg}") from err

        if not rpath.exists():
            raise ErrorNotFound(f"Path '{rpath}' does not exist")

        return rpath

    def mkdtemp(self, prefix: str = "", basedir: str | Path | None = None) -> Path:
        """Refer to 'ProcessManagerBase.mkdtemp()'."""

        try:
            path = tempfile.mkdtemp(prefix=prefix, dir=basedir)
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to create a temporary directory:\n{msg}") from err

        _LOG.debug("Created a temporary directory '%s'", path)
        return Path(path)

    def get_envar(self, envar: str) -> str | None:
        """Refer to 'ProcessManagerBase.get_envar()'."""

        return os.environ.get(envar)

    def _get_children(self) -> dict[int, list[int]]:
        """
        Refer to 'ProcessManagerBase._get_children()'. Read '/proc' instead of running 'ps', so
        that the method does not start processes.
        """

        try:
            names = os.listdir("/proc")
        except OSError as err:
            msg = Error(str(err)).indent(2)
            raise Error(f"Failed to list the processes in '/proc':\n{msg}") from err

        children: dict[int, list[int]] = {}
        for name in names:
            if not name.isdigit():
                continue

            path = Path("/proc") / name / "stat"
            try:
                stat = path.read_bytes()
            except (FileNotFoundError, ProcessLookupError):
                # The process exited.
                continue
            except PermissionError:
                # The process is hidden, for example by the 'hidepid' option of '/proc'.
                continue
            except OSError as err:
                msg = Error(str(err)).indent(2)
                raise Error(f"Failed to read '{path}':\n{msg}") from err

            # The command name may contain spaces and parentheses, so find the fields after the last
            # ')'. For example, the parent PID of '1240 (sleep) S 1234 ...' is 1234.
            fields = stat.rsplit(b")", 1)[-1].split()
            if len(fields) < 2 or not fields[1].isdigit():
                raise Error(f"Unexpected contents of '{path}': {stat[:200]!r}")
            children.setdefault(int(fields[1]), []).append(int(name))

        return children

    def which(self, program: str | Path) -> Path:
        """Refer to 'ProcessManagerBase.which()'."""

        if "/" in str(program):
            if os.access(program, os.F_OK | os.X_OK) and Path(program).is_file():
                return Path(program).absolute()
            raise ErrorNotFound(f"Program '{program}' does not exist or is not an executable file")

        envpaths = os.environ.get("PATH")
        if envpaths is None:
            raise ErrorNotFound(f"Program '{program}' was not found: $PATH is not set")

        for path in envpaths.split(os.pathsep):
            # An empty '$PATH' entry stands for the current directory.
            path = path.strip('"') or "."
            candidate = (Path(path) / program).absolute()
            if os.access(candidate, os.F_OK | os.X_OK) and candidate.is_file():
                return candidate

        raise ErrorNotFound(f"Program '{program}' was not found in $PATH ({envpaths})")
