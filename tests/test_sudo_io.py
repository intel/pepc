# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the '_SudoIO' module.

The tests use a local process manager that claims passwordless sudo, but runs the sudo commands
without sudo. This way 'open(su=True)' returns a 'SudoFObj' object on any host.
"""

from __future__ import annotations

import os
import shlex
import shutil
import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager, _ProcessManagerFObjBase, _SudoIO
from pepclibs.helperlibs._ProcessManagerTypes import ProcWaitResultJoinType
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorPermissionDenied,
    ErrorTimeOut,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import Any, Final, NoReturn

_LINES: Final = ("one\n", "two\n", "three")

@pytest.fixture(name="pman")
def get_pman(monkeypatch: pytest.MonkeyPatch) -> Generator[LocalProcessManager.LocalProcessManager,
                                                           None, None]:
    """
    Yield a local process manager that runs the sudo commands without sudo.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The local process manager.
    """

    with LocalProcessManager.LocalProcessManager() as pman:
        run = pman.run

        def _run_nosu(cmd: str, **kwargs: Any) -> Any:
            """
            Check that 'cmd' is meant to run with sudo, and run it without sudo.

            Args:
                cmd: The command to run.
                **kwargs: The 'run()' arguments.

            Returns:
                The value 'run()' returns.
            """

            assert kwargs.get("su") is True, f"Command '{cmd}' runs without 'su=True'"
            kwargs["su"] = False
            return run(cmd, **kwargs)

        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: True)
        monkeypatch.setattr(pman, "run", _run_nosu)
        yield pman

def test_sudo_fobj_attrs(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path):
    """Test the 'SudoFObj' attributes and the methods that follow from the mode."""

    path = tmp_path / "test.txt"
    path.write_text("".join(_LINES))

    with pman.open(path, "r", su=True) as fobj:
        assert isinstance(fobj, _SudoIO.SudoFObj)
        assert isinstance(fobj, _ProcessManagerFObjBase.ProcessManagerFObjBase)
        assert fobj.name == str(path)
        assert fobj.mode == "r"
        assert fobj.readable()
        assert not fobj.writable()
        assert fobj.seekable()
        assert not fobj.closed
    assert fobj.closed

    with pman.openb(path, "ab", su=True) as fobjb:
        assert not fobjb.readable()
        assert fobjb.writable()

def test_sudo_fobj_write(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path):
    """Test writing, appending, and truncating with 'SudoFObj'."""

    path = tmp_path / "test.txt"

    with pman.open(path, "w", su=True) as fobj:
        assert fobj.write("Hello, su!") == 10
        fobj.flush()
    assert path.read_text() == "Hello, su!"

    with pman.open(path, "r+", su=True) as fobj:
        assert fobj.seek(7) == 7
        fobj.write("root!")
        fobj.seek(0)
        assert fobj.read() == "Hello, root!"
        assert fobj.truncate(6) == 6
        assert fobj.tell() == 12
    assert path.read_text() == "Hello,"

    with pman.openb(path, "ab", su=True) as fobjb:
        fobjb.write(b" 'x'")
    with pman.openb(path, "rb", su=True) as fobjb:
        assert fobjb.read() == b"Hello, 'x'"

def test_sudo_fobj_lines(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path):
    """Test reading lines with 'SudoFObj', in text and binary mode."""

    path = tmp_path / "test.txt"
    path.write_text("".join(_LINES))
    lines = list(_LINES)
    blines = [line.encode() for line in lines]

    with pman.open(path, "r", su=True) as fobj:
        assert fobj.readline() == lines[0]
        assert fobj.tell() == len(lines[0])
        assert fobj.readline(2) == lines[1][:2]
        assert fobj.readlines() == [lines[1][2:], lines[2]]
        assert fobj.readline() == ""

        fobj.seek(0)
        assert fobj.readlines(1) == lines[:1]
        assert fobj.readlines(len(lines[1]) + 1) == lines[1:]

    with pman.open(path, "r", su=True) as fobj:
        assert list(fobj) == lines

    with pman.openb(path, "rb", su=True) as fobjb:
        assert fobjb.readline() == blines[0]
        assert fobjb.readlines() == blines[1:]
    with pman.openb(path, "rb", su=True) as fobjb:
        assert list(fobjb) == blines

def test_sudo_fobj_next(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path):
    """Test that 'SudoFObj' iteration keeps the file position up to date."""

    path = tmp_path / "test.txt"
    path.write_text("".join(_LINES))
    lines = list(_LINES)

    with pman.open(path, "r", su=True) as fobj:
        # 'next()' works without a prior 'iter()', like on other file objects.
        assert next(fobj) == lines[0]

        iterator = iter(fobj)
        assert next(iterator) == lines[1]
        assert fobj.tell() == len(lines[0]) + len(lines[1])

        # 'seek()' drops the lines that iteration buffered.
        fobj.seek(0)
        assert next(fobj) == lines[0]
        assert fobj.read() == lines[1] + lines[2]
        with pytest.raises(StopIteration):
            next(fobj)

    with pman.open(path, "r+", su=True) as fobj:
        iterator = iter(fobj)
        assert next(iterator) == lines[0]

        # 'write()' drops the buffered lines, so the next line comes from the updated file.
        fobj.write("TWO\n")
        assert next(iterator) == lines[2]

def test_sudo_fobj_newlines(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path):
    """Test that 'SudoFObj' splits lines only at newline characters, like 'readline()'."""

    path = tmp_path / "test.txt"
    path.write_bytes(b"a\rb\x0bc\n")

    with pman.open(path, "r", su=True) as fobj:
        assert fobj.readlines() == ["a\rb\x0bc\n"]
        fobj.seek(0)
        assert list(fobj) == ["a\rb\x0bc\n"]

def test_sudo_fobj_not_found(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path):
    """Test that 'SudoFObj' raises 'ErrorNotFound' for a missing file."""

    path = tmp_path / "missing.txt"

    with pman.open(path, "r", su=True) as fobj:
        with pytest.raises(ErrorNotFound, match=r"Method 'read\(\)' failed for file"):
            fobj.read()
        with pytest.raises(ErrorNotFound):
            list(fobj)

    with pytest.raises(ErrorNotFound, match=r"Method 'open\(\)' failed for file"):
        pman.open(path / "subdir.txt", "w", su=True)

@pytest.mark.parametrize("shell", ("sh", "dash"))
def test_sudo_fobj_no_space(pman: LocalProcessManager.LocalProcessManager,
                            monkeypatch: pytest.MonkeyPatch, shell: str):
    """
    Test that 'SudoFObj' raises 'ErrorNoSpace' when writing to '/dev/full'. Run the commands with
    'dash' too, because the 'printf' built-in of 'dash' reports every write error as an "I/O
    error". 'dash' is the default shell on some distributions, such as Ubuntu.

    Args:
        pman: The local process manager that runs the sudo commands without sudo.
        monkeypatch: The pytest monkeypatch fixture.
        shell: The shell to run the commands with.
    """

    if not shutil.which(shell):
        pytest.skip(f"The '{shell}' shell is not available")

    run = pman.run

    def _run_shell(cmd: str, **kwargs: Any) -> Any:
        """
        Run 'cmd' with 'shell'.

        Args:
            cmd: The command to run.
            **kwargs: The 'run()' arguments.

        Returns:
            The value 'run()' returns.
        """

        return run(f"{shell} -c {shlex.quote(cmd)}", **kwargs)

    monkeypatch.setattr(pman, "run", _run_shell)

    match = "No space left on device"
    for mode in ("a", "r+"):
        with pman.open("/dev/full", mode, su=True) as fobj, \
             pytest.raises(ErrorNoSpace, match=match):
            fobj.write("data")

def test_sudo_fobj_write_device(pman: LocalProcessManager.LocalProcessManager):
    """
    Test that 'SudoFObj' writes to a device that never ends in a non-append mode, without reading
    it first.
    """

    with pman.open("/dev/zero", "r+", su=True) as fobj:
        assert fobj.write("data") == 4

def test_sudo_fobj_permission_denied(pman: LocalProcessManager.LocalProcessManager,
                                     tmp_path: Path):
    """Test that 'SudoFObj' raises 'ErrorPermissionDenied' for a file without access."""

    if os.geteuid() == 0:
        pytest.skip("The superuser can access files without permissions")

    path = tmp_path / "test.txt"
    path.write_text("".join(_LINES))
    path.chmod(0)

    with pman.open(path, "r", su=True) as fobj, pytest.raises(ErrorPermissionDenied):
        fobj.readline()

    match = r"Method 'write\(\)' failed for file"
    with pman.open(path, "a", su=True) as fobj, pytest.raises(ErrorPermissionDenied, match=match):
        fobj.write("four\n")

def test_sudo_fobj_vanished(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path,
                            monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'SudoFObj' raises 'ErrorNotFound' when a command fails and the file no longer exists.
    """

    path = tmp_path / "test.txt"
    path.write_text("".join(_LINES))
    run = pman.run

    def _run_cat_fails(cmd: str, **kwargs: Any) -> Any:
        """
        Fail 'cat' commands with an error message that does not say why, run other commands.

        Args:
            cmd: The command to run.
            **kwargs: The 'run()' arguments.

        Returns:
            The value 'run()' returns.
        """

        if cmd.startswith("cat "):
            return ProcWaitResultJoinType("", "cat: Odd failure\n", 1)
        return run(cmd, **kwargs)

    monkeypatch.setattr(pman, "run", _run_cat_fails)

    with pman.open(path, "r", su=True) as fobj:
        with pytest.raises(Error, match="Odd failure") as excinfo:
            fobj.read()
        assert not isinstance(excinfo.value, ErrorNotFound)

        path.unlink()
        with pytest.raises(ErrorNotFound, match="Odd failure"):
            fobj.read()

    # A dangling symlink exists, like for 'lstat()'.
    path.symlink_to(tmp_path / "nowhere")
    with pman.open(path, "r", su=True) as fobj, pytest.raises(Error) as excinfo:
        fobj.read()
    assert not isinstance(excinfo.value, ErrorNotFound)

