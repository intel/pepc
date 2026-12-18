#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Niklas Neronin <niklas.neronin@intel.com>

"""
Common functions for class-level C-state, P-state, and uncore property tests ('CStates.CStates',
'PStates.PStates', 'Uncore.Uncore').
"""

from __future__ import annotations

import contextlib
import typing

import pytest

from pepclibs import PStates
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported, ErrorPermissionDenied

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable
    from typing import cast

    from pepclibs import CPUInfo
    from pepclibs.CPUInfoTypes import AbsNumsType, RelNumsType
    from pepclibs.PropsTypes import PropertyTypeType, PropertyValueType, PropsClassType
    from tests._TestsCommon import CommonTestParamsTypedDict

    class PropsTestParamsTypedDict(CommonTestParamsTypedDict, total=False):
        """
        The test parameters dictionary.

        Attributes:
            cpuinfo: A 'CPUInfo.CPUInfo' object.
            pobj: A 'CStates.CStates', 'PStates.PStates' or 'Uncore.Uncore' object.
        """

        cpuinfo: CPUInfo.CPUInfo
        pobj: PropsClassType

def get_enable_cache_param() -> Generator[bool, None, None]:
    """
    Yield boolean values to toggle the 'enable_cache' parameter for the 'CStates', 'PStates' or
    'Uncore' modules.

    Yields:
        The next value for the 'enable_cache' parameter (True or False).
    """

    yield True
    yield False

def extend_params(params: CommonTestParamsTypedDict,
                  pobj: PropsClassType,
                  cpuinfo: CPUInfo.CPUInfo) -> PropsTestParamsTypedDict:
    """
    Extend the common test parameters dictionary with additional keys required for running
    properties tests.

    Args:
        params: The common test parameters dictionary.
        pobj: The properties object for the host under test.
        cpuinfo: The 'CPUInfo.CPUInfo' object for the host under test.

    Returns:
        A dictionary with test parameters.
    """

    if typing.TYPE_CHECKING:
        params = cast(PropsTestParamsTypedDict, params)

    params["cpuinfo"] = cpuinfo
    params["pobj"] = pobj

    return params

def _resolve_min_max(pobj: PropsClassType, cpu: int, val: PropertyValueType) -> PropertyValueType:
    """
    Resolve "min" and "max" property values to the actual minimum and maximum values.

    Args:
        pobj: The property object.
        cpu: CPU number to get the property value for if 'val' is "min" or "max".
        val: The value to resolve. If it is not "min" or "max", it is returned as is.

    Returns:
        The resolved value if 'val' is "min" or "max", or 'val' itself otherwise.
    """

    if isinstance(pobj, PStates.PStates) and val == "max":
        driver = pobj.get_cpu_prop("driver", cpu)["val"]
        if driver != "intel_pstate":
            # In case of AMD CPUs with 'amd_pstate' driver, the 'available_frequencies' file is
            # present and contains the maximum frequency. The 'cpuinfo_max_freq' file is also
            # present, but the value from that file cannot be written to 'scaling_max_freq', the
            # kernel returns an error.
            freqs = pobj.get_cpu_prop("frequencies", cpu)["val"]
            if typing.TYPE_CHECKING:
                freqs = cast(list[int], freqs)
            return freqs[-1]

    if val == "min":
        return pobj.get_cpu_prop(f"{val}_freq_limit", cpu)["val"]
    if val == "max":
        return pobj.get_cpu_prop(f"{val}_freq_limit", cpu)["val"]

    return val

