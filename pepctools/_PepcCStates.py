# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Implement the 'pepc cstates' command.

Public functions overview.

    - 'cstates_info_command()': Implement the 'pepc cstates info' command.
    - 'cstates_config_command()': Implement the 'pepc cstates config' command.
"""

from __future__ import annotations

import contextlib
import typing

from pepclibs import CStates
from pepclibs.helperlibs import Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error
from pepctools import _PepcCommon, _PepcPrinter, _PepcSetter

if typing.TYPE_CHECKING:
    import argparse
    from typing import Literal

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepctools._PepcCommon import PropsCmdlineArgsTypedDict
    from pepctools._PepcPrinter import PrintFormatType

    class _InfoCmdlineArgsTypedDict(PropsCmdlineArgsTypedDict, total=False):
        """
        A typed dictionary for command-line arguments of the 'pepc cstates info' command.

        Attributes:
            csnames: List of C-state names to operate on, or "all" to indicate all available
                     C-states.
        """

        csnames: list[str] | Literal["all"]

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def _get_info_cmdline_args(args: argparse.Namespace) -> _InfoCmdlineArgsTypedDict:
    """
    Format the 'pepc cstates info' command-line arguments into a typed dictionary.

    Args:
        args: Command-line arguments namespace.

    Returns:
        A dictionary containing the parsed command-line arguments.
    """

    csnames: list[str] | Literal["all"]

    # 'args.csname' is "default" if '--csnames' option was not specified, and 'None' if it was
    # specified, but without an argument.
    if not args.csnames or args.csnames == "all":
        csnames = "all"
    elif args.csnames == "default":
        csnames = []
    else:
        csnames = Trivial.split_csv_line(args.csnames, allow_blank=False, what="C-state names")

    cmdl: _InfoCmdlineArgsTypedDict = {**_PepcCommon.get_props_cmdline_args(args)}
    cmdl["csnames"] = csnames

    return cmdl

def cstates_info_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'cstates info' command which displays C-state properties of the target host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _get_info_cmdline_args(args)

    # The output format to use.
    fmt: PrintFormatType = "yaml" if cmdl["yaml"] else "human"

    with contextlib.ExitStack() as stack:
        cpuinfo = _PepcCommon.get_cpuinfo(pman, user_vfm=cmdl["override_cpu_model"])
        stack.enter_context(cpuinfo)

        pobj = CStates.CStates(pman=pman, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        pprinter = _PepcPrinter.CStatesPrinter(pobj, cpuinfo, fmt=fmt)
        stack.enter_context(pprinter)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)
        cpus = optar.get_cpus()

        printed = 0
        if not cmdl["oargs"] and not cmdl["csnames"]:
            # No options were specified. Print all the information. Skip the unsupported ones as
            # they add clutter.
            printed += pprinter.print_cstates(csnames="all", cpus=cpus, mnames=mnames, group=True)

            printed += pprinter.print_props("all", optar, mnames=mnames, skip_unsupp_props=True,
                                            skip_unsupp_mechanisms=True, group=True)
        else:
            if cmdl["csnames"]:
                csnames = cmdl["csnames"]
                if cmdl["csnames"] is None:
                    csnames = "all"
                printed += pprinter.print_cstates(csnames=csnames, cpus=cpus, mnames=mnames)

            pnames = _PepcCommon.expand_subprops(cmdl["oargs"], pobj.props)
            if pnames:
                printed += pprinter.print_props(pnames, optar, mnames=mnames)

        if not cmdl["yaml"]:
            _PepcCommon.report_unprinted_props(printed, pprinter.denied_pnames, "C-state", pman)

def cstates_config_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'cstates config' command which sets or displays C-state properties of the target
    host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _PepcCommon.get_props_cmdline_args(args)

    if not cmdl["oargs"]:
        raise Error("Please, provide a configuration option")

    # The '--enable' and '--disable' options.
    enable_opts: dict[str, str] = {}

    # All the other options.
    oargs: dict[str, str] = {}

    for optname, optval in cmdl["oargs"].items():
        if optname in {"enable", "disable"}:
            enable_opts[optname] = optval
        else:
            oargs[optname] = optval

    spinfo, print_opts = _PepcCommon.split_config_oargs(oargs)

    with contextlib.ExitStack() as stack:
        cpuinfo = _PepcCommon.get_cpuinfo(pman, user_vfm=cmdl["override_cpu_model"])
        stack.enter_context(cpuinfo)

        msr = _PepcCommon.get_msr(cpuinfo, pman)
        if msr:
            stack.enter_context(msr)

        pobj = CStates.CStates(pman=pman, msr=msr, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)
        for pname_spinfo in spinfo.values():
            pname_spinfo["mnames"] = mnames

        printer = _PepcPrinter.CStatesPrinter(pobj, cpuinfo)
        stack.enter_context(printer)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)
        cpus = optar.get_cpus()

        all_cstates_printed = False
        for optname in list(enable_opts):
            if not enable_opts[optname]:
                # Handle the special case of '--enable' and '--disable' option without arguments. In
                # this case, print only the C-states enable/disable status.
                if not all_cstates_printed:
                    printer.print_cstates(csnames="all", cpus=cpus, mnames=mnames)
                    all_cstates_printed = True
                del enable_opts[optname]

        if print_opts:
            printer.print_props(print_opts, optar, mnames=mnames)

        if spinfo or enable_opts:
            setter = _PepcSetter.CStatesSetter(pman, pobj, cpuinfo, printer, msr=msr)
            stack.enter_context(setter)

            if enable_opts:
                for optname, optval in enable_opts.items():
                    csnames: list[str] | Literal["all"]
                    if optval == "all":
                        csnames = "all"
                    else:
                        csnames = Trivial.split_csv_line(optval, allow_empty=False,
                                                         what="C-state names")
                    enable = optname == "enable"
                    setter.set_cstates(csnames=csnames, cpus=cpus, enable=enable, mnames=mnames)

            if spinfo:
                setter.set_props(spinfo, optar)

    if enable_opts or spinfo:
        _PepcCommon.check_tuned_presence(pman)
