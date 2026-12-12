#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2022-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Antti Laakso <antti.laakso@linux.intel.com>
#          Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Test public methods of Featured MSR modules."""

from __future__ import annotations

import typing

import pytest

from pepclibs import CPUInfo
from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat
from pepclibs.msr import MSR, PCStateConfigCtl
from tests import _MSRCommon, _TestsCommon
from tests._MSRCommon import get_params  # pylint: disable=unused-import

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import cast

    from pepclibs.msr import _FeaturedMSR
    from pepclibs.msr._FeaturedMSR import FeatureTypedDict, FeatureValueType
    from tests._MSRCommon import FeaturedMSRTestParamsTypedDict

def _get_fmsr(params: FeaturedMSRTestParamsTypedDict) -> \
                                            Generator[_FeaturedMSR.FeaturedMSR, None, None]:
    """
    Yield initialized FeaturedMSR subclass objects for testing (e.g., 'PCStateConfigCtl').

    Args:
        params: The test parameters dictionary.

    Yields:
        Featured MSR objects initialized with different parameters for testing.
    """

    cpuinfo = params["cpuinfo"]
    for fmsr_class in params["feature_classes"]:
        for enable_cache in (True, False):
            with MSR.MSR(cpuinfo, pman=params["pman"], enable_cache=enable_cache) as msr, \
                 fmsr_class(pman=params["pman"], cpuinfo=cpuinfo, msr=msr) as fmsr:
                yield fmsr

def _get_msr_feature_test_params(fmsr: _FeaturedMSR.FeaturedMSR,
                                 params: FeaturedMSRTestParamsTypedDict,
                                 include_ro: bool = True,
                                 include_rw: bool=True,
                                 supported_only: bool = True) -> \
                                            Generator[tuple[str, FeatureTypedDict], None, None]:
    """
    Yield tuples of feature name and feature information dictionary for testing featured MSR
    modules.

    Args:
        fmsr: The featured MSR module object that is being tested.
        params: The test parameters dictionary.
        include_ro: Include read-only features if True.
        include_rw: Include writable features if True.
        supported_only: Include unsupported features if True.

    Yields:
        Tuples containing the feature name and the feature information dictionary.
    """

    for name, finfo in fmsr.features.items():
        if finfo.get("writable"):
            if not include_rw:
                continue
        elif not include_ro:
            continue

        if not fmsr.is_feature_supported(name, params["cpus"]) and supported_only:
            continue

        # The 'pkg_cstate_limit' has a dependency to 'lock' feature. If 'lock' feature is
        # enabled, then 'pkg_cstate_limit' not included.
        if name == "pkg_cstate_limit" and \
           fmsr.is_feature_supported("pkg_cstate_limit_lock", params["cpus"]) and \
           fmsr.is_cpu_feature_enabled("pkg_cstate_limit_lock", 0):
            continue

        if not _MSRCommon.is_safe_to_set(name, params["hostname"]):
            continue

        yield name, finfo

def _get_bad_feature_names() -> Generator[str, None, None]:
    """Yield invalid feature names for testing purposes."""

    vals = ("C1_demotion", " c1_demotion", "c1_demotion ", "", "all", "0")
    yield from vals

def _get_bad_feature_values(finfo: FeatureTypedDict) -> Generator[bool | str | int, None, None]:
    """
    Yield invalid values for a feature based on its type information.

    Args:
        finfo: A feature information dictionary to yield invalid values for.

    Yields:
        Invalid values for the feature based on its type.
    """

    vals: set[str | int]

    ftype = finfo.get("type")
    if ftype == "bool":
        vals = {"0", "all", -1, ""}
    elif ftype in ("int", "float"):
        vals = {"True", True, -1, ""}
    else:
        raise AssertionError(f"Unknown feature type: {ftype}")

    # Ensure we don't return valid values.
    if "vals" in finfo:
        vals -= set(finfo["vals"].values())

    yield from vals

def _get_good_feature_values(finfo: FeatureTypedDict) -> Generator[bool | str, None, None]:
    """
    Yield valid values for a feature based on its type information.

    Args:
        finfo: A feature information dictionary to yield valid values for.

    Yields:
        Valid values for the feature based on its type.
    """

    ftype = finfo.get("type")
    if ftype == "bool":
        vals = (True, False, "enable", "disable")
        yield from vals

