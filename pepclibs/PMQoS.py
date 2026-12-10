# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide a capability of retrieving and setting Linux PM QoS properties.

Public classes overview.

    - 'PMQoS' - get and set Linux PM QoS properties.

Public constants overview.

    - 'PROPS' - the PM QoS property descriptions.
"""

from __future__ import annotations

import typing

from pepclibs import PMQoSVars, _PropsClassBase
from pepclibs.helperlibs import ClassHelpers
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from typing import Final, cast

    from pepclibs import CPUInfo, _LinuxPMQoS, _SysfsIO
    from pepclibs._PropsTypes import MechanismNameType, PropertyValueType
    from pepclibs.CPUInfoTypes import AbsNumsType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR

# Re-exported for users of this module.
PROPS: Final = PMQoSVars.PROPS

class PMQoS(_PropsClassBase.PropsClassBase):
    """
    Provide API for managing platform settings related to PM QoS.

    Refer to '_PropsClassBase.PropsClassBase' docstring for public methods overview.
    """

    def __init__(self,
                 pman: ProcessManagerType | None = None,
                 cpuinfo: CPUInfo.CPUInfo | None = None,
                 msr: MSR.MSR | None = None,
                 sysfs_io: _SysfsIO.SysfsIO | None = None,
                 enable_cache: bool = True):
        """Refer to 'PropsClassBase.__init__()'."""

        super().__init__(pman=pman, cpuinfo=cpuinfo, msr=msr, sysfs_io=sysfs_io,
                         enable_cache=enable_cache)

        self._linux_pmqos_obj: _LinuxPMQoS.LinuxPMQoS | None = None

        self._init_props_dict(PROPS)

    def close(self):
        """Uninitialize the class instance."""

        close_attrs = ("_linux_pmqos_obj",)
        ClassHelpers.close(self, close_attrs=close_attrs)

        super().close()

    def _get_linux_pmqos_obj(self) -> _LinuxPMQoS.LinuxPMQoS:
        """
        Return an instance of 'LinuxPMQoS'.

        Returns:
           The cached or newly created 'LinuxPMQos' object.
        """

        if not self._linux_pmqos_obj:
            from pepclibs import _LinuxPMQoS  # pylint: disable=import-outside-toplevel

            sysfs_io = self._get_sysfs_io()
            self._linux_pmqos_obj = _LinuxPMQoS.LinuxPMQoS(pman=self._pman, sysfs_io=sysfs_io,
                                                           enable_cache=self._enable_cache)
        return self._linux_pmqos_obj

    def _get_prop_cpus(self,
                       pname: str,
                       cpus: AbsNumsType,
                       mname: MechanismNameType,
                       mnames: Sequence[MechanismNameType]) -> \
                                            Generator[tuple[int, PropertyValueType], None, None]:
        """Refer to 'PropsClassBase._get_prop_cpus()'."""

        linux_pmqos_obj = self._get_linux_pmqos_obj()

        if pname == "latency_limit":
            yield from linux_pmqos_obj.get_latency_limit(cpus)
        elif pname == "global_latency_limit":
            limit = linux_pmqos_obj.get_global_latency_limit()
            for cpu in cpus:
                yield (cpu, limit)
        else:
            raise Error(f"BUG: Unknown property '{pname}'")

    def _set_prop_cpus(self,
                       pname: str,
                       val: PropertyValueType,
                       cpus: AbsNumsType,
                       mname: MechanismNameType,
                       mnames: Sequence[MechanismNameType]):
        """Refer to 'PropsClassBase._set_prop_cpus()'."""

        linux_pmqos_obj = self._get_linux_pmqos_obj()

        if pname == "latency_limit":
            if typing.TYPE_CHECKING:
                # Note: The base class validates the type of 'val', so this cast is safe.
                val_float = cast(float, val)
            else:
                val_float = val
            linux_pmqos_obj.set_latency_limit(val_float, cpus)
        else:
            raise Error(f"BUG: Unknown property '{pname}'")
