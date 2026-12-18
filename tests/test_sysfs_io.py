#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the '_SysfsIO' module."""

from __future__ import annotations

import io
import os
import typing
from functools import partial
from pathlib import Path

import pytest

from pepclibs import _SysfsIO
from pepclibs.helperlibs import LocalProcessManager
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorIO,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorVerifyFailed,
)
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from typing import Any, Final

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType


def test_commit_failure_ends_transaction(monkeypatch: pytest.MonkeyPatch):
    """Test that a failed transaction commit ends the transaction."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        def _fail_write(path: Path, val: str, what: str, su: bool = False):
            """Fail writing a sysfs file."""

            raise ErrorIO(f"Cannot write '{val}' to '{path}': Input/output error", path=path)

        monkeypatch.setattr(sysfs_io, "_write", _fail_write)

        sysfs_io.start_transaction()
        sysfs_io.write(path, "powersave")
        with pytest.raises(ErrorIO):
            sysfs_io.commit_transaction()

        monkeypatch.undo()
        sysfs_io.start_transaction()
        sysfs_io.commit_transaction()

def test_commit_failure_drops_buffer(monkeypatch: pytest.MonkeyPatch):
    """Test that a failed transaction commit discards the buffered writes."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")
    other_path = Path("/sys/devices/system/cpu/cpufreq/policy1/scaling_governor")
    written: list[tuple[Path, str]] = []

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        def _fail_write(path: Path, val: str, what: str, su: bool = False):
            """Fail writing a sysfs file."""

            raise ErrorIO(f"Cannot write '{val}' to '{path}': Input/output error", path=path)

        def _record_write(path: Path, val: str, *_args: object, **_kwargs: object):
            """Record a sysfs file write instead of writing the file."""

            written.append((path, val))

        def _verify(*_args: object, **_kwargs: object):
            """Pretend verifying a sysfs file write succeeded."""

        monkeypatch.setattr(sysfs_io, "_write", _fail_write)

        sysfs_io.start_transaction()
        sysfs_io.write(path, "powersave")
        sysfs_io.write(other_path, "powersave")
        with pytest.raises(ErrorIO):
            sysfs_io.commit_transaction()

        monkeypatch.setattr(sysfs_io, "_write", _record_write)
        monkeypatch.setattr(sysfs_io, "_verify", _verify)

        sysfs_io.start_transaction()
        sysfs_io.write(path, "performance", su=True)
        sysfs_io.commit_transaction()

    expected = [(path, "performance")]
    assert written == expected, f"Bad writes after a failed transaction commit: {written}"

def test_write_verify_int_failure_values(monkeypatch: pytest.MonkeyPatch):
    """Test that a failed 'write_verify_int()' reports integer expected and actual values."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        def _write(*_args: object, **_kwargs: object):
            """Pretend writing a sysfs file succeeded."""

        def _fail_verify(path: Path, val: str, what: str, retries: int, sleep: float):
            """Fail verifying a sysfs file write, reporting the values as strings."""

            raise ErrorVerifyFailed(f"Wrote '{val}' to '{path}', but read '1000' back",
                                    expected=val, actual="1000", path=path)

        monkeypatch.setattr(sysfs_io, "_write", _write)
        monkeypatch.setattr(sysfs_io, "_verify", _fail_verify)

        with pytest.raises(ErrorVerifyFailed) as excinfo:
            sysfs_io.write_verify_int(path, "2000")

        assert excinfo.value.attrs["expected"] == 2000
        assert excinfo.value.attrs["actual"] == 1000

class _VanishedFObj(io.StringIO):
    """A file object that fails reads, like a sysfs file removed after it was opened."""

    def read(self, size: int | None = -1) -> str:
        """Fail the read."""

        raise ErrorNotFound("No such file or directory")

def test_read_file_vanished(monkeypatch: pytest.MonkeyPatch):
    """Test that a sysfs file removed after opening is handled like a missing file."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        monkeypatch.setattr(pman, "open", lambda *_args, **_kwargs: _VanishedFObj())

        assert sysfs_io.read(path, val_if_not_found="none") == "none"

class _FailingWriteFObj(io.StringIO):
    """A file object that fails writes with a generic error."""

    def write(self, s: str) -> int:
        """Fail the write."""

        raise Error("Generic write failure")

