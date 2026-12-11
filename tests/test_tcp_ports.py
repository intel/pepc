# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'TCPPorts' module."""

from __future__ import annotations

import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager, TCPPorts
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from collections.abc import Generator

@pytest.fixture(name="lpman")
def fixture_lpman() -> Generator[LocalProcessManager.LocalProcessManager, None, None]:
    """
    Yield a local process manager for mocking the 'ss' output.

    Yields:
        The local process manager.
    """

    with LocalProcessManager.LocalProcessManager() as lpman:
        yield lpman

def _mock_ss(monkeypatch: pytest.MonkeyPatch,
             lpman: LocalProcessManager.LocalProcessManager,
             stdout: str):
    """
    Make 'lpman' return 'stdout' as the output of any command.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        lpman: The local process manager to mock.
        stdout: The command output.
    """

    monkeypatch.setattr(lpman, "run_verify_join", lambda cmd: (stdout, ""))

def test_list_listening(monkeypatch: pytest.MonkeyPatch,
                        lpman: LocalProcessManager.LocalProcessManager):
    """
    Test parsing the listening ports and processes from the 'ss' output.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        lpman: The local process manager fixture.
    """

    stdout = 'LISTEN 0 1 127.0.0.1:4000 0.0.0.0:* users:(("qemu-system-x86",pid=1234,fd=12))\n' \
             'LISTEN 0 1 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=10,fd=3),("sshd",pid=11,fd=3))\n' \
             'LISTEN 0 1 [::]:22 [::]:* users:(("sshd",pid=10,fd=4))\n' \
             'LISTEN 0 1 *:9090 *:*\n'
    _mock_ss(monkeypatch, lpman, stdout)

    expected = {4000: [("qemu-system-x86", 1234)],
                22: [("sshd", 10), ("sshd", 11), ("sshd", 10)],
                9090: []}
    assert TCPPorts.list_listening(pman=lpman) == expected

def test_list_established(monkeypatch: pytest.MonkeyPatch,
                          lpman: LocalProcessManager.LocalProcessManager):
    """
    Test parsing the local ports of the established connections from the 'ss' output.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        lpman: The local process manager fixture.
    """

    stdout = "0      0      127.0.0.1:4000     127.0.0.1:51000\n" \
             "0      0      127.0.0.1:51000    127.0.0.1:4000\n" \
             "0      0      10.0.0.1:22        10.0.0.2:40000\n" \
             "0      0      [::1]:5000         [::1]:52000\n"
    _mock_ss(monkeypatch, lpman, stdout)

    assert TCPPorts.list_established(pman=lpman) == {4000, 51000, 22, 5000}
    assert TCPPorts.list_established(address="127.0.0.1", pman=lpman) == {4000, 51000}
    assert TCPPorts.list_established(address="[::1]", pman=lpman) == {5000}
    assert TCPPorts.list_established(address="10.0.0.2", pman=lpman) == set()

def test_find_free_port(monkeypatch: pytest.MonkeyPatch,
                        lpman: LocalProcessManager.LocalProcessManager):
    """
    Test finding a TCP port that is not listening on any address.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        lpman: The local process manager fixture.
    """

    stdout = "LISTEN 0      4096   127.0.0.1:2001      0.0.0.0:*\n" \
             "LISTEN 0      128    [::]:2002           [::]:*\n" \
             "LISTEN 0      128    *:2003              *:*\n"
    _mock_ss(monkeypatch, lpman, stdout)

    assert TCPPorts.find_free_port(2000, pman=lpman) == 2000
    assert TCPPorts.find_free_port(2001, pman=lpman) == 2004

def test_find_free_port_range(monkeypatch: pytest.MonkeyPatch,
                              lpman: LocalProcessManager.LocalProcessManager):
    """
    Test inclusive port bounds, exclusions, reuse, and exhaustion.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        lpman: The local process manager fixture.
    """

    listening: dict[int, list[tuple[str, int]]] = {4000: [], 4001: []}
    monkeypatch.setattr(TCPPorts, "list_listening", lambda pman: listening)

    assert TCPPorts.find_free_port(4000, end=4002, pman=lpman) == 4002
    with pytest.raises(Error, match="No free TCP port from 4000 to 4002"):
        TCPPorts.find_free_port(4000, excluded={4002}, end=4002, pman=lpman)

    del listening[4000]
    assert TCPPorts.find_free_port(4000, end=4002, pman=lpman) == 4000
    assert TCPPorts.find_free_port(TCPPorts.MAX_PORT, end=TCPPorts.MAX_PORT, pman=lpman) == \
           TCPPorts.MAX_PORT
