# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Tests for closing 'SSHProcessManager'. The tests use an SSH server that runs in the test process
and do not need a host.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from tests import _FakeSSHServer


def test_close_sftp(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Test that closing an SSH process manager closes its SFTP session without warnings."""

    with _FakeSSHServer.FakeSSHServer() as server:
        pman = _FakeSSHServer.get_ssh_pman(server, tmp_path)
        assert pman.read_file("/hello") == _FakeSSHServer.HELLO_DATA.decode()

        # pylint: disable-next=protected-access
        sftp_chan = pman._sftp_chan
        assert sftp_chan is not None

        with caplog.at_level(logging.WARNING):
            pman.close()

        assert not caplog.records, f"Unexpected warnings:\n{caplog.text}"
        assert sftp_chan.closed
