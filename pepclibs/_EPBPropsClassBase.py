# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide the base class for property classes that have the 'epb' property.

Public classes overview.

    - 'EPBPropsClassBase' - the base class for property classes with the 'epb' property.
"""

from __future__ import annotations

import typing

from pepclibs import _PropsClassBase
from pepclibs.helperlibs import ClassHelpers
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from collections.abc import Generator

    from pepclibs import EPB, CPUInfo, _SysfsIO
    from pepclibs._PropsTypes import MechanismNameType, PropertyValueType
    from pepclibs.CPUInfoTypes import AbsNumsType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR

# The class is abstract, like its base class. The subclasses implement the property methods.
# pylint: disable-next=abstract-method
class EPBPropsClassBase(_PropsClassBase.PropsClassBase):
    """
    The base class for property classes that have the 'epb' property (Energy Performance Bias).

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

        self._epbobj: EPB.EPB | None = None

    def close(self):
        """Uninitialize the class instance."""

        ClassHelpers.close(self, close_attrs=("_epbobj",))
        super().close()

    def _get_epbobj(self) -> EPB.EPB:
        """
        Return an instance of 'EPB.EPB'.

        Returns:
            An instance of 'EPB.EPB'.
        """

        if not self._epbobj:
            # pylint: disable-next=import-outside-toplevel
            from pepclibs import EPB

            msr = self._get_msr()
            self._epbobj = EPB.EPB(pman=self._pman, cpuinfo=self._cpuinfo, msr=msr,
                                   enable_cache=self._enable_cache)

        return self._epbobj

    def _get_epb(self,
                 cpus: AbsNumsType,
                 mname: MechanismNameType) -> Generator[tuple[int, str], None, None]:
        """
        Retrieve and yield EPB values for the specified CPUs using the specified mechanism.

        Args:
            cpus: CPU numbers to retrieve EPB values for.
            mname: Mechanism name to use for retrieving EPB values.

        Yields:
            Tuples of (cpu, val), where 'cpu' is the CPU number and 'val' is its EPB value.
        """

        for cpu, val, _ in self._get_epbobj().get_vals(cpus, mnames=(mname,)):
            yield cpu, str(val)

    def _set_epb(self, val: PropertyValueType, cpus: AbsNumsType, mname: MechanismNameType):
        """
        Set EPB for the specified CPUs using the specified mechanism.

        Args:
            val: The EPB value to set, an integer or a string, refer to 'EPB.EPB.set_vals()'.
            cpus: CPU numbers to set EPB for.
            mname: Mechanism name to use for setting EPB.
        """

        if not isinstance(val, (str, int)):
            raise Error(f"BUG: Unexpected 'epb' value type '{type(val).__name__}'")

        self._get_epbobj().set_vals(val, cpus, mnames=(mname,))
