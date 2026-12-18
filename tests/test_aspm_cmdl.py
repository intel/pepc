#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2021-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""Test 'pepc aspm' command-line options."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest

from pepclibs import ASPM
from pepclibs.helperlibs import LocalProcessManager
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
)
from tests import _TestsCommon, _TestsPropsCommonCmdl

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import IO

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from tests._TestsCommon import CommonTestParamsTypedDict

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[CommonTestParamsTypedDict, None, None]:
    """
    Generate a dictionary with testing parameters.

    Establish a connection to the host described by 'hostspec' and build a dictionary of parameters
    required for testing.

    Args:
        hostspec: Host specification used to establish the connection.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary containing test parameters.
    """

    with _TestsCommon.get_pman(hostspec, username=username) as pman:
        params = _TestsCommon.build_params(pman)
        yield params

def test_aspm_info(params: CommonTestParamsTypedDict):
    """
    Test 'pepc aspm info'.

    Args:
        params: The test parameters dictionary.
    """

    good = [
        "",
        "--policy",
        "--policies",
        "--policy --policies"]

    pman = params["pman"]

    for option in good:
        _TestsPropsCommonCmdl.run_pepc(f"aspm info {option}", pman)

    # Error: bad device address.
    _TestsPropsCommonCmdl.run_pepc("aspm info --device bad:dev:addr.0", pman, exp_exc=Error)
    _TestsPropsCommonCmdl.run_pepc("aspm info --policy --policies --device bad:dev:addr.0", pman,
                                   exp_exc=Error)

    device = _get_l1_device(pman)
    _TestsPropsCommonCmdl.run_pepc(f"aspm info --device {device}", pman)
    _TestsPropsCommonCmdl.run_pepc(f"aspm info --policy --policies --device {device}", pman)

def test_aspm_config(params: CommonTestParamsTypedDict):
    """
    Test 'pepc aspm config'.

    Args:
        params: The test parameters dictionary.
    """

    good = ["--policy performance",
            "--policy powersave",
            "--policy powersupersave"]

    pman = params["pman"]

    # Error: no options provided.
    _TestsPropsCommonCmdl.run_pepc("aspm config", pman, exp_exc=Error)

    # Error: bad policy name, no superuser or passwordless sudo needed.
    _TestsPropsCommonCmdl.run_pepc("aspm config --policy badpolicyname", pman, exp_exc=Error)

    # Display the current ASPM policy without changing it.
    _TestsPropsCommonCmdl.run_pepc("aspm config --policy", pman)

    if not pman.has_su():
        pytest.skip("Superuser or passwordless sudo access is required")

    for option in good:
        try:
            _TestsPropsCommonCmdl.run_pepc(f"aspm config {option}", pman, re_raise=True)
        except ErrorPermissionDenied as err:
            # Quirk: some real hosts reject global ASPM policy sysfs writes even for root.
            # In that case the test cannot validate policy changes, so skip it.
            if not pman.is_emulated and "pcie_aspm/parameters/policy" in str(err):
                pytest.skip(f"The host kernel rejects ASPM policy sysfs writes even for root:\n"
                            f"{err}")
            raise

def _get_l1_devices(pman: ProcessManagerType) -> Generator[str, None, None]:
    """
    Yield PCI device addresses that have L1 ASPM support.

    Args:
        pman: The process manager to use for querying the system.

    Yields:
        PCI device address strings (e.g., '0000:01:00.0') for devices that have the L1 ASPM
        sysfs file.
    """

    sysfs_base = Path("/sys/bus/pci/devices")
    try:
        for entry in pman.lsdir(sysfs_base):
            if pman.exists(sysfs_base / entry["name"] / "link" / "l1_aspm"):
                yield entry["name"]
    except ErrorNotFound:
        pass

def _get_l1_device(pman: ProcessManagerType) -> str:
    """
    Return one PCI device address that has L1 ASPM support.

    Args:
        pman: The process manager to use for querying the system.

    Returns:
        A PCI device address string (e.g., '0000:01:00.0').
    """

    for device in _get_l1_devices(pman):
        return device

    pytest.skip("No PCI devices with L1 ASPM support found")

    # The return is here just to silence pylint about missing return statements, but 'pytest.skip()'
    # will always raise an exception and never return.
    return ""

