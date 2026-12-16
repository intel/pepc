# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide 'ASPMPolicyFObj' class to emulate the global PCI ASPM policy file
('/sys/module/pcie_aspm/parameters/policy').

Public classes overview.

    - 'ASPMPolicyFObj' - a file object of the emulated global PCI ASPM policy file.
"""

from __future__ import annotations

from pepclibs.helperlibs.emul import _EmulFObj
from pepclibs.helperlibs.Exceptions import Error


# pylint: disable-next=inherit-non-class
class ASPMPolicyFObj(_EmulFObj.EmulFObj[str]):
    """
    A file object of the emulated global PCI ASPM policy file. A write selects one of the listed
    policies.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """

    def write(self, data: str) -> int:
        """
        Select the ASPM policy 'data'.

        Args:
            data: The policy name to write to the sysfs file.

        Returns:
            The number of characters written to the file.
        """

        # Mimic the sysfs ASPM policy file behavior, which provides the current policy name in
        # brackets. Example:
        #     - Initial policy file contents:
        #         [default] performance powersave powersupersave
        #     - File contents after writing 'performance':
        #         default [performance] powersave powersupersave

        self.seek(0)

        policies = self.read()
        policies = policies.replace("[", "").replace("]", "")

        data = data.rstrip("\n")
        if data not in policies.rstrip("\n").split():
            raise Error(f"Invalid ASPM policy: '{data}'")

        policies = policies.replace(data, f"[{data}]")

        self.truncate(len(policies))
        self.seek(0)
        return super().write(policies)
