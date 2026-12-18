#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>

"""Test for the 'CStates' module."""

from __future__ import annotations

import contextlib
import io
import logging
import typing
from pathlib import Path

import pytest

from pepclibs import CPUIdle, CPUInfo, CStates
from pepclibs.helperlibs import LocalProcessManager, Trivial
from pepclibs.helperlibs.Exceptions import ErrorNotFound, ErrorNotSupported, ErrorPermissionDenied
from pepctools import _PepcPrinter
from tests import _TestsCommon, _TestsPropsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import cast

    from pepclibs.helperlibs._ProcessManagerTypes import LsdirSortbyType, LsdirTypedDict
    from tests._TestsPropsCommon import PropsTestParamsTypedDict

@pytest.fixture(name="params", scope="module", params=_TestsPropsCommon.get_enable_cache_param())
def get_params(hostspec: str,
               username: str,
               request: pytest.FixtureRequest) -> Generator[PropsTestParamsTypedDict, None, None]:
    """
    Yield a dictionary containing parameters required for the tests.

    Args:
        hostspec: The host specification/name to create a process manager for. If the hostspec
                  starts with "emulation:", it indicates an emulated environment.
        username: The username to use when connecting to a remote host.
        request: The pytest fixture request object.

    Yields:
        A dictionary with test parameters.
    """

    enable_cache = request.param

    with _TestsCommon.get_pman(hostspec, username=username) as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CStates.CStates(pman=pman, cpuinfo=cpuinfo, enable_cache=enable_cache) as pobj:
        params = _TestsCommon.build_params(pman)
        yield _TestsPropsCommon.extend_params(params, pobj, cpuinfo)

def _get_set_and_verify_data(params: PropsTestParamsTypedDict,
                             cpu: int) -> Generator[tuple[str, str | int], None, None]:
    """
    Yield property name and value pairs running various tests for the property and the value.

    Args:
        params: The test parameters.
        cpu: CPU to test property with.

    Yields:
        A pair containing the property name and the value to run a test with.
    """

    pobj = params["pobj"]

    # Current value of the property is not known, so we yield more than one value for each
    # property. This makes sure the property gets changed.
    bool_pnames = ("c1_demotion", "c1_undemotion", "c1e_autopromote", "cstate_prewake")
    for pname in bool_pnames:
        yield pname, "on"
        yield pname, "off"

    yield "epb", "0"
    yield "epb", "15"

    with contextlib.suppress(ErrorNotSupported):
        pvinfo = pobj.get_cpu_prop("governors", cpu)

        if typing.TYPE_CHECKING:
            governors = cast(list[str], pvinfo["val"])
        else:
            governors = pvinfo["val"]
        yield "governor", governors[0]
        yield "governor", governors[-1]

def test_cstates_set_and_verify(params: PropsTestParamsTypedDict):
    """
    Test setting and verifying C-state properties.

    Args:
        params: The test parameters.
    """

    props_vals = _get_set_and_verify_data(params, 0)
    _TestsPropsCommon.set_and_verify(params, props_vals, 0)

def test_cstates_get_all_props(params: PropsTestParamsTypedDict):
    """
    Verify 'get_cpu_prop()' works for all available properties.

    Args:
        params: The test parameters.
    """

    _TestsPropsCommon.verify_get_all_props(params, 0)

def test_cstates_prop_is_supported(params: PropsTestParamsTypedDict):
    """
    Verify that the 'prop_is_supported_*()' methods agree with the 'get_*_prop()' methods.

    Args:
        params: The test parameters.
    """

    _TestsPropsCommon.verify_prop_is_supported(params, 0)

def test_cstates_set_props_mechanisms_bool(params: PropsTestParamsTypedDict):
    """
    Verify that 'set_prop_cpus()' works correctly for boolean.

    Args:
        params: The test parameters.
    """

    _TestsPropsCommon.verify_set_bool_props(params, 0)

def test_cstates_partial_scope_error(params: PropsTestParamsTypedDict):
    """
    Verify that setting core or die scope C-state properties on partial cores or dies fails.

    Args:
        params: The test parameters.
    """

    if not _TestsPropsCommon.verify_partial_scope_error(params, 0):
        pytest.skip("No writable core or die scope properties with multiple CPUs per scope")

