# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>

"""
Provide an API for MSR 0x774 (MSR_HWP_REQUEST), an architectural MSR available on many Intel
platforms.

Public classes overview.

    - 'HWPRequest' - read and write the MSR_HWP_REQUEST features.

Public constants overview.

    - 'MSR_HWP_REQUEST' - the MSR address.
    - 'FEATURES' - the MSR feature descriptions.
"""

from __future__ import annotations

import copy
import typing

from pepclibs.helperlibs.Exceptions import ErrorNotSupported
from pepclibs.msr import PMEnable, _FeaturedMSR

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from typing import Final

    from pepclibs import CPUInfo
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.msr import MSR
    from pepclibs.msr._FeaturedMSR import PartialFeatureTypedDict

# The Hardware Power Management Request Model Specific Register.
MSR_HWP_REQUEST: Final = 0x774

# Description of CPU features controlled by 'MSR_HWP_REQUEST'.
FEATURES: Final[dict[str, PartialFeatureTypedDict]] = {
    "min_perf": {
        "name": "Min. CPU performance",
        "sname": "CPU",
        "iosname": "CPU",
        "help": """The minimum desired CPU performance.""",
        "cpuflags": frozenset({"hwp"}),
        "type": "int",
        "bits": (7, 0),
        "writable": True,
    },
    "max_perf": {
        "name": "Max. CPU performance",
        "sname": "CPU",
        "iosname": "CPU",
        "help": """The maximum desired CPU performance.""",
        "cpuflags": frozenset({"hwp"}),
        "type": "int",
        "bits": (15, 8),
        "writable": True,
    },
    "epp": {
        "name": "Energy Performance Preference",
        "sname": "CPU",
        "iosname": "CPU",
        "help": """Energy Performance Preference is a hint to the CPU running in HWP mode about the
                   power and performance preference. Value 0 indicates highest performance and
                   value 255 indicates maximum energy savings.""",
        "cpuflags": frozenset({"hwp", "hwp_epp"}),
        "type": "int",
        "bits": (31, 24),
        "writable": True,
    },
    "pkg_control": {
        "name": "HWP is controlled by MSR_HWP_REQUEST_PKG",
        "sname": "CPU",
        "iosname": "CPU",
        "help": f"""When enabled, the CPU ignores this per-CPU MSR {MSR_HWP_REQUEST}
                    (MSR_HWP_REQUEST), and instead, uses per-package MSR 0x772
                    (MSR_HWP_REQUEST_PKG).""",
        "cpuflags": frozenset({"hwp", "hwp_pkg_req"}),
        "type": "bool",
        "vals": {"on": 1, "off": 0},
        "bits": (42, 42),
        "writable": True,
    },
    "epp_valid": {
        "name": "EPP is controlled by MSR_HWP_REQUEST",
        "sname": "CPU",
        "iosname": "CPU",
        "help": f"""When set, the CPU reads the EPP value from per-CPU MSR {MSR_HWP_REQUEST}
                    (MSR_HWP_REQUEST), even if bit 42 ('pkg_control') is set.""",
        "cpuflags": frozenset({"hwp", "hwp_epp"}),
        "type": "bool",
        "vals": {"on": 1, "off": 0},
        "bits": (60, 60),
        "writable": True,
    },
    "max_perf_valid": {
        "name": "Max. performance is controlled by MSR_HWP_REQUEST",
        "sname": "CPU",
        "iosname": "CPU",
        "help": f"""When set, the CPU reads the Maximum performance value from per-CPU MSR
                   {MSR_HWP_REQUEST} (MSR_HWP_REQUEST), even if bit 42 ('pkg_control') is set.""",
        "cpuflags": frozenset({"hwp"}),
        "type": "bool",
        "vals": {"on": 1, "off": 0},
        "bits": (62, 62),
        "writable": True,
    },
    "min_perf_valid": {
        "name": "Min. performance is controlled by MSR_HWP_REQUEST",
        "sname": "CPU",
        "iosname": "CPU",
        "help": f"""When set, the CPU reads the Minimum performance value from per-CPU MSR
                    {MSR_HWP_REQUEST} (MSR_HWP_REQUEST), even if bit 42 ('pkg_control') is set.""",
        "cpuflags": frozenset({"hwp"}),
        "type": "bool",
        "vals": {"on": 1, "off": 0},
        "bits": (63, 63),
        "writable": True,
    },
}

