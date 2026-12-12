#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>

"""
Common functions for property class command-line option tests (e.g., PStates, CStates, Uncore).
"""

from __future__ import annotations

import typing

from pepclibs.helperlibs import TestRunner, Trivial
from pepctools import _Pepc

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from typing import cast

    from pepclibs import CPUInfo
    from pepclibs.CPUInfoTypes import ScopeNameType
    from pepclibs.helperlibs.Exceptions import ExceptionTypeType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.PropsTypes import PropsClassType
    from tests._TestsCommon import CommonTestParamsTypedDict

    class PropsCmdlTestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary with keys used by the common part of the command-line
        property tests.

        Attributes:
            cpuinfo: A 'CPUInfo.CPUInfo' object.
            pobj: A property object.
            cpus: List of CPU numbers available on the test platform.
            cores: A dictionary mapping package numbers to lists of core numbers in the package.
            modules: A dictionary mapping package numbers to lists of module numbers in the package.
            dies: A dictionary mapping package numbers to lists of die numbers in the package.
            packages: List of package numbers available on the test platform.
        """

        cpuinfo: CPUInfo.CPUInfo
        pobj: PropsClassType
        cpus: list[int]
        cores: dict[int, list[int]]
        modules: dict[int, list[int]]
        dies: dict[int, list[int]]
        packages: list[int]

def extend_params(params: CommonTestParamsTypedDict,
                  pobj: PropsClassType,
                  cpuinfo: CPUInfo.CPUInfo) -> PropsCmdlTestParamsTypedDict:
    """
    Extend the common test parameters dictionary with additional keys required for running
    properties tests.

    Args:
        params: The common test parameters dictionary.
        pobj: A property object for the host under test.
        cpuinfo: The 'CPUInfo.CPUInfo' object for the host under test.

    Returns:
        A dictionary with test parameters.
    """

    if typing.TYPE_CHECKING:
        params = cast(PropsCmdlTestParamsTypedDict, params)

    params["cpuinfo"] = cpuinfo
    params["pobj"] = pobj

    params["cpus"] = cpuinfo.get_cpus()
    params["packages"] = cpuinfo.get_packages()

    params["cores"] = {}
    params["modules"] = {}
    params["dies"] = {}

    for pkg in params["packages"]:
        params["cores"][pkg] = cpuinfo.get_package_cores(package=pkg)
        params["modules"][pkg] = cpuinfo.package_to_modules(pkg)
        params["dies"][pkg] = cpuinfo.get_all_package_dies(package=pkg)

    return params

def run_pepc(arguments: str,
             pman: ProcessManagerType,
             exp_exc: ExceptionTypeType | None = None,
             ignore: Mapping[ExceptionTypeType, str] | None = None,
             capture_output: bool = False,
             re_raise: bool = False) -> tuple[str, str]:
    """
    Run the 'pepc' command and validate the outcome.

    Args:
        arguments: The command-line arguments to execute, for example, 'pstate info --cpus 0-43'.
        pman: The process manager object specifying the host to run the command on.
        exp_exc: The expected exception type. When provided, the test fails if the command does
                 not raise this exception. When not provided, any exception is considered a test
                 failure unless 're_raise' is enabled.
        ignore: Dictionary mapping exception types to command argument substrings. Ignore exceptions
                matching both the type and substring.
        capture_output: Whether to capture and return stdout and stderr.
        re_raise: Whether to re-raise unexpected exceptions as-is instead of converting them to
                  test assertions.

    Returns:
        Tuple of (stdout, stderr) strings. Return empty strings when 'capture_output' is 'False'.

    Notes:
        - Raise 'AssertionError' when the command raises an unexpected exception, or does not
          raise the exception type specified by 'exp_exc', and 're_raise' is 'False'.
    """

    if typing.TYPE_CHECKING:
        _ignore = cast(dict[type[Exception], str], ignore)
    else:
        _ignore = ignore
    return TestRunner.run_tool(_Pepc, _Pepc.TOOLNAME, arguments, pman=pman, exp_exc=exp_exc,
                               ignore=_ignore, capture_output=capture_output, re_raise=re_raise)

def get_mechanism_opts(params: PropsCmdlTestParamsTypedDict,
                       allow_readonly: bool = True) -> Generator[str, None, None]:
    """
    Generate the '--mechanism <mechanism name>' command-line options for testing.

    Args:
        params: The test parameters dictionary.
        allow_readonly: Whether to include read-only mechanisms.

    Yields:
        Command-line option string for each mechanism.
    """

    for mname, minfo in params["pobj"].mechanisms.items():
        if not allow_readonly and not minfo["writable"]:
            continue
        yield f"--mechanism {mname}"

def get_good_optarget_opts(params: PropsCmdlTestParamsTypedDict,
                           sname: ScopeNameType = "package") -> Generator[str, None, None]:
    """
    Yield valid command-line options for specifying the operation target options, such as '--cpus',
    '--packages', etc.

    Args:
        params: The test parameters dictionary.
        sname: Scope name indicating the topology level for which to generate options.

    Yields:
        Valid operation target command-line options for the specified scope.
    """

    def _get_package_opts(params: PropsCmdlTestParamsTypedDict,
                          pkg: int) -> Generator[str, None, None]:
        """
        Yield operation target command-line options for the package scope.

        Args:
            params: The test parameters dictionary.
            pkg: The package number for which to generate options.

        Yields:
            Package scope command-line option string for the specified package.
        """

        yield f"--packages {pkg}"
        yield f"--packages {pkg}-{params['packages'][-1]}"

    def _get_die_opts(params: PropsCmdlTestParamsTypedDict, pkg: int) -> Generator[str, None, None]:
        """
        Yield operation target command-line options for the die scope.

        Args:
            params: The test parameters dictionary.
            pkg: The package number for which to generate die options.

        Yields:
            Command-line option string for the specified die within the package.
        """

        first_die = params["dies"][pkg][0]
        last_die = params["dies"][pkg][-1]

        opts: tuple[str, ...] = (f"--packages {pkg} --dies {first_die}",
                                 f"--package {pkg} --dies all")
        yield from opts

        if first_die != last_die:
            yield f"--packages {pkg} --dies {last_die}"

    def _get_module_opts(params: PropsCmdlTestParamsTypedDict,
                         pkg: int) -> Generator[str, None, None]:
        """
        Yield operation target command-line options for the module scope.

        Args:
            params: The test parameters dictionary.
            pkg: The package number for which to generate module options.

        Yields:
            Command-line option string for the specified module within the package.
        """

        first_module = params["modules"][pkg][0]
        last_module = params["modules"][pkg][-1]

        opts = (f"--package {pkg} --modules {first_module}", f"--package {pkg} --modules all")
        yield from opts

        if first_module != last_module:
            yield f"--package {pkg} --modules {last_module}"
        else:
            return

        if len(params["modules"][pkg]) > 1:
            pkg_modules_range_part = Trivial.rangify(params["modules"][pkg][1:])
            yield f"--packages {pkg} --modules {pkg_modules_range_part}"
            pkg_modules_range_part = Trivial.rangify(params["modules"][pkg][:-1])
            yield f"--packages {pkg} --modules {pkg_modules_range_part}"

            if len(params["packages"]) > 1:
                pkgs_range_part = Trivial.rangify(params["packages"][1:])
                yield f"--packages {pkgs_range_part} --modules {first_module}"
                pkg_modules_range_part = Trivial.rangify(params["modules"][pkg][1:])
                yield f"--packages {pkgs_range_part} --modules {pkg_modules_range_part}"

    if sname == "global":
        opts = ["",
                "--packages all --dies all --modules all --cores all",
                f"--cpus 0-{params['cpus'][-1]}"]
        yield from opts
        return

    if sname == "package":
        yield from _get_package_opts(params, params["packages"][0])
        if len(params["packages"]) > 1:
            yield from _get_package_opts(params, params["packages"][-1])
        return

    if sname == "die":
        yield from _get_die_opts(params, params["packages"][0])
        if len(params["packages"]) > 1:
            yield from _get_die_opts(params, params["packages"][-1])
        return

    if sname == "module":
        yield from _get_module_opts(params, params["packages"][0])
        if len(params["packages"]) > 1:
            yield from _get_module_opts(params, params["packages"][-1])
        return

    assert sname == "CPU", f"BUG: Bad scope name {sname}"

    yield from ["--core-siblings 0", "--module-siblings 0"]

    cpus_per_pkg = len(params["cpus"]) // len(params["packages"])
    cores_per_pkg = len(params["cores"][0])
    modules_per_pkg = len(params["modules"][0])

    cpus_per_core = cpus_per_pkg // cores_per_pkg
    if cpus_per_core > 1:
        siblings = ",".join([str(i) for i in range(0, cpus_per_core + 1)])
        yield f"--core-siblings {siblings}"
        siblings = ",".join([str(i) for i in range(1, cpus_per_core)])
        yield f"--core-siblings {siblings}"

    cpus_per_module = cpus_per_pkg // modules_per_pkg
    if cpus_per_module > 1:
        siblings = ",".join([str(i) for i in range(0, cpus_per_module + 1)])
        yield f"--module-siblings {siblings}"
        siblings = ",".join([str(i) for i in range(1, cpus_per_module)])
        yield f"--module-siblings {siblings}"

def get_bad_optarget_opts(params: PropsCmdlTestParamsTypedDict) -> Generator[str, None, None]:
    """
    Yield invalid command-line options for specifying the operation target options.

    Args:
        params: The test parameters dictionary.

    Yields:
        Invalid operation target command-line options.
    """

    opts = (f"--cpus {params['cpus'][-1] + 1}",
            f"--packages 0 --cores {params['cores'][0][-1] + 1}",
            f"--packages {params['packages'][-1] + 1}")
    yield from opts

    # The '--cores' option must be used together with '--packages', except on single-package or
    # single-socket systems.
    if len(params["packages"]) > 1:
        pkg0_core_ranges = Trivial.rangify(params["cores"][0])
        yield f"--cores {pkg0_core_ranges}"
