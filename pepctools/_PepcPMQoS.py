# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Implement the 'pepc pmqos' command.

Public functions overview.

    - 'pmqos_info_command()': Implement the 'pepc pmqos info' command.
    - 'pmqos_config_command()': Implement the 'pepc pmqos config' command.
"""

from __future__ import annotations

import contextlib
import typing

from pepclibs import CPUInfo, PMQoS, _SysfsIO
from pepclibs.helperlibs import Logging
from pepclibs.helperlibs.Exceptions import Error
from pepctools import _PepcCommon, _PepcPrinter, _PepcSetter

if typing.TYPE_CHECKING:
    import argparse

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepctools._PepcPrinter import PrintFormatType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def pmqos_info_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'pmqos info' command which displays PM QoS properties.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _PepcCommon.get_props_cmdline_args(args)

    # The output format to use.
    fmt: PrintFormatType = "yaml" if cmdl["yaml"] else "human"

    with contextlib.ExitStack() as stack:
        cpuinfo = CPUInfo.CPUInfo(pman=pman)
        stack.enter_context(cpuinfo)

        pobj = PMQoS.PMQoS(pman=pman, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        pprinter = _PepcPrinter.PMQoSPrinter(pobj, cpuinfo, fmt=fmt)
        stack.enter_context(pprinter)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)

        printed = pprinter.print_props_info(cmdl["oargs"], optar, mnames=mnames)
        if not cmdl["yaml"]:
            _PepcCommon.report_unprinted_props(printed, pprinter.denied_pnames, "PM QoS", pman)

def pmqos_config_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'pmqos config' command which sets or displays PM QoS properties of the target
    host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _PepcCommon.get_props_cmdline_args(args)

    if not cmdl["oargs"]:
        raise Error("Please, provide a configuration option")

    spinfo, print_opts = _PepcCommon.split_config_oargs(cmdl["oargs"])
    for optname in ("latency_limit", "global_latency_limit"):
        if optname in spinfo:
            spinfo[optname]["default_unit"] = "us"

    with contextlib.ExitStack() as stack:
        cpuinfo = CPUInfo.CPUInfo(pman=pman)
        stack.enter_context(cpuinfo)

        sysfs_io = _SysfsIO.SysfsIO(pman=pman)
        stack.enter_context(sysfs_io)

        pobj = PMQoS.PMQoS(pman=pman, sysfs_io=sysfs_io, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)
        for pname_spinfo in spinfo.values():
            pname_spinfo["mnames"] = mnames

        printer = _PepcPrinter.PMQoSPrinter(pobj, cpuinfo)
        stack.enter_context(printer)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)

        if print_opts:
            printer.print_props(print_opts, optar, mnames=mnames)

        if spinfo:
            setter = _PepcSetter.PMQoSSetter(pman, pobj, cpuinfo, printer, sysfs_io=sysfs_io)
            stack.enter_context(setter)
            setter.set_props(spinfo, optar)

    if spinfo:
        _PepcCommon.check_tuned_presence(pman)