def _verify_after_set_per_cpu(pobj: PropsClassType,
                              pname: str,
                              val: PropertyValueType,
                              cpus: AbsNumsType) -> None:
    """
    Verify that a property value was correctly set for specified CPUs.

    Args:
        pobj: The property object.
        pname: Name of the property to verify.
        val: Expected value of the property.
        cpus: List of CPU numbers to verify.
    """

    cpus_set = set(cpus)

    for pvinfo in pobj.get_prop_cpus(pname, cpus=cpus):
        exp_val = val
        if "freq" in pname and val in ("min", "max"):
            exp_val = _resolve_min_max(pobj, pvinfo["cpu"], val)

        if pvinfo["val"] != exp_val:
            cpus_str = ", ".join([str(cpu) for cpu in cpus])
            assert False, f"Set property '{pname}' to value '{exp_val}' for the following CPUs: " \
                          f"{cpus_str}.\n" \
                          f"Read back property '{pname}', got a different value " \
                          f"'{pvinfo['val']}' for CPU {pvinfo['cpu']}."

        cpus_set.remove(pvinfo["cpu"])

    if not cpus_set:
        return

    cpus_str = ", ".join([str(cpu) for cpu in cpus])
    assert False, f"Set property '{pname}' to value '{val}' for the following CPUs: " \
                  f"{cpus_str}.\n" \
                  f"Read back property '{pname}', but did not get value for the " \
                  f"following CPUs: {cpus_set}"

def _verify_after_set_per_die(pobj: PropsClassType,
                              cpuinfo: CPUInfo.CPUInfo,
                              pname: str,
                              val: PropertyValueType,
                              dies: RelNumsType) -> None:
    """
    Verify that a property value was correctly set for specified dies.

    Args:
        pobj: The property object.
        cpuinfo: A 'CPUInfo.CPUInfo' object.
        pname: Name of the property to verify.
        val: Expected value of the property.
        dies: Die numbers to verify for.
    """

    dies_left: dict[int, set[int]] = {}
    for pkg, dies_list in dies.items():
        dies_left[pkg] = set(dies_list)

    for pvinfo in pobj.get_prop_dies(pname, dies=dies):
        exp_val = val
        if val in ("min", "max") and "freq" in pname:
            limit_pname = f"{val}_freq_limit"
            exp_val = pobj.get_die_prop(limit_pname, pvinfo["die"], pvinfo["package"])["val"]

        pkg = pvinfo["package"]
        die = pvinfo["die"]
        if pvinfo["val"] != exp_val:
            dies_str = cpuinfo.dies_to_str(dies)
            assert False, f"Set property '{pname}' to value '{exp_val}' for the following " \
                          f"package and dies: {dies_str}\n" \
                          f"Read back property '{pname}', got a different value " \
                          f"'{pvinfo['val']}' for die {die} and package {pkg}."

        dies_left[pkg].remove(die)
        if not dies_left[pkg]:
            del dies_left[pkg]

    if not dies_left:
        return

    dies_str = cpuinfo.dies_to_str(dies)
    dies_left_str = cpuinfo.dies_to_str({pkg: list(pkgdies) for pkg, pkgdies in dies_left.items()})
    assert False, f"Set property '{pname}' to value '{val}' for the following packages " \
                  f"and dies: {dies_str}.\n" \
                  f"Read back property '{pname}', but did not get value for the " \
                  f"following packages and dies: {dies_left_str}"

def _verify_after_set_per_package(pobj: PropsClassType,
                                  pname: str,
                                  val: PropertyValueType,
                                  packages: AbsNumsType) -> None:
    """
    Verify that a property value was correctly set for specified packages.

    Args:
        pobj: The property object.
        pname: Name of the property to verify.
        val: Expected value of the property.
        packages: List of package numbers to verify.
    """

    packages_set = set(packages)

    for pvinfo in pobj.get_prop_packages(pname, packages=packages):
        if pvinfo["val"] != val:
            packages_str = ", ".join([str(pkg) for pkg in packages])
            assert False, f"Set property '{pname}' to value '{val}' for the following packages: " \
                          f"{packages_str}.\n" \
                          f"Read back property '{pname}', got a different value " \
                          f"'{pvinfo['val']}' for package {pvinfo['package']}."

        packages_set.remove(pvinfo["package"])

    if not packages_set:
        return

    packages_str = ", ".join([str(pkg) for pkg in packages])
    packages_set_str = ", ".join([str(pkg) for pkg in packages_set])
    assert False, f"Set property '{pname}' to value '{val}' for the following " \
                  f"packages: {packages_str}.\n" \
                  f"Read back property '{pname}', but did not get value for the " \
                  f"following packages: {packages_set_str}"