@pytest.mark.parametrize("transaction", (False, True), ids=("direct", "transaction"))
def test_write_generic_failure(monkeypatch: pytest.MonkeyPatch, transaction: bool):
    """Test that a generic failure writing an opened sysfs file raises 'ErrorIO'."""

    path = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor")

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        monkeypatch.setattr(pman, "open", lambda *_args, **_kwargs: _FailingWriteFObj())

        if transaction:
            sysfs_io.start_transaction()
            sysfs_io.write(path, "powersave")
            with pytest.raises(ErrorIO, match="Generic write failure"):
                sysfs_io.commit_transaction()
        else:
            with pytest.raises(ErrorIO, match="Generic write failure"):
                sysfs_io.write(path, "powersave")

def _get_failing_path(tmp_path: Path, kind: str) -> Path:
    """
    Return the path of a file that fails writing in the way that 'kind' names.

    Args:
        tmp_path: A temporary directory to create files in.
        kind: The kind of failure: "missing" for a file that does not exist, "readonly" for a file
              without write permissions, "nospace" for a file that fails every write with
              'ENOSPC', or "directory" for a directory, which fails opening with a generic error.

    Returns:
        The file path.
    """

    if kind == "missing":
        return tmp_path / "missing"

    if kind == "readonly":
        if os.geteuid() == 0:
            pytest.skip("The superuser can write a read-only file")

        path = tmp_path / "readonly"
        path.write_text("1\n", encoding="utf-8")
        path.chmod(0o444)
        return path

    if kind == "nospace":
        return Path("/dev/full")

    if kind == "directory":
        return tmp_path

    raise Error(f"BUG: Unknown failure kind '{kind}'")

_WRITE_FAILURES: Final = (("missing", ErrorNotSupported),
                          ("readonly", ErrorPermissionDenied),
                          ("nospace", ErrorNoSpace),
                          ("directory", ErrorIO))

@pytest.mark.parametrize("batch", (False, True), ids=("plain", "batch"))
@pytest.mark.parametrize("transaction", (False, True), ids=("direct", "transaction"))
@pytest.mark.parametrize(("kind", "errtype"), _WRITE_FAILURES, ids=[k for k, _ in _WRITE_FAILURES])
def test_write_failure_types(tmp_path: Path,
                             monkeypatch: pytest.MonkeyPatch,
                             batch: bool,
                             transaction: bool,
                             kind: str,
                             errtype: type[Error]):
    """
    Test that a failed sysfs write raises the same error type with and without batch I/O,
    for direct writes and for transactions.
    """

    path = _get_failing_path(tmp_path, kind)

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use batch I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_batch_io", batch)

        with pytest.raises(errtype):
            if transaction:
                sysfs_io.start_transaction()
                sysfs_io.write(path, "0")
                sysfs_io.commit_transaction()
            else:
                sysfs_io.write_paths((path,), "0")

@pytest.mark.parametrize("batch", (False, True), ids=("plain", "batch"))
@pytest.mark.parametrize("transaction", (False, True), ids=("direct", "transaction"))
def test_write_special_chars(tmp_path: Path,
                             monkeypatch: pytest.MonkeyPatch,
                             batch: bool,
                             transaction: bool):
    """
    Test that values with quotes and backslashes are written as is, with and without batch I/O,
    for direct writes and for transactions.
    """

    path = tmp_path / "file"
    path.write_text("", encoding="utf-8")
    val = "a'b\"c\\d"

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use batch I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_batch_io", batch)

        if transaction:
            sysfs_io.start_transaction()
            sysfs_io.write(path, val)
            sysfs_io.commit_transaction()
        else:
            sysfs_io.write_paths((path,), val)

    assert path.read_text(encoding="utf-8") == val

@pytest.mark.parametrize("batch", (False, True), ids=("plain", "batch"))
def test_read_special_chars_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, batch: bool):
    """
    Test that files with quotes and backslashes in the path are read, with and without batch I/O.
    """

    path = tmp_path / "a'b\"c\\d"
    path.write_text("val\n", encoding="utf-8")

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use batch I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_batch_io", batch)

        assert list(sysfs_io.read_paths((path,))) == [(path, "val")]

