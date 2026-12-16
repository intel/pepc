#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Emulation data generator, a tool to collect data from a real system and generate emulation data
files which can be used for emulating that system.

Public functions overview.

    - 'main()' - run the 'emulation-data-generator' tool.
"""

from __future__ import annotations

import datetime
import importlib
import inspect
import pkgutil
import re
import shutil
import stat
import typing
from pathlib import Path

try:
    argcomplete: types.ModuleType | None
    import argcomplete
except ImportError:
    # We can live without argcomplete, we only lose tab completions.
    argcomplete = None

import pepclibs.msr
from pepclibs import CPUInfo, CPUModels, CPUOnline, CStates, PStates, Uncore
from pepclibs.helperlibs import YAML, ArgParse, Logging, ProcessManager
from pepclibs.helperlibs.emul import EmulCommon
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported
from pepclibs.msr import MSR, _FeaturedMSR

if typing.TYPE_CHECKING:
    import argparse
    import types
    from collections.abc import Generator, Sequence
    from typing import Final, TypedDict

    from pepclibs.helperlibs.ArgParse import SSHArgsTypedDict
    from pepclibs.helperlibs.emul.EmulCommon import EDConfTypedDict
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    class _SysfsInlineCmdTypedDict(TypedDict):
        """
        A typed dictionary describing a single sysfs inline data collection command.

        Attributes:
            command: The grep command used to read sysfs file contents.
            readonly: Whether the collected sysfs files are read-only.
        """

        command: str
        readonly: bool

    class _CmdlineArgsTypedDict(SSHArgsTypedDict, total=False):
        """
        A typed dictionary for command-line arguments of this tool.

        Attributes:
            outdir: Path to the output directory.
            replace: If True, remove the output directory contents before proceeding.
        """

        outdir: Path
        replace: bool

_TOOLNAME: Final = "emulation-data-generator"
_VERSION: Final = "0.1"

# Default base directory for emulation datasets, relative to the current working directory.
# The tool is intended to be run from the project root.
_EMUL_DATA_DIR: Final = Path("tests") / "emul-data"

# Note, logger name is the project name, not the tool name.
_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")

# The procfs data sub-directory name in the dataset directory.
_PROCFS_SUBDIR: Final = "proc"

# The procfs files to collect from the SUT.
_PROCFS_FILES: Final = (
    Path("/proc/cpuinfo"),
    Path("/proc/cmdline"),
    Path("/proc/version"),
    Path("/proc/mounts"),
    Path("/proc/modules"),
)

# The sysfs data sub-directory name in the dataset directory.
_SYSFS_SUBDIR: Final = "sys"

# The sysfs inline data file name in the dataset directory.
_SYSFS_DATA_FILE: Final = "inlinefiles.txt"

# Base directory for TPMI sysfs files.
_SYSFS_TPMI_BASEDIR: Final = Path("/sys/kernel/debug")

# Regex patterns for TPMI sysfs files that should be registered as read-write in emulation.
# 'mem_write' is the only writable TPMI debugfs file, all others are read-only.
_SYSFS_TPMI_RW_PATTERNS: Final = (r".*/mem_write$",)

# Each entry describes a set of sysfs files to collect, grouped by read-only status.
# 'command' is passed directly to the process manager (grep with sysfs glob patterns).
_SYSFS_INLINE_CMDS: Final[tuple[_SysfsInlineCmdTypedDict, ...]] = (
    # CPU topology.
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/topology/die_id "
                r"/sys/devices/system/cpu/cpu[0-9]*/topology/die_cpus_list",
     "readonly": True},
    # CPU cache info.
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/cache/index[0-9]/id "
                r"/sys/devices/system/cpu/cpu[0-9]*/cache/index[0-9]/shared_cpu_list",
     "readonly": True},
    # Online CPUs and all present CPUs.
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/online "
                r"/sys/devices/system/cpu/present",
     "readonly": True},
    # NUMA node info.
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/node/online "
                r"/sys/devices/system/node/node[0-9]/cpulist",
     "readonly": True},
    # Hybrid CPU topology (Atom, Core, Lowpower clusters).
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/cpu_atom/cpus "
                r"/sys/devices/cpu_core/cpus "
                r"/sys/devices/cpu_lowpower/cpus",
     "readonly": True},
    # ASPM policy.
    {"command": r"grep -Z -H '.*' "
                r"/sys/module/pcie_aspm/parameters/policy",
     "readonly": False},
    # Per-device L1 ASPM state. The glob matches only devices that have the file.
    {"command": r"grep -Z -H '.*' "
                r"/sys/bus/pci/devices/*/link/l1_aspm",
     "readonly": False},
    # Per-CPU online state.
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/online",
     "readonly": False},
    # C-state sysfs files.
    {"command": r"grep -Z -H --directories=skip '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/cpuidle/state[0-9]/* "
                r"/sys/devices/system/cpu/cpuidle/*",
     "readonly": False},
    # P-states: cpufreq (all files under the directory tree). Exclude the read-only available EPP
    # policies collected below, and the multi-line statistics files, which pepc does not use.
    {"command": r"grep -Z -H --directories=recurse '.*' "
                r"--exclude=energy_performance_available_preferences --exclude-dir=stats "
                r"/sys/devices/system/cpu/cpufreq",
     "readonly": False},
    # P-states: Intel P-state driver.
    {"command": r"grep -Z -H --directories=recurse '.*' "
                r"/sys/devices/system/cpu/intel_pstate",
     "readonly": False},
    # P-states: Intel uncore frequency.
    {"command": r"grep -Z -H --directories=recurse '.*' "
                r"/sys/devices/system/cpu/intel_uncore_frequency/*/*",
     "readonly": False},
    # P-states: energy performance bias.
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/power/energy_perf_bias",
     "readonly": False},
    # P-states: ACPI CPPC (excluding counter files).
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/acpi_cppc/* --exclude '*_ctrs'",
     "readonly": False},
    # P-states: available EPP policies (read-only).
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpufreq/policy[0-9]*/"
                r"energy_performance_available_preferences",
     "readonly": True},
    # P-states: BIOS frequency limit (read-only).
    {"command": r"grep -Z -H '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/cpufreq/bios_limit",
     "readonly": True},
    # PM QoS resume latency limit.
    {"command": r"grep -Z -H --directories=skip '.*' "
                r"/sys/devices/system/cpu/cpu[0-9]*/power/pm_qos_resume_latency_us",
     "readonly": False},
)

# MSR data are stored in a text file, one line per MSR address, in the
# "<hex_addr>:<cpu_num>|<hex_val> ...", for example:
# 1a0:0|45 1|45 2|45 3|45 ...
# The MSR data sub-directory name in the dataset directory.
_MSR_SUBDIR: Final = "msr"

# The MSR data file name in the dataset directory.
_MSR_DATA_FILE: Final = "msr.txt"

def _build_arguments_parser() -> ArgParse.ArgsParser:
    """
    Build and return the command-line arguments parser.

    Returns:
        An initialized command-line arguments parser object.
    """

    text = f"{_TOOLNAME} - Emulation data generator, for collecting and creating emulation data."
    parser = ArgParse.ArgsParser(description=text, prog=_TOOLNAME, ver=_VERSION)
    ArgParse.add_ssh_options(parser)

    text = """Path to the directory to store the output of the commands at. Defaults to
              'tests/emul-data/<hostname>' relative to the current working directory if that
              directory exists, otherwise defaults to './<hostname>'. If '-H' is not specified,
              '<hostname>' is 'localhost'. See the '-H' option."""
    parser.add_argument("-o", "--outdir", type=Path, help=text)

    text = """If the output directory already exists and is not empty, remove its contents before
              proceeding. Without this option the tool will error out if the output directory
              already exists and is not empty."""
    parser.add_argument("--replace", action="store_true", help=text)

    if argcomplete is not None:
        argcomplete.autocomplete(parser)

    return parser

def _parse_arguments() -> argparse.Namespace:
    """
    Parse the command-line arguments.

    Returns:
        argparse.Namespace: The parsed arguments.
    """

    parser = _build_arguments_parser()
    args = parser.parse_args()

    return args

def _get_cmdline_args(args: argparse.Namespace) -> _CmdlineArgsTypedDict:
    """
    Format command-line arguments into a typed dictionary.

    Args:
        args: Command-line arguments namespace.

    Returns:
        A dictionary containing the parsed command-line arguments.
    """

    cmdl: _CmdlineArgsTypedDict = {**ArgParse.format_ssh_args(args)}

    outdir = args.outdir
    if outdir:
        cmdl["outdir"] = outdir
    elif _EMUL_DATA_DIR.exists():
        cmdl["outdir"] = _EMUL_DATA_DIR / cmdl["hostname"]
    else:
        cmdl["outdir"] = Path(cmdl["hostname"])

    cmdl["replace"] = getattr(args, "replace", False)

    return cmdl

def _copy_file(pman: ProcessManagerType, src: Path, outdir: Path):
    """
    Copy a file from the SUT.

    Args:
        pman: The process manager object that defines the remote SUT to copy the file from.
        src: Path to the source file to copy.
        outdir: Path to the destination directory.
    """

    dst = Path(outdir / str(src).lstrip("/"))

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to create directory '{dst.parent}':\n{errmsg}") from err

    # In some cases '/proc/cpuinfo' is not fully copied when using 'scp' or 'rsync'.
    res = pman.run(f"cat -- '{src}'")
    if res.exitcode != 0:
        _LOG.notice("'cat %s' exited with code %d", src, res.exitcode)

    try:
        with dst.open("w", encoding="utf-8") as fobj:
            fobj.write(res.stdout)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to write to file '{dst}':\n{errmsg}") from err

def _generate_config_file(outpath: Path, config_yml: EDConfTypedDict):
    """
    Generate the emulation data YAML configuration file.

    Args:
        outpath: Path to the output configuration file.
        config_yml: The emulation data configuration dictionary.
    """

    date = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    config_yml["metadata"] = {
        "generated_by": {
            "tool": _TOOLNAME,
            "version": _VERSION,
            "date": date,
        }
    }
    try:
        with outpath.open("w", encoding="utf-8") as fobj:
            YAML.dump(config_yml, fobj)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to write the configuration file '{outpath}':\n{errmsg}") from err

def _discover_msr_classes() -> Generator[type[_FeaturedMSR.FeaturedMSR], None, None]:
    """
    Yield all 'FeaturedMSR' subclasses found in the 'pepclibs.msr' package, one per module, in
    module iteration order.

    Yields:
        'FeaturedMSR' subclasses, one per MSR module.
    """

    yielded: set[type[_FeaturedMSR.FeaturedMSR]] = set()

    for _, modname, ispkg in pkgutil.iter_modules(pepclibs.msr.__path__):
        if modname.startswith("_") or ispkg:
            continue
        module = importlib.import_module(f"pepclibs.msr.{modname}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if not issubclass(obj, _FeaturedMSR.FeaturedMSR):
                continue
            if obj is _FeaturedMSR.FeaturedMSR:
                continue
            if obj in yielded:
                continue
            yielded.add(obj)
            yield obj
            break

def _get_msr_data(cpuinfo: CPUInfo.CPUInfo,
                  pman: ProcessManagerType,
                  cpus: Sequence[int]) -> Generator[tuple[int, dict[int, str]], None, None]:
    """
    Collect MSR data from the SUT for all 'FeaturedMSR' subclasses found in the 'pepclibs.msr'
    package.

    Args:
        cpuinfo: CPU information object for the SUT.
        pman: The process manager object that defines the SUT to read the MSR values from.
        cpus: List of CPU numbers to read MSR values for.

    Yields:
        Tuples of '(addr, vals)', where 'addr' is the MSR address and 'vals' is a
        '{cpu: hex_val}' dictionary for that address.
    """

    seen_addrs: set[int] = set()

    with MSR.MSR(cpuinfo, pman=pman) as msr:
        for cls in _discover_msr_classes():
            try:
                with cls(cpuinfo=cpuinfo, pman=pman, msr=msr) as fmsr:
                    addr = fmsr.regaddr
            except ErrorNotSupported:
                continue

            if addr in seen_addrs:
                raise Error(f"BUG: MSR address {addr:#x} is covered by multiple classes")

            seen_addrs.add(addr)

            vals: dict[int, str] = {}
            for cpu, regval in msr.read(addr, cpus):
                vals[cpu] = f"{regval:x}"

            yield addr, vals

def _copy_tpmi_dir(pman: ProcessManagerType, srcdir: Path, dstdir: Path):
    """
    Recursively copy a TPMI debugfs directory from the SUT to 'dstdir'.

    Args:
        pman: The process manager object that defines the SUT to copy directories from.
        srcdir: The source directory path on the SUT.
        dstdir: The local destination directory path.

    Notes:
        - 'rsync' cannot be used here. TPMI debugfs files like 'mem_dump' are virtual kernel files
          that report 'size=0' in their 'stat()' output, but produce real content when read
          sequentially. 'rsync' uses 'stat()' to determine how many bytes to read and transfer, so
          it reads 0 bytes and creates empty destination files. Instead, this function reads each
          file using 'cat', which does not rely on 'stat()' and captures the real content.
    """

    try:
        dstdir.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise Error(f"Failed to create directory '{dstdir}':\n{Error(str(err)).indent(2)}") from err

    for entry in pman.lsdir(srcdir):
        dst = dstdir / entry["name"]
        if stat.S_ISDIR(entry["mode"]):
            _copy_tpmi_dir(pman, entry["path"], dst)
        elif stat.S_ISREG(entry["mode"]):
            result = pman.run(f"cat -- '{entry['path']}'")
            if result.exitcode != 0:
                raise Error(f"Failed to read '{entry['path']}'{pman.hostmsg}:\n"
                            f"{result.stderr.strip()}")
            try:
                with dst.open("w", encoding="utf-8") as fobj:
                    fobj.write(result.stdout)
            except OSError as err:
                raise Error(f"Failed to write '{dst}':\n{Error(str(err)).indent(2)}") from err

def _collect_sysfs_rcopy(pman: ProcessManagerType, basedir: Path) -> Generator[Path, None, None]:
    """
    Recursively copy sysfs directories from the SUT into the output sysfs directory tree.

    Args:
        pman: The process manager object that defines the SUT to copy directories from.
        basedir: Path to the base output directory.

    Yields:
        Paths relative to the sysfs sub-directory for each copied top-level directory
        (e.g., Path("kernel/debug/dir0")).
    """

    for entry in pman.lsdir(_SYSFS_TPMI_BASEDIR):
        if not re.fullmatch(r"tpmi-.*", entry["name"]):
            continue
        if not stat.S_ISDIR(entry["mode"]):
            continue

        # The 'relative_to("/")' is needed because concatenating two paths starting with '/' would
        # ignore the first one. E.g., Path("/base") / Path("/sys/kernel/debug/dir0") would result
        # in Path("/sys/kernel/debug/dir0") instead of Path("/base/sys/kernel/debug/dir0").
        dst = basedir / entry["path"].parent.relative_to("/")
        _copy_tpmi_dir(pman, entry["path"], dst / entry["name"])

        yield entry["path"].relative_to(f"/{_SYSFS_SUBDIR}")

def _collect_sysfs(pman: ProcessManagerType, basedir: Path, config_yml: EDConfTypedDict):
    """
    Collect sysfs emulation data from the SUT and populate the emulation data configuration
    dictionary with sysfs information.

    Args:
        pman: The process manager object that defines the SUT to read sysfs files from.
        basedir: Path to the base output directory.
        config_yml: The emulation data configuration dictionary to populate with the sysfs section.
    """

    outdir = basedir / _SYSFS_SUBDIR
    try:
        outdir.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to create directory '{outdir}':\n{errmsg}") from err

    path = outdir / _SYSFS_DATA_FILE

    try:
        with path.open("w", encoding="utf-8") as fobj:
            # The output format is one entry per line: <mode>|<sysfs_path>|<value>.
            # 'mode' is 'ro' for read-only entries and 'rw' for read-write entries.
            # '|' is used as a separator because ':' may appear in sysfs paths (e.g., PCI
            # addresses like '0000:00:00.0').
            fobj.write("# Format: <ro|rw>|<sysfs_path>|<value>\n")

            # The commands that collected each sysfs path, for detecting duplicate paths.
            path_cmds: dict[str, str] = {}

            for entry in _SYSFS_INLINE_CMDS:
                res = pman.run(entry["command"])
                if res.exitcode != 0:
                    _LOG.notice("Command '%s' exited with code %d",
                                entry["command"], res.exitcode)

                if not res.stdout:
                    continue

                mode = "ro" if entry["readonly"] else "rw"
                for line in res.stdout.splitlines():
                    # 'grep -Z -H' separates the path and value with a '\0' byte, which avoids
                    # ambiguity when the path or value contains ':'.
                    sysfs_path, _, value = line.partition("\0")

                    # A path cannot have more than one entry, the inline data format has no
                    # multi-line values and no way to merge entries.
                    first_cmd = path_cmds.get(sysfs_path)
                    if first_cmd == entry["command"]:
                        raise Error(f"Sysfs file '{sysfs_path}'{pman.hostmsg} has more than one "
                                    f"line, collected by command:\n  {first_cmd}")
                    if first_cmd is not None:
                        raise Error(f"Sysfs file '{sysfs_path}'{pman.hostmsg} is collected by "
                                    f"two commands:\n  {first_cmd}\n  {entry['command']}")

                    path_cmds[sysfs_path] = entry["command"]
                    fobj.write(f"{mode}|{sysfs_path}|{value}\n")
    except OSError as err:
        raise Error(f"Failed to perform I/O on file '{path}'{pman.hostmsg}:\n"
                    f"{Error(str(err)).indent(2)}") from err

    rcopy_paths = list(_collect_sysfs_rcopy(pman, basedir))

    config_yml["sysfs"] = {
        "dirname": _SYSFS_SUBDIR,
        "inlinefiles": _SYSFS_DATA_FILE,
    }
    if rcopy_paths:
        config_yml["sysfs"]["rcopy"] = {
            "paths": rcopy_paths,
            "rw_patterns": list(_SYSFS_TPMI_RW_PATTERNS),
        }

def _collect_procfs(pman: ProcessManagerType, basedir: Path, config_yml: EDConfTypedDict):
    """
    Collect procfs emulation data from the SUT and populate the emulation data configuration
    dictionary with procfs information.

    Args:
        pman: The process manager object that defines the SUT to read procfs files from.
        basedir: Path to the base output directory.
        config_yml: The emulation data configuration dictionary to populate with the procfs section.
    """

    # Current design: all procfs files are always treated as read-only.
    for src in _PROCFS_FILES:
        _copy_file(pman, src, basedir)

    config_yml["procfs"] = {
        "dirname": _PROCFS_SUBDIR,
    }

def _collect_msrs(cpuinfo: CPUInfo.CPUInfo,
                  pman: ProcessManagerType,
                  basedir: Path,
                  config_yml: EDConfTypedDict) -> None:
    """
    Collect MSR emulation data from the SUT and populate the emulation data configuration dictionary
    with MSR information.

    Args:
        cpuinfo: CPU information object for the SUT.
        pman: The process manager object that defines the SUT to read the MSR values from.
        basedir: Path to the base output directory.
        config_yml: The emulation data configuration dictionary to populate with the MSR section.
    """

    proc_cpuinfo = cpuinfo.get_proc_cpuinfo()
    if proc_cpuinfo["vendor"] != CPUModels.VENDOR_INTEL:
        _LOG.notice("The SUT CPU vendor is '%s', not Intel, skipping MSR collection",
                    proc_cpuinfo["vendor_name"])
        return

    cpus = cpuinfo.get_cpus()

    outdir = basedir / _MSR_SUBDIR
    try:
        outdir.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to create directory '{outdir}':\n{errmsg}") from err

    path = outdir / _MSR_DATA_FILE

    try:
        with path.open("w+", encoding="utf-8") as fobj:
            # The output format is:
            # # <hex_addr>:<cpu_num>|<hex_val> <cpu_num>|<hex_val> ...
            # All values are hexadecimal without the '0x' prefix.
            fobj.write("# Format: <msr_hex_addr>:<cpu_num>|<hex_val> ... for every CPU ...\n")

            for addr, cpu_data in _get_msr_data(cpuinfo, pman, cpus):
                if not cpu_data:
                    continue
                pairs = " ".join(f"{cpu}|{val}" for cpu, val in cpu_data.items())
                fobj.write(f"{addr:x}:{pairs}\n")
    except OSError as err:
        raise Error(f"Failed to perform I/O on file '{path}'{pman.hostmsg}:\n"
                    f"{Error(str(err)).indent(2)}") from err

    config_yml["msr"] = {
        "dirname": _MSR_SUBDIR,
        "filename": _MSR_DATA_FILE,
    }

def _prepare(pman: ProcessManagerType, cpuinfo: CPUInfo.CPUInfo):
    """
    Prepare the SUT for emulation data collection.

    Args:
        pman: The process manager object that defines the SUT.
        cpuinfo: CPU information object for the SUT.
    """

    with CPUOnline.CPUOnline(pman=pman, cpuinfo=cpuinfo) as onl:
        onl.online()

    cpus = cpuinfo.get_cpus()

    with PStates.PStates(pman=pman, cpuinfo=cpuinfo) as pstates:
        try:
            pstates.set_prop_cpus("min_freq", "min", cpus)
            pstates.set_prop_cpus("max_freq", "max", cpus)
        except ErrorNotSupported:
            pass

    dies = {pkg: cpuinfo.get_package_dies(package=pkg) for pkg in cpuinfo.get_packages()}
    with Uncore.Uncore(pman=pman, cpuinfo=cpuinfo) as uncore:
        try:
            uncore.set_prop_dies("min_freq", "min", dies)
            uncore.set_prop_dies("max_freq", "max", dies)
        except ErrorNotSupported:
            pass

    with CStates.CStates(pman=pman, cpuinfo=cpuinfo) as cstates:
        try:
            cstates.enable_cstates(cpus=cpus, csnames="all")
        except ErrorNotSupported:
            pass

def _do_main(pman: ProcessManagerType, outdir: Path, cpuinfo: CPUInfo.CPUInfo):
    """
    Collect emulation data from the SUT and store it in 'outdir'.

    Args:
        pman: The process manager object that defines the SUT to collect data from.
        outdir: Path to the output directory to store the collected data at.
        cpuinfo: CPU information object for the SUT.
    """

    _prepare(pman, cpuinfo)

    # The contents of the main configuration file (EMUL_CONFIG_FNAME), which will be
    # created in the emulation data root directory and describe the collected emulation data.
    config_yml: EDConfTypedDict = {}
    config_yml["metadata"] = {}

    _collect_msrs(cpuinfo, pman, outdir, config_yml)
    _collect_sysfs(pman, outdir, config_yml)
    _collect_procfs(pman, outdir, config_yml)

    _generate_config_file(outdir / EmulCommon.EMUL_CONFIG_FNAME, config_yml)

def main() -> int:
    """
    Run the 'emulation-data-generator' tool.

    Returns:
        The program exit code.
    """

    try:
        _LOG.configure(prefix=_TOOLNAME)
        args = _parse_arguments()
        cmdl = _get_cmdline_args(args)

        outdir = cmdl["outdir"]
        if outdir.exists() and any(outdir.iterdir()):
            if not cmdl["replace"]:
                raise Error(f"Output directory '{outdir}' already exists and is not empty. Use "
                            f"'--replace' to remove its contents and proceed.")
            shutil.rmtree(outdir)

        with ProcessManager.get_pman(cmdl["hostname"], username=cmdl["username"],
                                     privkeypath=cmdl["privkey"]) as pman, \
             CPUInfo.CPUInfo(pman=pman) as cpuinfo:
            _do_main(pman, cmdl["outdir"], cpuinfo)
    except KeyboardInterrupt:
        _LOG.info("\nInterrupted, exiting")
        return 130
    except Error as err:
        _LOG.debug_print_stacktrace()
        _LOG.error(str(err))
        return 1

    return 0