def test_sudo_fobj_canned_errors(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path,
                                 monkeypatch: pytest.MonkeyPatch):
    """Test the 'SudoFObj' error classes for canned command failures of an existing file."""

    path = tmp_path / "permission denied"
    path.write_text("".join(_LINES))
    run = pman.run
    canned: dict[str, ProcWaitResultJoinType | Error] = {}

    def _run_canned(cmd: str, **kwargs: Any) -> Any:
        """
        Return or raise the canned result for the first word of 'cmd', or run 'cmd'.

        Args:
            cmd: The command to run.
            **kwargs: The 'run()' arguments.

        Returns:
            The canned result or the value 'run()' returns.

        Raises:
            Error: The canned error.
        """

        result = canned.get(cmd.split()[0])
        if isinstance(result, Error):
            raise result
        if result is not None:
            return result
        return run(cmd, **kwargs)

    monkeypatch.setattr(pman, "run", _run_canned)

    # The path in the standard error does not make the error look like "permission denied".
    canned["cat"] = ProcWaitResultJoinType("", f"cat: {path}: Odd failure\n", 1)
    with pman.open(path, "r", su=True) as fobj, pytest.raises(Error) as excinfo:
        fobj.read()
    assert not isinstance(excinfo.value, (ErrorPermissionDenied, ErrorNotFound))

    # A failing existence check does not make the file look gone.
    canned["test"] = Error("The check failed")
    with pman.open(path, "r", su=True) as fobj, pytest.raises(Error) as excinfo:
        fobj.readlines()
    assert not isinstance(excinfo.value, ErrorNotFound)

    # When 'sudo' fails, every command exits with 1, and the file does not look gone.
    sudo_failure = ProcWaitResultJoinType("", "sudo: a password is required\n", 1)
    canned["cat"] = canned["test"] = sudo_failure
    with pman.open(path, "r", su=True) as fobj, pytest.raises(Error) as excinfo:
        list(fobj)
    assert not isinstance(excinfo.value, ErrorNotFound)

    canned["cat"] = ProcWaitResultJoinType("", "cat: Operation not permitted\n", 1)
    match = r"Method 'truncate\(\)' failed for file"
    with pman.open(path, "r+", su=True) as fobj, pytest.raises(ErrorPermissionDenied, match=match):
        fobj.truncate(1)

