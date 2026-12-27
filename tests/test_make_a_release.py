#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test 'make-a-release' command-line options."""

from __future__ import annotations

import pytest

from pepclibs.helperlibs.Exceptions import ErrorBadFormat
from pepctools import _MakeARelease


def test_skip():
    """Test the '--skip' option of 'make-a-release'."""

    # pylint: disable=protected-access

    parser = _MakeARelease._build_arguments_parser()

    args = parser.parse_args(["--skip", ""])
    cmdl = _MakeARelease._get_cmdline_args(args)
    assert not cmdl["skip"]

    step = _MakeARelease._SKIPPABLE_STEPS[0]
    args = parser.parse_args(["--skip", f"{step},"])
    cmdl = _MakeARelease._get_cmdline_args(args)
    assert cmdl["skip"] == {step}

    for skip in (",", " ", " , ,"):
        args = parser.parse_args(["--skip", skip])
        with pytest.raises(ErrorBadFormat, match=f"^Bad step names '{skip}': No values$"):
            _MakeARelease._get_cmdline_args(args)
