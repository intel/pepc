# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'PythonPrjInstaller' module."""

from __future__ import annotations

import logging
import stat
import subprocess
import sys
import typing
import zipfile
from pathlib import Path

import pytest

from pepclibs.helperlibs import LocalProcessManager, Logging
from pepclibs.helperlibs.Exceptions import Error
from pepctools import InstallPepc, PythonPrjInstaller
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from typing import IO, Final

    from tests._TestsCommon import CommonTestParamsTypedDict

    class _TestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary for 'PythonPrjInstaller' tests.

        Attributes:
            installer: A 'PythonPrjInstaller' instance with pepc installed.
            tpmi_debugfs: Path to the TPMI debugfs dump on the target host.
        """

        installer: PythonPrjInstaller.PythonPrjInstaller
        tpmi_debugfs: Path

# Path to the TPMI debugfs dump used for data-file verification tests.
_TPMI_DEBUGFS_DUMP: Final = _TestsCommon.get_test_data_base() / "test_tpmi_nohost" / "debugfs-dump"

# Messages that pip prints when it cannot connect to the package index or to the proxy.
_PIP_NETWORK_ERRORS: Final = ("ConnectTimeoutError", "NewConnectionError", "ProxyError")

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Install pepc on the target host and yield test parameters.

    Args:
        hostspec: The host specification/name to create a process manager for.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary with test parameters including the installer and TPMI test data path.
    """

    with _TestsCommon.get_pman(hostspec, username=username) as pman:
        install_path = pman.mkdtemp(prefix="pepc-venv-")
        tpmi_base: Path | None = None
        try:
            prj_src_path = _TestsCommon.get_prj_src_path()
            inst = PythonPrjInstaller.PythonPrjInstaller("pepc", str(prj_src_path), pman=pman,
                                                         install_path=install_path, logging=True)
            try:
                inst.install(exclude=InstallPepc.PEPC_COPY_EXCLUDE)
            except Error as err:
                if any(pattern in str(err) for pattern in _PIP_NETWORK_ERRORS):
                    pytest.skip(f"Cannot reach the Python package index{pman.hostmsg}:\n"
                                f"{err.indent(2)}")
                raise

            inst.create_rc_file()

            if pman.is_remote:
                # Copy the TPMI test data to the remote host for use in tests.
                tpmi_base = pman.mkdtemp(prefix="pepc-tpmi-test-")
                tpmi_debugfs = tpmi_base / "debugfs-dump"
                pman.rsync(str(_TPMI_DEBUGFS_DUMP) + "/", tpmi_debugfs,
                           remotesrc=False, remotedst=True)
            else:
                tpmi_debugfs = _TPMI_DEBUGFS_DUMP

            params: _TestParamsTypedDict = {**_TestsCommon.build_params(pman),
                                            "installer": inst,
                                            "tpmi_debugfs": tpmi_debugfs}
            yield params
        finally:
            pman.rmtree(install_path)
            if tpmi_base is not None:
                pman.rmtree(tpmi_base)

def test_install_layout(params: _TestParamsTypedDict):
    """
    Verify that 'install()' creates the expected virtual environment layout.

    Args:
        params: A dictionary with test parameters.
    """

    pman = params["pman"]
    installer = params["installer"]

    pepc_bin = installer.install_path / "bin" / "pepc"
    assert pman.is_file(pepc_bin), f"Expected 'pepc' binary at '{pepc_bin}'"

    rcfile = installer.rcfile_path
    assert pman.is_file(rcfile), f"Expected RC file at '{rcfile}'"

def test_install_runs(params: _TestParamsTypedDict):
    """
    Verify the installed 'pepc' binary executes and reports its version.

    Args:
        params: A dictionary with test parameters.
    """

    pman = params["pman"]
    pepc_bin = params["installer"].install_path / "bin" / "pepc"
    pman.run_verify(f"'{pepc_bin}' --version")

def test_standalone_created(params: _TestParamsTypedDict, tmp_path: Path):
    """
    Verify that 'create_standalone()' produces an executable file.

    Args:
        params: A dictionary with test parameters.
        tmp_path: The pytest temporary directory for the standalone output file.
    """

    if params["pman"].is_remote:
        pytest.skip("Standalone creation is not supported for remote hosts")

    output_path = tmp_path / "pepc-standalone"
    params["installer"].create_standalone("pepc", output_path)

    assert output_path.is_file(), f"Expected standalone executable at '{output_path}'"
    assert output_path.stat().st_mode & stat.S_IXUSR, \
           f"Standalone executable is not executable: '{output_path}'"

def test_standalone_runs(params: _TestParamsTypedDict, tmp_path: Path):
    """
    Verify the standalone 'pepc' executable runs and reports its version.

    Args:
        params: A dictionary with test parameters.
        tmp_path: The pytest temporary directory for the standalone output file.
    """

    if params["pman"].is_remote:
        pytest.skip("Standalone creation is not supported for remote hosts")

    output_path = tmp_path / "pepc-standalone"
    params["installer"].create_standalone("pepc", output_path)

    result = subprocess.run([str(output_path), "--version"], capture_output=True, check=False)
    assert result.returncode == 0, \
           f"Standalone 'pepc --version' failed with exit code {result.returncode}:\n" \
           f"{result.stderr.decode()}"

def test_install_data_files(params: _TestParamsTypedDict):
    """
    Verify the installed 'pepc' can access its data files (e.g., TPMI spec files).

    Run 'pepc tpmi ls' against a local debugfs dump. If the TPMI spec files are missing from the
    installation, the command will fail to decode any features.

    Args:
        params: A dictionary with test parameters.
    """

    pman = params["pman"]
    pepc_bin = params["installer"].install_path / "bin" / "pepc"
    tpmi_debugfs = params["tpmi_debugfs"]
    pman.run_verify(f"'{pepc_bin}' tpmi ls --base '{tpmi_debugfs}'")