def _check_feature_val_and_type(val: FeatureValueType, name: str, fmsr: _FeaturedMSR.FeaturedMSR):
    """
    Check feature value and its type.

    Args:
        val: The feature value to check.
        name: The name of the feature.
        fmsr: The featured MSR module object that is being tested.
    """

    finfo = fmsr.features[name]
    if "type" in finfo:
        if finfo["type"] == "int":
            assert isinstance(val, int)
        elif finfo["type"] == "float":
            assert isinstance(val, float)
        elif finfo["type"] == "bool":
            assert val in ("on", "off")
        elif finfo["type"] == "str":
            assert isinstance(val, str)
        else:
            raise AssertionError(f"Unknown '{name}' feature type: {type(val)}")

def test_msr_read_feature_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'read_feature()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name, _ in _get_msr_feature_test_params(fmsr, params):
            for cpu, val in fmsr.read_feature(name, params["testcpus"]):
                _check_feature_val_and_type(val, name, fmsr)
                assert cpu in params["testcpus"]

            allcpus = []
            for cpu, val in fmsr.read_feature(name, params["cpus"]):
                _check_feature_val_and_type(val, name, fmsr)
                allcpus.append(cpu)
            assert allcpus == params["cpus"]

def test_msr_read_feature_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'read_feature()' method with invalid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name in _get_bad_feature_names():
            with pytest.raises(Error):
                for cpu, val in fmsr.read_feature(name, params["testcpus"]):
                    _check_feature_val_and_type(val, name, fmsr)
                    assert cpu in params["testcpus"]
            with pytest.raises(Error):
                for bad_cpus in _MSRCommon.get_bad_cpus_nums(params):
                    bad_cpus_norm = params["cpuinfo"].normalize_cpus(bad_cpus)
                    for cpu, val in fmsr.read_feature(name, bad_cpus_norm):
                        _check_feature_val_and_type(val, name, fmsr)
                        assert cpu in params["testcpus"]

def _flip_bits(val: int, bits: tuple[int, int]) -> int:
    """
    Flip the bits of an integer value within a specified bit range.

    Args:
        val: The integer value to flip bits of.
        bits: A tuple containing the bits range (MSB, LSB).

    Returns:
        The integer value with the specified bits flipped.
    """

    bits_cnt = (bits[0] - bits[1]) + 1
    max_val = (1 << bits_cnt) - 1
    return max_val ^ val

def test_msr_write_feature_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'write_feature()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name, finfo in _get_msr_feature_test_params(fmsr, params, include_ro=False):
            if "vals" in finfo:
                for val in finfo["vals"]:
                    fmsr.write_feature(name, val, params["testcpus"])
            else:
                val = fmsr.read_cpu_feature(name, params["testcpus"][0])
                assert finfo["type"] == "int", \
                       f"Unexpected type for '{name}' feature: {finfo['type']}"
                if typing.TYPE_CHECKING:
                    val = cast(int, val)
                newval = _flip_bits(val, finfo["bits"])
                fmsr.write_feature(name, newval, params["testcpus"])

def test_msr_write_feature_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'write_feature()' method with invalid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name in _get_bad_feature_names():
            with pytest.raises(Error):
                fmsr.write_feature(name, 0, params["testcpus"])

        for name, _ in _get_msr_feature_test_params(fmsr, params, include_rw=False):
            val = fmsr.read_cpu_feature(name, params["testcpus"][0])
            with pytest.raises(Error):
                fmsr.write_feature(name, val, params["testcpus"])

        for name, finfo in _get_msr_feature_test_params(fmsr, params, include_ro=False):
            val = fmsr.read_cpu_feature(name, params["testcpus"][0])
            if "vals" in finfo:
                for bad_val in _get_bad_feature_values(finfo):
                    with pytest.raises(Error):
                        fmsr.write_feature(name, bad_val, params["testcpus"])
            else:
                bad_bits = (finfo["bits"][0] + 1, finfo["bits"][1])
                assert finfo["type"] == "int", \
                       f"Unexpected type for '{name}' feature: {finfo['type']}"
                if typing.TYPE_CHECKING:
                    val = cast(int, val)
                bad_val = _flip_bits(val, bad_bits)
                with pytest.raises(Error):
                    fmsr.write_feature(name, bad_val, params["testcpus"])

def test_msr_enable_feature_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'enable_feature()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name, finfo in _get_msr_feature_test_params(fmsr, params, include_ro=False):
            if finfo.get("type") != "bool":
                continue

            for enable in _get_good_feature_values(finfo):
                fmsr.enable_feature(name, enable, params["testcpus"])
                fmsr.enable_feature(name, enable, params["cpus"])