def set_and_verify(params: PropsTestParamsTypedDict,
                   props_vals: Iterable[tuple[str, PropertyValueType]],
                   cpu: int):
    """
    Set property values for a CPU, verify them by reading back, and check consistency across
    different scopes (CPU, die, package).

    Args:
        params: The test parameters dictionary.
        props_vals: Iterable of (property name, value) tuples to set and verify.
        cpu: CPU number to set properties for.
    """

    pobj = params["pobj"]
    cpuinfo = params["cpuinfo"]

    tline = cpuinfo.get_tline_by_cpu(cpu)
    dies = {tline["package"]: (tline["die"],)}
    packages = (tline["package"],)
    core_cpus = cpuinfo.cores_to_cpus(cores=(tline["core"],), packages=(tline["package"],))

    for pname, val in props_vals:
        with contextlib.suppress(ErrorNotSupported):
            sname = pobj.get_sname(pname)

            if sname == "CPU":
                pobj.set_prop_cpus(pname, val, (cpu,))
            elif sname == "core":
                pobj.set_prop_cpus(pname, val, core_cpus)
            elif sname == "die":
                pobj.set_prop_dies(pname, val, dies)
            elif sname == "package":
                pobj.set_prop_packages(pname, val, packages)
            elif sname == "global":
                all_packages = cpuinfo.get_packages()
                pobj.set_prop_packages(pname, val, all_packages)
            else:
                assert False, f"Unknown scope name '{sname}'."

            _verify_after_set_per_cpu(pobj, pname, val, (cpu,))

            if pobj.props[pname]["sname"] in {"core", "die", "package", "global"}:
                _verify_after_set_per_cpu(pobj, pname, val, core_cpus)

            if pobj.props[pname]["sname"] in {"die", "package", "global"}:
                _verify_after_set_per_die(pobj, cpuinfo, pname, val, dies)

            if pobj.props[pname]["sname"] in ("package", "global"):
                _verify_after_set_per_package(pobj, pname, val, packages)

def _verify_value_type(pname: str, ptype: PropertyTypeType, val: PropertyValueType):
    """
    Verify that a property value matches the expected type.

    Args:
        pname: Name of the property being checked.
        ptype: Expected type of the property as a string.
        val: Value to verify against the expected type.
    """

    if ptype == "int":
        ret = isinstance(val, int)
    elif ptype == "str":
        ret = isinstance(val, str)
    elif ptype == "float":
        ret = isinstance(val, float)
    elif ptype == "list[str]":
        ret = isinstance(val, list) and all(isinstance(item, str) for item in val)
    elif ptype == "list[int]":
        ret = isinstance(val, list) and all(isinstance(item, int) for item in val)
    elif ptype == "bool":
        ret = val in ("on", "off")
    elif ptype == "dict[str,str]":
        ret = isinstance(val, dict) and \
              all(isinstance(key, str) and isinstance(val, str) for key, val in val.items())
    else:
        assert False, f"Unknown '{pname}' property datatype: {ptype}."

    assert ret, f"Property '{pname}' value '{val}' has the wrong datatype. Should be " \
                f"'{ptype}' but returns type '{type(val)}'."