def test_standalone_data_files(params: _TestParamsTypedDict, tmp_path: Path):
    """
    Verify the standalone 'pepc' zipapp bundles its data files (e.g., TPMI spec files).

    Run 'pepc tpmi ls' against a local debugfs dump using the standalone executable. If the TPMI
    spec files are not bundled in the zip archive, the command will fail to decode any features.

    Args:
        params: A dictionary with test parameters.
        tmp_path: The pytest temporary directory for the standalone output file.
    """

    if params["pman"].is_remote:
        pytest.skip("Standalone creation is not supported for remote hosts")

    output_path = tmp_path / "pepc-standalone"
    params["installer"].create_standalone("pepc", output_path)

    cmd = (str(output_path), "tpmi", "ls", "--base", str(_TPMI_DEBUGFS_DUMP))
    result = subprocess.run(cmd, capture_output=True, check=False)

    assert result.returncode == 0, \
           f"Standalone 'pepc tpmi ls' failed with exit code {result.returncode}:\n" \
           f"{result.stderr.decode()}"

def _create_fake_venv(install_path: Path, lib64_symlink: bool):
    """
    Create a fake virtual environment with a tool that imports a package from each 'site-packages'
    directory.

    Args:
        install_path: Path to the fake virtual environment to create.
        lib64_symlink: If True, make 'lib64' a symlink to 'lib', otherwise make 'lib64' a separate
                       directory, as on Fedora.
    """

    purelib = install_path / "lib" / "python3.99" / "site-packages"
    if lib64_symlink:
        platlib = purelib
    else:
        platlib = install_path / "lib64" / "python3.99" / "site-packages"

    for pkgdir, name in ((purelib, "purepkg"), (platlib, "platpkg")):
        (pkgdir / name).mkdir(parents=True)
        (pkgdir / name / "__init__.py").write_text(f"NAME = '{name}'\n", encoding="utf-8")

    if lib64_symlink:
        (install_path / "lib64").symlink_to("lib")

    bindir = install_path / "bin"
    bindir.mkdir()
    tool = "#!/usr/bin/python3\nimport platpkg, purepkg\nprint(purepkg.NAME, platpkg.NAME)\n"
    (bindir / "tool").write_text(tool, encoding="utf-8")

@pytest.mark.parametrize("lib64_symlink", (False, True))
def test_standalone_site_packages(tmp_path: Path, lib64_symlink: bool):
    """
    Verify the standalone zipapp bundles the packages of the 'lib' and 'lib64' 'site-packages'
    directories, once each when 'lib64' is a symlink to 'lib'.

    Args:
        tmp_path: The pytest temporary directory for the fake virtual environment.
        lib64_symlink: Whether 'lib64' is a symlink to 'lib'.
    """

    install_path = tmp_path / "venv"
    _create_fake_venv(install_path, lib64_symlink)

    output_path = tmp_path / "tool-standalone"
    with PythonPrjInstaller.PythonPrjInstaller("tool", str(tmp_path),
                                               install_path=install_path) as installer:
        installer.create_standalone("tool", output_path)

    with zipfile.ZipFile(output_path) as zipobj:
        names = zipobj.namelist()
    assert len(names) == len(set(names)), f"Duplicate entries in '{output_path}': {names}"

    result = subprocess.run((sys.executable, str(output_path)), capture_output=True, check=False)
    assert result.returncode == 0, \
           f"Standalone 'tool' failed with exit code {result.returncode}:\n" \
           f"{result.stderr.decode()}"
    assert result.stdout.decode().split() == ["purepkg", "platpkg"], \
           f"Unexpected standalone 'tool' output: {result.stdout.decode()}"

def test_install_logs_last_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                caplog: pytest.LogCaptureFixture):
    """
    Verify that 'install()' with logging enabled logs the last 'rsync' and 'pip' output line, which
    does not end with a newline.

    Args:
        tmp_path: The pytest temporary directory for the installation sources and path.
        monkeypatch: The pytest monkeypatch fixture.
        caplog: The pytest log capture fixture.
    """

    def _write_output(output_fobjs: Sequence[IO[str] | None]):
        """Write output without a newline at the end to the output file objects."""

        for fobj in output_fobjs:
            assert fobj is not None
            fobj.write("first line\nlast line")

    def _rsync(*_args, output_fobjs: Sequence[IO[str] | None] = (None, None), **_kwargs):
        """Fake 'rsync()': only write output."""

        _write_output(output_fobjs)

    def _run_verify(*_args, output_fobjs: Sequence[IO[str] | None] = (None, None),
                    **_kwargs) -> tuple[str, str]:
        """Fake 'run_verify()': only write output."""

        _write_output(output_fobjs)
        return "", ""

    with LocalProcessManager.LocalProcessManager() as pman:
        monkeypatch.setattr(pman, "rsync", _rsync)
        monkeypatch.setattr(pman, "run_verify", _run_verify)

        with caplog.at_level(logging.INFO, logger=f"{Logging.MAIN_LOGGER_NAME}.pepc"), \
             PythonPrjInstaller.PythonPrjInstaller("tool", str(tmp_path), pman=pman,
                                                   install_path=tmp_path / "venv",
                                                   logging=True) as installer:
            installer.install()

    messages = [record.getMessage() for record in caplog.records]
    for tool in ("rsync", "pip"):
        line = f"  [{tool}] last line"
        assert messages.count(line) == 2, f"'{line}' was not logged twice:\n{messages}"
