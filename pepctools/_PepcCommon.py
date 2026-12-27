# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Common functions for pepc command-line tools.

Public functions overview.

    1. Command-line arguments.
        - 'get_optar_cmdline_args()': Format the operation target command-line arguments.
        - 'get_props_cmdline_args()': Format the command-line arguments of a property command.
        - 'split_config_oargs()': Split 'config' command options into options to set and print.
        - 'parse_mechanisms()': Parse and validate comma-separated mechanism names.
    2. Operation target and CPU information.
        - 'get_optar()': Create an operation target object.
        - 'get_cpuinfo()': Create a 'CPUInfo' object, optionally overriding the CPU model.
        - 'override_cpu_model()': Override the CPU model in a 'CPUInfo' object.
        - 'get_msr()': Create an 'MSR' object, if MSR access is available.
    3. Properties.
        - 'expand_subprops()': Expand property names to include their sub-properties.
        - 'get_sname_and_nums()': Return the scope and target numbers for a property operation.
        - 'report_unprinted_props()': Log why an 'info' command did not print properties.
    4. Miscellaneous.
        - 'check_tuned_presence()': Warn if the 'tuned' service may override pepc changes.

Public types overview.

    - 'OpTargetCmdlineArgsTypedDict': The operation target command-line arguments.
    - 'PropsCmdlineArgsTypedDict': The command-line arguments of property commands.
