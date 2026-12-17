#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the public methods of the '_DieInfo' module."""

from __future__ import annotations

import typing

import pytest

from pepclibs import TPMI, CPUInfo, CPUModels, ProcCpuinfo, _DieInfo
from pepclibs.helperlibs import EmulProcessManager
from pepclibs.helperlibs.Exceptions import ErrorIO, ErrorPermissionDenied
from pepclibs.msr import _SimpleMSR
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import Any, cast

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from tests._TestsCommon import CommonTestParamsTypedDict

    class _TestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary.

        Attributes:
            dieinfo: A '_DieInfo' instance.
        """

        dieinfo: _DieInfo.DieInfo

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Yield a dictionary containing parameters required for the tests.

    Args:
        hostspec: The host specification/name to create a process manager for. If the hostspec
                  starts with "emulation:", it indicates an emulated environment.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary with test parameters.
    """

    with _TestsCommon.get_pman(hostspec, username=username) as pman:
        proc_cpuinfo = ProcCpuinfo.get_proc_cpuinfo(pman)

        # TODO: Cover compute dies as well.
        if proc_cpuinfo["vfm"] not in CPUModels.MODELS_WITH_NONCOMP_DIES:
            pytest.skip(f"The CPU model '{proc_cpuinfo['vfm']}' does not support non-compute dies")

        params = _TestsCommon.build_params(pman)
        if typing.TYPE_CHECKING:
            params = cast(_TestParamsTypedDict, params)

        with _DieInfo.DieInfo(pman) as dieinfo:
            params["dieinfo"] = dieinfo
            yield params

def test_get_noncomp_dies(params: _TestParamsTypedDict):
    """Test the 'get_noncomp_dies()' method returns properly sorted package and die numbers."""

    pman = params["pman"]
    dieinfo = params["dieinfo"]

    proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman)
    noncomp_dies = dieinfo.get_noncomp_dies(proc_percpuinfo)
    if not noncomp_dies:
        pytest.skip("No non-compute dies found, cannot test 'get_noncomp_dies()'")

    # Ensure the ascending package and die numbers.
    assert list(noncomp_dies) == sorted(noncomp_dies), \
           "The package numbers returned by 'get_noncomp_dies()' are not in ascending order"
    for package, dies in noncomp_dies.items():
        assert dies == sorted(dies), \
               f"The die numbers for package {package} returned by 'get_noncomp_dies()' are not " \
               f"in ascending order"

    # Verify that all packages are present by comparing with cpuinfo. Test 'get_tpmi()' at the same
    # time.
    with CPUInfo.CPUInfo(pman=params["pman"], dieinfo=dieinfo) as cpuinfo:
        packages = cpuinfo.get_packages()
        assert set(noncomp_dies) == set(packages), \
               "Package numbers from 'get_noncomp_dies()' don't match packages from CPUInfo"

        compute_dies = cpuinfo.get_compute_dies()

        for package, dies in noncomp_dies.items():
            compute_dies_set = set(compute_dies[package])
            noncomp_dies_set = set(dies)
            overlap = compute_dies_set.intersection(noncomp_dies_set)
            assert not overlap, f"Non-compute die numbers overlap with compute die numbers " \
                                f"in package {package}: {overlap}"

def test_get_noncomp_dies_info(params: _TestParamsTypedDict):
    """
    Test the 'get_noncomp_dies_info()' method returns consistent information with
    'get_noncomp_dies()'.
    """

    pman = params["pman"]
    dieinfo = params["dieinfo"]

    # Verify that the returned information is consistent with 'get_noncomp_dies()'.
    proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman)
    noncomp_dies = dieinfo.get_noncomp_dies(proc_percpuinfo)
    noncomp_dies_info = dieinfo.get_noncomp_dies_info(proc_percpuinfo)

    assert list(noncomp_dies) == list(noncomp_dies_info), \
           "The package numbers returned by 'get_noncomp_dies()' and 'get_noncomp_dies_info()' " \
           "do not match"

    for package, dies_info in noncomp_dies_info.items():
        dies = list(dies_info)

        assert list(noncomp_dies[package]) == dies, \
               f"The die numbers for package {package} returned by 'get_noncomp_dies()' and " \
               f"'get_noncomp_dies_info()' do not match"

def test_compute_dies_discovery_error():
    """
    Test that after a failed compute die discovery, later calls raise the same error instead of
    returning empty die information, and that 'cpus_hotplugged()' makes the next call discover the
    dies again.
    """

    with EmulProcessManager.EmulProcessManager() as pman:
        pman.init_emul_data(_TestsCommon.get_emul_data_path("spr1"))
        proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman)

        with _DieInfo.DieInfo(pman) as dieinfo:
            expected = dieinfo.get_compute_dies(proc_percpuinfo)
        assert expected, "No compute dies found in the 'spr1' dataset"

        read_file = pman.read_file
        fail = True

        def _read_file(path: Path | str, *args: Any, **kwargs: Any) -> str:
            """Fail reading the die ID files while 'fail' is 'True'."""

            if fail and str(path).endswith("/die_id"):
                raise ErrorPermissionDenied(f"Permission denied: {path}")
            return read_file(path, *args, **kwargs)

        with _DieInfo.DieInfo(pman) as dieinfo, \
             pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(pman, "read_file", _read_file)

            with pytest.raises(ErrorPermissionDenied):
                dieinfo.get_compute_dies(proc_percpuinfo)

            # The cause of the failure is gone, but the error is cached.
            fail = False
            with pytest.raises(ErrorPermissionDenied):
                dieinfo.get_compute_dies_cpus(proc_percpuinfo)

            dieinfo.cpus_hotplugged()
            compute_dies = dieinfo.get_compute_dies(proc_percpuinfo)
            assert compute_dies == expected, \
                   f"Compute dies after 'cpus_hotplugged()' are {compute_dies}, expected " \
                   f"{expected}"

