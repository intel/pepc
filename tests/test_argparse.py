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
