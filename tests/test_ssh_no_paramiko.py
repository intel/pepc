# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Test 'SSHProcessManager' when the 'paramiko' module cannot be imported, for example in a standalone
executable. The test does not need a host.
"""

from __future__ import annotations

import pytest

from pepclibs.helperlibs import DummyParamiko, SSHProcessManager
from pepclibs.helperlibs.Exceptions import ErrorConnect


def test_no_paramiko(monkeypatch: pytest.MonkeyPatch):
    """Test that connecting without the 'paramiko' module raises 'ErrorConnect'."""

    monkeypatch.setattr(SSHProcessManager, "paramiko", DummyParamiko)

    with pytest.raises(ErrorConnect) as excinfo:
        SSHProcessManager.SSHProcessManager("node1", connection_timeout=1)

    errmsg = str(excinfo.value)
    assert "Cannot connect to the SSH server on host node1" in errmsg
    assert "The 'paramiko' Python module is not available" in errmsg