def test_req_cstates(params: PropsTestParamsTypedDict) -> None:
    """
    Test requestable C-states API.

    Args:
        params: The test parameters.
    """

    if typing.TYPE_CHECKING:
        pobj = cast(CStates.CStates, params["pobj"])
    else:
        pobj = params["pobj"]

    cpu = params["cpuinfo"].get_cpus()[-1]

    try:
        driver = pobj.get_cpu_prop("idle_driver", cpu)["val"]
    except ErrorNotSupported:
        pytest.skip("Property 'idle_driver' is not supported")

    if driver == "none":
        pytest.skip("Idle driver is 'none'")

    csinfo = pobj.get_cpu_cstates_info(cpu)
    if driver == "intel_idle":
        assert "POLL" in csinfo, "'POLL' C-state is missing for the 'intel_idle' driver"
        assert csinfo["POLL"]["index"] == 0, "'POLL' C-state index is not 0"

    # Enable all C-states.
    pobj.enable_cstates(csnames="all", cpus="all")

    # Verify all C-states are enabled.
    for _, csinfo in pobj.get_cstates_info():
        for csname, info in csinfo.items():
            assert not info["disable"], f"C-state '{csname}' is not enabled"

    # Disable 'POLL' on one CPU.
    pobj.disable_cstates(csnames=("POLL",), cpus=[cpu])
    csinfo = pobj.get_cpu_cstates_info(cpu, csnames=("POLL",))
    assert csinfo["POLL"]["disable"], "'POLL' C-state is not disabled"
    assert len(csinfo) == 1, "More C-states returned than requested"

def test_print_cstates_differing_values(caplog: pytest.LogCaptureFixture):
    """
    Test that the requestable C-state output names the CPUs of C-state properties that differ
    between CPUs, and stays compact for properties that do not.
    """

    latency_path = "/sys/devices/system/cpu/cpu1/cpuidle/state2/latency"

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo:
        with pman.open(latency_path, "w") as fobj:
            fobj.write("5")

        with CStates.CStates(pman=pman, cpuinfo=cpuinfo) as pobj, \
             _PepcPrinter.CStatesPrinter(pobj, cpuinfo) as printer, \
             caplog.at_level(logging.INFO):
            printer.print_cstates(csnames=["C1E"])

    lines = [record.getMessage() for record in caplog.records]
    output = "\n".join(lines)

    latency_lines = [line for line in lines if "expected latency" in line]
    assert len(latency_lines) == 2, f"Expected 2 latency lines, got:\n{output}"
    assert any(line.endswith("'5 us' for CPU 1") for line in latency_lines), \
           f"No latency line for CPU 1:\n{output}"

    residency_lines = [line for line in lines if "target residency" in line]
    assert len(residency_lines) == 1 and " for " not in residency_lines[0], \
           f"Expected one residency line without CPUs:\n{output}"

def test_print_cstates_fobj(caplog: pytest.LogCaptureFixture):
    """Test that the human output to a file object has the same lines as the output to the log."""

    fobj = io.StringIO()

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CStates.CStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        with _PepcPrinter.CStatesPrinter(pobj, cpuinfo) as printer, caplog.at_level(logging.INFO):
            printer.print_cstates(csnames=["C1E"])
        with _PepcPrinter.CStatesPrinter(pobj, cpuinfo, fobj=fobj) as printer:
            printer.print_cstates(csnames=["C1E"])

    log_lines = [rec.getMessage() for rec in caplog.records if rec.name.endswith("._PepcPrinter")]
    assert len(log_lines) > 1, f"Expected several lines, got: {log_lines}"

    output = fobj.getvalue()
    assert output.endswith("\n"), f"No newline at the end of the output:\n{output!r}"
    assert output.splitlines() == log_lines, f"Output to a file object:\n{output}\n" \
                                             f"Output to the log:\n{log_lines}"

def test_cstates_info_cpu_without_cpuidle(monkeypatch: pytest.MonkeyPatch):
    """
    Test that C-states information is yielded for every requested CPU, including a CPU without a
    'cpuidle' sysfs directory.
    """

    no_cpuidle_path = Path("/sys/devices/system/cpu/cpu1/cpuidle")
    cpus = [0, 1, 2]

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CPUIdle.CPUIdle(pman=pman, cpuinfo=cpuinfo) as cpuidle:
        orig_lsdir = pman.lsdir

        def _lsdir(path: str | Path,
                   sort_by: LsdirSortbyType = "none",
                   reverse: bool = False,
                   su: bool = False) -> Generator[LsdirTypedDict, None, None]:
            """Report that CPU 1 has no 'cpuidle' directory."""

            if Path(path) == no_cpuidle_path:
                raise ErrorNotFound(f"No such directory '{path}'")
            yield from orig_lsdir(path, sort_by=sort_by, reverse=reverse, su=su)

        monkeypatch.setattr(pman, "lsdir", _lsdir)

        result = dict(cpuidle.get_cstates_info(cpus))

    assert list(result) == cpus, f"Got C-states information for CPUs {list(result)}, " \
                                 f"expected {cpus}"
    assert result[1] == {}, f"CPU 1 has no 'cpuidle' directory, but got: {result[1]}"
    assert result[0] and result[2], "CPUs 0 and 2 have no C-states information"

