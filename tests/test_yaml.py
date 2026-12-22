# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the YAML module."""

from __future__ import annotations

import io
import re
import typing
from pathlib import Path

import pytest
import yaml

from pepclibs.helperlibs import YAML
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound

if typing.TYPE_CHECKING:
    from typing import IO, Any

def _assert(fobj: IO[str], expected: str):
    """
    Verify that the contents of the given file object match the expected string.

    Args:
        fobj: The file object to check.
        expected: The expected string content to compare against.
    """

    fobj.seek(0)
    assert fobj.read().strip() == expected.strip()

def test_yaml_dump(tmp_path: Path):
    """
    Test the YAML dump function.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    yaml_dict: dict[str, Any] = {"key": "value"}
    fobj: IO[str] = io.StringIO()
    YAML.dump(yaml_dict, fobj)
    _assert(fobj, "key: value")

    # Test dumping to a file defined by a path.
    with (tmp_path / "test.yaml").open("w+", encoding="utf-8") as fobj:
        YAML.dump(yaml_dict, fobj)
        _assert(fobj, "key: value")

    # Test additional options for dumping.
    yaml_dict = {"key": 1.238, "key2": None}

    fobj = io.StringIO()
    YAML.dump(yaml_dict, fobj)
    _assert(fobj, "key: 1.238\nkey2:")

    fobj = io.StringIO()
    YAML.dump(yaml_dict, fobj, skip_none=True)
    _assert(fobj, "key: 1.238")

    fobj = io.StringIO()
    YAML.dump(yaml_dict, fobj, float_format="%2.2f", skip_none=True)
    _assert(fobj, "key: 1.24")

def test_yaml_dump_formats_do_not_leak():
    """
    Test that the number formats of a YAML dump call do not affect later calls or the global
    'yaml.Dumper'.
    """

    yaml_dict: dict[str, Any] = {"float": 1.238, "int": 10, "none": None}

    fobj = io.StringIO()
    YAML.dump(yaml_dict, fobj, float_format="%.1f", int_format="%#x")
    _assert(fobj, "float: 1.2\nint: 0xa\nnone:")

    fobj = io.StringIO()
    YAML.dump(yaml_dict, fobj)
    _assert(fobj, "float: 1.238\nint: 10\nnone:")

    assert yaml.dump(yaml_dict, sort_keys=False).strip() == "float: 1.238\nint: 10\nnone: null"

def test_yaml_load(tmp_path: Path):
    """
    Test the YAML load function with and without a custom render function.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    yaml_str = """cm:
    sut1:
        type: qemu
        cpus: 5
        image: !path "/tmp/image"
"""

    fobj: IO[str] = io.StringIO(yaml_str)
    yaml_dict = YAML.load(Path("/tmp/fake/path"), fobj=fobj)
    assert yaml_dict == {
        "cm": {
            "sut1": {
                "type": "qemu",
                "cpus": 5,
                "image": Path("/tmp/image"),
            }
        }
    }

    def _render_func(path: Path, fobj: IO[str], *_: Any) -> tuple[Path, IO[str]]:
        """
        A dummy YAML file render function. Add a marker to the contents.

        Args:
            path: The path to the YAML file to render.
            fobj: The file object to read the contents from.
            *_: Additional arguments (unused).

        Returns:
            A tuple containing the path to the rendered version of the YAML file and a file object
            that can be used for reading the rendered contents.
        """

        contents: str = fobj.read()
        contents += "rendered: true"
        return path, io.StringIO(contents)

    path = tmp_path / "test.yaml"
    with path.open("w+", encoding="utf-8") as fobj:
        fobj.write(yaml_str)

    render: YAML.RenderTypedDict = {
        "func": _render_func,
        "args": []
    }

    yaml_dict = YAML.load(path, render=render)
    assert yaml_dict == {
        "cm": {
            "sut1": {
                "type": "qemu",
                "cpus": 5,
                "image": Path("/tmp/image"),
            }
        },
        "rendered": True
    }

def test_yaml_load_include(tmp_path: Path):
    """
    Test the YAML load function for YAML files that contain 'include' directives.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    yaml_str1 = f"""cm:
    sut1:
        type: qemu
        misc: "descr"
        cpus: 2
