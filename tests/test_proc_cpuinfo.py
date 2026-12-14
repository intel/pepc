# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'ProcCpuinfo' module."""

from __future__ import annotations

import re
import typing

import pytest

from pepclibs import ProcCpuinfo
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from pathlib import Path

def test_colons_in_value(monkeypatch: pytest.MonkeyPatch):
    """Test that '/proc/cpuinfo' values containing colons are parsed."""

    modelname = "Test CPU: rev 1:2"

    with _TestsCommon.get_pman("emulation:emr0") as pman:
        percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman=pman)

        orig_text = pman.read_file("/proc/cpuinfo")
        text = re.sub(r"^model name\s*:.*$", f"model name\t: {modelname}", orig_text,
                      flags=re.MULTILINE)
        assert text != orig_text

        orig_read_file = pman.read_file

        def _read_file(path: Path | str) -> str:
            """Return the changed '/proc/cpuinfo' contents."""

            if str(path) == "/proc/cpuinfo":
                return text
            return orig_read_file(path)

        monkeypatch.setattr(pman, "read_file", _read_file)

        assert ProcCpuinfo.get_proc_cpuinfo(pman=pman)["modelname"] == modelname
        assert ProcCpuinfo.get_proc_percpuinfo(pman=pman) == percpuinfo