def verify_get_all_props(params: PropsTestParamsTypedDict, cpu: int):
    """
    Verify 'get_cpu_prop()' works for all available properties.

    Check all mechanisms, verify the type of the returned property value. Skip properties that are
    not supported or not accessible, for example, TPMI properties when debugfs is not accessible.

    Args:
        params: The test parameters dictionary.
        cpu: CPU number to verify.
    """

    pobj = params["pobj"]

    for pname, pinfo in pobj.props.items():
        with contextlib.suppress(ErrorNotSupported, ErrorPermissionDenied):
            # Test all mechanisms one by one.
            for mname in pinfo["mnames"]:
                pvinfo = pobj.get_cpu_prop(pname, cpu, mnames=(mname,))

                assert pvinfo["mname"] == mname, \
                       f"Bad mechanism name returned by " \
                       f"'get_cpu_props(\"{pname}\", {cpu}, mnames=(\"{mname}\",))'.\n" \
                       f"Expected '{mname}', got '{pvinfo['mname']}'."

            pvinfo = pobj.get_cpu_prop(pname, cpu)

            _verify_value_type(pname, pobj.props[pname]["type"], pvinfo["val"])

            # Test all mechanisms in reverse order.
            reverse_mnames = list(pinfo["mnames"])
            reverse_mnames.reverse()

            pvinfo = pobj.get_cpu_prop(pname, cpu, mnames=reverse_mnames)

            assert pvinfo["mname"] in reverse_mnames, \
                   f"Bad mechanism name returned by " \
                   f"'get_cpu_props(\"{pname}\", {cpu}, mnames=(\"{reverse_mnames}\",))'.\n" \
                   f"Expected one of '{reverse_mnames}', got '{pvinfo['mname']}'."

            # Read using the claimed mechanisms and compare.
            mnames = (pvinfo["mname"],)
            pvinfo1 = pobj.get_cpu_prop(pname, cpu, mnames=mnames)

            assert pvinfo1["mname"] == pvinfo["mname"], \
                   f"Bad mechanism name returned by " \
                   f"'get_cpu_props(\"{pname}\", {cpu}, mnames=(\"{mnames}\",))'\n" \
                   f"Expected '{pvinfo['mname']}', got '{pvinfo1['mname']}'."

def verify_set_bool_props(params: PropsTestParamsTypedDict, cpu: int):
    """
    Verify that 'set_prop_cpus()' works correctly for all available boolean properties with
    different mechanisms.

    Args:
        params: The test parameters dictionary.
        cpu: CPU number to verify.
    """

    siblings = {}
    cpuinfo = params["cpuinfo"]
    pobj = params["pobj"]

    for pname, pinfo in pobj.props.items():
        with contextlib.suppress(ErrorNotSupported):
            if not pinfo["writable"]:
                continue
            if pinfo["type"] != "bool":
                continue

            sname = pobj.get_sname(pname)

            if sname not in siblings:
                siblings[sname] = cpuinfo.get_cpu_siblings(cpu, sname)
            cpus = siblings[sname]

            dies: RelNumsType = {}
            if sname == "die":
                # Per-die properties do not support CPU-based API at the moment. Have to use per-die
                # API instead.
                dies = {cpuinfo.cpu_to_package(cpu): (cpuinfo.cpu_to_die(cpu),)}

            for mname in pinfo["mnames"]:
                pvinfo = pobj.get_cpu_prop(pname, cpu, mnames=(mname,))

                if pvinfo["val"] == "on":
                    val = "off"
                else:
                    val = "on"

                saved_val = pvinfo["val"]

                if sname != "die":
                    used_mname = pobj.set_prop_cpus(pname, val, cpus, mnames=(mname,))
                else:
                    used_mname = pobj.set_prop_dies(pname, val, dies, mnames=(mname,))

                if sname != "die":
                    what = f"CPU {cpu}"
                else:
                    package = cpuinfo.cpu_to_package(cpu)
                    die = cpuinfo.cpu_to_die(cpu)
                    what = f"package {package} die {die}"

                assert used_mname == mname, f"Set property '{pname}' to value '{val}' on {what} " \
                                            f"using mechanism '{used_mname}', but " \
                                            f"'set_prop_cpus()' returned mechanism name '{mname}'."

                pvinfo = pobj.get_cpu_prop(pname, cpu, mnames=(mname,))
                assert pvinfo["val"] == val, f"Set property '{pname}' to value '{val}' on " \
                                             f"{what}, but read back value '{pvinfo['val']}'."

                if sname != "die":
                    pobj.set_prop_cpus(pname, saved_val, cpus, mnames=(mname,))
                else:
                    pobj.set_prop_dies(pname, saved_val, dies, mnames=(mname,))

