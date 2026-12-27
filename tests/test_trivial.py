# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'Trivial' module."""

from __future__ import annotations

import typing

import pytest

from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.Exceptions import ErrorBadFormat, ErrorOutOfRange

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, TypedDict

    class _SplitCSVLineTestDataType(TypedDict, total=False):
        """Type for the '_SPLIT_CSV_LINE_TEST_DATA' list."""
        line: str
        sep: str
        dedup: bool
        keep_empty: bool
        result: list[str]

    class _SplitCSVLineIntTestDataType(TypedDict, total=False):
        """Type for the '_SPLIT_CSV_LINE_INT_TEST_DATA' list."""
        line: str
        dedup: bool
        result: list[int]

_SPLIT_CSV_LINE_TEST_DATA: Final[tuple[_SplitCSVLineTestDataType, ...]] = (
    {"line": "", "result": []},
    {"line": " ", "result": []},
    {"line": "a", "result": ["a"]},
    {"line": " a , b ", "result": ["a", "b"]},
    {"line": ",a,,b,", "result": ["a", "b"]},
    {"line": "a, ,b, ", "result": ["a", "b"]},
    {"line": "a,b,a", "dedup": True, "result": ["a", "b"]},
    {"line": "a b \n", "sep": " ", "result": ["a", "b"]},
    {"line": "a:b", "sep": ":", "result": ["a", "b"]},
    {"line": "", "keep_empty": True, "result": [""]},
    {"line": ",a,,b,", "keep_empty": True, "result": ["", "a", "", "b", ""]},
    {"line": "a, ,b", "keep_empty": True, "result": ["a", "", "b"]},
)

def test_split_csv_line():
    """Test the 'split_csv_line()' function."""

    for entry in _SPLIT_CSV_LINE_TEST_DATA:
        line = entry["line"]
        sep = entry.get("sep", ",")
        dedup = entry.get("dedup", False)
        keep_empty = entry.get("keep_empty", False)
        expected = entry["result"]

        result = Trivial.split_csv_line(line, sep=sep, dedup=dedup, keep_empty=keep_empty)

        assert result == expected, \
               f"Bad result of split_csv_line({line!r}, sep={sep!r}, dedup={dedup}, " \
               f"keep_empty={keep_empty}):\nexpected {expected}, got {result}"

_SPLIT_CSV_LINE_INT_TEST_DATA: Final[tuple[_SplitCSVLineIntTestDataType, ...]] = (
    {"line": "0,1-3,7", "result": [0, 1, 2, 3, 7]},
    {"line": "4,3-4", "result": [4, 3, 4]},
    {"line": "4,4", "dedup": True, "result": [4]},
    {"line": "4,3-4", "dedup": True, "result": [4, 3]},
    {"line": "3-4,4", "dedup": True, "result": [3, 4]},
    {"line": "1-3,2-5", "dedup": True, "result": [1, 2, 3, 4, 5]},
    {"line": "5,2-3,1-4", "dedup": True, "result": [5, 2, 3, 1, 4]},
)

def test_split_csv_line_int():
    """Test the 'split_csv_line_int()' and 'parse_int_list()' functions."""

    for entry in _SPLIT_CSV_LINE_INT_TEST_DATA:
        line = entry["line"]
        dedup = entry.get("dedup", False)
        expected = entry["result"]

        result = Trivial.split_csv_line_int(line, dedup=dedup)
        assert result == expected, \
               f"Bad result of split_csv_line_int({line!r}, dedup={dedup}):\n" \
               f"expected {expected}, got {result}"

        result = Trivial.parse_int_list(line, dedup=dedup)
        assert result == expected, \
               f"Bad result of parse_int_list({line!r}, dedup={dedup}):\n" \
               f"expected {expected}, got {result}"

