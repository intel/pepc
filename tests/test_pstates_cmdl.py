#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2021-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test 'pepc pstates' command-line options."""

from __future__ import annotations

import contextlib
import typing
from types import MappingProxyType

import pytest

from pepclibs import CPUInfo, CPUOnline, PStates
from pepclibs.helperlibs import Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat, ErrorNotSupported
from pepclibs.PStates import ErrorTryAnotherMechanism
from tests import _TestCommon, _TestPropsCommonCmdl

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Final

    from pepclibs.CPUInfoTypes import ScopeNameType
    from pepclibs.helperlibs.Exceptions import ExceptionTypeType
    from tests._TestPropsCommonCmdl import PropsCmdlTestParamsTypedDict

# If the '--mechanism' option is present, the command may fail because the mechanism may not be
# supported. Ignore these failures.
_IGNORE: Final[MappingProxyType[ExceptionTypeType, str]] = MappingProxyType({
    ErrorNotSupported: "",
    ErrorTryAnotherMechanism: "--mechanism",
})

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[PropsCmdlTestParamsTypedDict, None, None]:
    """
    Yield a dictionary containing parameters required for the tests.

    Args:
        hostspec: The host specification/name to create a process manager for. If the hostspec
                  starts with "emulation:", it indicates an emulated environment.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary with test parameters.
    """

    with _TestCommon.get_pman(hostspec, username=username) as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        with CPUOnline.CPUOnline(pman=pman, cpuinfo=cpuinfo) as cpuonline:
            # Online all CPUs before capturing the topology, so test parameters reflect the
            # complete CPU set regardless of the initial system state.
            cpuonline.online(cpus="all")
        params = _TestCommon.build_params(pman)
        yield _TestPropsCommonCmdl.extend_params(params, pobj, cpuinfo)

def _get_good_info_opts(sname: ScopeNameType = "package") -> Generator[str, None, None]:
    """
    Return valid command-line options for testing 'pepc pstates info'.

    Args:
        sname: Scope name indicating the topology level for which to generate options.

    Yields:
        Command-line option strings suitable for the specified scope.
    """

    if sname == "global":
        opts: tuple[str, ...] = ("",
                                 "--turbo",
                                 "--intel-pstate-mode",
                                 "--governor",
                                 "--governors",
                                 "--governors --turbo")
        yield from opts
    elif sname == "package":
        opts = ("--bus-clock",
                "--epp")
        yield from opts
    elif sname == "CPU":
        opts = ("--min-freq",
                "--base-freq",
                "--epp",
                "--epp --base-freq",
                "--max-freq-limit")
        yield from opts
    else:
        assert False, f"BUG: Bad scope name {sname}"

def test_pstates_info(params: PropsCmdlTestParamsTypedDict):
    """
    Test the 'pepc pstates info' command.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    for opt in _get_good_info_opts(sname="CPU"):
        for mopt in _TestPropsCommonCmdl.get_mechanism_opts(params):
            for cpu_opt in _TestPropsCommonCmdl.get_good_optarget_opts(params, sname="global"):
                cmd = f"pstates info {opt} {cpu_opt} {mopt}"
                _TestPropsCommonCmdl.run_pepc(cmd, pman, ignore=_IGNORE)

    for cpu_opt in _TestPropsCommonCmdl.get_bad_optarget_opts(params):
        _TestPropsCommonCmdl.run_pepc(f"pstates info {cpu_opt}", pman, exp_exc=Error)

    _TestPropsCommonCmdl.run_pepc("pstates info --mechanisms ,", pman, exp_exc=ErrorBadFormat)

    # Cover '--list-mechanisms'.
    _TestPropsCommonCmdl.run_pepc("pstates info --list-mechanisms", pman)

def _get_good_config_freq_opts(sname: ScopeNameType = "CPU") -> Generator[str, None, None]:
    """
    Yield valid frequency configuration options for testing the 'pepc pstates config' command.

    Args:
        sname: Scope name indicating the topology level for which to generate options.

    Yields:
        Command-line option strings suitable for the specified scope.
    """

    if sname == "CPU":
        opts = ("--min-freq",
                "--max-freq",
                "--min-freq --max-freq",
                "--min-freq min",
                "--max-freq min",
                "--max-freq max",
                "--min-freq min --max-freq max",
                "--max-freq max --min-freq min",
                "--max-freq base",
                "--max-freq hfm",
                "--min-freq base",
                "--min-freq hfm")
        yield from opts
    else:
        assert False, f"BUG: Bad scope name {sname}"

def test_pstates_config_freq_good(params: PropsCmdlTestParamsTypedDict):
    """
    Test the 'pepc pstates config' command with good frequency options.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    for opt in _get_good_config_freq_opts(sname="CPU"):
        for mopt in _TestPropsCommonCmdl.get_mechanism_opts(params, allow_readonly=True):
            cmd = f"pstates config {opt} {mopt}"
            _TestPropsCommonCmdl.run_pepc(cmd, pman, ignore=_IGNORE)

