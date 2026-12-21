# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'OSRelease' module. The tests create 'os-release' files in a temporary system root
directory and do not need a host.
"""

from __future__ import annotations

import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager, OSRelease
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

def _write_os_release(sysroot: Path, relpath: str, text: str):
    """
    Create an 'os-release' file in a system root directory.

    Args:
        sysroot: The system root directory.
        relpath: Path of the 'os-release' file relative to 'sysroot', such as 'etc/os-release'.
        text: The contents of the 'os-release' file.
    """

    path = sysroot / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)

def test_read_os_release(tmp_path: Path):
    """Test that 'read_os_release()' parses quoted and unquoted values, comments and blank lines."""

    lines = ("# A comment.\n",
             "\n",
             'NAME="Fedora Linux"\n',
             "  \n",
             "ID=fedora\n",
             "VERSION_ID=44\n",
             "  # An indented comment.\n",
             'PRETTY_NAME="Fedora Linux 44 (Server Edition)"\n')
    _write_os_release(tmp_path, "usr/lib/os-release", "".join(lines))

    expected = {"NAME": "Fedora Linux", "ID": "fedora", "VERSION_ID": "44",
                "PRETTY_NAME": "Fedora Linux 44 (Server Edition)"}

    with LocalProcessManager.LocalProcessManager() as pman:
        osinfo = OSRelease.read_os_release(pman, sysroot=tmp_path)

    assert osinfo == expected, f"Bad OS information:\nexpected {expected}\ngot {osinfo}"

# The 'os-release' values as written, as expected after parsing, and whether parsing them logs a
# warning.
_VALUES: Final = (
    ('"Fedora Linux"', "Fedora Linux", False),
    ("'Fedora Linux'", "Fedora Linux", False),
    ("fedora", "fedora", False),
    ("", "", False),
    ('""', "", False),
    ('"A \\"b\\" \\$c \\\\ \\`d\\`"', 'A "b" $c \\ `d`', False),
    ("'A \\b'", "A \\b", False),
    ('"A\\nb"', "A\\nb", False),
    ("a\\;b", "a;b", False),
    ("a=b", "a=b", False),
    ("a#b", "a#b", False),
    ('"Fedora', '"Fedora', True),
    ("Fedora Linux", "Fedora Linux", True),
    ('"a"b', '"a"b', True),
    ("a\\", "a\\", True),
)

@pytest.mark.parametrize(("value", "expected", "warns"), _VALUES)
def test_read_os_release_quoting(tmp_path: Path, caplog: pytest.LogCaptureFixture, value: str,
                                 expected: str, warns: bool):
    """
    Test that 'read_os_release()' removes shell quotes and backslash escapes from values, and keeps
    an invalid value as written with a warning.

    Args:
        tmp_path: A temporary directory for the system root.
        caplog: The pytest log capture fixture.
        value: The value as written in the 'os-release' file.
        expected: The expected value after parsing.
        warns: Whether parsing 'value' logs a warning.
    """

    _write_os_release(tmp_path, "etc/os-release", f"NAME={value}\n")

    with LocalProcessManager.LocalProcessManager() as pman:
        osinfo = OSRelease.read_os_release(pman, sysroot=tmp_path)

    assert osinfo == {"NAME": expected}, \
           f"Bad OS information for value {value!r}:\nexpected {expected!r}\ngot {osinfo}"

    warned = "Unexpected value" in caplog.text
    assert warned == warns, f"Bad warning for value {value!r}: expected {warns}, got {warned}"

def test_read_os_release_precedence(tmp_path: Path):
    """Test that 'read_os_release()' prefers '/etc/os-release' over '/usr/lib/os-release'."""

    _write_os_release(tmp_path, "etc/os-release", "ID=fedora\nVERSION_ID=44\n")
    _write_os_release(tmp_path, "usr/lib/os-release", "NAME=CentOS\nID=centos\nVERSION_ID=9\n")

    expected = {"ID": "fedora", "VERSION_ID": "44"}

    with LocalProcessManager.LocalProcessManager() as pman:
        osinfo = OSRelease.read_os_release(pman, sysroot=tmp_path)

    assert osinfo == expected, f"Bad OS information:\nexpected {expected}\ngot {osinfo}"

def test_read_os_release_fallback(tmp_path: Path):
    """Test that 'read_os_release()' reads '/usr/lib/os-release' if '/etc/os-release' is missing."""

    _write_os_release(tmp_path, "usr/lib/os-release", "ID=ubuntu\nVERSION_ID=\"24.04\"\n")

    expected = {"ID": "ubuntu", "VERSION_ID": "24.04"}

    with LocalProcessManager.LocalProcessManager() as pman:
        osinfo = OSRelease.read_os_release(pman, sysroot=str(tmp_path))

    assert osinfo == expected, f"Bad OS information:\nexpected {expected}\ngot {osinfo}"

def test_read_os_release_no_data(tmp_path: Path):
    """
    Test that 'read_os_release()' returns an empty dictionary and ignores '/usr/lib/os-release' if
    '/etc/os-release' has only comments.
    """

    _write_os_release(tmp_path, "etc/os-release", "# A comment.\n\n")
    _write_os_release(tmp_path, "usr/lib/os-release", "ID=debian\nVERSION_ID=13\n")

    with LocalProcessManager.LocalProcessManager() as pman:
        osinfo = OSRelease.read_os_release(pman, sysroot=tmp_path)

    assert not osinfo, f"Bad OS information:\nexpected an empty dictionary\ngot {osinfo}"

def test_read_os_release_unreadable(tmp_path: Path):
    """
    Test that 'read_os_release()' raises an error and ignores '/usr/lib/os-release' if
    '/etc/os-release' cannot be read.
    """

    # A directory cannot be opened as a file, even by the superuser.
    (tmp_path / "etc" / "os-release").mkdir(parents=True)
    _write_os_release(tmp_path, "usr/lib/os-release", "ID=debian\nVERSION_ID=13\n")

    with LocalProcessManager.LocalProcessManager() as pman, \
         pytest.raises(Error, match="etc/os-release"):
        OSRelease.read_os_release(pman, sysroot=tmp_path)

def test_read_os_release_not_found(tmp_path: Path):
    """Test that 'read_os_release()' raises 'ErrorNotFound' if no 'os-release' file exists."""

    with LocalProcessManager.LocalProcessManager() as pman, \
         pytest.raises(ErrorNotFound, match="Cannot discover OS information"):
        OSRelease.read_os_release(pman, sysroot=tmp_path)