def test_split_csv_line_no_values():
    """Test the 'allow_empty' argument of the functions that split comma-separated lines."""

    for line in ("", " ", ",", " , ,"):
        assert not Trivial.split_csv_line(line, what="names")
        assert not Trivial.split_csv_line_int(line, what="numbers")
        assert not Trivial.parse_int_list(line, what="numbers")

        with pytest.raises(ErrorBadFormat, match=f"^Bad names '{line}': No values$"):
            Trivial.split_csv_line(line, allow_empty=False, what="names")
        with pytest.raises(ErrorBadFormat, match=f"^Bad numbers '{line}': No values$"):
            Trivial.split_csv_line_int(line, allow_empty=False, what="numbers")
        with pytest.raises(ErrorBadFormat, match=f"^Bad numbers '{line}': No values$"):
            Trivial.parse_int_list(line, allow_empty=False, what="numbers")

    with pytest.raises(ErrorBadFormat, match="^Bad value ',': No values$"):
        Trivial.split_csv_line(",", allow_empty=False)
    with pytest.raises(ErrorBadFormat, match="^Bad value ',': No values$"):
        Trivial.split_csv_line_int(",", allow_empty=False)
    with pytest.raises(ErrorBadFormat, match="^Bad numbers '': No values$"):
        Trivial.parse_int_list([], allow_empty=False, what="numbers")

    assert Trivial.split_csv_line("", keep_empty=True, allow_empty=False) == [""]
    assert Trivial.split_csv_line(" a,,b ", allow_empty=False) == ["a", "b"]
    assert Trivial.split_csv_line_int("1,,2", allow_empty=False) == [1, 2]
    assert Trivial.parse_int_list(["1", 2], allow_empty=False) == [1, 2]

def test_split_csv_line_blank():
    """Test the 'allow_blank' argument of the functions that split comma-separated lines."""

    assert not Trivial.split_csv_line("", allow_blank=False, what="names")
    assert not Trivial.split_csv_line_int("", allow_blank=False, what="numbers")
    assert not Trivial.parse_int_list("", allow_blank=False, what="numbers")
    assert not Trivial.parse_int_list([], allow_blank=False, what="numbers")

    for line in (" ", ",", " , ,"):
        with pytest.raises(ErrorBadFormat, match=f"^Bad names '{line}': No values$"):
            Trivial.split_csv_line(line, allow_blank=False, what="names")
        with pytest.raises(ErrorBadFormat, match=f"^Bad numbers '{line}': No values$"):
            Trivial.split_csv_line_int(line, allow_blank=False, what="numbers")
        with pytest.raises(ErrorBadFormat, match=f"^Bad numbers '{line}': No values$"):
            Trivial.parse_int_list(line, allow_blank=False, what="numbers")

    with pytest.raises(ErrorBadFormat, match="^Bad value '': No values$"):
        Trivial.split_csv_line("", allow_empty=False, allow_blank=False)
    with pytest.raises(ErrorBadFormat, match="^Bad value ',': No values$"):
        Trivial.split_csv_line(",", allow_blank=False)

    assert Trivial.split_csv_line(",", keep_empty=True, allow_blank=False) == ["", ""]
    assert Trivial.split_csv_line(" a,,b ", allow_blank=False) == ["a", "b"]
    assert Trivial.split_csv_line_int("1,,2", allow_blank=False) == [1, 2]
    assert Trivial.parse_int_list(["1", 2], allow_blank=False) == [1, 2]

def test_str_to_int_in_range():
    """Test the 'str_to_int_in_range()' function."""

    assert Trivial.str_to_int_in_range("5", 0, 10) == 5
    assert Trivial.str_to_int_in_range(7, 0, 10) == 7
    assert Trivial.str_to_int_in_range("0", 0, 10) == 0
    assert Trivial.str_to_int_in_range("10", 0, 10) == 10
    assert Trivial.str_to_int_in_range("0x10", 0, 20) == 16
    assert Trivial.str_to_int_in_range("ff", 0, 255, base=16) == 255

    with pytest.raises(ErrorBadFormat):
        Trivial.str_to_int_in_range("x", 0, 10)

    for val in ("-1", "11"):
        with pytest.raises(ErrorOutOfRange, match="out of range"):
            Trivial.str_to_int_in_range(val, 0, 10, what="test value")

    with pytest.raises(ErrorOutOfRange, match="CPU frequency '11'"):
        Trivial.str_to_int_in_range("11", 0, 10, what="CPU frequency")

def test_realpath(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Test that 'realpath()' resolves symlinks and relative paths, and does not fail on a symlink
    loop.

    Args:
        tmp_path: A temporary directory for the test files and symlinks.
        monkeypatch: The pytest monkeypatch fixture.
    """

    tmpdir = tmp_path.resolve()
    target = tmpdir / "target"
    target.write_text("data")
    link = tmpdir / "link"
    link.symlink_to(target)

    assert Trivial.realpath(link) == target
    assert Trivial.realpath(str(link)) == target

    monkeypatch.chdir(tmpdir)
    assert Trivial.realpath("target") == target

    loop1 = tmpdir / "loop1"
    loop2 = tmpdir / "loop2"
    loop1.symlink_to(loop2)
    loop2.symlink_to(loop1)

    assert Trivial.realpath(loop1) in (loop1, loop2)
