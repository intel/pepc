# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide functionality for reading and modifying uncore frequency and other properties on Intel CPUs
via TPMI.

Public classes overview.

    - 'UncoreFreqTPMI' - read and change uncore frequency and ELC properties via TPMI.

Public constants overview.

    - 'RATIO_MULTIPLIER' - the uncore frequency ratio to Hz multiplier.
    - 'MIN_FREQ_LIMIT' - the hard-coded minimum uncore frequency limit, in Hz.
    - 'MAX_FREQ_LIMIT' - the hard-coded maximum uncore frequency limit, in Hz.
"""

from __future__ import annotations

import typing

from pepclibs import TPMI, _UncoreFreqBase
from pepclibs.helperlibs import ClassHelpers
from pepclibs.helperlibs.Exceptions import Error, ErrorNotSupported

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Final

    from pepclibs import CPUInfo
    from pepclibs._UncoreFreqBase import (
        ELCThresholdType,
        ELCZoneType,
        FreqValueType,
        UncoreDieInfoTypedDict,
    )
    from pepclibs.CPUInfoTypes import RelNumsType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.PropsTypes import MechanismNameType

# The uncore frequency ratio -> uncore frequency Hz multiplier (100MHz).
RATIO_MULTIPLIER: Final = 100_000_000

# TPMI hardware does not provide frequency limit values. The sysfs implementation has access
# to correct limits because the Linux kernel driver initializes at boot time and reads the
# BIOS-configured values, which it then assumes are the actual hardware limits. However, when
# using TPMI directly, we don't have access to those boot-time initial values, because the current
# TPMI register values may have been modified after boot by software. Therefore, we use
# hard-coded reasonable limits instead: 100MHz and 5GHz.
MIN_FREQ_LIMIT: Final = 100_000_000
MAX_FREQ_LIMIT: Final = 5_000_000_000

class UncoreFreqTPMI(_UncoreFreqBase.UncoreFreqBase):
    """
    Provide functionality for reading and modifying uncore frequency and other properties on Intel
    CPUs via TPMI.

    Refer to '_UncoreFreqBase.UncoreFreqBase' docstring for public methods overview.

    Note: Methods of this class do not validate the 'cpus' and 'dies' arguments. The caller is
    responsible for ensuring that the provided package, die, and CPU numbers exist and that CPUs are
    online.
    """

    mname: MechanismNameType = "tpmi"

    def __init__(self, cpuinfo: CPUInfo.CPUInfo, pman: ProcessManagerType | None = None):
        """
        Initialize a class instance.

        Args:
            cpuinfo: The CPU information object ('CPUInfo.CPUInfo()').
            pman: The process manager object for the target system. If not provided, a local process
                  manager is created.
        """

        super().__init__(cpuinfo, pman, enable_cache=False)

        self._tpmi: TPMI.TPMI = cpuinfo.get_dieinfo().get_tpmi()

        # Find the first die to do the checks on it. Assume all dies have the same values
        # (optimization).
        dies_info = self._cpuinfo.get_all_dies_info()
        for pkg_dies in dies_info.values():
            for die_info in pkg_dies.values():
                addr = die_info["addr"]
                instance = die_info["instance"]
                cluster = die_info["cluster"]
                break
            else:
                raise Error(f"BUG: No dies found{self._pman.hostmsg}")
            break
        else:
            raise Error(f"BUG: No dies found{self._pman.hostmsg}")

        # Verify TPMI interface version. Both uncore frequency control and ELC require
        # version 0.2 or later.
        major, minor = self._tpmi.get_version("ufs", addr, instance)
        if major < 0 or (major == 0 and minor < 2):
            raise ErrorNotSupported(f"Uncore frequency control via TPMI is not "
                                    f"supported{self._pman.hostmsg}: TPMI interface version is "
                                    f"{major}.{minor}, but version 0.2 or later is required")

        # Check if ELC is enabled. ELC is disabled if the AUTONOMOUS_UFS_DISABLED bit is
        # set (it may be disabled in BIOS or not supported at all).
        autonomous_disabled = self._tpmi.read_ufs_register(addr, instance, cluster,
                                                           "UFS_HEADER",
                                                           bfname="AUTONOMOUS_UFS_DISABLED")
        self._elc_enabled = not bool(autonomous_disabled)

        # Verify that RATIO_UNIT is 0 (100MHz). Other values are reserved/unsupported.
        ratio_unit = self._tpmi.read_ufs_register(addr, instance, cluster, "UFS_HEADER",
                                                  bfname="RATIO_UNIT")
        if ratio_unit != 0:
            raise ErrorNotSupported(f"Unsupported RATIO_UNIT value "
                                    f"{ratio_unit}{self._pman.hostmsg}: Only value 0 (100MHz) is "
                                    f"supported")

    def close(self):
        """Uninitialize the class instance."""

        unref_attrs = ("_tpmi",)
        ClassHelpers.close(self, unref_attrs=unref_attrs)

    def _get_tpmi_addr(self, package: int, die: int) -> tuple[str, int, int]:
        """
        Return the TPMI address, instance, and cluster for the given package and die.

        Args:
            package: The package number.
            die: The die number.

        Returns:
            Tuple containing:
                - addr: The TPMI PCI device address.
                - instance: The TPMI instance number.
                - cluster: The TPMI cluster number.
        """

        dies_info = self._cpuinfo.get_all_dies_info()
        die_info = dies_info[package][die]

        addr = die_info["addr"]
        instance = die_info["instance"]
        cluster = die_info["cluster"]

        return addr, instance, cluster

    def _check_elc_enabled(self):
        """
        Check if ELC (Efficiency Latency Control) is enabled.

        Raises:
            ErrorNotSupported: ELC is disabled because AUTONOMOUS_UFS_DISABLED is set.
        """

        if not self._elc_enabled:
            raise ErrorNotSupported(f"ELC is disabled{self._pman.hostmsg}: The "
                                    f"AUTONOMOUS_UFS_DISABLED bit is set in the TPMI UFS_HEADER "
                                    f"register")

    @staticmethod
    def _get_freq_regname(ftype: FreqValueType) -> tuple[str, str]:
        """
        Return the TPMI register name and bit field name corresponding to the frequency value type.

        Args:
            ftype: The frequency value type.

        Returns:
            Tuple containing:
                - regname: TPMI register name.
                - bfname: TPMI bitfield name.
        """

        if ftype == "min":
            regname = "UFS_CONTROL"
            bfname = "MIN_RATIO"
        elif ftype == "max":
            regname = "UFS_CONTROL"
            bfname = "MAX_RATIO"
        else:
            regname = "UFS_STATUS"
            bfname = "CURRENT_RATIO"

        return regname, bfname

    def _get_freq_dies(self,
                       ftype: FreqValueType,
                       dies: RelNumsType,
                       limit: bool = False) -> Generator[tuple[int, int, int], None, None]:
        """Refer to '_UncoreFreqBase._get_freq_dies()'."""

        if limit:
            raise ErrorNotSupported("TPMI does not support min/max uncore frequency limit values")

        regname, bfname = self._get_freq_regname(ftype)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                ratio = self._tpmi.read_ufs_register(addr, instance, cluster, regname,
                                                     bfname=bfname)
                yield (package, die, ratio * RATIO_MULTIPLIER)

    @staticmethod
    def _get_elc_zone_freq_regname(ztype: ELCZoneType, ftype: FreqValueType) -> tuple[str, str]:
        """
        Return the TPMI register name and bit field name for the ELC zone frequency.

        Args:
            ztype: The ELC zone type.
            ftype: The frequency value type.

        Returns:
            Tuple containing:
                - regname: TPMI register name.
                - bfname: TPMI bitfield name.
        """

        if ftype != "min":
            raise ErrorNotSupported(f"ELC {ztype} zone {ftype} uncore frequency is not available")

        if ztype == "low":
            regname = "UFS_CONTROL"
            bfname = "EFFICIENCY_LATENCY_CTRL_LOW_RATIO"
        elif ztype == "mid":
            regname = "UFS_CONTROL"
            bfname = "EFFICIENCY_LATENCY_CTRL_MID_RATIO"
        else:
            raise Error(f"BUG: Bad ELC zone type '{ztype}'")

        return regname, bfname

    def _get_elc_zone_freq_dies(self,
                                ztype: ELCZoneType,
                                ftype: FreqValueType,
                                dies: RelNumsType) -> Generator[tuple[int, int, int], None, None]:
        """Refer to '_UncoreFreqBase._get_elc_zone_freq_dies()'."""

        regname, bfname = self._get_elc_zone_freq_regname(ztype, ftype)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                ratio = self._tpmi.read_ufs_register(addr, instance, cluster, regname,
                                                     bfname=bfname)
                yield (package, die, ratio * RATIO_MULTIPLIER)

    def _validate_freq(self,
                       freq: int,
                       package: int,
                       die: int,
                       ftype: FreqValueType,
                       ztype: ELCZoneType | None = None):
        """
        Validate that a frequency value is within the acceptable range.

        Args:
            freq: The uncore frequency value to validate, in Hz.
            package: Package number to validate the frequency for.
            die: Die number to validate the frequency for.
            ftype: The uncore frequency value type (e.g., "min" for the minimum frequency).
            ztype: The uncore frequency ELC zone type (e.g., "low" for the low zone). The default
                   None value means that this is not an ELC zone frequency.

        Raises:
            ErrorOutOfRange: The uncore frequency value is outside the allowed range.
            ErrorBadOrder: Max. uncore frequency is less than min. uncore frequency.

        Notes:
            The sysfs implementation has access to correct frequency limits because the kernel
            driver initializes at boot time and reads the BIOS-configured values, treating them
            as the actual hardware limits. In contrast, this TPMI implementation must use
            hard-coded MIN_FREQ_LIMIT and MAX_FREQ_LIMIT constants because the current TPMI
            register values may have been modified after boot and don't reflect the original
            hardware limits.
        """

        min_freq: int | None = None
        max_freq: int | None = None

        addr, instance, cluster = self._get_tpmi_addr(package, die)

        if ftype == "min":
            regname, bfname = self._get_freq_regname("max")
            ratio = self._tpmi.read_ufs_register(addr, instance, cluster, regname, bfname=bfname)
            max_freq = ratio * RATIO_MULTIPLIER
        else:
            regname, bfname = self._get_freq_regname("min")
            ratio = self._tpmi.read_ufs_register(addr, instance, cluster, regname, bfname=bfname)
            min_freq = ratio * RATIO_MULTIPLIER

        if ztype:
            zname = f"ELC {ztype} zone "
        else:
            zname = ""
        self._validate_frequency(freq, ftype, package, die, MIN_FREQ_LIMIT, MAX_FREQ_LIMIT,
                                 min_freq=min_freq, max_freq=max_freq, zname=zname)

    def _set_freq_dies(self, freq: int, ftype: FreqValueType, dies: RelNumsType):
        """Refer to '_UncoreFreqBase._set_freq_dies()'."""

        ratio = int(freq / RATIO_MULTIPLIER)
        regname, bfname = self._get_freq_regname(ftype)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                self._validate_freq(freq, package, die, ftype)
                self._tpmi.write_ufs_register(ratio, addr, instance, cluster, regname,
                                              bfname=bfname)

    def _set_elc_zone_freq_dies(self,
                                freq: int,
                                ztype: ELCZoneType,
                                ftype: FreqValueType,
                                dies: RelNumsType):
        """Refer to '_UncoreFreqBase._set_elc_zone_freq_dies()'."""

        self._check_elc_enabled()

        ratio = int(freq / RATIO_MULTIPLIER)
        regname, bfname = self._get_elc_zone_freq_regname(ztype, ftype)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                self._validate_freq(freq, package, die, ftype, ztype=ztype)
                self._tpmi.write_ufs_register(ratio, addr, instance, cluster, regname,
                                              bfname=bfname)

    @staticmethod
    def _get_elc_threshold_regname(thrtype: ELCThresholdType,
                                   status: bool = False) -> tuple[str, str]:
        """
        Return the TPMI register name and bit field name corresponding to the ELC threshold type.

        Args:
            thrtype: The ELC threshold type.
            status: Return the register for the ELC threshold value if False, return the register
                    for the ELC threshold enabled/disable status if True.

        Returns:
            Tuple containing:
                - regname: TPMI register name.
                - bfname: TPMI bitfield name.
        """

        if thrtype == "low":
            if status:
                raise Error("BUG: ELC low threshold enabled/disabled status TPMI register does not "
                            "exist")
            regname = "UFS_CONTROL"
            bfname = "EFFICIENCY_LATENCY_CTRL_LOW_THRESHOLD"
        elif thrtype == "high":
            regname = "UFS_CONTROL"
            if status:
                bfname = "EFFICIENCY_LATENCY_CTRL_HIGH_THRESHOLD_ENABLE"
            else:
                bfname = "EFFICIENCY_LATENCY_CTRL_HIGH_THRESHOLD"
        else:
            raise Error(f"BUG: Bad ELC threshold type '{thrtype}'")

        return regname, bfname

    def _elc_threshold_raw2percent(self, raw_threshold: int) -> int:
        """
        Convert a raw TPMI ELC threshold value to a percentage.

        Args:
            raw_threshold: Raw TPMI ELC threshold value (0-127).

        Returns:
            Percentage representation of the threshold (0-100).
        """

        # TPMI represents the ELC threshold as an integer between 0 and 127, where 0 corresponds to
        # 0% and 127 corresponds to 100%.
        return (raw_threshold * 100 + 126) // 127

    def _elc_threshold_percent2raw(self, threshold: int) -> int:
        """
        Convert a TPMI ELC threshold value in percent to a raw value.

        Args:
            threshold: TPMI ELC threshold value in percent (0-100).

        Returns:
            Raw TPMI ELC threshold value (0-127).
        """

        # TPMI represents the ELC threshold as an integer between 0 and 127, where 0 corresponds to
        # 0% and 127 corresponds to 100%.
        return (threshold * 127) // 100

    def _get_elc_threshold_dies(self,
                                thrtype: ELCThresholdType,
                                dies: RelNumsType) -> Generator[tuple[int, int, int], None, None]:
        """Refer to '_UncoreFreqBase._get_elc_threshold_dies()'."""

        regname, bfname = self._get_elc_threshold_regname(thrtype)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                threshold = self._tpmi.read_ufs_register(addr, instance, cluster, regname,
                                                         bfname=bfname)
                yield (package, die, self._elc_threshold_raw2percent(threshold))

    def _get_elc_threshold_status_dies(self,
                                       thrtype: ELCThresholdType,
                                       dies: RelNumsType) -> \
                                                    Generator[tuple[int, int, bool], None, None]:
        """Refer to '_UncoreFreqBase._get_elc_threshold_status_dies()'."""

        regname, bfname = self._get_elc_threshold_regname(thrtype, status=True)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                status = self._tpmi.read_ufs_register(addr, instance, cluster, regname,
                                                      bfname=bfname)
                yield (package, die, bool(status))

    def _set_elc_threshold_dies(self, threshold: int, thrtype: ELCThresholdType, dies: RelNumsType):
        """Refer to '_UncoreFreqBase._set_elc_threshold_dies()'."""

        self._check_elc_enabled()

        regname, bfname = self._get_elc_threshold_regname(thrtype)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                self._validate_elc_threshold(threshold, thrtype, package, die)
                threshold_raw = self._elc_threshold_percent2raw(threshold)
                self._tpmi.write_ufs_register(threshold_raw, addr, instance, cluster, regname,
                                              bfname=bfname)

    def _set_elc_threshold_status_dies(self,
                                       status: bool,
                                       thrtype: ELCThresholdType,
                                       dies: RelNumsType):
        """Refer to '_UncoreFreqBase._set_elc_threshold_status_dies()'."""

        self._check_elc_enabled()

        regname, bfname = self._get_elc_threshold_regname(thrtype, status=True)

        for package, pkg_dies in dies.items():
            for die in pkg_dies:
                addr, instance, cluster = self._get_tpmi_addr(package, die)
                self._tpmi.write_ufs_register(int(status), addr, instance, cluster, regname,
                                              bfname=bfname)
