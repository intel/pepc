#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test that the tool entry points enable Tab completion through the argcomplete global hook."""

from __future__ import annotations

import re
import typing
from pathlib import Path

import pytest

from tests import _TestCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Final

# The argcomplete global hook completes a Python program only if this marker is in its first
# 1024 bytes. For a pip-generated wrapper, the hook checks the entry-point module instead.
_MARKER: Final = b"PYTHON_ARGCOMPLETE_OK"
_MARKER_LIMIT: Final = 1024

_PRJ_PATH: Final = _TestCommon.get_prj_src_path()

def _iter_script_paths() -> Generator[Path, None, None]:
    """
    Yield the paths of the Python scripts in the project checkout.

    Yields:
        The path of the 'pepc' script, then the paths of the Python scripts in the 'tools'
        directory.
    """

    yield _PRJ_PATH / "pepc"

    for path in sorted((_PRJ_PATH / "tools").iterdir()):
        if not path.is_file():
            continue

        with path.open("rb") as fobj:
            shebang = fobj.readline()
        if shebang.startswith(b"#!") and b"python" in shebang:
            yield path

def _iter_entry_point_paths() -> Generator[Path, None, None]:
    """
    Yield the paths of the entry-point modules in the '[project.scripts]' section of
    'pyproject.toml'.

    Yields:
        The path of each entry-point module.
    """

    # For example, 'pepc = "pepctools._Pepc:main"' gives the module name 'pepctools._Pepc'.
    regex = re.compile(r'^\S+\s*=\s*"([\w.]+):\w+"$')

    in_scripts = False
    for line in (_PRJ_PATH / "pyproject.toml").read_text().splitlines():
        line = line.strip()
        if line.startswith("["):
            in_scripts = line == "[project.scripts]"
            continue

        if not in_scripts or not line or line.startswith("#"):
            continue

        match = regex.match(line)
        assert match, f"Cannot parse the '[project.scripts]' line '{line}' in 'pyproject.toml'"

        # Build the path from the checkout, not from 'sys.path', which may find an installed copy.
        path = _PRJ_PATH / (match.group(1).replace(".", "/") + ".py")
        assert path.is_file(), f"Entry-point module '{match.group(1)}' not found at '{path}'"
        yield path

_PATHS: Final = (*_iter_script_paths(), *_iter_entry_point_paths())

def test_paths_found():
    """Test that the scripts and the entry-point modules to check are found."""

    names = {path.name for path in _PATHS}
    assert "pepc" in names, f"The 'pepc' script is not among the checked files: {sorted(names)}"
    assert "_Pepc.py" in names, \
           f"The '_Pepc.py' entry-point module is not among the checked files: {sorted(names)}"
    assert "make-a-release" in names, \
           f"The 'tools' scripts are not among the checked files: {sorted(names)}"

@pytest.mark.parametrize("path", _PATHS, ids=lambda path: path.name)
def test_argcomplete_marker(path: Path):
    """
    Test that a tool entry point has the argcomplete marker in its first 1024 bytes.

    Args:
        path: Path to the script or entry-point module to check.
    """

    with path.open("rb") as fobj:
        head = fobj.read(_MARKER_LIMIT)

    assert _MARKER in head, \
           f"'{path}' has no '{_MARKER.decode()}' marker in its first {_MARKER_LIMIT} bytes, " \
           f"so the argcomplete global hook does not complete it"