@pytest.mark.parametrize("batch", (False, True), ids=("plain", "batch"))
def test_read_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, batch: bool):
    """Test that reading a missing sysfs file behaves the same with and without batch I/O."""

    path = tmp_path / "missing"

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use batch I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_batch_io", batch)

        with pytest.raises(ErrorNotSupported):
            list(sysfs_io.read_paths((path,)))

        result = list(sysfs_io.read_paths((path,), val_if_not_found="none"))
        assert result == [(path, "none")], f"Bad result of reading missing file '{path}': {result}"

@pytest.mark.parametrize("batch", (False, True), ids=("plain", "batch"))
def test_read_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, batch: bool):
    """Test that reading a directory raises 'ErrorIO' with and without batch I/O."""

    with LocalProcessManager.LocalProcessManager() as pman, \
         _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
        # Remote hosts use batch I/O. Set it explicitly to test both on the local host.
        monkeypatch.setattr(sysfs_io, "_batch_io", batch)

        with pytest.raises(ErrorIO):
            list(sysfs_io.read_paths((tmp_path,)))

def _check_no_space(pman: ProcessManagerType, monkeypatch: pytest.MonkeyPatch):
    """
    Check the write errors for '/dev/full', which fails every write with 'ENOSPC', against the
    '_SysfsIO' module docstring: the batch write methods raise 'ErrorNoSpace' on all hosts, and the
    single file write methods raise 'ErrorIO' instead when they write via SFTP.

    Args:
        pman: The process manager for the target host.
        monkeypatch: The pytest monkeypatch fixture.
    """

    path = Path("/dev/full")
    su_vals = (False, True) if pman.has_su() else (False,)

    def _write(*_args: Any, **_kwargs: Any):
        """
        Fail the test, because 'write_paths*()' and transactions on remote hosts must use batch I/O.

        Args:
            *_args: The positional arguments of '_write()'.
            **_kwargs: The keyword arguments of '_write()'.
        """

        raise AssertionError("A multi-file write on a remote host did not use batch I/O")

    for su in su_vals:
        via_sudo = su and not pman.is_superuser()
        single_errtype = ErrorIO if pman.is_remote and not via_sudo else ErrorNoSpace

        # Use a new object for every 'su' value, because on remote hosts the '_write()' monkeypatch
        # below stays on the object.
        with _SysfsIO.SysfsIO(pman=pman) as sysfs_io:
            single_writes = (partial(sysfs_io.write, path, "0"),
                             partial(sysfs_io.write_int, path, 0),
                             partial(sysfs_io.write_verify, path, "0"),
                             partial(sysfs_io.write_verify_int, path, 0))

            # A single file write via sudo reads a file outside '/sys' before writing it, and
            # reading '/dev/full' never ends.
            if not via_sudo:
                for write in single_writes:
                    with pytest.raises(single_errtype):
                        write(su=su)

            if pman.is_remote:
                monkeypatch.setattr(sysfs_io, "_write", _write)

            batch_writes = (partial(sysfs_io.write_paths, (path,), "0"),
                            partial(sysfs_io.write_paths_int, (path,), 0),
                            partial(sysfs_io.write_paths_verify, (path,), "0"),
                            partial(sysfs_io.write_paths_verify_int, (path,), 0))
            for write in batch_writes:
                with pytest.raises(ErrorNoSpace):
                    write(su=su)

            sysfs_io.start_transaction()
            sysfs_io.write(path, "0", su=su)
            with pytest.raises(ErrorNoSpace):
                sysfs_io.commit_transaction()

def test_no_space_local(monkeypatch: pytest.MonkeyPatch):
    """Test the write errors for 'ENOSPC' on the local host."""

    with LocalProcessManager.LocalProcessManager() as pman:
        _check_no_space(pman, monkeypatch)

def test_no_space(hostspec: str, username: str, monkeypatch: pytest.MonkeyPatch):
    """
    Test the write errors for 'ENOSPC' on the target host.

    Args:
        hostspec: The host specification of the target host.
        username: The username to use when connecting to a remote host.
        monkeypatch: The pytest monkeypatch fixture.
    """

    with _TestsCommon.get_pman(hostspec, username=username) as pman:
        if pman.is_emulated:
            pytest.skip("Emulated hosts have no '/dev/full' and do not use batch I/O")

        _check_no_space(pman, monkeypatch)
