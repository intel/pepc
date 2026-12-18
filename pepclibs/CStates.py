# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>

"""
Provide a capability of retrieving and setting C-state related properties.

Public classes overview.

    - 'CStates' - get and set C-state properties, and enable or disable C-states.

Public constants overview.

    - 'PROPS' - the C-state property descriptions.
"""

from __future__ import annotations

import typing

from pepclibs import CPUIdle, CStatesVars, _EPBPropsClassBase
from pepclibs._PropsClassBase import ErrorTryAnotherMechanism
from pepclibs.helperlibs import ClassHelpers
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound, ErrorNotSupported
from pepclibs.msr import PCStateConfigCtl, PowerCtl

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence
    from typing import Final, Literal, Union, cast

    from pepclibs import CPUInfo
    from pepclibs._PropsTypes import MechanismNameType, PropertyValueType
    from pepclibs.CPUIdle import (
        ReqCStateInfoKeysType,
        ReqCStateInfoTypedDict,
        ReqCStateInfoValuesType,
        ReqCStateToggleResultType,
    )
    from pepclibs.CPUInfoTypes import AbsNumsType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import FeatureValueType

# Re-exported for users of this module.
PROPS: Final = CStatesVars.PROPS

class CStates(_EPBPropsClassBase.EPBPropsClassBase):
    """
    Provide API for managing platform settings related to C-states.

    Refer to '_PropsClassBase.PropsClassBase' docstring for public methods overview. In addition to
    the base class methods, provide the following public methods.

    - 'enable_cstates()' - enable Linux C-states on multiple CPUs.
    - 'disable_cstates()' - disable Linux C-states on multiple CPUs.
    - 'get_cstates_info()' - yield Linux C-state information for multiple CPUs.
    - 'get_cpu_cstates_info()' - return Linux C-state information for a single CPU.
    """

    def __init__(self,
                 pman: ProcessManagerType | None = None,
                 cpuinfo: CPUInfo.CPUInfo | None = None,
                 cpuidle: CPUIdle.CPUIdle | None = None,
                 msr: MSR.MSR | None = None,
                 enable_cache: bool = True):
        """Refer to 'PropsClassBase.__init__()'."""

        super().__init__(pman=pman, cpuinfo=cpuinfo, msr=msr, enable_cache=enable_cache)

        self._cpuidle = cpuidle
        self._close_cpuidle = cpuidle is None

        self._powerctl: PowerCtl.PowerCtl | None = None
        self._pcstatectl: PCStateConfigCtl.PCStateConfigCtl | None = None

        self._init_props_dict(PROPS)

    def close(self):
        """Uninitialize the class instance."""

        close_attrs = {"_pcstatectl": True, "_powerctl": True, "_cpuidle": self._close_cpuidle}
        ClassHelpers.close(self, close_attrs=close_attrs)

        super().close()

    def _get_cpuidle(self) -> CPUIdle.CPUIdle:
        """
        Return a 'CPUIdle' object.

        Returns:
            An instance of the 'CPUIdle' class.
        """

        if not self._cpuidle:
            self._cpuidle = CPUIdle.CPUIdle(self._pman, cpuinfo=self._cpuinfo,
                                            enable_cache=self._enable_cache)
        return self._cpuidle

    def _get_powerctl(self) -> PowerCtl.PowerCtl:
        """
        Return a 'PowerCtl' object.

        Returns:
            An instance of the 'PowerCtl' class.
        """

        if not self._powerctl:
            msr = self._get_msr()
            self._powerctl = PowerCtl.PowerCtl(pman=self._pman, cpuinfo=self._cpuinfo, msr=msr)

        return self._powerctl

    def _get_pcstatectl(self) -> PCStateConfigCtl.PCStateConfigCtl:
        """
        Return a 'PCStateConfigCtl' object.

        Returns:
            An instance of the 'PCStateConfigCtl' class.
        """

        if not self._pcstatectl:
            msr = self._get_msr()
            self._pcstatectl = PCStateConfigCtl.PCStateConfigCtl(pman=self._pman,
                                                                 cpuinfo=self._cpuinfo, msr=msr)
        return self._pcstatectl

    def get_cstates_info(self,
                         cpus: Iterable[int] | Literal["all"] = "all",
                         csnames: Iterable[str] | Literal["all"] = "all") -> \
                            Generator[tuple[int, dict[str, ReqCStateInfoTypedDict]], None, None]:
        """Refer to 'CPUIdle.get_cstates_info()'."""

        cpus = self._cpuinfo.normalize_cpus(cpus)
        yield from self._get_cpuidle().get_cstates_info(cpus=cpus, csnames=csnames)

    def get_cpu_cstates_info(self,
                             cpu: int,
                             csnames: Iterable[str] | Literal["all"] = "all") -> \
                                                                dict[str, ReqCStateInfoTypedDict]:
        """Refer to 'CPUIdle.get_cpu_cstates_info()'."""

        return self._get_cpuidle().get_cpu_cstates_info(cpu, csnames=csnames)

    def enable_cstates(self,
                       cpus: Iterable[int] | Literal["all"] = "all",
                       csnames: Iterable[str] | Literal["all"] = "all",
                       mnames: Sequence[MechanismNameType] = ()) -> ReqCStateToggleResultType:
        """
        Enable specified C-states on selected CPUs using the specified mechanisms.

        Args:
            cpus: CPU numbers to enable C-states on, or "all" for all CPUs.
            csnames: C-state names to enable, or "all" to enable all available C-states.
            mnames: Mechanism names to use for enabling C-states. If empty, use all available
                    mechanisms.

        Returns:
            A dictionary providing a list of enabled C-state names for every CPU number.

        Raises:
            ErrorTryAnotherMechanism: None of the provided mechanisms support enabling C-states.
            ErrorNotSupported: One or more of the specified C-states are not supported.
        """

        mnames = self._normalize_mnames(mnames, allow_readonly=False)
        if "sysfs" not in mnames:
            raise ErrorTryAnotherMechanism("Use the 'sysfs' mechanism to enable C-states")

        cpus = self._cpuinfo.normalize_cpus(cpus)
        return self._get_cpuidle().enable_cstates(cpus=cpus, csnames=csnames)

    def disable_cstates(self,
                        cpus: Iterable[int] | Literal["all"] = "all",
                        csnames: Iterable[str] | Literal["all"] = "all",
                        mnames: Sequence[MechanismNameType] = ()) -> dict:
        """
        Disable specified C-states on selected CPUs using the specified mechanisms. Arguments,
        return value, and exceptions are the same as in 'enable_cstates()'.
        """

        mnames = self._normalize_mnames(mnames, allow_readonly=False)
        if "sysfs" not in mnames:
            raise ErrorTryAnotherMechanism("Use the 'sysfs' mechanism to disable C-states")

        cpus = self._cpuinfo.normalize_cpus(cpus)
        try:
            return self._get_cpuidle().disable_cstates(cpus=cpus, csnames=csnames)
        except ErrorNotFound as err:
            raise err.copy_as(ErrorNotSupported) from err

    def _get_prop_from_msr(self,
                           pname: str,
                           cpus: AbsNumsType) -> \
                                            Generator[tuple[int, PropertyValueType], None, None]:
        """
        Retrieve and yield property 'pname' value for CPUs in 'cpus'.

        Args:
            pname: The name of the property to retrieve the value for.
            cpus: The CPU numbers to retrieve the property value for.

        Yields:
            Tuples of (cpu, value), where 'cpu' is the CPU number and 'value' is the property value.
        """

        _featured_msr_obj: Union[PowerCtl.PowerCtl, PCStateConfigCtl.PCStateConfigCtl]
        if pname in PowerCtl.FEATURES:
            _featured_msr_obj = self._get_powerctl()
        else:
            _featured_msr_obj = self._get_pcstatectl()

        yield from _featured_msr_obj.read_feature(pname, cpus)

    def _get_pkg_cstate_limit(self,
                              pname: str,
                              cpus: AbsNumsType) -> \
                                            Generator[tuple[int, PropertyValueType], None, None]:
        """
        Retrieve and yield package C-state property 'pname' value for CPUs in 'cpus'.

        Args:
            pname: Name of the package C-state property to retrieve.
            cpus: The CPU numbers to retrieve the property value for.

        Yields:
            Tuples of (cpu, value), where 'cpu' is the CPU number and 'value' is the property value.
        """

        pcstatectl = self._get_pcstatectl()

        if pname == "pkg_cstate_limit_lock":
            yield from pcstatectl.read_feature(pname, cpus)
        elif pname == "pkg_cstate_limit":
            for cpu, features in pcstatectl.read_feature("pkg_cstate_limit", cpus):
                yield cpu, features
        elif pname == "pkg_cstate_limits":
            pcstatectl.validate_feature_supported("pkg_cstate_limit", cpus)

            # The "vals" attribute contains a dictionary with keys being the limit names and
            # values being the limit values.
            limits = list(pcstatectl.features["pkg_cstate_limit"]["vals"])
            for cpu in cpus:
                if typing.TYPE_CHECKING:
                    yield cpu, cast(list[str], limits)
                else:
                    yield cpu, limits

    def _get_cpuidle_prop(self,
                          pname: str,
                          cpus: AbsNumsType) -> \
                                            Generator[tuple[int, PropertyValueType], None, None]:
        """
        Retrieve and yield CPU idle property 'pname' value for CPUs in 'cpus'.

        Args:
            pname: Name of the CPU idle property to retrieve.
            cpus: The CPU numbers to retrieve the property value for.

        Yields:
            Tuples of (cpu, value), where 'cpu' is the CPU number and 'value' is the property value.
        """

        val: PropertyValueType
        if pname == "idle_driver":
            val = self._get_cpuidle().get_idle_driver()
        elif pname == "governor":
            val = self._get_cpuidle().get_current_governor()
        else:
            val = self._get_cpuidle().get_available_governors()

        # All the properties are global, so read only once and yield the same value for all CPUs.
        for cpu in cpus:
            yield cpu, val

    def _get_prop_cpus(self,
                       pname: str,
                       cpus: AbsNumsType,
                       mname: MechanismNameType,
                       mnames: Sequence[MechanismNameType]) -> \
                                            Generator[tuple[int, PropertyValueType], None, None]:
        """Refer to 'PropsClassBase._get_prop_cpus()'."""

        if pname.startswith("pkg_cstate_"):
            yield from self._get_pkg_cstate_limit(pname, cpus)
        elif pname in ("idle_driver", "governor", "governors"):
            yield from self._get_cpuidle_prop(pname, cpus)
        elif pname == "epb":
            yield from self._get_epb(cpus, mname)
        elif mname == "msr":
            yield from self._get_prop_from_msr(pname, cpus)
        else:
            raise Error(f"BUG: Unsupported property '{pname}'")

    def _set_prop_cpus(self,
                       pname: str,
                       val: PropertyValueType,
                       cpus: AbsNumsType,
                       mname: MechanismNameType,
                       mnames: Sequence[MechanismNameType]) -> None:
        """Refer to 'PropsClassBase._set_prop_cpus()'."""

        if pname == "epb":
            self._set_epb(val, cpus, mname)
            return

        if typing.TYPE_CHECKING:
            _val = cast(FeatureValueType, val)
        else:
            _val = val

        if mname == "msr":
            if pname in PowerCtl.FEATURES:
                self._get_powerctl().write_feature(pname, _val, cpus)
                return
            if pname in PCStateConfigCtl.FEATURES:
                self._get_pcstatectl().write_feature(pname, _val, cpus)
                return

        if mname == "sysfs" and pname == "governor":
            if typing.TYPE_CHECKING:
                _value = cast(str, val)
            else:
                _value = val
            self._get_cpuidle().set_current_governor(_value)
            return

        raise Error(f"BUG: Unsupported property '{pname}'")

    def _set_sname(self, pname: str) -> None:
        """
        Set the scope name ('sname') for the specified property.

        Args:
            pname: The name of the property for which to set the scope name.
        """

        prop = self._props[pname]
        if prop["sname"]:
            return

        if pname == "epb":
            prop["sname"] = prop["iosname"] = self._get_epbobj().sname
            self.props[pname]["sname"] = prop["sname"]
            return

        finfo = None
        if pname in PCStateConfigCtl.FEATURES:
            finfo = self._get_pcstatectl().features
        elif pname in PowerCtl.FEATURES:
            finfo = self._get_powerctl().features

        if finfo:
            prop["sname"] = finfo[pname]["sname"]
            prop["iosname"] = finfo[pname]["iosname"]
            self.props[pname]["sname"] = prop["sname"]
        else:
            raise Error(f"BUG: Unexpected property '{pname}'")
