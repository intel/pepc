# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for the 'Trivial' module.
"""

from __future__ import annotations

import typing

from pepclibs.helperlibs import Trivial

if typing.TYPE_CHECKING:
    from typing import Final, TypedDict

    class _SplitCSVLineTestDataType(TypedDict, total=False):
        """Type for the '_SPLIT_CSV_LINE_TEST_DATA' list."""
        line: str
        sep: str
        dedup: bool
        keep_empty: bool
        result: list[str]

_SPLIT_CSV_LINE_TEST_DATA: Final[list[_SplitCSVLineTestDataType]] = [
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
]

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