def test_sudo_fobj_locale(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path,
                          monkeypatch: pytest.MonkeyPatch):
    """Test that 'SudoFObj' runs the commands that may fail in the C locale."""

    path = tmp_path / "test.txt"
    run = pman.run
    envs: dict[str, Any] = {}

    def _run_record_env(cmd: str, **kwargs: Any) -> Any:
        """
        Record the 'env' argument value for the first word of 'cmd', and run 'cmd'.

        Args:
            cmd: The command to run.
            **kwargs: The 'run()' arguments.

        Returns:
            The value 'run()' returns.
        """

        envs[cmd.split()[0]] = kwargs.get("env")
        return run(cmd, **kwargs)

    monkeypatch.setattr(pman, "run", _run_record_env)

    with pman.open(path, "w+", su=True) as fobj:
        fobj.write("data")
        fobj.flush()
        fobj.seek(0)
        assert fobj.read() == "data"

    assert envs["printf"] == {"LC_ALL": "C"}
    assert envs["cat"] == {"LC_ALL": "C"}

def test_sudo_fobj_timeout(pman: LocalProcessManager.LocalProcessManager, tmp_path: Path,
                           monkeypatch: pytest.MonkeyPatch):
    """Test that 'SudoFObj' passes the process manager errors, such as timeouts, through."""

    def _run_timeout(cmd: str, **kwargs: Any) -> NoReturn:
        """
        Raise 'ErrorTimeOut' instead of running 'cmd'.

        Args:
            cmd: The command to run.
            **kwargs: The 'run()' arguments.

        Raises:
            ErrorTimeOut: Always.
        """

        raise ErrorTimeOut(f"Command '{cmd}' with arguments {kwargs} timed out")

    monkeypatch.setattr(pman, "run", _run_timeout)

    with pman.open(tmp_path / "test.txt", "r", su=True) as fobj, pytest.raises(ErrorTimeOut):
        fobj.read()
