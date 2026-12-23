# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Test that 'LocalProcessManager' methods let a Ctrl-C ('KeyboardInterrupt') pass through instead of
turning it into an 'Error'.
"""

from __future__ import annotations

import threading
import typing

import pytest

from pepclibs.helperlibs import LocalProcessManager

if typing.TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

def _interrupt(*_args: Any, **_kwargs: Any):
    """Emulate a Ctrl-C."""

    raise KeyboardInterrupt

def test_local_interrupt_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that a Ctrl-C while opening a file is not turned into an error."""

    path = tmp_path / "file"
    path.write_text("data")

    with LocalProcessManager.LocalProcessManager() as pman:
        monkeypatch.setattr(LocalProcessManager, "open", _interrupt, raising=False)
        with pytest.raises(KeyboardInterrupt):
            pman.open(path, "r")
        with pytest.raises(KeyboardInterrupt):
            pman.openb(path, "rb")

@pytest.mark.parametrize("interrupted", (0, 1), ids=("stdout", "stderr"))
def test_local_interrupt_thread_start(monkeypatch: pytest.MonkeyPatch, interrupted: int):
    """
    Test that a Ctrl-C while starting a stream fetcher thread is not turned into an error, and that
    the next 'wait()' starts the missing threads.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        interrupted: The number of thread starts that succeed before the interrupted one: 0 for the
                     stdout thread, 1 for the stderr thread.
    """

    starts: list[threading.Thread] = []
    orig_start = threading.Thread.start

    def _start(thread: threading.Thread):
        """Start the thread, but interrupt the start number 'interrupted'."""

        if len(starts) == interrupted:
            starts.append(thread)
            raise KeyboardInterrupt
        starts.append(thread)
        orig_start(thread)

    with LocalProcessManager.LocalProcessManager() as pman, \
         pman.run_async("echo out; echo err >&2") as proc:
        with monkeypatch.context() as mpatch:
            mpatch.setattr(threading.Thread, "start", _start)
            with pytest.raises(KeyboardInterrupt):
                proc.wait()

        assert len(starts) == interrupted + 1, "The thread start was not interrupted"
        assert proc.wait(timeout=10) == ("out\n", "err\n", 0)
