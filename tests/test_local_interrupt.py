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

def test_local_interrupt_thread_start(monkeypatch: pytest.MonkeyPatch):
    """Test that a Ctrl-C while starting a stream fetcher thread is not turned into an error."""

    with LocalProcessManager.LocalProcessManager() as pman, \
         pman.run_async("echo hello") as proc:
        monkeypatch.setattr(threading.Thread, "start", _interrupt)
        with pytest.raises(KeyboardInterrupt):
            proc.wait()

        # Read the output and reap the process, because 'proc.close()' closes neither the output
        # pipes nor the 'Popen' object of a process that was not waited for.
        monkeypatch.undo()
        proc.pobj.communicate()