def _get_bad_config_freq_opts() -> Generator[str, None, None]:
    """
    Generate invalid frequency command-line options for testing 'pepc pstates config'.

    Yields:
        Invalid frequency command-line option strings.
    """

    opts = ("--min-freq 1000ghz",
            "--max-freq 3",
            "--max-freq hfm --mechanism kuku",
            "--min-freq maximum",
            "--min-freq max --max-freq min")
    yield from opts

def test_pstates_config_freq_bad(params: PropsCmdlTestParamsTypedDict):
    """
    Test the 'pepc pstates config' command with bad frequency options.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    for opt in _get_bad_config_freq_opts():
        _TestPropsCommonCmdl.run_pepc(f"pstates config {opt}", pman, exp_exc=Error)

    for opt in _get_good_config_freq_opts():
        for cpu_opt in _TestPropsCommonCmdl.get_bad_optarget_opts(params):
            _TestPropsCommonCmdl.run_pepc(f"pstates config {opt} {cpu_opt}", pman, exp_exc=Error)

def _get_good_config_non_freq_opts(params: PropsCmdlTestParamsTypedDict,
                                   sname: ScopeNameType = "package") -> Generator[str, None, None]:
    """
    Yield valid non-frequency configuration options for testing the 'pepc pstates config' command.

    Args:
        params: The test parameters dictionary.
        sname: Scope name indicating the topology level for which to generate options.

    Yields:
        Command-line option string suitable for testing 'pepc pstates config'.
    """

    cpu = 0
    pobj = params["pobj"]

    if sname == "global":
        with contextlib.suppress(ErrorNotSupported):
            if pobj.get_cpu_prop("hwp", cpu)["val"] == "off":
                # The "off" mode is not supported when HWP is enabled.
                yield "--intel-pstate-mode off"

        # Note, the last mode is intentionally something else but "off", because in "off" mode
        # many options do not work. For example, switching turbo on/off does not work in the
        # "off" mode.
        opts: tuple[str, ...] = ("--intel-pstate-mode",
                                 "--intel-pstate-mode passive",
                                 "--turbo",
                                 "--turbo enable",
                                 "--turbo OFF")
        yield from opts

        yield "--governor"

    with contextlib.suppress(ErrorNotSupported):
        governors = pobj.get_cpu_prop("governors", cpu)["val"]
        if typing.TYPE_CHECKING:
            assert isinstance(governors, list)
        for governor in governors:
            yield f"--governor {governor}"

    opts = ("--epp",
            "--epp 0",
            "--epp 128",
            "--epp performance",
            "--epb",
            "--epb 0",
            "--epb 15",
            "--epb performance")
    yield from opts

def test_pstates_config_non_freq_good(params: PropsCmdlTestParamsTypedDict):
    """
    Test valid 'pepc pstates config' command options, not related to CPU frequency.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    for opt in _get_good_config_non_freq_opts(params, sname="CPU"):
        for cpu_opt in _TestPropsCommonCmdl.get_good_optarget_opts(params, sname="CPU"):
            for mopt in _TestPropsCommonCmdl.get_mechanism_opts(params, allow_readonly=False):
                cmd = f"pstates config {opt} {cpu_opt} {mopt}"
                _TestPropsCommonCmdl.run_pepc(cmd, pman, ignore=_IGNORE)

    for opt in _get_good_config_non_freq_opts(params, sname="global"):
        for cpu_opt in _TestPropsCommonCmdl.get_good_optarget_opts(params, sname="global"):
            cmd = f"pstates config {opt} {cpu_opt}"
            _TestPropsCommonCmdl.run_pepc(cmd, pman, ignore=_IGNORE)