def test_noncomp_dies_tpmi_error(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a TPMI initialization error is reported on every non-compute die discovery attempt,
    with the original error type.
    """

    def _tpmi_init(*_args: Any, **_kwargs: Any):
        """Fail as if reading TPMI debugfs files failed."""

        raise ErrorIO("I/O error: TPMI debugfs")

    monkeypatch.setattr(TPMI, "TPMI", _tpmi_init)

    with EmulProcessManager.EmulProcessManager() as pman:
        pman.init_emul_data(_TestsCommon.get_emul_data_path("gnr0"))
        proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman)

        with _DieInfo.DieInfo(pman) as dieinfo:
            for _ in range(2):
                with pytest.raises(ErrorIO):
                    dieinfo.get_noncomp_dies(proc_percpuinfo)

def test_noncomp_dies_tpmi_permission_denied(monkeypatch: pytest.MonkeyPatch):
    """
    Test that when TPMI is not accessible, 'DieInfo' reports no non-compute dies and still discovers
    the compute dies.
    """

    with EmulProcessManager.EmulProcessManager() as pman:
        pman.init_emul_data(_TestsCommon.get_emul_data_path("gnr0"))
        proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman)

        with _DieInfo.DieInfo(pman) as dieinfo:
            expected = dieinfo.get_compute_dies(proc_percpuinfo)
        assert expected, "No compute dies found in the 'gnr0' dataset"

        def _tpmi_init(*_args: Any, **_kwargs: Any):
            """Fail as if TPMI debugfs files are not accessible."""

            raise ErrorPermissionDenied("Permission denied: TPMI debugfs")

        monkeypatch.setattr(TPMI, "TPMI", _tpmi_init)

        with _DieInfo.DieInfo(pman) as dieinfo:
            noncomp_dies = dieinfo.get_noncomp_dies(proc_percpuinfo)
            assert not noncomp_dies, \
                   f"Non-compute dies without TPMI access are {noncomp_dies}, expected none"

            all_dies = dieinfo.get_all_dies(proc_percpuinfo)
            assert all_dies == expected, \
                   f"All dies without TPMI access are {all_dies}, expected the compute dies " \
                   f"{expected}"

            all_dies_info = dieinfo.get_all_dies_info(proc_percpuinfo)
            assert list(all_dies_info) == list(expected), \
                   f"Packages in all dies info without TPMI access are {list(all_dies_info)}, " \
                   f"expected {list(expected)}"
            for package, dies_info in all_dies_info.items():
                assert list(dies_info) == expected[package], \
                       f"Dies in package {package} info without TPMI access are " \
                       f"{list(dies_info)}, expected the compute dies {expected[package]}"

def test_compute_dies_msr_error(monkeypatch: pytest.MonkeyPatch):
    """
    Test that a failure to access MSRs on a CPU that enumerates compute dies via
    'MSR_PM_LOGICAL_ID' is reported with the original error type.
    """

    class _FailingSimpleMSR(_SimpleMSR.SimpleMSR):
        """A 'SimpleMSR' class that fails as if the MSR device files are not accessible."""

        # pylint: disable-next=super-init-not-called
        def __init__(self, *_args: Any, **_kwargs: Any):
            """Raise 'ErrorPermissionDenied'."""

            raise ErrorPermissionDenied("Permission denied: MSR device")

    # Replace the class, not with a function, because the 'MSR' module sub-classes 'SimpleMSR'.
    monkeypatch.setattr(_SimpleMSR, "SimpleMSR", _FailingSimpleMSR)

    with EmulProcessManager.EmulProcessManager() as pman:
        pman.init_emul_data(_TestsCommon.get_emul_data_path("gnr0"))

        with CPUInfo.CPUInfo(pman=pman) as cpuinfo:
            proc_cpuinfo = cpuinfo.get_proc_cpuinfo()
            assert proc_cpuinfo["vfm"] in CPUModels.MODELS_WITH_HIDDEN_DIES, \
                   "The 'gnr0' dataset CPU does not enumerate compute dies via MSR"

            for _ in range(2):
                with pytest.raises(ErrorPermissionDenied):
                    cpuinfo.get_compute_dies()

def test_compute_dies_msr_closed(monkeypatch: pytest.MonkeyPatch):
    """
    Test that compute die discovery via 'MSR_PM_LOGICAL_ID' closes the MSR access object, so that
    an 'msr' driver loaded by the object does not stay loaded.
    """

    msrs: list[_RecordingSimpleMSR] = []

    class _RecordingSimpleMSR(_SimpleMSR.SimpleMSR):
        """A 'SimpleMSR' class that records its instances and whether they are closed."""

        def __init__(self, *args: Any, **kwargs: Any):
            """Initialize the instance and record it."""

            super().__init__(*args, **kwargs)
            self.closed = False
            msrs.append(self)

        def close(self):
            """Record closing and close the instance."""

            self.closed = True
            super().close()

    monkeypatch.setattr(_SimpleMSR, "SimpleMSR", _RecordingSimpleMSR)

    with EmulProcessManager.EmulProcessManager() as pman:
        pman.init_emul_data(_TestsCommon.get_emul_data_path("gnr0"))
        proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(pman)

        with _DieInfo.DieInfo(pman) as dieinfo:
            compute_dies = dieinfo.get_compute_dies(proc_percpuinfo)
            assert compute_dies, "No compute dies found in the 'gnr0' dataset"

            assert msrs, "Compute die discovery did not use 'SimpleMSR'"
            for msr in msrs:
                assert msr.closed, "Compute die discovery did not close the 'SimpleMSR' object"