include: "file2.yaml"
include: "{tmp_path}/file3.yaml"
"""

    yaml_str2 = """cm:
    sut1:
        type: container
        misc: ["descr1", "descr2"]
    sut2:
        type: qemu"""

    yaml_str3 = """cm:
    sut1:
        type: "baremetal"
        misc: false
    sut2:
        cpus: 4"""

    with (tmp_path / "file1.yaml").open("w+", encoding="utf-8") as fobj1, \
         (tmp_path / "file2.yaml").open("w+", encoding="utf-8") as fobj2, \
         (tmp_path / "file3.yaml").open("w+", encoding="utf-8") as fobj3:
        fobj1.write(yaml_str1)
        fobj2.write(yaml_str2)
        fobj3.write(yaml_str3)

    yaml_dict = YAML.load(tmp_path / "file1.yaml")
    assert yaml_dict == {
        "cm": {
            "sut1": {
                "type": "baremetal",
                "misc": False,
                "cpus": 2,
            },
            "sut2": {
                "type": "qemu",
                "cpus": 4,
            }
        },
    }

def test_yaml_load_nested_include(tmp_path: Path):
    """
    Test that an included YAML file resolves its own relative 'include' paths and is named in
    error messages.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    subdir = tmp_path / "sub"
    subdir.mkdir()
    (tmp_path / "file1.yaml").write_text("a: 1\ninclude: sub/file2.yaml\n", encoding="utf-8")
    (subdir / "file2.yaml").write_text("b: 2\ninclude: file3.yaml\n", encoding="utf-8")
    (subdir / "file3.yaml").write_text("c: 3\n", encoding="utf-8")

    yaml_dict = YAML.load(tmp_path / "file1.yaml")
    assert yaml_dict == {"a": 1, "b": 2, "c": 3}

    (subdir / "file3.yaml").write_text("c: 3\nc: 4\n", encoding="utf-8")
    with pytest.raises(Error, match=r"Failed to parse YAML file .*/sub/file3\.yaml"):
        YAML.load(tmp_path / "file1.yaml")

def test_yaml_load_include_twice(tmp_path: Path):
    """
    Test that a YAML file may be included more than once, but not by itself.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    (tmp_path / "file1.yaml").write_text("include: file2.yaml\ninclude: file3.yaml\n",
                                         encoding="utf-8")
    (tmp_path / "file2.yaml").write_text("b: 2\ninclude: file4.yaml\n", encoding="utf-8")
    (tmp_path / "file3.yaml").write_text("c: 3\ninclude: file4.yaml\n", encoding="utf-8")
    (tmp_path / "file4.yaml").write_text("d: 4\n", encoding="utf-8")

    yaml_dict = YAML.load(tmp_path / "file1.yaml")
    assert yaml_dict == {"b": 2, "c": 3, "d": 4}

    (tmp_path / "file4.yaml").write_text("include: file2.yaml\n", encoding="utf-8")
    with pytest.raises(Error, match="Circular dependency found"):
        YAML.load(tmp_path / "file1.yaml")

def test_yaml_load_symlink_loop(tmp_path: Path):
    """
    Test that loading a symlink loop, directly or through an 'include' statement, raises 'Error'.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    loop = tmp_path / "loop.yaml"
    loop.symlink_to(loop)
    (tmp_path / "file1.yaml").write_text("include: loop.yaml\n", encoding="utf-8")

    for path in (loop, tmp_path / "file1.yaml"):
        with pytest.raises(Error, match="Failed to open") as excinfo:
            YAML.load(path)
        assert not isinstance(excinfo.value, ErrorNotFound)

def test_yaml_load_not_found(tmp_path: Path):
    """
    Test that loading a missing YAML file, directly or through an 'include' statement, raises
    'ErrorNotFound' naming the missing file.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    missing = tmp_path / "missing.yaml"
    (tmp_path / "file1.yaml").write_text("include: missing.yaml\n", encoding="utf-8")
    (tmp_path / "file2.yaml").write_text("include: file1.yaml\n", encoding="utf-8")

    for path in (missing, tmp_path / "file1.yaml", tmp_path / "file2.yaml"):
        with pytest.raises(ErrorNotFound, match=f"Failed to open .*'{re.escape(str(missing))}'"):
            YAML.load(path)

def test_yaml_load_render_error(tmp_path: Path):
    """
    Test that an exception raised by the render function for the top level or an included YAML
    file propagates unchanged, and is not reported as a failure to open the YAML file.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    def _render_func(path: Path, fobj: IO[str], bad_name: str) -> tuple[Path, IO[str]]:
        """
        A dummy YAML file render function that fails to find the template of one YAML file.

        Args:
            path: The path to the YAML file to render.
            fobj: The file object to read the contents from.
            bad_name: The name of the YAML file to fail for.

        Returns:
            A tuple of 'path' and 'fobj'.
        """

        if path.name == bad_name:
            raise FileNotFoundError(f"Template for '{path}' not found")
        return path, fobj

    (tmp_path / "file1.yaml").write_text("include: file2.yaml\n", encoding="utf-8")
    (tmp_path / "file2.yaml").write_text("a: 1\n", encoding="utf-8")

    for bad_name in ("file1.yaml", "file2.yaml"):
        render: YAML.RenderTypedDict = {"func": _render_func, "args": (bad_name,)}
        with pytest.raises(FileNotFoundError, match=f"Template for '.*/{bad_name}' not found"):
            YAML.load(tmp_path / "file1.yaml", render=render)