def _get_bad_config_non_freq_opts(sname: ScopeNameType = "package") -> Generator[str, None, None]:
    """
    Generate invalid non-frequency configuration options for 'pepc pstates config' command.

    Args:
        sname: Scope name indicating the topology level for which to generate options.

    Yields:
        Invalid command-line option for 'pepc pstates config'.
    """

    if sname == "global":
        opts = ("--intel-pstate-mode Dagny",
                "--turbo 1",
                "--governor savepower",
                "--epp 256",
                "--epp green_tree",
                "--epb 16",
                "--epb green_tree")
        yield from opts

def test_pstates_config_non_freq_bad(params: PropsCmdlTestParamsTypedDict):
    """
    Test invalid 'pepc pstates config' command options, not related to CPU frequency.

    Args:
        params: The test parameters dictionary.
    """

    pman = params["pman"]

    for opt in _get_bad_config_non_freq_opts(sname="package"):
        _TestPropsCommonCmdl.run_pepc(f"pstates config {opt}", pman, exp_exc=Error)

    for opt in _get_bad_config_non_freq_opts(sname="global"):
        _TestPropsCommonCmdl.run_pepc(f"pstates config {opt}", pman, exp_exc=Error)

def _set_freq_pairs(params: PropsCmdlTestParamsTypedDict, min_pname: str, max_pname: str) -> None:
    """
    Set minimum and maximum CPU frequency pairs, validating how the order is handled.

    Args:
        params: The test parameters dictionary.
        min_pname: Name of the property for the minimum frequency.
        max_pname: Name of the property for the maximum frequency.
    """

    cpu = 0
    pman = params["pman"]
    pobj = params["pobj"]

    try:
        pvinfo = pobj.get_cpu_prop("frequencies", cpu)
    except ErrorNotSupported:
        pytest.skip("Property 'frequencies' is not supported")

    frequencies = pvinfo["val"]
    if typing.TYPE_CHECKING:
        assert isinstance(frequencies, list)
    if len(frequencies) < 2:
        pytest.skip("Fewer than 2 CPU frequencies are available")

    freq0 = frequencies[0]
    freq1 = frequencies[1]
    freq2 = frequencies[-2]
    freq3 = frequencies[-1]

    min_opt = f"--{min_pname.replace('_', '-')}"
    max_opt = f"--{max_pname.replace('_', '-')}"

    sname = pobj.get_sname(min_pname)

    siblings = params["cpuinfo"].get_cpu_siblings(0, sname)
    cpus_opt = f"--cpus {Trivial.rangify(siblings)}"

    # [Min ------------------ Max ----------------------------------------------------------]
    freq_opts = f"{min_opt} {freq0} {max_opt} {freq1}"
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} {freq_opts}", pman)

    # [-------------------------------------------------------- Min -------------------- Max]
    freq_opts = f"{min_opt} {freq2} {max_opt} {freq3}"
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} {freq_opts}", pman)

    # [Min ------------------ Max ----------------------------------------------------------]
    freq_opts = f"{min_opt} {freq0} {max_opt} {freq1}"
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} {freq_opts}", pman)

