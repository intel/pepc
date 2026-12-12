# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'EmulProcessManager' behavior that emulates a real host."""

from __future__ import annotations

from pathlib import Path

import pytest

from pepclibs.helperlibs.Exceptions import ErrorPermissionDenied
from tests import _Common


def test_emul_open_readonly():
    """Test that opening a read-only emulated file for writing fails and keeps the contents."""

    path = "/sys/devices/system/cpu/cpu0/topology/die_id"

    with _Common.get_pman("emulation:cpx0", username="") as pman:
        contents = pman.read_file(path)

        for mode in ("w", "r+", "a"):
            with pytest.raises(ErrorPermissionDenied), pman.open(path, mode) as fobj:
                fobj.write("1")

            assert pman.read_file(path) == contents, \
                   f"Opening read-only file '{path}' with mode '{mode}' changed its contents"

def test_emul_lsdir_paths():
    """Test that 'lsdir()' of an emulated host yields absolute paths of the emulated host."""

    dirpath = Path("/sys/devices/system/cpu")

    with _Common.get_pman("emulation:cpx0", username="") as pman:
        entries = list(pman.lsdir(dirpath))
        assert entries, f"No entries in '{dirpath}'"

        for entry in entries:
            assert entry["path"] == dirpath / entry["name"], \
                   f"Bad path '{entry['path']}' of entry '{entry['name']}' in '{dirpath}'"