class HWPRequest(_FeaturedMSR.FeaturedMSR):
    """
    Provide an API for MSR 0x774 (MSR_HWP_REQUEST), an architectural MSR available on many Intel
    platforms.

    Refer to '_FeaturedMSR.FeaturedMSR' docstring for public methods overview. In addition to the
    base class methods, provide the following public methods.

    1. Multi-CPU package control.
        - 'is_feature_pkg_controlled()' - check if MSR_HWP_REQUEST_PKG controls a feature.
        - 'disable_feature_pkg_control()' - disable the MSR_HWP_REQUEST_PKG control of a feature.
        - 'disable_feature_pkg_control_remote()' - same as 'disable_feature_pkg_control()', but
                                                   use bulk MSR accesses.
    2. Single-CPU package control.
        - 'is_cpu_feature_pkg_controlled()' - check if MSR_HWP_REQUEST_PKG controls a feature.
        - 'disable_cpu_feature_pkg_control()' - disable the MSR_HWP_REQUEST_PKG control of a
                                                feature.
    """

    regaddr = MSR_HWP_REQUEST
    regname = "MSR_HWP_REQUEST"
    vendor_name = "GenuineIntel"

    def __init__(self,
                 cpuinfo: CPUInfo.CPUInfo,
                 pman: ProcessManagerType | None = None,
                 msr: MSR.MSR | None = None):
        """
        Initialize a class instance.

        Args:
            cpuinfo: The CPU information object.
            pman: The process manager object that defines the target host. If not provided, a
                  local process manager will be used.
            msr: An optional 'MSR.MSR()' object to use for writing to the MSR register. If not
                 provided, a new MSR object will be created.

        Raises:
            ErrorNotSupported: CPU vendor is not supported or the CPU does not have the MSR.
        """

        self._partial_features = copy.deepcopy(FEATURES)

        super().__init__(cpuinfo, pman=pman, msr=msr)

        # Mark HWP features as unsupported on CPUs that do not support HWP or have it disabled.
        hwp_disabled_cpus = PMEnable.get_hwp_disabled_cpus(self._cpuinfo, self._msr)
        self._mark_cpuflag_features_unsupported("hwp", hwp_disabled_cpus)

    def is_feature_pkg_controlled(self, fname: str, cpus: Sequence[int]) -> \
                                                            Generator[tuple[int, bool], None, None]:
        """
        Check whether the specified HWP feature is managed by the package-level MSR
        ('MSR_HWP_REQUEST_PKG') or by the per-CPU MSR ('MSR_HWP_REQUEST'). If package control is not
        supported, the feature is considered to be controlled per-CPU. If package control is
        enabled, further check if the "valid" bit of the feature allows per-CPU override.

        Args:
            fname: Name of the feature to check.
            cpus: CPU numbers to check the feature for.

        Yields:
            Tuples of (cpu, pkg_controlled), where 'cpu' is the CPU number and 'pkg_controlled' is
            True if the feature is controlled by the package-level MSR, False if controlled per-CPU.
        """

        # Check if pkg_control is supported.
        try:
            self.validate_feature_supported("pkg_control", cpus)
        except ErrorNotSupported:
            # If package control is not supported, 'fname' is controlled on a per-CPU basis.
            for cpu in cpus:
                yield cpu, False
            return

        # Determine which features to read.
        valid_fname = f"{fname}_valid"
        fnames = ["pkg_control"]

        try:
            self.validate_feature_supported(valid_fname, cpus)
            fnames.append(valid_fname)
        except ErrorNotSupported:
            pass

        # Read features in bulk.
        for cpu, vals in self.read_features(fnames, cpus):
            pkg_control = vals["pkg_control"] in {"on", "enabled"}
            if not pkg_control:
                yield cpu, False
                continue

            # Package control is enabled. Check if it can be overridden by the valid bit.
            if valid_fname in vals:
                valid = vals[valid_fname] in {"on", "enabled"}
                if valid:
                    # The valid bit is set, so per-CPU control overrides package control.
                    yield cpu, False
                else:
                    yield cpu, True
            else:
                # No valid bit exists for this feature, so package control applies.
                yield cpu, True

    def is_cpu_feature_pkg_controlled(self, fname: str, cpu: int) -> bool:
        """
        Check whether the specified HWP feature is managed by the package-level MSR
        ('MSR_HWP_REQUEST_PKG') or by the per-CPU MSR ('MSR_HWP_REQUEST'). If package control is not
        supported, the feature is considered to be controlled per-CPU. If package control is
        enabled, further check if the "valid" bit of the feature allows per-CPU override.

        Args:
            fname: Name of the feature to check.
            cpu: CPU number to check the feature for.

        Returns:
           True if the feature is controlled by the package-level MSR, False if controlled per-CPU.
        """

        try:
            pkg_control = self.is_cpu_feature_enabled("pkg_control", cpu)
        except ErrorNotSupported:
            # If package control is not supported, 'fname' is controlled on a per-CPU basis.
            return False

        if pkg_control:
            # Even if package control is enabled, it can be overridden by the 'fname' "valid" bit.
            valid = self.is_cpu_feature_enabled(f"{fname}_valid", cpu)
            if not valid:
                return True

        return False

    def disable_feature_pkg_control_remote(self, fname: str, cpus: Sequence[int]) -> None:
        """
        Disable the 'MSR_HWP_REQUEST_PKG' control for the specified HWP feature using bulk MSR
        accesses. Read the package control state of all CPUs in one bulk read operation, then set
        the valid bit on CPUs with package control enabled in one bulk write operation.

        Args:
            fname: The feature name to disable package control for.
            cpus: CPU numbers to disable package control for.
        """

        try:
            self.validate_feature_supported("pkg_control", cpus)
        except ErrorNotSupported:
            # If package control is not supported, 'fname' is controlled on a per-CPU basis.
            return

        # Find CPUs where pkg_control is enabled.
        cpus_to_update: list[int] = []
        for cpu, vals in self.read_features(["pkg_control"], cpus):
            if vals["pkg_control"] in {"on", "enabled"}:
                cpus_to_update.append(cpu)

        # Set the valid bit for all CPUs that need it in a single bulk operation.
        if cpus_to_update:
            self.write_feature(f"{fname}_valid", "on", cpus_to_update)

    def disable_feature_pkg_control(self, fname: str, cpus: Sequence[int]):
        """
        Disable the 'MSR_HWP_REQUEST_PKG' control for the specified HWP feature, allowing the
        feature to be managed on a per-CPU basis instead of at the package level. If package-level
        control is not supported on the target CPUs, return without making changes.

        Args:
            fname: Name of the HWP feature associated with 'MSR_HWP_REQUEST'.
            cpus: CPU numbers for which to disable package-level control.
        """

        if self._pman.is_remote:
            self.disable_feature_pkg_control_remote(fname, cpus)
        else:
            for cpu in cpus:
                self.disable_cpu_feature_pkg_control(fname, cpu)

    def disable_cpu_feature_pkg_control(self, fname: str, cpu: int) -> None:
        """
        Disable the 'MSR_HWP_REQUEST_PKG' control for the specified HWP feature, allowing the
        feature to be managed on a per-CPU basis instead of at the package level. If package-level
        control is not supported on the target CPU, return without making changes.

        Args:
            fname: Name of the HWP feature associated with 'MSR_HWP_REQUEST'.
            cpu: CPU number for which to disable package-level control.
        """

        try:
            pkg_control = self.is_cpu_feature_enabled("pkg_control", cpu)
        except ErrorNotSupported:
            # If package control is not supported, 'fname' is controlled on a per-CPU basis.
            return

        if pkg_control:
            self.write_cpu_feature(f"{fname}_valid", "on", cpu)