def test_aspm_info_l1(params: CommonTestParamsTypedDict):
    """
    Test 'pepc aspm info' options related to L1 ASPM.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    # Error: '--l1-aspm' requires '--device'.
    _TestsPropsCommonCmdl.run_pepc("aspm info --l1-aspm", pman, exp_exc=Error)

    device = _get_l1_device(pman)
    _TestsPropsCommonCmdl.run_pepc(f"aspm info --l1-aspm --device {device}", pman)

def test_aspm_config_l1(params: CommonTestParamsTypedDict):
    """
    Test 'pepc aspm config' options related to L1 ASPM.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    # Error: '--l1-aspm' requires '--device', no superuser or passwordless sudo needed.
    _TestsPropsCommonCmdl.run_pepc("aspm config --l1-aspm on", pman, exp_exc=Error)

    device = _get_l1_device(pman)

    # Error paths that need a device address but not superuser or passwordless sudo.
    _TestsPropsCommonCmdl.run_pepc(f"aspm config --l1-aspm badval --device {device}", pman,
                                   exp_exc=Error)

    _TestsPropsCommonCmdl.run_pepc("aspm config --l1-aspm on --device bad:dev:addr.0", pman,
                                   exp_exc=Error)

    _TestsPropsCommonCmdl.run_pepc(f"aspm config --policy performance --device {device}", pman,
                                   exp_exc=Error)

    _TestsPropsCommonCmdl.run_pepc(f"aspm config --policy performance --l1-aspm badval --device "
                                   f"{device}", pman, exp_exc=Error)

    # Display the current L1 ASPM state and ASPM policy without changing them.
    _TestsPropsCommonCmdl.run_pepc(f"aspm config --l1-aspm --device {device}", pman)
    _TestsPropsCommonCmdl.run_pepc(f"aspm config --policy --l1-aspm --device {device}", pman)

    if not pman.has_su():
        pytest.skip("Superuser or passwordless sudo access is required")

    # Toggle through all valid state values.
    vals = ("on", "off", "enable", "disable", "true", "false")
    for val in vals:
        _TestsPropsCommonCmdl.run_pepc(f"aspm config --l1-aspm {val} --device {device}", pman)

    _TestsPropsCommonCmdl.run_pepc(f"aspm config --policy performance --l1-aspm on "
                                   f"--device {device}", pman)

class _NoCreateSysfsProcessManager(LocalProcessManager.LocalProcessManager):
    """
    A local process manager that fails opening files for writing with 'ErrorPermissionDenied',
    like sysfs does for a missing file, and that has only the paths in 'existing'.
    """

    def __init__(self, existing: frozenset[str]):
        """
        Initialize a class instance.

        Args:
            existing: The paths that exist.
        """

        super().__init__()
        self._existing = existing

    def open(self, path: str | Path, mode: str, su: bool = False) -> IO[str]:
        """Raise 'ErrorPermissionDenied'."""
        raise ErrorPermissionDenied(f"Permission denied to open '{path}' with mode '{mode}'")

    def exists(self, path: str | Path, su: bool = False) -> bool:
        """Return 'True' if 'path' is in 'existing'."""
        return str(path) in self._existing

def _get_l1_toggle_error(addr: str, existing: frozenset[str]) -> Error:
    """
    Enable L1 ASPM for a PCI device, with only the paths in 'existing' present, and return the
    raised error.

    Args:
        addr: The PCI device address.
        existing: The paths that exist.

    Returns:
        The error raised by 'toggle_l1_state()'.
    """

    with _NoCreateSysfsProcessManager(existing) as pman, ASPM.ASPM(pman=pman) as aspm:
        with pytest.raises(Error) as excinfo:
            aspm.toggle_l1_state(addr, True)

        return excinfo.value

def test_aspm_l1_missing_file():
    """
    Test that 'toggle_l1_state()' reports a missing L1 ASPM sysfs file as not supported, although
    sysfs refuses to create the file with "permission denied".
    """

    addr = "0000:00:00.0"
    devpath = f"/sys/bus/pci/devices/{addr}"
    l1_path = f"{devpath}/link/l1_aspm"

    err = _get_l1_toggle_error(addr, frozenset({devpath}))
    assert isinstance(err, ErrorNotSupported), f"Unexpected error:\n{err}"

    # When the file exists, the permission error is a real one.
    err = _get_l1_toggle_error(addr, frozenset({devpath, l1_path}))
    assert isinstance(err, ErrorPermissionDenied), f"Unexpected error:\n{err}"
    assert "Sysfs file write operation failed" in str(err)

    # When the PCI device does not exist, report that it was not found.
    err = _get_l1_toggle_error(addr, frozenset())
    assert not isinstance(err, (ErrorNotSupported, ErrorPermissionDenied)), \
           f"Unexpected error:\n{err}"
    assert "PCI device was not found" in str(err)