"""

from __future__ import annotations

import typing

from pepclibs import CPUInfo, CPUModels
from pepclibs.helperlibs import Logging, Systemctl, Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported, ErrorPermissionDenied
from pepctools import _OpTarget
from pepctools._OpTarget import ErrorNoTarget

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Mapping
    from typing import TypedDict, Union, cast

    from pepclibs.CPUInfoTypes import AbsNumsType, RelNumsType, ScopeNameType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.PropsTypes import MechanismNameType, PropertyTypedDict, PropsClassType
    from pepctools._PepcSetter import PropSetInfoTypedDict

    class OpTargetCmdlineArgsTypedDict(TypedDict, total=False):
        """
        A typed dictionary for the operation target command-line arguments, such as '--cpus'.

        Attributes:
            cpus: CPU numbers to operate on.
            cores: Core numbers to operate on.
            modules: Module numbers to operate on.
            dies: Die numbers to operate on.
            packages: Package numbers to operate on.
            core_siblings: Core sibling indices to operate on.
            module_siblings: Module sibling indices to operate on.
        """

        cpus: str
        cores: str
        modules: str
        dies: str
        packages: str
        core_siblings: str
        module_siblings: str

    class PropsCmdlineArgsTypedDict(OpTargetCmdlineArgsTypedDict, total=False):
        """
        A typed dictionary for command-line arguments of property commands, such as
        'pepc pstates info' and 'pepc pstates config'.

        Attributes:
            yaml: Whether to output results in YAML format.
            override_cpu_model: Override the CPU model with a custom value.
            mechanisms: Mechanism names to use for accessing the properties.
            oargs: Dictionary of command line argument names and values matching the order of
                   appearance in the command line.
        """

        yaml: bool
        override_cpu_model: str
        mechanisms: str
        oargs: dict[str, str]

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def get_optar_cmdline_args(args: argparse.Namespace) -> OpTargetCmdlineArgsTypedDict:
    """
    Format the operation target command-line arguments into a typed dictionary.

    Args:
        args: Command-line arguments namespace.

    Returns:
        A dictionary containing the operation target command-line arguments.
    """

    cmdl: OpTargetCmdlineArgsTypedDict = {}
    cmdl["cpus"] = args.cpus
    cmdl["cores"] = args.cores
    cmdl["modules"] = args.modules
    cmdl["dies"] = args.dies
    cmdl["packages"] = args.packages
    cmdl["core_siblings"] = args.core_siblings
    cmdl["module_siblings"] = args.module_siblings

    return cmdl

def get_props_cmdline_args(args: argparse.Namespace) -> PropsCmdlineArgsTypedDict:
    """
    Format command-line arguments of a property command into a typed dictionary.

    Args:
        args: Command-line arguments namespace.

    Returns:
        A dictionary containing the parsed command-line arguments.
    """

    cmdl: PropsCmdlineArgsTypedDict = {**get_optar_cmdline_args(args)}
    cmdl["yaml"] = getattr(args, "yaml", False)
    cmdl["override_cpu_model"] = getattr(args, "override_cpu_model", "")
    cmdl["mechanisms"] = args.mechanisms
    cmdl["oargs"] = getattr(args, "oargs", {})

    return cmdl

def get_optar(pman: ProcessManagerType,
              cpuinfo: CPUInfo.CPUInfo,
              cmdl: OpTargetCmdlineArgsTypedDict,
              offline_ok: bool = False) -> _OpTarget.OpTarget:
    """
    Create an operation target object from the operation target command-line arguments.

    Args:
        pman: Process manager object for the target host.
        cpuinfo: The 'CPUInfo' object for the target host.
        cmdl: The operation target command-line arguments.
        offline_ok: Same as in 'OpTarget.__init__()'.

    Returns:
        The operation target object.
    """

    return _OpTarget.OpTarget(pman=pman, cpuinfo=cpuinfo, cpus=cmdl["cpus"], cores=cmdl["cores"],
                              modules=cmdl["modules"], dies=cmdl["dies"],
                              packages=cmdl["packages"], core_siblings=cmdl["core_siblings"],
                              module_siblings=cmdl["module_siblings"], offline_ok=offline_ok)

def split_config_oargs(oargs: dict[str, str]) -> tuple[dict[str, PropSetInfoTypedDict], list[str]]:
    """
    Split the options of a 'config' command into options to set and options to print. Options
    without a value are to be printed.

    Args:
        oargs: Dictionary of command line option names and values.

    Returns:
        A tuple of (spinfo, print_opts), where 'spinfo' is the property set information dictionary
        for the options to set, and 'print_opts' is a list of option names to print. Mechanism
        names in 'spinfo' are initialized to an empty tuple.
    """

    spinfo: dict[str, PropSetInfoTypedDict] = {}
    print_opts: list[str] = []

    for optname, optval in oargs.items():
        if optval is None:
            print_opts.append(optname)
        else:
            spinfo[optname] = {"val": optval, "mnames": ()}

    return spinfo, print_opts

def check_tuned_presence(pman: ProcessManagerType):
    """
    Check if the 'tuned' service is active and warn if it may override pepc changes.

    Args:
        pman: Process manager object for the target host.
    """

    try:
        with Systemctl.Systemctl(pman=pman) as systemctl:
            if systemctl.is_active("tuned"):
                _LOG.warning("The 'tuned' service is active%s! It may override the changes made by "
                             "'pepc'.\nConsider having 'tuned' disabled while experimenting with "
                             "power management settings.", pman.hostmsg)
    except ErrorNotSupported:
        pass
    except Error as err:
        _LOG.warning("Failed to check for 'tuned' presence:\n%s", err.indent(2))

def override_cpu_model(cpuinfo: CPUInfo.CPUInfo, user_vfm: str):
    """
    Override the CPU model in the provided 'CPUInfo' object.

    Args:
        cpuinfo: The 'CPUInfo' object to modify CPU model in.
        user_vfm: The user-provided CPU model specification. It can be either and integer VFM code
                  or a string in the format '[<Vendor>]:<Family>:<Model>'.

    Raises:
        ErrorBadFormat: The provided 'user_vfm' string is not in the correct format or contains
                        invalid values.
        ErrorNotSupported: The specified CPU vendor is not supported.
    """

    mdict = CPUModels.parse_user_vfm(user_vfm)

    proc_cpuinfo = cpuinfo.get_proc_cpuinfo()
    proc_cpuinfo["vendor_name"] = mdict["vendor_name"]
    proc_cpuinfo["vendor"] = mdict["vendor"]
    proc_cpuinfo["family"] = mdict["family"]
    proc_cpuinfo["model"] = mdict["model"]
    proc_cpuinfo["vfm"] = CPUModels.make_vfm(mdict["vendor"], mdict["family"],
                                             mdict["model"])

    _LOG.notice("Overriding CPU model with '%s', resulting VFM is '%s:%s:%s'",
                user_vfm, mdict["vendor_name"], mdict["family"], mdict["model"])

def get_cpuinfo(pman: ProcessManagerType, user_vfm: str = "") -> CPUInfo.CPUInfo:
    """
    Create a 'CPUInfo' object and optionally override the CPU model.

    Args:
        pman: Process manager object for the target host.
        user_vfm: The user-provided CPU model specification (refer to 'override_cpu_model()'). Do
                  not override the CPU model if empty.

    Returns:
        The created 'CPUInfo' object.
    """

    cpuinfo = CPUInfo.CPUInfo(pman=pman)

    if user_vfm:
        try:
            override_cpu_model(cpuinfo, user_vfm)
        except BaseException:
            cpuinfo.close()
            raise

    return cpuinfo

def get_msr(cpuinfo: CPUInfo.CPUInfo, pman: ProcessManagerType) -> MSR.MSR | None:
    """
    Create an 'MSR' object, if MSR access is available on the target host.

    Args:
        cpuinfo: The CPU information object.
        pman: Process manager object for the target host.

    Returns:
        The created 'MSR' object, or 'None' if MSR access is not available.
    """

    # pylint: disable-next=import-outside-toplevel
    from pepclibs.msr import MSR

    try:
        return MSR.MSR(cpuinfo, pman=pman)
    except (ErrorNotSupported, ErrorPermissionDenied) as err:
        _LOG.debug("MSR access is not available%s:\n%s", pman.hostmsg, err.indent(2))
        return None

def expand_subprops(pnames: Iterable[str], props: Mapping[str, PropertyTypedDict]) -> list[str]:
    """
    Expand a list of property names to include their sub-properties.

    Args:
        pnames: A collection of property names to expand.
        props: The properties dictionary (e.g., 'CStates.PROPS').

    Returns:
        A list of property names including the original names and their sub-properties.
    """

    expanded: list[str] = []

    for pname in pnames:
        expanded.append(pname)

        prop = props.get(pname)
        if prop and "subprops" in prop:
            spnames = prop["subprops"]
            expanded.extend(spnames)

    return expanded

def report_unprinted_props(printed: int,
                           denied_pnames: set[str],
                           what: str,
                           pman: ProcessManagerType):
    """
    Log why an 'info' command did not print properties: denied permissions, or no supported
    properties.

    Args:
        printed: The number of printed properties.
        denied_pnames: Names of the properties not printed because of denied permissions.
        what: The kind of the properties for the messages, for example "uncore".
        pman: The process manager object for the target host.
    """

    if denied_pnames:
        count = len(denied_pnames)
        noun = "property" if count == 1 else "properties"
        _LOG.info("%d %s %s not shown%s: permission denied. Run as root or with passwordless "
                  "sudo.", count, what, noun, pman.hostmsg)
    elif not printed:
        _LOG.info("No %s properties supported%s", what, pman.hostmsg)

def parse_mechanisms(mechanisms: str | None, pobj: PropsClassType) -> list[MechanismNameType]:
    """
    Parse and validate comma-separated mechanism names.

    Args:
        mechanisms: Comma-separated string of mechanism names.
        pobj: The properties object (e.g., 'PStates', 'CStates') containing valid mechanisms.

    Returns:
        List of validated mechanism names. An empty list if 'mechanisms' is empty or None.

    Raises:
        ErrorBadFormat: 'mechanisms' is not empty, but has no mechanism names, such as ','.
        ErrorNotSupported: A mechanism in 'mechanisms' is not supported by 'pobj'.
    """

    if mechanisms is None:
        return []

    mnames = Trivial.split_csv_line(mechanisms, dedup=True, allow_blank=False,
                                    what="mechanism names")
    for mname in mnames:
        if mname not in pobj.mechanisms:
            mnames_str = ", ".join(pobj.mechanisms)
            raise ErrorNotSupported(f"Mechanism '{mname}' is not supported. The supported "
                                    f"mechanisms are: {mnames_str}")
    if typing.TYPE_CHECKING:
        return cast(list[MechanismNameType], mnames)
    return mnames

def get_sname_and_nums(pobj: PropsClassType,
                       pname: str,
                       optar: _OpTarget.OpTarget,
                       override_sname: ScopeNameType | None = None) -> \
                                        tuple[ScopeNameType, Union[AbsNumsType, RelNumsType]]:
    """
    Determine the scope and target CPU, die, or package number for a property operation.

    Args:
        pobj: The properties object (e.g., 'PStates', 'CStates').
        pname: Name of the property to query.
        optar: Operation target object containing information about the target CPUs, dies, packages
               for an ongoing operation on property 'pname'.
        override_sname: Optional scope name to use instead of the default scope of the property.

    Returns:
        A tuple of (scope_name, target_numbers) where scope_name is "CPU", "die", or "package",
        and target_numbers are the CPU/die/package numbers to operate on.
    """

    if override_sname is None:
        try:
            sname = pobj.get_sname(pname)
        except ErrorNotSupported:
            sname = "CPU"
    else:
        sname = override_sname

    if sname == "global":
        return "global", optar.get_cpus()

    if sname == "package":
        try:
            return "package", optar.get_packages()
        except ErrorNoTarget:
            sname = "CPU"

    if sname == "die":
        try:
            return "die", optar.get_all_dies()
        except ErrorNoTarget:
            sname = "CPU"

    return "CPU", optar.get_cpus()
