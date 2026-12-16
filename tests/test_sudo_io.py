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

import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager, _ProcessManagerFObjBase, _SudoIO

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import Any, Final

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
        run_verify = pman.run_verify

        def _run_verify_nosu(cmd: str, **kwargs: Any) -> Any:
            """
            Run 'cmd' without sudo.

            Args:
                cmd: The command to run.
                **kwargs: The 'run_verify()' arguments.

            Returns:
                The value 'run_verify()' returns.
            """

            kwargs["su"] = False
            return run_verify(cmd, **kwargs)

        monkeypatch.setattr(pman, "is_superuser", lambda: False)
        monkeypatch.setattr(pman, "has_passwdless_sudo", lambda: True)
        monkeypatch.setattr(pman, "run_verify", _run_verify_nosu)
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