def _make_cpuidle_tree(basepath: Path):
    """
    Create a fake '/sys/devices/system/cpu' tree for C-state directory listing tests. CPU 0 has 12
    C-state directories and entries that are not C-state directories, CPU 1 has no 'cpuidle'
    directory, and CPU 2 has an empty one.

    Args:
        basepath: The directory to create the tree in.
    """

    cpuidle_path = basepath / "cpu0" / "cpuidle"
    for idx in range(12):
        (cpuidle_path / f"state{idx}").mkdir(parents=True)

    for name in ("state", "stateX", "driver"):
        (cpuidle_path / name).mkdir()
    (cpuidle_path / "state12").write_text("")

    (basepath / "cpu1").mkdir()
    (basepath / "cpu2" / "cpuidle").mkdir(parents=True)

@pytest.mark.parametrize("remote", (False, True), ids=("local", "remote"))
def test_cstate_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: bool):
    """
    Test that listing C-state directories gives the same result with the local host code and with
    the remote host code, which runs a Python script on the target host.
    """

    _make_cpuidle_tree(tmp_path)

    cpus = [2, 0, 1]
    cpuidle_path = tmp_path / "cpu0" / "cpuidle"
    expected: list[Path] = []
    for idx in range(12):
        expected.append(cpuidle_path / f"state{idx}")

    with LocalProcessManager.LocalProcessManager() as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CPUIdle.CPUIdle(pman=pman, cpuinfo=cpuinfo, enable_cache=False) as cpuidle:
        monkeypatch.setattr(cpuidle, "_sysfs_base", tmp_path)
        # Remote hosts run a script to list the directories. Run it on the local host.
        monkeypatch.setattr(pman, "is_remote", remote)

        # pylint: disable-next=protected-access
        result = list(cpuidle._get_cstate_dirs(cpus))

    assert result == expected, f"Bad C-state directories:\n{result}\nexpected:\n{expected}"

@pytest.mark.parametrize("remote", (False, True), ids=("local", "remote"))
def test_cstate_dirs_permission_denied(tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch,
                                       remote: bool):
    """
    Test that listing C-state directories raises 'ErrorPermissionDenied' for an unreadable
    'cpuidle' directory with the local host code and with the remote host code.
    """

    if Trivial.is_root():
        pytest.skip("The superuser can read a directory without read permissions")

    cpuidle_path = tmp_path / "cpu0" / "cpuidle"
    (cpuidle_path / "state0").mkdir(parents=True)
    cpuidle_path.chmod(0)

    try:
        with LocalProcessManager.LocalProcessManager() as pman, \
             CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
             CPUIdle.CPUIdle(pman=pman, cpuinfo=cpuinfo, enable_cache=False) as cpuidle:
            monkeypatch.setattr(cpuidle, "_sysfs_base", tmp_path)
            # Remote hosts run a script to list the directories. Run it on the local host.
            monkeypatch.setattr(pman, "is_remote", remote)

            with pytest.raises(ErrorPermissionDenied):
                # pylint: disable-next=protected-access
                list(cpuidle._get_cstate_dirs([0]))
    finally:
        cpuidle_path.chmod(0o755)

def test_reduce_cpus_ioscope_partial_group():
    """
    Test that reducing CPUs to one CPU per I/O scope group keeps a group whose first CPU is not
    in the CPU list.
    """

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CStates.CStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        siblings = cpuinfo.get_cpu_siblings(0, "core")
        assert len(siblings) > 1, f"CPU 0 has no core siblings: {siblings}"

        # Emulated hosts disable the I/O scope optimization, enable it for this test.
        # pylint: disable-next=protected-access
        pobj._enable_scope = True

        cpus = siblings[1:]
        # pylint: disable-next=protected-access
        reduced = pobj._reduce_cpus_ioscope(cpus, "core")
        assert reduced == [cpus[0]], f"Reduced CPUs {cpus} of core 0 to {reduced}, expected " \
                                     f"[{cpus[0]}]"
