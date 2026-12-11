# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide types and protocol classes defining the interfaces of process manager and process objects.

Public classes overview.

    - 'ProcessProtocol' - the interface of process objects.
    - 'DetachedProcessProtocol' - the interface of detached process objects.
    - 'ProcessManagerProtocol' - the interface of process manager objects.

Public types overview.

    - 'ProcWaitResultJoinType' - the result of 'run()' and 'wait()' with joined output.
    - 'ProcWaitResultNoJoinType' - the result of 'run()' and 'wait()' with output lines.
    - 'ProcWaitResultType' - the result of 'run()' and 'wait()' with either output form.
    - 'LsdirTypedDict' - a directory entry yielded by 'lsdir()'.
    - 'LsdirSortbyType' - the 'sort_by' argument of 'lsdir()'.
"""

from __future__ import annotations

import typing
from pathlib import Path
from typing import NamedTuple, Protocol, Union

if typing.TYPE_CHECKING:
    import signal
    from collections.abc import Generator, Iterable, Sequence
    from contextlib import AbstractContextManager
    from typing import IO, Literal, TypedDict

    from typing_extensions import Self

    class LsdirTypedDict(TypedDict):
        """
        A directory entry information dictionary.

        Attributes:
            name: The name of the directory entry (a file, a directory, etc).
            path: The full path to the directory entry.
            mode: The mode (permissions) of the directory entry.
            ctime: The creation time of the directory entry in seconds since the epoch.
        """

        name: str
        path: Path
        mode: int
        ctime: float

    LsdirSortbyType = Literal["none", "ctime", "alphabetic", "natural"]

class ProcWaitResultJoinType(NamedTuple):
    """
    The result of the 'run()' and 'wait()' methods for a process with joined output.

    Attributes:
        stdout: The standard output of the process as a single string. The trailing newline is
                not stripped.
        stderr: The standard error of the process as a single string. The trailing newline is
                not stripped.
        exitcode: The exit code of the process. Can be 'None' if the process is still running.
    """

    stdout: str
    stderr: str
    exitcode: int | None

class ProcWaitResultNoJoinType(NamedTuple):
    """
    The result of the 'run()' and 'wait()' methods for a process with non-joined output lines.

    Attributes:
        stdout: The standard output of the process as a list of strings lines. The tailing
                newline is not stripped.
        stderr: The standard error of the process as a list of strings lines. The tailing
                newline is not stripped.
        exitcode: The exit code of the process. Can be 'None' if the process is still running.
    """

    stdout: list[str]
    stderr: list[str]
    exitcode: int | None

ProcWaitResultType = Union[ProcWaitResultJoinType, ProcWaitResultNoJoinType]

# Protocol methods require '...' after docstrings to satisfy Pylance. But Pylint flags this as
# unnecessary '...', so disable the "unnecessary-ellipsis" warning for the entire file.
# pylint: disable=unnecessary-ellipsis

class ProcessProtocol(Protocol):
    """
    Protocol describing the public interface of a process object.

    Refer to '_ProcessManagerBase.ProcessBase' docstring for public methods overview.
    """

    pid: int
    exitcode: int | None
    cmd: str
    real_cmd: str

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
             timeout: float | None = ...,
             capture_output: bool = ...,
             output_fobjs: Sequence[IO[str] | None] = ...,
             lines: tuple[int, int] = ...,
             join: bool = ...) -> ProcWaitResultType:
        """Refer to 'ProcessBase.wait()'."""
        ...

    def wait_join(self,
                  timeout: float | None = ...,
                  capture_output: bool = ...,
                  output_fobjs: Sequence[IO[str] | None] = ...,
                  lines: tuple[int, int] = ...) -> ProcWaitResultJoinType:
        """Refer to 'ProcessBase.wait_join()'."""
        ...

    def wait_nojoin(self,
                    timeout: float | None = ...,
                    capture_output: bool = ...,
                    output_fobjs: Sequence[IO[str] | None] = ...,
                    lines: tuple[int, int] = ...) -> ProcWaitResultNoJoinType:
        """Refer to 'ProcessBase.wait_nojoin()'."""
        ...

    def poll(self) -> int | None:
        """Refer to 'ProcessBase.poll()'."""
        ...

    def get_cmd_failure_msg(self,
                            stdout: str | list[str],
                            stderr: str | list[str],
                            exitcode: int | None,
                            timeout: float | None = ...,
                            startmsg: str = ...,
                            failed: bool = ...) -> str:
        """Refer to 'ProcessBase.get_cmd_failure_msg()'."""
        ...

    def close(self):
        """Refer to 'ProcessBase.close()'."""
        ...

    def __enter__(self) -> Self:
        """Refer to 'ProcessBase.__enter__()'."""
        ...

    def __exit__(self, *args: object):
        """Refer to 'ProcessBase.__exit__()'."""
        ...

class DetachedProcessProtocol(Protocol):
    """
    Protocol describing the public interface of a detached process object.

    Refer to '_DetachedProcess.DetachedProcess' docstring for public methods overview.
    """

    pman: ProcessManagerProtocol
    cmd: str
    pid: int
    pgid: int
    start_time: int
    wrapper_pid: int
    wrapper_start_time: int
    stdout_path: Path
    stderr_path: Path | None
    exitcode_path: Path | None
    su: bool

    def is_running(self) -> bool:
        """Refer to 'DetachedProcess.is_running()'."""
        ...

    def signal(self, sig: signal.Signals = ...) -> bool:
        """Refer to 'DetachedProcess.signal()'."""
        ...

    def get_exitcode(self) -> int | None:
        """Refer to 'DetachedProcess.get_exitcode()'."""
        ...

    def wait_exitcode(self, timeout: float) -> int:
        """Refer to 'DetachedProcess.wait_exitcode()'."""
        ...

    def read_stdout(self) -> str:
        """Refer to 'DetachedProcess.read_stdout()'."""
        ...

    def read_stderr(self) -> str:
        """Refer to 'DetachedProcess.read_stderr()'."""
        ...

class ProcessManagerProtocol(Protocol):
    """
    Protocol describing the public interface of a process manager object.

    Refer to '_ProcessManagerBase.ProcessManagerBase' docstring for public methods overview.
    """

    is_remote: bool
    is_emulated: bool
    hostname: str
    hostmsg: str

    def run_async(self,
                  cmd: str | Path,
                  cwd: str | Path | None = ...,
                  intsh: bool = ...,
                  stdin: IO | None = ...,
                  stdout: IO | None = ...,
                  stderr: IO | None = ...,
                  env: dict[str, str] | None = ...,
                  newgrp: bool = ...,
                  su: bool = ...) -> ProcessProtocol:
        """Refer to 'ProcessManagerBase.run_async()'."""
        ...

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
            env: dict[str, str] | None = ...,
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
            env: dict[str, str] | None = ...,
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
            env: dict[str, str] | None = ...,
            newgrp: bool = ...,
            su: bool = ...) -> ProcWaitResultType:
        ...

    def run(self,
            cmd: str | Path,
            timeout: float | None = ...,
            capture_output: bool = ...,
            mix_output: bool = ...,
            join: bool = ...,
            output_fobjs: Sequence[IO[str] | None] = ...,
            cwd: str | Path | None = ...,
            intsh: bool = ...,
            env: dict[str, str] | None = ...,
            newgrp: bool = ...,
            su: bool = ...) -> ProcWaitResultType:
        """Refer to 'ProcessManagerBase.run()'."""
        ...

    def run_join(self,
                 cmd: str | Path,
                 timeout: float | None = ...,
                 capture_output: bool = ...,
                 mix_output: bool = ...,
                 output_fobjs: Sequence[IO[str] | None] = ...,
                 cwd: str | Path | None = ...,
                 intsh: bool = ...,
                 env: dict[str, str] | None = ...,
                 newgrp: bool = ...,
                 su: bool = ...) -> ProcWaitResultJoinType:
        """Refer to 'ProcessManagerBase.run_join()'."""
        ...

    def run_nojoin(self,
                   cmd: str | Path,
                   timeout: float | None = ...,
                   capture_output: bool = ...,
                   mix_output: bool = ...,
                   output_fobjs: Sequence[IO[str] | None] = ...,
                   cwd: str | Path | None = ...,
                   intsh: bool = ...,
                   env: dict[str, str] | None = ...,
                   newgrp: bool = ...,
                   su: bool = ...) -> ProcWaitResultNoJoinType:
        """Refer to 'ProcessManagerBase.run_nojoin()'."""
        ...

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
                   env: dict[str, str] | None = ...,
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
                   env: dict[str, str] | None = ...,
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
                   env: dict[str, str] | None = ...,
                   newgrp: bool = ...,
                   su: bool = ...) -> tuple[str, str] | tuple[list[str], list[str]]:
        ...

    def run_verify(self,
                   cmd: str | Path,
                   timeout: float | None = ...,
                   capture_output: bool = ...,
                   mix_output: bool = ...,
                   join: bool = ...,
                   output_fobjs: Sequence[IO[str] | None] = ...,
                   cwd: str | Path | None = ...,
                   intsh: bool = ...,
                   env: dict[str, str] | None = ...,
                   newgrp: bool = ...,
                   su: bool = ...) -> tuple[str, str] | tuple[list[str], list[str]]:
        """Refer to 'ProcessManagerBase.run_verify()'."""
        ...

    def run_verify_join(self,
                        cmd: str | Path,
                        timeout: float | None = ...,
                        capture_output: bool = ...,
                        mix_output: bool = ...,
                        output_fobjs: Sequence[IO[str] | None] = ...,
                        cwd: str | Path | None = ...,
                        intsh: bool = ...,
                        env: dict[str, str] | None = ...,
                        newgrp: bool = ...,
                        su: bool = ...) -> tuple[str, str]:
        """Refer to 'ProcessManagerBase.run_verify_join()'."""
        ...

    def run_verify_nojoin(self,
                          cmd: str | Path,
                          timeout: float | None = ...,
                          capture_output: bool = ...,
                          mix_output: bool = ...,
                          output_fobjs: Sequence[IO[str] | None] = ...,
                          cwd: str | Path | None = ...,
                          intsh: bool = ...,
                          env: dict[str, str] | None = ...,
                          newgrp: bool = ...,
                          su: bool = ...) -> tuple[list[str], list[str]]:
        """Refer to 'ProcessManagerBase.run_verify_nojoin()'."""
        ...

    def run_detached(self,
                     cmd: str | Path,
                     stdout_path: str | Path,
                     stderr_path: str | Path = ...,
                     exitcode_path: str | Path = ...,
                     cwd: str | Path = ...,
                     env: dict[str, str] | None = ...,
                     su: bool = ...) -> DetachedProcessProtocol:
        """Refer to 'ProcessManagerBase.run_detached()'."""
        ...

    def get_default_timeout(self) -> float:
        """Refer to 'ProcessManagerBase.get_default_timeout()'."""
        ...

    def set_default_timeout(self, timeout: float):
        """Refer to 'ProcessManagerBase.set_default_timeout()'."""
        ...

    def is_superuser(self) -> bool:
        """Refer to 'ProcessManagerBase.is_superuser()'."""
        ...

    def has_passwdless_sudo(self) -> bool:
        """Refer to 'ProcessManagerBase.has_passwdless_sudo()'."""
        ...

    def rsync(self,
              src: str | Path,
              dst: str | Path,
              opts: str = ...,
              remotesrc: bool = ...,
              remotedst: bool = ...,
              exclude: Iterable[str] = ...,
              output_fobjs: Sequence[IO[str] | None] = ...):
        """Refer to 'ProcessManagerBase.rsync()'."""
        ...

    def get(self, src: str | Path, dst: str | Path):
        """Refer to 'ProcessManagerBase.get()'."""
        ...

    def put(self, src: str | Path, dst: str | Path):
        """Refer to 'ProcessManagerBase.put()'."""
        ...

    def get_cmd_failure_msg(self,
                            cmd: str | Path,
                            stdout: str | list[str],
                            stderr: str | list[str],
                            exitcode: int | None,
                            timeout: float | None = ...,
                            startmsg: str = ...,
                            failed: bool = ...) -> str:
        """Refer to 'ProcessManagerBase.get_cmd_failure_msg()'."""
        ...

    def open(self, path: str | Path, mode: str, su: bool = ...) -> IO[str]:
        """Refer to 'ProcessManagerBase.open()'."""
        ...

    def openb(self, path: str | Path, mode: str, su: bool = ...) -> IO[bytes]:
        """Refer to 'ProcessManagerBase.openb()'."""
        ...

    def read_file(self, path: Path | str) -> str:
        """Refer to 'ProcessManagerBase.read_file()'."""
        ...

    def get_python_path(self) -> Path:
        """Refer to 'ProcessManagerBase.get_python_path()'."""
        ...

    def time_time(self) -> float:
        """Refer to 'ProcessManagerBase.time_time()'."""
        ...

    def mkdir(self, dirpath: str | Path, parents: bool = ..., exist_ok: bool = ...):
        """Refer to 'ProcessManagerBase.mkdir()'."""
        ...

    def mksocket(self, path: str | Path, exist_ok: bool = ...):
        """Refer to 'ProcessManagerBase.mksocket()'."""
        ...

    def mkfifo(self, path: str | Path, exist_ok: bool = ...):
        """Refer to 'ProcessManagerBase.mkfifo()'."""
        ...

    def lsdir(self,
              path: str | Path,
              sort_by: LsdirSortbyType = ...,
              reverse: bool = ...,
              su: bool = ...) -> Generator[LsdirTypedDict, None, None]:
        """Refer to 'ProcessManagerBase.lsdir()'."""
        ...

    def exists(self, path: str | Path) -> bool:
        """Refer to 'ProcessManagerBase.exists()'."""
        ...

    def is_file(self, path: str | Path) -> bool:
        """Refer to 'ProcessManagerBase.is_file()'."""
        ...

    def is_dir(self, path: str | Path) -> bool:
        """Refer to 'ProcessManagerBase.is_dir()'."""
        ...

    def is_exe(self, path: str | Path) -> bool:
        """Refer to 'ProcessManagerBase.is_exe()'."""
        ...

    def is_socket(self, path: str | Path) -> bool:
        """Refer to 'ProcessManagerBase.is_socket()'."""
        ...

    def is_fifo(self, path: str | Path) -> bool:
        """Refer to 'ProcessManagerBase.is_fifo()'."""
        ...

    def get_mtime(self, path: str | Path) -> float:
        """Refer to 'ProcessManagerBase.get_mtime()'."""
        ...

    def unlink(self, path: str | Path):
        """Refer to 'ProcessManagerBase.unlink()'."""
        ...

    def rmtree(self, path: str | Path):
        """Refer to 'ProcessManagerBase.rmtree()'."""
        ...

    def abspath(self, path: str | Path) -> Path:
        """Refer to 'ProcessManagerBase.abspath()'."""
        ...

    def mkdtemp(self, prefix: str = ..., basedir: str | Path | None = ...) -> Path:
        """Refer to 'ProcessManagerBase.mkdtemp()'."""
        ...

    def mkdtemp_ctx(self,
                    prefix: str = ...,
                    basedir: str | Path | None = ...) -> AbstractContextManager[Path]:
        """Refer to 'ProcessManagerBase.mkdtemp_ctx()'."""
        ...

    def get_envar(self, envar: str) -> str | None:
        """Refer to 'ProcessManagerBase.get_envar()'."""
        ...

    def which(self, program: str | Path) -> Path:
        """Refer to 'ProcessManagerBase.which()'."""
        ...

    def which_or_none(self, program: str | Path) -> Path | None:
        """Refer to 'ProcessManagerBase.which_or_none()'."""
        ...

    def close(self):
        """Refer to 'ProcessManagerBase.close()'."""
        ...

    def __enter__(self) -> Self:
        """Refer to 'ProcessManagerBase.__enter__()'."""
        ...

    def __exit__(self, *args: object):
        """Refer to 'ProcessManagerBase.__exit__()'."""
        ...