def test_msr_enable_feature_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'enable_feature()' method with invalid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name, finfo in _get_msr_feature_test_params(fmsr, params, include_ro=False):
            if finfo.get("type") != "bool":
                finfo["type"] = "bool"
                valid = True
                with pytest.raises(Error):
                    fmsr.enable_feature(name, valid, params["testcpus"])
                with pytest.raises(Error):
                    fmsr.enable_feature(name, valid, params["cpus"])

            for invalid in _get_bad_feature_values(finfo):
                if typing.TYPE_CHECKING:
                    invalid = cast(bool | str, invalid)
                with pytest.raises(Error):
                    fmsr.enable_feature(name, invalid, params["testcpus"])
                with pytest.raises(Error):
                    fmsr.enable_feature(name, invalid, params["cpus"])

def test_msr_is_feature_enabled_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'is_feature_enabled()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name, finfo in _get_msr_feature_test_params(fmsr, params, include_ro=False):
            if finfo.get("type") != "bool":
                continue

            for enable in (True, False):
                fmsr.enable_feature(name, enable, params["testcpus"])
                for cpu, enabled in fmsr.is_feature_enabled(name, params["testcpus"]):
                    assert enable == enabled
                    assert cpu in params["testcpus"]

                fmsr.enable_feature(name, enable, params["cpus"])
                allcpus = []
                for cpu, enabled in fmsr.is_feature_enabled(name, params["cpus"]):
                    assert enable == enabled
                    allcpus.append(cpu)
                assert allcpus == params["cpus"]

def test_msr_is_feature_enabled_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'is_feature_enabled()' method with invalid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name, finfo in _get_msr_feature_test_params(fmsr, params, include_ro=False):
            if finfo.get("type") != "bool":
                with pytest.raises(Error):
                    for cpu, _ in fmsr.is_feature_enabled(name, params["testcpus"]):
                        assert cpu in params["testcpus"]
                with pytest.raises(Error):
                    for cpu, _ in fmsr.is_feature_enabled(name, params["cpus"]):
                        assert cpu in params["cpus"]

        for name in _get_bad_feature_names():
            with pytest.raises(Error):
                for cpu, _ in fmsr.is_feature_enabled(name, params["cpus"]):
                    assert cpu in params["cpus"]

def test_msr_is_feature_supported_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'is_feature_supported()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        supported = []
        for name, _ in _get_msr_feature_test_params(fmsr, params):
            assert fmsr.is_feature_supported(name, params["cpus"])
            supported.append(name)
        for name, _ in _get_msr_feature_test_params(fmsr, params, supported_only=False):
            if name in supported:
                continue
            assert not fmsr.is_feature_supported(name, params["cpus"])

def test_msr_is_feature_supported_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'is_feature_supported()' method with invalid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name in _get_bad_feature_names():
            with pytest.raises(Error):
                fmsr.is_feature_supported(name, params["cpus"])

def test_msr_validate_feature_supported_good(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'validate_feature_supported()' method with valid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        supported = []
        for name, _ in _get_msr_feature_test_params(fmsr, params):
            fmsr.validate_feature_supported(name, params["cpus"])
            supported.append(name)
        for name, _ in _get_msr_feature_test_params(fmsr, params, supported_only=False):
            if name in supported:
                continue
            with pytest.raises(Error):
                fmsr.validate_feature_supported(name, params["cpus"])

def test_msr_validate_feature_supported_bad(params: FeaturedMSRTestParamsTypedDict):
    """
    Test 'validate_feature_supported()' method with invalid values.

    Args:
        params: The test parameters dictionary.
    """

    for fmsr in _get_fmsr(params):
        for name in _get_bad_feature_names():
            with pytest.raises(Error):
                fmsr.is_feature_supported(name, params["cpus"])

def test_msr_read_unknown_value():
    """
    Test that reading a feature value that has no user-friendly name fails with 'ErrorBadFormat',
    not with 'ErrorNotSupported', which would show the feature as not supported.
    """

    fname = "pkg_cstate_limit"

    with _TestsCommon.get_pman("emulation:cpx0") as pman, \
         CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         MSR.MSR(cpuinfo, pman=pman) as msr, \
         PCStateConfigCtl.PCStateConfigCtl(cpuinfo, pman=pman, msr=msr) as pcstatectl:
        finfo = pcstatectl.features[fname]
        bits = finfo["bits"]
        assert finfo["vals"], f"Feature '{fname}' has no user-friendly values"

        # Find a value that fits the feature bits, but has no user-friendly name.
        known = set(finfo["vals"].values())
        unknown = min(set(range(2 ** (bits[0] - bits[1] + 1))) - known)
        msr.write_bits(pcstatectl.regaddr, bits, unknown, [0])

        with pytest.raises(ErrorBadFormat):
            list(pcstatectl.read_feature(fname, [0]))
        with pytest.raises(ErrorBadFormat):
            list(pcstatectl.read_features([fname], [0]))