def verify_prop_is_supported(params: PropsTestParamsTypedDict, cpu: int):
    """
    Verify that the 'prop_is_supported_*()' methods agree with the 'get_*_prop()' methods.

    For every property, check that 'prop_is_supported_cpu()' returns 'True' if and only if
    'get_cpu_prop()' succeeds for CPU 'cpu'. For die and package scope properties, check the same
    for the die and package of CPU 'cpu'. Skip properties that are not accessible.

    Args:
        params: The test parameters dictionary.
        cpu: CPU number to verify.
    """

    cpuinfo = params["cpuinfo"]
    pobj = params["pobj"]

    package = cpuinfo.cpu_to_package(cpu)
    die = cpuinfo.cpu_to_die(cpu)

    for pname in pobj.props:
        try:
            pobj.get_cpu_prop(pname, cpu)
            supported = True
        except ErrorNotSupported:
            supported = False
        except ErrorPermissionDenied:
            # The property is not accessible, for example, a TPMI property when debugfs is not
            # accessible. The 'prop_is_supported_*()' methods raise the same error, skip it.
            continue

        assert pobj.prop_is_supported_cpu(pname, cpu) == supported, \
               f"'prop_is_supported_cpu(\"{pname}\", {cpu})' did not return '{supported}'"

        try:
            sname = pobj.get_sname(pname)
        except ErrorNotSupported:
            continue

        if sname == "die":
            try:
                pobj.get_die_prop(pname, die, package)
                supported = True
            except ErrorNotSupported:
                supported = False

            assert pobj.prop_is_supported_die(pname, die, package) == supported, \
                   f"'prop_is_supported_die(\"{pname}\", {die}, {package})' did not return " \
                   f"'{supported}'"
        elif sname == "package":
            try:
                pobj.get_package_prop(pname, package)
                supported = True
            except ErrorNotSupported:
                supported = False

            assert pobj.prop_is_supported_package(pname, package) == supported, \
                   f"'prop_is_supported_package(\"{pname}\", {package})' did not return " \
                   f"'{supported}'"

def verify_partial_scope_error(params: PropsTestParamsTypedDict, cpu: int) -> int:
    """
    Verify that 'set_prop_cpus()' rejects CPUs that do not form complete cores or dies.

    For every writable core or die scope property, pass all siblings of CPU 'cpu' except one to
    'set_prop_cpus()' and check that it raises 'Error'. The scope check runs before any write, so
    property values do not change.

    Args:
        params: The test parameters dictionary.
        cpu: CPU number whose core and die siblings to use.

    Returns:
        Number of verified properties.
    """

    count = 0
    cpuinfo = params["cpuinfo"]
    pobj = params["pobj"]

    for pname, pinfo in pobj.props.items():
        with contextlib.suppress(ErrorNotSupported):
            if not pinfo["writable"]:
                continue

            sname = pobj.get_sname(pname)
            if sname not in ("core", "die"):
                continue

            siblings = cpuinfo.get_cpu_siblings(cpu, sname)
            if len(siblings) < 2:
                continue

            pvinfo = pobj.get_cpu_prop(pname, cpu)
            if pvinfo["val"] is None:
                continue

            cpus = siblings[:-1]
            with pytest.raises(Error, match="do not comprise full"):
                pobj.set_prop_cpus(pname, pvinfo["val"], cpus)

            count += 1

    return count
