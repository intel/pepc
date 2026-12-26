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
