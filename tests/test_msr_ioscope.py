#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test the 'msr-ioscope' tool."""

from __future__ import annotations

from pepclibs import CPUInfo
from pepclibs.msr import MSR
from pepctools import _MSRIOScope
from tests import _TestsCommon


def test_detect_ioscope_not_cpu0():
    """
    Test I/O scope detection with a CPU other than CPU 0. Every CPU of an emulated host has its own
    MSR values, so the detected I/O scope is "CPU".
    """

    # The 'MSR_HWP_REQUEST' minimum performance bits.
    addr = 0x774
    bits = [7, 0]
    values = (1, 2)

    with _TestsCommon.get_pman("emulation:spr1") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         MSR.MSR(cpuinfo, pman=pman, enable_cache=False) as msr:
        cpu = cpuinfo.get_cpus()[-1]

        # pylint: disable-next=protected-access
        sname = _MSRIOScope._detect_msr_bits_range_ioscope(cpuinfo, msr, addr, bits, values, cpu)
        assert sname == "CPU", f"Detected I/O scope '{sname}' for CPU {cpu}, expected 'CPU'"
