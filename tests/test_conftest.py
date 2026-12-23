# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the pytest-xdist rules in 'tests/conftest.py'."""

from __future__ import annotations

import sys
import typing
from pathlib import Path

import pytest

from pepclibs.helperlibs import LocalProcessManager

if typing.TYPE_CHECKING:
    from typing import Final

# The inner test records the pytest-xdist worker it ran in, 'master' outside of workers. The
# 'PYTEST_XDIST_WORKER' environment variable does not tell, because the inner pytest run inherits
# it when the outer run uses pytest-xdist.
_INNER_TEST: Final = """
import os
from pathlib import Path

def test_worker(worker_id):
    Path(os.environ["PEPC_TEST_WORKER_FILE"]).write_text(worker_id)
"""

def _run_inner_test(tmp_path: Path, hostname: str) -> str:
    """
    Run the inner test with the 'tests/conftest.py' rules, '-H <hostname>', and '-n 2'.

    Args:
        tmp_path: The directory for the inner test files.
        hostname: The '-H' option value.

    Returns:
        The pytest-xdist worker the inner test ran in, for example 'gw0', or 'master'.
    """

    pytest.importorskip("xdist")

    test_path = tmp_path / "test_inner.py"
    test_path.write_text(_INNER_TEST)
    worker_path = tmp_path / "worker"

    # Load 'tests/conftest.py' as the 'tests.conftest' plugin, because pytest does not use it as
    # a conftest file for a test outside of the 'tests' directory.
    cmd = f"{sys.executable} -m pytest -q -p no:cacheprovider -p tests.conftest -H {hostname} " \
          f"-n 2 {test_path}"
    env = {"PEPC_TEST_WORKER_FILE": str(worker_path)}
    cwd = Path(__file__).parent.parent

    with LocalProcessManager.LocalProcessManager() as pman:
        stdout, stderr, exitcode = pman.run(cmd, cwd=cwd, env=env)

    assert exitcode == 0, f"The inner pytest run failed with exit code {exitcode}:\n" \
                          f"{stdout}{stderr}"
    return worker_path.read_text()

def test_real_host_serial(tmp_path: Path):
    """Test that '-H <host> -n 2' runs the tests serially instead of failing."""

    worker = _run_inner_test(tmp_path, "nohost.invalid")
    assert worker == "master", f"Ran in pytest-xdist worker '{worker}' with a real host"

def test_emulation_parallel(tmp_path: Path):
    """Test that '-n 2' on emulation runs the tests in pytest-xdist workers."""

    worker = _run_inner_test(tmp_path, "emulation")
    assert worker.startswith("gw"), f"Ran in '{worker}' instead of a pytest-xdist worker"
