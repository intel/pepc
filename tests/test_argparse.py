# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'ArgParse' module."""

from __future__ import annotations

import argparse
import typing

import pytest

from pepclibs.helperlibs import ArgParse

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_NAMES: Final = ("sw0", "sw1", "sw10", "pdu0")

# The typed list and the expected completions of the '_NAMES' names.
_CASES: Final = (
    ("", ("sw0", "sw1", "sw10", "pdu0")),
    ("sw1", ("sw1", "sw10")),
    ("sw0,", ("sw0,sw1", "sw0,sw10", "sw0,pdu0")),
    ("sw0,sw", ("sw0,sw1", "sw0,sw10")),
    ("sw0,sw1,s", ("sw0,sw1,sw10", "sw0,sw1,sw10,")),
    ("sw0,sw1,sw", ("sw0,sw1,sw10", "sw0,sw1,sw10,")),
    ("sw10,sw", ("sw10,sw0", "sw10,sw1")),
    ("pdu", ("pdu0", "pdu0,")),
    ("x", ()),
    ("0", ()),
    ("sw0,x", ()),
    ("sw0, s", ("sw0, sw1", "sw0, sw10")),
    (" sw0 ,sw", (" sw0 ,sw1", " sw0 ,sw10")),
    ("sw0, p", ("sw0, pdu0", "sw0, pdu0,")),
    (" sw0 ,p", (" sw0 ,pdu0", " sw0 ,pdu0,")),
)

@pytest.mark.parametrize("prefix, expected", _CASES)
def test_complete_list(prefix: str, expected: tuple[str, ...]):
    """
    Test that 'complete_list()' completes the last name of a list and skips the names that the
    list already has.

    Args:
        prefix: The list typed so far.
        expected: The expected completions.
    """

    completions = tuple(ArgParse.complete_list(prefix, _NAMES))
    assert completions == expected, f"Bad completions of '{prefix}': {completions}"

@pytest.mark.parametrize("name", ("host:", "key=", "dir/"))
def test_complete_list_continuation(name: str):
    """
    Test that 'complete_list()' does not double a single match that ends with a character after
    which argcomplete does not append a space.

    Args:
        name: The only name to complete.
    """

    completions = tuple(ArgParse.complete_list("a,", (name,)))
    assert completions == (f"a,{name}",), f"Bad completions of 'a,': {completions}"

_DEFCONFIGS: Final = ("reasonable_defconfig", "tdx_guest_defconfig")
_PATHS: Final = ("rfile", "rdir/", "tdx_guest_defconfig")

# The typed list and the expected completions of the '_DEFCONFIGS' names and the '_PATHS' paths.
_COMPLETER_CASES: Final = (
    ("old,r", ("old,reasonable_defconfig", "old,rfile", "old,rdir/")),
    ("t", ("tdx_guest_defconfig", "tdx_guest_defconfig,")),
    ("old,rf", ("old,rfile", "old,rfile,")),
    ("old,rd", ("old,rdir/",)),
    ("old, rf", ("old, rfile", "old, rfile,")),
    ("reasonable_defconfig,r", ("reasonable_defconfig,rfile", "reasonable_defconfig,rdir/")),
    ("rfile,rf", ("rfile,rfile", "rfile,rfile,")),
    ("old,x", ()),
    ("old,tdx", ("old,tdx_guest_defconfig", "old,tdx_guest_defconfig,")),
)

def _complete_paths(last: str) -> tuple[str, ...]:
    """
    Return the '_PATHS' paths that start with 'last', like a file completer would.

    Args:
        last: The last, partly typed list element.

    Returns:
        The matching paths.
    """

    return tuple(path for path in _PATHS if path.startswith(last))

@pytest.mark.parametrize("prefix, expected", _COMPLETER_CASES)
def test_complete_list_with_completer(prefix: str, expected: tuple[str, ...]):
    """
    Test that 'complete_list()' completes the last element of a list with both the names and the
    'completer' results, and doubles a single match with a trailing comma unless it ends with '/'.

    Args:
        prefix: The list typed so far.
        expected: The expected completions.
    """

    completions = tuple(ArgParse.complete_list(prefix, _DEFCONFIGS, completer=_complete_paths))
    assert completions == expected, f"Bad completions of '{prefix}': {completions}"

def test_list_completer_with_completer():
    """
    Test that a 'ListCompleter' object passes the last list element and the other 'argcomplete'
    arguments to its completer.
    """

    calls: list[dict[str, str]] = []

    def complete_paths(**kwargs: str) -> tuple[str, ...]:
        """Record the arguments and return the '_PATHS' paths that start with the prefix."""

        calls.append(kwargs)
        return _complete_paths(kwargs["prefix"])

    completer = ArgParse.ListCompleter(_DEFCONFIGS, completer=complete_paths)
    completions = tuple(completer(prefix="old,rd", action="action", parser="parser"))

    assert completions == ("old,rdir/",), f"Bad completions of 'old,rd': {completions}"
    assert calls == [{"prefix": "rd", "action": "action", "parser": "parser"}], \
           f"Bad completer arguments: {calls}"

def test_add_options_completer_object():
    """
    Test that an option with a 'ListCompleter' object completes the list when called the way
    'argcomplete' calls completers.
    """

    pytest.importorskip("argcomplete")

    opt: ArgParse.ArgTypedDict = {"short": None, "long": "--names",
                                  "argcomplete": ArgParse.ListCompleter(iter(_NAMES)),
                                  "kwargs": {}}
    parser = argparse.ArgumentParser()
    ArgParse.add_options(parser, (opt,))

    action = parser._option_string_actions["--names"] # pylint: disable=protected-access
    completer = getattr(action, "completer")  # noqa: B009

    # Call the completer twice to check that it does not exhaust the 'names' iterator.
    for _ in range(2):
        completions = tuple(completer(prefix="sw0,s", action=action, parser=parser,
                                      parsed_args=argparse.Namespace()))
        assert completions == ("sw0,sw1", "sw0,sw10"), \
               f"Bad completions of 'sw0,s': {completions}"

@pytest.mark.parametrize("name", ("FilesCompleter", "DirectoriesCompleter"))
def test_add_options_completer_name(name: str, tmp_path: Path):
    """
    Test that an option with an 'argcomplete.completers' class name completes paths when called the
    way 'argcomplete' calls completers.

    Args:
        name: The 'argcomplete.completers' class name.
        tmp_path: A temporary directory for the path to complete.
    """

    pytest.importorskip("argcomplete")

    subdir = tmp_path / "subdir"
    subdir.mkdir()

    opt: ArgParse.ArgTypedDict = {"short": None, "long": "--path", "argcomplete": name,
                                  "kwargs": {}}
    parser = argparse.ArgumentParser()
    ArgParse.add_options(parser, (opt,))

    action = parser._option_string_actions["--path"] # pylint: disable=protected-access
    completer = getattr(action, "completer")  # noqa: B009
    prefix = f"{tmp_path}/s"
    completions = tuple(completer(prefix=prefix, action=action, parser=parser,
                                  parsed_args=argparse.Namespace()))

    assert f"{subdir}/" in completions, f"Bad completions of '{prefix}': {completions}"
