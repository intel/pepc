#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test 'pepc pmqos' command-line options."""

from __future__ import annotations

import io
import typing
from pathlib import Path

import pytest

from pepclibs import CPUInfo, PMQoS
from pepclibs._PropsClassBase import ErrorTryAnotherMechanism
from pepclibs.helperlibs import YAML
from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat, ErrorNotSupported
from tests import _TestCommon, _TestPropsCommonCmdl

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import cast

    from tests._TestCommon import CommonTestParamsTypedDict

    class _TestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary.

        Attributes:
            cpuinfo: A 'CPUInfo.CPUInfo' object.
            pobj: A 'PMQoS.PMQoS' object.
            cpus: All CPU numbers in the system.
        """

        cpuinfo: CPUInfo.CPUInfo
        pobj: PMQoS.PMQoS
        cpus: list[int]

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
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

    with _TestCommon.get_pman(hostspec, username=username) as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         PMQoS.PMQoS(pman=pman, cpuinfo=cpuinfo) as pobj:
        params = _TestCommon.build_params(pman)

        if typing.TYPE_CHECKING:
            params = cast(_TestParamsTypedDict, params)

        params["pobj"] = pobj
        params["cpuinfo"] = cpuinfo

        allcpus = cpuinfo.get_cpus()
        params["cpus"] = allcpus

        yield params

def test_pmqos_info(params: _TestParamsTypedDict):
    """
    Test the 'pepc pmqos info' command.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]

    _TestPropsCommonCmdl.run_pepc("pmqos info", pman)
    _TestPropsCommonCmdl.run_pepc("pmqos info --cpus 0", pman)

    pobj = params["pobj"]
    for mname in pobj.mechanisms:
        _TestPropsCommonCmdl.run_pepc(f"pmqos info --mechanisms {mname}", pman)

    # Check that 'pmqos info' reads the property via the mechanism given in '--mechanisms'.
    if pobj.prop_is_supported_cpu("latency_limit", 0):
        for mname in pobj.mechanisms:
            cmd = f"pmqos info --cpus 0 --latency-limit --yaml --mechanisms {mname}"
            stdout, _ = _TestPropsCommonCmdl.run_pepc(cmd, pman, capture_output=True)
            info = YAML.load(Path("pepc-pmqos-info.yml"), fobj=io.StringIO(stdout))
            used_mname = info["latency_limit"]["mechanism"]
            assert used_mname == mname, \
                   f"'pepc {cmd}' used mechanism '{used_mname}', expected '{mname}'"

    _TestPropsCommonCmdl.run_pepc("pmqos info --mechanisms foo", pman, exp_exc=ErrorNotSupported)
    _TestPropsCommonCmdl.run_pepc("pmqos info --mechanisms ,", pman, exp_exc=ErrorBadFormat)

def _get_good_config_opts(params: _TestParamsTypedDict) -> Generator[str, None, None]:
    """
    Yield valid command-line options for testing 'pepc pmqos config'.

    Args:
        params: The test parameters.

    Yields:
        Valid command-line options for 'pepc pmqos config'.
    """

    cpu = 0
    pobj = params["pobj"]

    if pobj.prop_is_supported_cpu("latency_limit", cpu):
        yield "--latency-limit"
        yield "--latency-limit 100us"
        yield "--latency-limit 100ms"

def test_pmqos_config_good(params: _TestParamsTypedDict):
    """
    Verify that the 'pepc pmqos config' command works correctly with valid options.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]

    for opt in _get_good_config_opts(params):
        cmd = f"pmqos config {opt} --cpus 0"
        _TestPropsCommonCmdl.run_pepc(cmd, pman)

def _get_bad_config_opts() -> Generator[str, None, None]:
    """
    Yield invalid command-line options for testing the 'pepc pmqos config'.

    Yields:
        Invalid options for 'pepc pmqos config'.
    """

    yield "--latency-limit 5mb"
    yield "--latency-limit 1Hz"

def test_pmqos_config_bad(params: _TestParamsTypedDict):
    """
    Verify that the 'pepc pmqos config' command works correctly with invalid options.

    Args:
        params: The test parameters.
    """

    pman = params["pman"]

    for opt in _get_bad_config_opts():
        _TestPropsCommonCmdl.run_pepc(f"pmqos config {opt}", pman, exp_exc=Error)
        _TestPropsCommonCmdl.run_pepc(f"pmqos config --cpus 0 {opt}", pman, exp_exc=Error)

    cmd = "pmqos config --cpus 0 --mechanisms foo --latency-limit 100us"
    _TestPropsCommonCmdl.run_pepc(cmd, pman, exp_exc=ErrorNotSupported)

    # Setting a property via a mechanism it does not support must fail.
    pobj = params["pobj"]
    if pobj.prop_is_supported_cpu("latency_limit", 0):
        for mname in pobj.mechanisms:
            if mname in pobj.props["latency_limit"]["mnames"]:
                continue
            cmd = f"pmqos config --cpus 0 --mechanisms {mname} --latency-limit 100us"
            _TestPropsCommonCmdl.run_pepc(cmd, pman, exp_exc=ErrorTryAnotherMechanism)

            cmd = f"pmqos config --cpus 0 --mechanisms {mname} --latency-limit"
            stdout, _ = _TestPropsCommonCmdl.run_pepc(cmd, pman, capture_output=True)
            assert "not supported" in stdout, \
                   f"'pepc {cmd}' printed a value via mechanism '{mname}', which does not " \
                   f"support it:\n{stdout}"
