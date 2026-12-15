# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Provide 'ASPMPolicyEmulFile' class to emulate the global PCI ASPM policy file
('/sys/module/pcie_aspm/parameters/policy').

Public classes overview.

    - 'ASPMPolicyFileIO' - the opened emulated global PCI ASPM policy file.
    - 'ASPMPolicyEmulFile' - the emulated global PCI ASPM policy file.
"""

from __future__ import annotations

import typing

from pepclibs.helperlibs.emul import _EmulFileBase, _EmulFileIO
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from typing import IO

# pylint: disable-next=inherit-non-class
class ASPMPolicyFileIO(_EmulFileIO.EmulFileIO[str]):
    """
    The opened emulated global PCI ASPM policy file. A write selects one of the listed policies.

    Refer to '_ProcessManagerFileBase.ProcessManagerFileBase' docstring for public methods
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

class ASPMPolicyEmulFile(_EmulFileBase.EmulFileBase):
    """
    Emulate the global PCI ASPM policy file ('/sys/module/pcie_aspm/parameters/policy').

    Refer to '_EmulFileBase.EmulFileBase' docstring for public methods overview.
    """

    def _create_fileio(self, fobj: IO, mode: str, hostmsg: str) -> ASPMPolicyFileIO:
        """Refer to '_EmulFileBase.EmulFileBase._create_fileio()'."""
        return ASPMPolicyFileIO(fobj, str(self.path), mode, hostmsg)
