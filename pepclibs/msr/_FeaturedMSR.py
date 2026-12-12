# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@linux.intel.com>

"""
Base class for accessing Model-Specific Register (MSR) features.

Terminology:
    - MSR feature scope (sname): The functional scope of an MSR feature - whether it applies
        per-CPU, per-core, per-package, etc.
    - MSR feature I/O scope (iosname): The I/O scope of the feature. Typically the same as the
        functional scope, but may be different for some MSRs. More information:
        https://github.com/dedekind/dedekind-share/blob/master/2025/msr-scope.md

Public classes overview.

    - 'FeaturedMSR' - the base class for MSR classes that expose MSR features.

Public types overview.

    - 'FeatureTypedDict' - MSR feature information.
    - 'PartialFeatureTypedDict' - partially initialized MSR feature information.
    - 'FeatureValueType' - the type of MSR feature values.
"""

from __future__ import annotations

import copy
import typing

from pepclibs import CPUInfoVars, CPUModels
from pepclibs.helperlibs import ClassHelpers, LocalProcessManager, Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat, ErrorNotSupported
from pepclibs.msr import MSR

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence
    from typing import Literal, TypedDict, Union, cast

    from pepclibs import CPUInfo
    from pepclibs.CPUInfoTypes import ScopeNameType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    # The type of the feature value.
    FeatureValueType = Union[int, float, bool, str]

    _FeatureValsType = Union[dict[int, int], dict[float, int], dict[bool, int], dict[str, int]]

    class FeatureTypedDict(TypedDict, total=False):
        """
        Typed dictionary for MSR feature information.

        Attributes:
            name: The feature name.
            sname: The functional scope name of the feature.
            iosname: The I/O scope name for the feature.
            help: A short description of the feature.
            type: The feature type (e.g., "int", "str", etc.).
            writable: Whether the feature can be modified.
            cpuflags: A set of CPU flags that must be present for the feature to be supported.
            vfms: A list of valid VFM values for the feature.
            vals: A dictionary mapping user-friendly names to MSR values.
            bits: The MSR bits range for the feature.
        """

        name: str
        sname: ScopeNameType
        iosname: ScopeNameType
        help: str
        type: str
        writable: bool
        cpuflags: frozenset[str]
        vfms: frozenset[int]
        vals: _FeatureValsType
        bits: tuple[int, int]

    class PartialFeatureTypedDict(TypedDict, total=False):
        """
        Partially initialized MSR feature information. May include 'None' values for some keys.

        Attributes:
            name: The feature name.
            sname: The functional scope name of the feature.
            iosname: The I/O scope name for the feature.
            help: A short description of the feature.
            type: The feature type (e.g., "int", "str", etc.).
            writable: Whether the feature can be modified (default is 'True').
            cpuflags: A set of CPU flags that must be present for the feature to be supported.
            vfms: A list of valid VFM values for the feature.
            vals: A dictionary mapping user-friendly names to MSR values.
            bits: The MSR bits range for the feature.
        """

        name: str
        sname: ScopeNameType | None
        iosname: ScopeNameType | None
        help: str
        type: str
        writable: bool
        cpuflags: frozenset[str]
        vfms: frozenset[int]
        vals: _FeatureValsType | None
        bits: tuple[int, int] | None

    class _FeatureTypedDict(FeatureTypedDict, total=False):
        """
        Internal version of feature information dictionary.

        Attributes:
            supported: A dictionary indicating whether the feature is supported on each CPU.
            rvals: A dictionary mapping MSR values to user-friendly names.
            vals_nocase: A case-insensitive version of 'vals'.
            rvals_nocase: A case-insensitive version of 'rvals'.
        """

        supported: dict[int, bool]
        rvals: dict[int, FeatureValueType]
        vals_nocase: dict[str, int]
        rvals_nocase: dict[int, str]

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class FeaturedMSR(ClassHelpers.SimpleCloseContext):
    """
    Base class for accessing Model-Specific Register (MSR) features.

    Public methods overview.

    1. Multi-CPU feature I/O.
        - 'read_features()' - read multiple features from CPUs.
        - 'read_feature()' - read a single feature from CPUs.
        - 'read_feature_int()' - read an integer feature from CPUs.
        - 'write_feature()' - write a feature value to CPUs.
        - 'enable_feature()' - enable or disable a boolean feature on CPUs.
        - 'is_feature_enabled()' - check if a boolean feature is enabled on CPUs.
    2. Single-CPU feature I/O.
        - 'read_cpu_feature()' - read a feature from a single CPU.
        - 'read_cpu_feature_int()' - read an integer feature from a single CPU.
        - 'write_cpu_feature()' - write a feature value to a single CPU.
        - 'enable_cpu_feature()' - enable or disable a boolean feature on a single CPU.
        - 'is_cpu_feature_enabled()' - check if a boolean feature is enabled on a single CPU.
    3. Feature support validation.
        - 'validate_feature_supported()' - validate feature support, raise if not supported.
        - 'is_feature_supported()' - check if a feature is supported on all CPUs.
        - 'is_cpu_feature_supported()' - check if a feature is supported on a single CPU.
    4. Miscellaneous.
        - 'msr_bits_str()' - return a string describing the MSR address and bit range.
        - 'close()' - uninitialize the class object.

    Notes:
        - Methods do not validate the 'cpus' argument. The caller must validate CPU numbers.
    """

    regaddr: int = 0
    regname: str = "<UNDEFINED>"
    vendor_name: str = "<UNDEFINED VENDOR>"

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

        _LOG.debug("Initializing MSR %s (0x%x)", self.regname, self.regaddr)

        self._cpuinfo = cpuinfo

        self._close_pman = pman is None
        self._close_msr = msr is None

        # The user-visible features dictionary.
        self.features: dict[str, FeatureTypedDict] = {}

        # The partially initialized features dictionary, must be set by the subclass.
        self._partial_features: dict[str, PartialFeatureTypedDict]

        # The private version of the 'self.features' dictionary.
        self._features: dict[str, _FeatureTypedDict] = {}

        if pman:
            self._pman = pman
        else:
            self._pman = LocalProcessManager.LocalProcessManager()

        proc_cpuinfo = self._cpuinfo.get_proc_cpuinfo()
        if proc_cpuinfo["vendor_name"] != self.vendor_name:
            raise ErrorNotSupported(f"CPU '{self._cpuinfo.get_cpudescr()}' does not support MSR "
                                    f"{self.regaddr:#x} ({self.regname}), which is only supported "
                                    f"by '{self.vendor_name}' CPUs")

        if msr:
            self._msr = msr
        else:
            self._msr = MSR.MSR(self._cpuinfo, pman=self._pman)

        fdict = copy.deepcopy(self._partial_features)
        if typing.TYPE_CHECKING:
            self._features = cast(dict[str, _FeatureTypedDict], fdict)
        else:
            self._features = fdict

        self._init_features_dict()

    def close(self):
        """Uninitialize the class object."""

        _LOG.debug("Closing MSR %s (0x%x)", self.regname, self.regaddr)

        close_attrs = {"_msr": self._close_msr, "_pman": self._close_pman}
        unref_attrs = ("_cpuinfo",)
        ClassHelpers.close(self, close_attrs=close_attrs, unref_attrs=unref_attrs)

    def _init_supported_flag(self):
        """Initialize the 'supported' flag for all features."""

        supported = False
        proc_cpuinfo = self._cpuinfo.get_proc_cpuinfo()
        vfm = proc_cpuinfo["vfm"]

        for finfo in self._features.values():
            finfo["supported"] = {}

            if "vfms" in finfo and vfm not in finfo["vfms"]:
                for cpu in self._cpuinfo.get_cpus():
                    finfo["supported"][cpu] = False
                continue

            if "cpuflags" not in finfo:
                for cpu in self._cpuinfo.get_cpus():
                    supported = True
                    finfo["supported"][cpu] = True
            else:
                proc_percpuinfo = self._cpuinfo.get_proc_percpuinfo()
                for cpu in self._cpuinfo.get_cpus():
                    cpuflags = proc_percpuinfo["flags"][cpu]
                    finfo["supported"][cpu] = finfo["cpuflags"].issubset(cpuflags)
                    if finfo["supported"][cpu]:
                        supported = True

        if not supported:
            # None of the features are supported by this processor.
            raise ErrorNotSupported(f"MSR {self.regaddr:#x} ({self.regname}) is not supported"
                                    f"{self._pman.hostmsg} ({self._cpuinfo.get_cpudescr()})")

    def _init_features_dict_defaults(self):
        """
        Ensure that each feature in the 'self._features' dictionary contains all required keys,
        setting missing keys to their default values.
        """

        for finfo in self._features.values():
            for cpu in self._cpuinfo.get_cpus():
                if finfo["supported"][cpu]:
                    # The 'feature' is supported by at least one CPU, continue initializing it.
                    break
            else:
                continue

            if "vals" in finfo:
                # Build the reverse dictionary for 'vals'.
                finfo["rvals"] = {}
                for name, code in finfo["vals"].items():
                    finfo["rvals"][code] = name

                if finfo["type"] in ("bool", "str"):
                    # Build a lowercase version of 'vals' and 'rvals' for case-insensitive matching.
                    finfo["vals_nocase"] = {}
                    finfo["rvals_nocase"] = {}
                    for name, code in finfo["vals"].items():
                        if typing.TYPE_CHECKING:
                            name_str = cast(str, name)
                        else:
                            name_str = name
                        name_str = name_str.lower()
                        finfo["vals_nocase"][name_str] = code
                        finfo["rvals_nocase"][code] = name_str

    def _init_public_features_dict(self):
        """Create and initialize the public version of the features dictionary."""

        features_copy = copy.deepcopy(self._features)

        # Remove flags we do not want the user to access from 'self.features'.
        for finfo in features_copy.values():
            del finfo["supported"]
            if "rvals" in finfo:
                del finfo["rvals"]
            if "vals_nocase" in finfo:
                del finfo["vals_nocase"]
                del finfo["rvals_nocase"]

        if typing.TYPE_CHECKING:
            self.features = cast(dict[str, FeatureTypedDict], features_copy)
        else:
            self.features = features_copy

    def _init_features_dict(self):
        """
        Initialize the 'features' dictionary with platform-specific information. The subclasses
        can re-define this method and call individual '_init_features_dict_*()' methods.
        """

        self._init_supported_flag()
        self._init_features_dict_defaults()
        self._init_public_features_dict()

    def _mark_cpuflag_features_unsupported(self, cpuflag: str, cpus: Sequence[int]):
        """
        Mark features that require a CPU flag as unsupported on specified CPUs.

        Args:
            cpuflag: The CPU flag name (e.g., "hwp"). Features with this flag in their 'cpuflags'
                     are marked as unsupported.
            cpus: CPU numbers to mark the features as unsupported on.
        """

        for finfo in self._features.values():
            if "cpuflags" in finfo and cpuflag in finfo["cpuflags"]:
                for cpu in cpus:
                    finfo["supported"][cpu] = False

    @staticmethod
    def _get_clx_ap_adjusted_msr_scope(cpuinfo: CPUInfo.CPUInfo) -> Literal["die", "package"]:
        """
        If the current platform is a Cascade Lake AP (CLX-AP), return "die", otherwise return
        "package".

        On CLX-AP platforms, which consist of two Cascade Lake-SP (CLX-SP) dies within a single
        package, most MSRs that have "package" scope on SKX or CLX platforms, have "die" scope on
        CLX-AP. This method helps to adjust the MSR scope accordingly.

        Args:
            cpuinfo: The CPU information object.

        Returns:
            "die" if the platform is CLX-AP (i.e., two dies in one package), otherwise "package".
        """

        proc_cpuinfo = cpuinfo.get_proc_cpuinfo()
        if proc_cpuinfo["vfm"] != CPUModels.MODELS["SKYLAKE_X"]["vfm"]:
            return "package"

        if len(cpuinfo.get_package_dies(package=0)) > 1:
            return "die"

        return "package"

    def validate_feature_supported(self, fname: str, cpus: Sequence[int]):
        """
        Validate that a feature is supported by the specified CPUs.

        Args:
            fname: Name of the feature to validate.
            cpus: CPU numbers to check support for (the caller must validate CPU numbers).

        Raises:
            ErrorNotSupported: The feature is not supported on one or more of the specified CPUs.
        """

        if fname not in self._features:
            features_str = ", ".join(set(self._features))
            raise Error(f"Unknown feature '{fname}', known features are: {features_str}")

        supported_cpus = []
        unsupported_cpus = []
        for cpu in cpus:
            if self._features[fname]["supported"][cpu]:
                supported_cpus.append(cpu)
            else:
                unsupported_cpus.append(cpu)

        if unsupported_cpus:
            if not supported_cpus:
                raise ErrorNotSupported(f"{self._features[fname]['name']} is not supported on "
                                        f"{self._cpuinfo.get_cpudescr()}")

            supported_str = Trivial.rangify(supported_cpus)
            unsupported_str = Trivial.rangify(unsupported_cpus)
            raise ErrorNotSupported(f"{self._features[fname]['name']} is not supported on CPUs "
                                    f"{unsupported_str}.\n{self._cpuinfo.get_cpudescr()} supports "
                                    f"{self._features[fname]['name']} only on the following CPUs: "
                                    f"{supported_str}")

    def is_feature_supported(self, fname: str, cpus: Sequence[int]) -> bool:
        """
        Check if a feature is supported by the specified CPUs.

        Args:
            fname: Name of the feature to check.
            cpus: CPU numbers to check (the caller must validate CPU numbers).

        Returns:
            True if the feature is supported for all specified CPUs, False otherwise.
        """

        result: bool = True
        try:
            self.validate_feature_supported(fname, cpus)
        except ErrorNotSupported:
            result = False

        _LOG.debug("Feature '%s' (%s) is %s on CPUs %s", fname, self.msr_bits_str(fname),
                   "supported" if result else "not supported", self._cpuinfo.cpus_to_str(cpus))

        return result

    def is_cpu_feature_supported(self, fname: str, cpu: int) -> bool:
        """
        Check if a specific CPU supports a given feature.

        Args:
            fname: Name of the feature to check for support.
            cpu: CPU number to check (the caller must validate CPU number).

        Returns:
            True if the specified CPU supports the feature, False otherwise.
        """

        return self.is_feature_supported(fname, (cpu,))

    def _check_fname(self, fname: str):
        """
        Verify that the provided feature name exists in the list of known features.

        Args:
            fname: Name of the feature to check.
        """

        if fname not in self._features:
            features_str = ", ".join(set(self._features))
            raise Error(f"Unknown feature '{fname}', known features are: {features_str}")

    def msr_bits_str(self, fname: str) -> str:
        """
        Return a string describing the MSR register address and bit range for the specified feature.

        Args:
            fname: Name of the feature for which to return the description.

        Returns:
            A string in the format "<name> (<address>) bits (<start>:<end>)" or
            "<name> <address> bit <n>".

        Examples:
            "MSR_PLATFORM_INFO (0xce) bits 55:48"
        """

        self._check_fname(fname)

        bits = self._features[fname].get("bits")
        if bits:
            if bits[0] == bits[1]:
                bits_str = f" bit {bits[0]}"
            else:
                bits_str = f" bits {bits[0]}:{bits[1]}"
        else:
            bits_str = ""

        return f"{self.regname} {self.regaddr:#x}{bits_str}"

    def _normalize_feature_value(self, fname: str, val: FeatureValueType) -> int:
        """
        Validate and normalize a feature value.

        Args:
            fname: The name of the feature whose value is being normalized.
            val: The value to normalize.

        Returns:
            The normalized value suitable for writing to the MSR register.
        """

        finfo = self._features[fname]

        if not finfo.get("vals"):
            return int(val)

        if finfo["type"] == "bool":
            # Treat boolean 'True' as "on", and 'False' as "off".
            if val is True:
                val_str = "on"
            elif val is False:
                val_str = "off"
            else:
                val_str = str(val)
        else:
            val_str = str(val)

        if val_str in finfo["vals"]:
            if typing.TYPE_CHECKING:
                vals_dict = cast(dict[str, int], finfo["vals"])
            else:
                vals_dict = finfo["vals"]
            return vals_dict[val_str]

        if "vals_nocase" in finfo and val_str.lower() in finfo["vals_nocase"]:
            return finfo["vals_nocase"][val_str.lower()]

        vals_str = ", ".join([str(v) for v in finfo["vals"]])
        raise Error(f"Bad value '{val}' for the '{finfo['name']}' feature, use one of:\n  "
                    f"{vals_str}")

    def _get_smallest_iosname(self, fnames: Sequence[str]) -> ScopeNameType:
        """
        Find the smallest (most granular) I/O scope among the specified features.

        Args:
            fnames: Feature names to compare.

        Returns:
            The smallest scope name among all features.
        """

        # I/O scope names -> granularity levels, in order to compare them.
        granularities = {name: level for level, name in enumerate(CPUInfoVars.SCOPE_NAMES)}

        # Find the minimum granularity level.
        min_granularity = len(CPUInfoVars.SCOPE_NAMES) - 1
        for fname in fnames:
            feature_iosname = self._features[fname]["iosname"]
            granularity = granularities[feature_iosname]
            min_granularity = min(min_granularity, granularity)

        return CPUInfoVars.SCOPE_NAMES[min_granularity]

    def _intval_to_val(self, fname: str, intval: int, cpu: int) -> FeatureValueType:
        """
        Convert a feature value read from the MSR to the user-friendly value, if the feature has
        one.

        Args:
            fname: Name of the feature.
            intval: The feature value read from the MSR.
            cpu: The CPU number the value was read from, for the error message.

        Returns:
            The user-friendly value, or 'intval' if the feature has no user-friendly values.

        Raises:
            ErrorBadFormat: The feature has user-friendly values, but none for 'intval'.
        """

        finfo = self._features[fname]
        if "rvals" not in finfo:
            return intval

        if intval not in finfo["rvals"]:
            known = ", ".join(f"{name} ({code})" for code, name in finfo["rvals"].items())
            raise ErrorBadFormat(f"Unknown value {intval} of feature '{fname}' "
                                 f"({self.msr_bits_str(fname)}) on CPU {cpu}"
                                 f"{self._pman.hostmsg}, the known values are {known}")

        return finfo["rvals"][intval]

    def read_features(self, fnames: Sequence[str], cpus: Sequence[int]) -> \
                                    Generator[tuple[int, dict[str, FeatureValueType]], None, None]:
        """
        Read the values of multiple features from the MSR for given CPUs and yield the results.

        Args:
            fnames: Sequence of feature names to read.
            cpus: CPU numbers to read from (the caller must validate CPU numbers).

        Yields:
            Tuples of (cpu, values), where 'cpu' is the CPU number and 'values' is a dictionary
            mapping feature names to their values for that CPU. The keys in 'values' are ordered
            according to the order of feature names in 'fnames'.

        Raises:
            ErrorBadFormat: A feature has user-friendly values, but none for the value read from
                            the MSR.
        """

        for fname in fnames:
            self.validate_feature_supported(fname, cpus)

        _LOG.debug("Reading features %s on CPUs %s",
                   ",".join(fnames), self._cpuinfo.cpus_to_str(cpus))

        # Read all features from MSR in bulk.
        min_iosname = self._get_smallest_iosname(fnames)
        msr_values: dict[int, int] = {}
        for cpu, regval in self._msr.read(self.regaddr, cpus, iosname=min_iosname):
            msr_values[cpu] = regval

        # Build the resulting feature values dictionary.
        for cpu in cpus:
            vals: dict[str, FeatureValueType] = {}

            for fname in fnames:
                regval = msr_values[cpu]
                bits = self._features[fname]["bits"]
                intval = self._msr.get_bits(regval, bits)
                vals[fname] = self._intval_to_val(fname, intval, cpu)

            yield cpu, vals

    def read_feature(self,
                     fname: str,
                     cpus: Sequence[int]) -> \
                                                Generator[tuple[int, FeatureValueType], None, None]:
        """
        Read the value of a feature from the MSR for given CPUs and yield the results.

        Args:
            fname: Name of the feature to read.
            cpus: CPU numbers to read from (the caller must validate CPU numbers).

        Yields:
            Tuples of (cpu, val), where 'cpu' is the CPU number and 'val' is the value of the
            feature read from that CPU.

        Raises:
            ErrorBadFormat: The feature has user-friendly values, but none for the value read
                            from the MSR.
        """

        self.validate_feature_supported(fname, cpus)

        _LOG.debug("Reading feature '%s' (%s) on CPUs %s",
                   fname, self.msr_bits_str(fname), self._cpuinfo.cpus_to_str(cpus))

        bits = self._features[fname]["bits"]
        for cpu, intval in self._msr.read_bits(self.regaddr, bits, cpus,
                                               iosname=self._features[fname]["iosname"]):
            yield cpu, self._intval_to_val(fname, intval, cpu)

    def read_feature_int(self,
                         fname: str,
                         cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Same as 'read_feature()', but ensures that the returned value is of type 'int'.

        Args:
            fname: Name of the feature to read.
            cpus: CPU numbers to read from (the caller must validate CPU numbers).

        Yields:
            Tuples of (cpu, val), where 'cpu' is the CPU number and 'val' is the integer value.
        """

        finfo = self._features[fname]
        if finfo["type"] != "int":
            raise Error(f"BUG: Feature '{fname}' is not of integer type")

        if typing.TYPE_CHECKING:
            for cpu, val in self.read_feature(fname, cpus):
                yield cpu, cast(int, val)
        else:
            yield from self.read_feature(fname, cpus)

    def read_cpu_feature(self, fname: str, cpu: int) -> FeatureValueType:
        """
        Read the value of a feature from for a given CPU and return the result.

        Args:
            fname: Name of the feature to read.
            cpu: CPU number to read the feature from (the caller must validate CPU number).

        Returns:
            The value of the requested feature for the specified CPU.
        """

        for _, val in self.read_feature(fname, (cpu,)):
            return val

        raise Error(f"Failed to read feature '{fname}' from CPU {cpu}")

    def read_cpu_feature_int(self, fname: str, cpu: int) -> int:
        """
        Same as 'read_cpu_feature()', but ensures that the returned value is of type 'int'.

        Args:
            fname: Name of the feature to read.
            cpu: CPU number to read the feature from (the caller must validate CPU number).

        Returns:
            The integer value of the requested feature for the specified CPU.
        """

        finfo = self._features[fname]
        if finfo["type"] != "int":
            raise Error(f"BUG: Feature '{fname}' is not of integer type")

        return int(self.read_cpu_feature(fname, cpu))

    def is_feature_enabled(self, fname: str, cpus: Sequence[int]) -> \
                                                            Generator[tuple[int, bool], None, None]:
        """
        Check whether a boolean feature is enabled for specified CPUs.

        Args:
            fname: Name of the feature to check.
            cpus: CPU numbers to check (the caller must validate CPU numbers).

        Yields:
            Tuples of (cpu, enabled), where 'cpu' is the CPU number and 'enabled' is True if the
            feature is enabled, False otherwise.
        """

        self.validate_feature_supported(fname, cpus)

        if self._features[fname]["type"] != "bool":
            raise Error(f"Feature '{fname}' is not boolean, use 'read_feature()' instead")

        _LOG.debug("Checking if feature '%s' (%s) is enabled on CPUs %s",
                   fname, self.msr_bits_str(fname), self._cpuinfo.cpus_to_str(cpus))

        for cpu, vals in self.read_features([fname], cpus):
            enabled = vals[fname] in {"on", "enabled"}
            yield cpu, enabled

    def is_cpu_feature_enabled(self, fname: str, cpu: int) -> bool:
        """
        Check if a CPU feature is enabled for a CPU.

        Args:
            fname: Name of the feature to check.
            cpu: CPU number to check (the caller must validate CPU number).

        Returns:
            True if the feature is enabled for the specified CPU, False otherwise.
        """

        for _, enabled in self.is_feature_enabled(fname, (cpu,)):
            return enabled

        raise Error(f"Failed to check if feature '{fname}' is enabled on CPU {cpu}")

    def write_feature(self, fname: str, val: FeatureValueType, cpus: Sequence[int]):
        """
        Write a feature value for the specified CPUs.

        Args:
            fname: Name of the feature to write.
            val: The value to write.
            cpus: CPU numbers to write the feature on (the caller must validate CPU numbers).
        """

        self.validate_feature_supported(fname, cpus)
        val = self._normalize_feature_value(fname, val)

        _LOG.debug("Writing feature '%s' (%s) on CPUs %s, value: %s",
                   fname, self.msr_bits_str(fname), self._cpuinfo.cpus_to_str(cpus), val)

        finfo = self._features[fname]
        if not finfo["writable"]:
            fullname = finfo["name"]
            raise Error(f"Feature '{fullname}' can not be modified{self._pman.hostmsg}, it is "
                        f"read-only")

        self._msr.write_bits(self.regaddr, finfo["bits"], val, cpus, iosname=finfo["iosname"])

    def write_cpu_feature(self, fname: str, val: FeatureValueType, cpu: int):
        """
        Write a feature value for a specified CPU.

        Args:
            fname: Name of the feature to write.
            val: The value to write.
            cpu: CPU number to write the feature for (the caller must validate CPU number).
        """

        self.write_feature(fname, val, (cpu,))

    def enable_feature(self, fname: str, enable: bool | str, cpus: Sequence[int]):
        """
        Enable or disable a boolean feature for specified CPUs.

        Args:
            fname: Name of the feature to enable or disable.
            enable: Enable the feature if True, "on", or "enable"; disable the feature if False,
                    "off", or "disable".
            cpus: CPU numbers to enable or disable the feature for (the caller must validate CPU
                  numbers).
        """

        self.validate_feature_supported(fname, cpus)

        if self._features[fname]["type"] != "bool":
            name = self._features[fname]["name"]
            raise Error(f"Feature '{name}' is not boolean, use 'write_feature()' instead")

        if enable in {True, "on", "enable"}:
            val = "on"
        elif enable in {False, "off", "disable"}:
            val = "off"
        else:
            name = self._features[fname]["name"]
            good_vals = "True/False, 'on'/'off', 'enable'/'disable'"
            raise Error(f"Bad value '{enable}' for a boolean feature '{name}', use: {good_vals}")

        self.write_feature(fname, val, cpus)

    def enable_cpu_feature(self, fname: str, enable: bool | str, cpu: int):
        """
        Enable or disable a boolean feature for a specified CPU.

        Args:
            fname: Name of the feature to enable or disable.
            enable: Enable the feature if True, "on", or "enable"; disable the feature if False,
                    "off", or "disable".
            cpu: CPU number to enable or disable the feature for (the caller must validate CPU
                 number).
        """

        self.enable_feature(fname, enable, (cpu,))
