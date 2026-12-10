# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Implement the 'pepc uncore' command.

Public functions overview.

    - 'uncore_info_command()' - implement the 'pepc uncore info' command.
    - 'uncore_config_command()' - implement the 'pepc uncore config' command.
"""

from __future__ import annotations

import contextlib
import sys
import typing

from pepclibs import CPUInfo, Uncore, _SysfsIO
from pepclibs.helperlibs import YAML, Logging
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported
from pepclibs.msr import MSR
from pepctools import _OpTarget, _PepcCommon, _PepcPrinter, _PepcSetter

if typing.TYPE_CHECKING:
    import argparse
    from typing import TypedDict

    from pepclibs._UncoreFreqBase import UncoreDieInfoTypedDict
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepctools._PepcCommon import PropsCmdlineArgsTypedDict
    from pepctools._PepcPrinter import PrintFormatType

    class _CmdlineArgsTypedDict(PropsCmdlineArgsTypedDict, total=False):
        """
        A type for command-line arguments of the 'pepc uncore info' and
        'pepc uncore config' commands.

        Attributes:
            dies_info: Display detailed non-compute dies information.
        """

        dies_info: bool

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def _get_cmdline_args(args: argparse.Namespace) -> _CmdlineArgsTypedDict:
    """
    Format command-line arguments into a typed dictionary.

    Args:
        args: Command-line arguments namespace.

    Returns:
        A dictionary containing the parsed command-line arguments.
    """

    cmdl: _CmdlineArgsTypedDict = {**_PepcCommon.get_props_cmdline_args(args)}
    cmdl["dies_info"] = getattr(args, "dies_info", False)

    return cmdl

def _display_dies_info(cmdl: _CmdlineArgsTypedDict,
                       pman: ProcessManagerType,
                       cpuinfo: CPUInfo.CPUInfo) -> None:
    """
    Display detailed non-compute die information and exit.

    Args:
        cmdl: Parsed command-line arguments.
        pman: Process manager object for target host.
        cpuinfo: 'CPUInfo' object for retrieving CPU topology information.
    """

    with _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, dies=cmdl["dies"],
                            packages=cmdl["packages"]) as optar:
        target_dies = optar.get_all_dies(strict=True)

    with Uncore.Uncore(pman=pman, cpuinfo=cpuinfo) as pobj:
        try:
            uncfreq_sysfs_obj = pobj.get_uncfreq_sysfs_obj()
            dies_info = uncfreq_sysfs_obj.get_dies_info(target_dies)
        except ErrorNotSupported:
            uncfreq_tpmi_obj = pobj.get_uncfreq_tpmi_obj()
            dies_info = uncfreq_tpmi_obj.get_dies_info(target_dies)

    if cmdl["yaml"]:
        # Drop uninitialized keys for cleaner output.
        _dies_info: dict[int, dict[int, UncoreDieInfoTypedDict]] = {}
        for package, pkg_dies in dies_info.items():
            _dies_info.setdefault(package, {})
            for die, die_info in pkg_dies.items():
                _die_info: UncoreDieInfoTypedDict = {}
                _die_info["title"] = die_info["title"]
                if die_info["path"]:
                    _die_info["path"] = die_info["path"]
                if die_info["addr"]:
                    _die_info["addr"] = die_info["addr"]
                    _die_info["instance"] = die_info["instance"]
                    _die_info["cluster"] = die_info["cluster"]
                _dies_info[package][die] = _die_info
        YAML.dump(_dies_info, sys.stdout)
        return

    for package, pkg_dies in dies_info.items():
        _LOG.info(f"Package {package}:")
        for die, die_info in pkg_dies.items():
            _LOG.info(f"  - Die {die} ({die_info['title']}):")
            if die_info["path"]:
                _LOG.info("    Linux UFS:")
                _LOG.info(f"    - Path: {die_info['path']}")
            if die_info["addr"]:
                _LOG.info("    TPMI UFS:")
                _LOG.info(f"    - Address: {die_info['addr']}")
                _LOG.info(f"    - Instance: {die_info['instance']}")
                _LOG.info(f"    - Cluster: {die_info['cluster']}")

def uncore_info_command(args: argparse.Namespace, pman: ProcessManagerType) -> None:
    """
    Implement the 'uncore info' command which displays uncore properties of the target host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _get_cmdline_args(args)

    # The output format to use.
    fmt: PrintFormatType = "yaml" if cmdl["yaml"] else "human"

    with contextlib.ExitStack() as stack:
        cpuinfo = CPUInfo.CPUInfo(pman=pman)
        stack.enter_context(cpuinfo)

        if cmdl["dies_info"]:
            _display_dies_info(cmdl, pman, cpuinfo)
            return

        if cmdl["override_cpu_model"]:
            _PepcCommon.override_cpu_model(cpuinfo, cmdl["override_cpu_model"])

        pobj = Uncore.Uncore(pman=pman, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        pprinter = _PepcPrinter.UncorePrinter(pobj, cpuinfo, fmt=fmt)
        stack.enter_context(pprinter)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)

        printed = pprinter.print_props_info(cmdl["oargs"], optar, mnames=mnames)
        if not printed:
            _LOG.info("No uncore properties supported%s", pman.hostmsg)

def uncore_config_command(args: argparse.Namespace, pman: ProcessManagerType):
    """
    Implement the 'uncore config' command which sets or displays uncore properties of the target
    host.

    Args:
        args: Parsed command-line arguments.
        pman: Process manager object for the target host.
    """

    cmdl = _get_cmdline_args(args)

    if not cmdl["oargs"]:
        raise Error("Please, provide a configuration option")

    spinfo, print_opts = _PepcCommon.split_config_oargs(cmdl["oargs"])

    with contextlib.ExitStack() as stack:
        cpuinfo = _PepcCommon.get_cpuinfo(pman, user_vfm=cmdl["override_cpu_model"])
        stack.enter_context(cpuinfo)

        msr = MSR.MSR(cpuinfo, pman=pman)
        stack.enter_context(msr)

        sysfs_io = _SysfsIO.SysfsIO(pman=pman)
        stack.enter_context(sysfs_io)

        pobj = Uncore.Uncore(pman=pman, msr=msr, sysfs_io=sysfs_io, cpuinfo=cpuinfo)
        stack.enter_context(pobj)

        mnames = _PepcCommon.parse_mechanisms(cmdl["mechanisms"], pobj)
        for pname_spinfo in spinfo.values():
            pname_spinfo["mnames"] = mnames

        printer = _PepcPrinter.UncorePrinter(pobj, cpuinfo)
        stack.enter_context(printer)

        optar = _PepcCommon.get_optar(pman, cpuinfo, cmdl)
        stack.enter_context(optar)

        if print_opts:
            printer.print_props(print_opts, optar, mnames=mnames)

        if spinfo:
            setter = _PepcSetter.UncoreSetter(pman, pobj, cpuinfo, printer, msr=msr,
                                              sysfs_io=sysfs_io)
            stack.enter_context(setter)
            setter.set_props(spinfo, optar)

    if spinfo:
        _PepcCommon.check_tuned_presence(pman)
