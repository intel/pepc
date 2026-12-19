# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Implement the 'pepc pstates' command.

Public functions overview.

    - 'pstates_info_command()' - implement the 'pepc pstates info' command.
    - 'pstates_config_command()' - implement the 'pepc pstates config' command.
"""

from __future__ import annotations

import contextlib
import typing

from pepclibs import PStates, _SysfsIO
from pepclibs.helperlibs import Logging
from pepclibs.helperlibs.Exceptions import Error
from pepctools import _PepcCommon, _PepcPrinter, _PepcSetter

if typing.TYPE_CHECKING:
    import argparse

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepctools._PepcPrinter import PrintFormatType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def pstates_info_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'pstates info' command which displays P-state properties of the target host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _PepcCommon.get_props_cmdline_args(args)

    # The output format to use.
    fmt: PrintFormatType = "yaml" if cmdl["yaml"] else "human"

    with contextlib.ExitStack() as stack:
        cpuinfo = _PepcCommon.get_cpuinfo(pman, user_vfm=cmdl["override_cpu_model"])
        stack.enter_context(cpuinfo)

        pobj = PStates.PStates(pman=pman, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        pprinter = _PepcPrinter.PStatesPrinter(pobj, cpuinfo, fmt=fmt)
        stack.enter_context(pprinter)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)

        printed = pprinter.print_props_info(cmdl["oargs"], optar, mnames=mnames)
        if not cmdl["yaml"]:
            _PepcCommon.report_unprinted_props(printed, pprinter.denied_pnames, "P-states", pman)

def pstates_config_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'pstates config' command which sets or displays P-state properties of the target
    host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _PepcCommon.get_props_cmdline_args(args)

    if not cmdl["oargs"]:
        raise Error("Please, provide a configuration option")

    spinfo, print_opts = _PepcCommon.split_config_oargs(cmdl["oargs"])

    with contextlib.ExitStack() as stack:
        cpuinfo = _PepcCommon.get_cpuinfo(pman, user_vfm=cmdl["override_cpu_model"])
        stack.enter_context(cpuinfo)

        msr = _PepcCommon.get_msr(cpuinfo, pman)
        if msr:
            stack.enter_context(msr)

        sysfs_io = _SysfsIO.SysfsIO(pman=pman)
        stack.enter_context(sysfs_io)

        pobj = PStates.PStates(pman=pman, msr=msr, sysfs_io=sysfs_io, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)
        for pname_spinfo in spinfo.values():
            pname_spinfo["mnames"] = mnames

        printer = _PepcPrinter.PStatesPrinter(pobj, cpuinfo)
        stack.enter_context(printer)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)

        if print_opts:
            printer.print_props(print_opts, optar, mnames=mnames)

        if spinfo:
            setter = _PepcSetter.PStatesSetter(pman, pobj, cpuinfo, printer, msr=msr,
                                               sysfs_io=sysfs_io)
            stack.enter_context(setter)
            setter.set_props(spinfo, optar)

    if spinfo:
        _PepcCommon.check_tuned_presence(pman)