def _check_load_error(yaml_str: str, pattern: str):
    """
    Verify that loading a YAML string fails with an error message matching a pattern.

    Args:
        yaml_str: The YAML contents to load.
        pattern: The regular expression the error message must match.
    """

    fobj = io.StringIO(yaml_str)
    with pytest.raises(Error, match=pattern):
        YAML.load(Path("/tmp/fake/dup.yaml"), fobj=fobj)

def test_yaml_load_duplicate_keys(tmp_path: Path):
    """
    Test that the YAML load function rejects duplicate keys, except for 'include' keys.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    _check_load_error("a: 1\nb: 2\na: 3\n",
                      r"(?s)/tmp/fake/dup\.yaml.*Duplicate key 'a' at line 3, first defined at "
                      r"line 1")
    _check_load_error("a: 1\nb:\n  c: 2\n  c: 3\n",
                      r"(?s)/tmp/fake/dup\.yaml.*Duplicate key 'c' at line 4, first defined at "
                      r"line 3")
    _check_load_error("1: a\ntrue: b\n",
                      r"(?s)Duplicate key 'true' at line 2, equal to key '1' at line 1")

    (tmp_path / "file2.yaml").write_text("b: 2\n", encoding="utf-8")
    (tmp_path / "file3.yaml").write_text("c: 3\n", encoding="utf-8")
    (tmp_path / "file1.yaml").write_text("a: 1\ninclude: file2.yaml\ninclude: file3.yaml\n",
                                         encoding="utf-8")

    yaml_dict = YAML.load(tmp_path / "file1.yaml")
    assert yaml_dict == {"a": 1, "b": 2, "c": 3}

def test_yaml_load_include_not_top_level():
    """Test that the YAML load function rejects 'include' statements below the top level."""

    pattern = r"(?s)Bad 'include' statement under key 'a/b' in YAML file '/tmp/fake/dup\.yaml'"
    _check_load_error("a:\n  b:\n    include: foo.yaml\n", pattern)

    pattern = r"(?s)Bad 'include' statement under key 'a/1' in YAML file"
    _check_load_error("a:\n  - x\n  - include: foo.yaml\n", pattern)

    # A list that contains itself through an alias must not cause infinite recursion.
    fobj = io.StringIO("a: &x\n  - *x\n")
    yaml_dict = YAML.load(Path("/tmp/fake/alias.yaml"), fobj=fobj)
    assert yaml_dict["a"][0] is yaml_dict["a"]

def test_yaml_load_merge_key():
    """Test that the YAML load function supports merge keys ('<<')."""

    yaml_str = """base1: &b1 {x: 1, y: 1}
base2: &b2 {x: 2, y: 2, z: 2}
single:
  <<: *b1
  y: 3
multi:
  <<: [*b1, *b2]
nested: &n
  <<: *b1
  x: 4
alias: *n
"""

    fobj = io.StringIO(yaml_str)
    yaml_dict = YAML.load(Path("/tmp/fake/merge.yaml"), fobj=fobj)
    assert yaml_dict["single"] == {"x": 1, "y": 3}
    assert yaml_dict["multi"] == {"x": 1, "y": 1, "z": 2}
    assert yaml_dict["nested"] == {"x": 4, "y": 1}
    assert yaml_dict["alias"] == {"x": 4, "y": 1}

    _check_load_error("b: &b {x: 1}\nd:\n  <<: *b\n  <<: *b\n",
                      r"(?s)Duplicate key '<<' at line 4, first defined at line 3")
    _check_load_error("d:\n  <<: 1\n",
                      r"(?s)Bad merge key value at line 2: Expected a mapping or a list of "
                      r"mappings")

def test_yaml_load_global_loader():
    """Test that the YAML load function does not change the global 'yaml.SafeLoader'."""

    fobj = io.StringIO("a: 1\n")
    YAML.load(Path("/tmp/fake/global.yaml"), fobj=fobj)

    assert yaml.safe_load("a: 1\na: 2\ninclude: x\n") == {"a": 2, "include": "x"}

def test_yaml_load_include_position(tmp_path: Path):
    """
    Test that the result of loading a YAML file does not depend on the position of the 'include'
    statement in the file.

    Args:
        tmp_path: A temporary directory path for testing (provided by the pytest framework).
    """

    (tmp_path / "included.yaml").write_text("key:\n  x: 1\n  y: 1\n", encoding="utf-8")
    (tmp_path / "first.yaml").write_text("include: included.yaml\nkey:\n  x: 2\n  z: 2\n",
                                         encoding="utf-8")
    (tmp_path / "last.yaml").write_text("key:\n  x: 2\n  z: 2\ninclude: included.yaml\n",
                                        encoding="utf-8")

    expected = {"key": {"x": 1, "y": 1, "z": 2}}
    for fname in ("first.yaml", "last.yaml"):
        yaml_dict = YAML.load(tmp_path / fname)
        assert yaml_dict == expected, f"Loaded {yaml_dict} from '{fname}', expected {expected}"