def test_pstates_hwp_perf_set_order(params: PropsCmdlTestParamsTypedDict):
    """
    Test setting HWP minimum and maximum performance levels in different orders, and setting
    values outside the HWP lowest and highest performance levels.

    Args:
        params: The test parameters dictionary.
    """

    cpu = 0
    pman = params["pman"]
    pobj = params["pobj"]

    if not pobj.prop_is_supported_cpu("hwp_min_perf", cpu):
        pytest.skip("Property 'hwp_min_perf' is not supported")

    lowest = pobj.get_cpu_prop("hwp_lowest_perf", cpu)["val"]
    highest = pobj.get_cpu_prop("hwp_highest_perf", cpu)["val"]
    if typing.TYPE_CHECKING:
        assert isinstance(lowest, int) and isinstance(highest, int)
    if highest - lowest < 3:
        pytest.skip("Fewer than 4 HWP performance levels are available")

    cpus_opt = f"--cpus {cpu}"
    low_opts = f"--hwp-min-perf {lowest} --hwp-max-perf {lowest + 1}"
    high_opts = f"--hwp-min-perf {highest - 1} --hwp-max-perf {highest}"

    # Moving both levels up or down requires setting them in the right order.
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} {low_opts}", pman)
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} {high_opts}", pman)
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} {low_opts}", pman)

    # A minimum level above the current maximum level, alone, must fail.
    _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} --hwp-min-perf {highest}", pman,
                                  exp_exc=Error)

    for val in (lowest - 1, highest + 1):
        if val < 0:
            continue
        _TestPropsCommonCmdl.run_pepc(f"pstates config {cpus_opt} --hwp-max-perf {val}", pman,
                                      exp_exc=Error)

def test_pstates_frequency_set_order(params: PropsCmdlTestParamsTypedDict):
    """
    Test setting minimum and maximum frequency values in different orders. Since the system
    minimum and maximum frequencies may be configured in various ways, care must be taken when
    updating both values simultaneously.

    Args:
        params: The test parameters dictionary.
    """

    cpu = 0
    cpuinfo = params["cpuinfo"]
    pobj = params["pobj"]

    # When Turbo is disabled, the max frequency may be limited.
    if pobj.prop_is_supported_cpu("turbo", cpu):
        sname = pobj.get_sname("turbo")
        siblings = cpuinfo.get_cpu_siblings(0, sname)
        pobj.set_prop_cpus("turbo", "on", siblings)

    if pobj.prop_is_supported_cpu("min_freq", cpu):
        _set_freq_pairs(params, "min_freq", "max_freq")

def test_pstates_config_partial_failure():
    """
    Test that when one of several properties fails, the properties set before it are applied, and
    the error names the properties that were set and those that were not.
    """

    cpu = 0

    with _TestCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pobj:
        highest = pobj.get_cpu_prop("hwp_highest_perf", cpu)["val"]
        if typing.TYPE_CHECKING:
            assert isinstance(highest, int)

        opts = f"--cpus {cpu} --governor performance --hwp-min-perf {highest + 1}"
        with pytest.raises(Error) as excinfo:
            _TestPropsCommonCmdl.run_pepc(f"pstates config {opts}", pman, re_raise=True)

        errmsg = str(excinfo.value)
        assert "Properties that were set: 'governor'." in errmsg, \
               f"The error does not name the set properties:\n{errmsg}"
        assert "Properties that were not set: 'hwp_min_perf'." in errmsg, \
               f"The error does not name the properties that were not set:\n{errmsg}"

        with PStates.PStates(pman=pman, cpuinfo=cpuinfo) as new_pobj:
            governor = new_pobj.get_cpu_prop("governor", cpu)["val"]
        assert governor == "performance", \
               f"Governor of CPU {cpu} is '{governor}', expected 'performance'"
