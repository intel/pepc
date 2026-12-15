#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""Tests for the 'PerCPUCache' class."""

from __future__ import annotations

import typing

import pytest

from pepclibs import CPUInfo, _PerCPUCache
from pepclibs.helperlibs.Exceptions import ErrorNotFound
from tests import _TestsCommon

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Final

    from pepclibs.CPUInfoTypes import ScopeNameType
    from tests._TestsCommon import CommonTestParamsAndCPUInfoTypedDict

    _TestParamsTypedDict = CommonTestParamsAndCPUInfoTypedDict

_SNAMES: Final[tuple[ScopeNameType, ...]] = (*CPUInfo.SCOPE_NAMES, "global")

@pytest.fixture(name="params", scope="module")
def get_params(hostspec: str, username: str) -> Generator[_TestParamsTypedDict, None, None]:
    """
    Yield a dictionary with testing parameters.

    Arguments are the same as in '_TestsCommon.get_cpuinfo_params()'.
    """

    yield from _TestsCommon.get_cpuinfo_params(hostspec, username)

def test_percpucache_scope(params: _TestParamsTypedDict):
    """
    Test that the 'PerCPUCache' class correctly caches values according to CPU scope.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    cpus = cpuinfo.get_cpus()

    # Test with first CPU to ensure consistent, deterministic behavior across different topologies.
    test_cpu = cpus[0]
    pcache = _PerCPUCache.PerCPUCache(cpuinfo=cpuinfo)

    for sname in _SNAMES:
        # Use unique objects to ensure each scope test is independent.
        val = object()
        key = (sname, "test_key")

        pcache.add(key, test_cpu, val, sname=sname)

        # Get CPUs that should have the cached value based on scope.
        siblings = cpuinfo.get_cpu_siblings(test_cpu, sname)

        # Verify cache behavior for all CPUs.
        for cpu in cpus:
            if cpu in siblings:
                # CPUs in the same scope should have the cached value.
                assert pcache.is_cached(key, cpu), \
                       f"CPU {cpu} should be cached in scope '{sname}' for test CPU {test_cpu}"

                assert pcache.get(key, cpu) is val, \
                       f"CPU {cpu} should have same value in scope '{sname}'"
            else:
                # CPUs outside the scope should not have the value.
                assert not pcache.is_cached(key, cpu), \
                       f"CPU {cpu} should not be cached in scope '{sname}' for test CPU {test_cpu}"

def test_percpucache_remove(params: _TestParamsTypedDict):
    """
    Test that the 'PerCPUCache' class correctly removes cached values according to CPU scope.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    cpus = cpuinfo.get_cpus()
    test_cpu = cpus[0]
    pcache = _PerCPUCache.PerCPUCache(cpuinfo=cpuinfo)

    for sname in _SNAMES:
        val = object()
        key = (sname, "remove_test")

        # Add to cache.
        pcache.add(key, test_cpu, val, sname=sname)
        siblings = cpuinfo.get_cpu_siblings(test_cpu, sname)

        # Verify it's cached.
        for cpu in siblings:
            assert pcache.is_cached(key, cpu), \
                   f"CPU {cpu} should be cached before removal in scope '{sname}'"

        # Remove from cache.
        pcache.remove(key, test_cpu, sname=sname)

        # Verify it's removed for all CPUs in the scope.
        for cpu in cpus:
            assert not pcache.is_cached(key, cpu), \
                   f"CPU {cpu} should not be cached after removal in scope '{sname}'"

def test_percpucache_remove_not_cached(params: _TestParamsTypedDict):
    """
    Test that 'PerCPUCache.remove()' does nothing for a key that is not cached, in every scope.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    test_cpu = cpuinfo.get_cpus()[0]
    pcache = _PerCPUCache.PerCPUCache(cpuinfo=cpuinfo)

    for sname in _SNAMES:
        key = (sname, "not_cached")
        pcache.remove(key, test_cpu, sname=sname)

        assert not pcache.is_cached(key, test_cpu), \
               f"CPU {test_cpu} should not be cached after removal in scope '{sname}'"

def test_percpucache_disabled(params: _TestParamsTypedDict):
    """
    Test that the 'PerCPUCache' class works correctly when caching is disabled.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    test_cpu = cpuinfo.get_cpus()[0]
    pcache = _PerCPUCache.PerCPUCache(cpuinfo=cpuinfo, enable_cache=False)

    val = object()
    key = ("test", "disabled")

    # 'add()' should return the value but not cache it.
    result = pcache.add(key, test_cpu, val, sname="package")
    assert result is val, "add() should return the value even when caching is disabled"

    # The value should not be cached.
    assert not pcache.is_cached(key, test_cpu), \
           "Value should not be cached when caching is disabled"

    # 'get()' should raise ErrorNotFound.
    with pytest.raises(ErrorNotFound, match="Caching is disabled"):
        pcache.get(key, test_cpu)

def test_percpucache_scope_disabled(params: _TestParamsTypedDict):
    """
    Test that the 'PerCPUCache' class works correctly when scope optimization is disabled.

    Args:
        params: The test parameters.
    """

    cpuinfo = params["cpuinfo"]
    cpus = cpuinfo.get_cpus()

    # Skip test if there's only one CPU (can't test scope behavior).
    if len(cpus) < 2:
        pytest.skip("Need at least 2 CPUs to test scope disabled behavior")

    test_cpu = cpus[0]
    pcache = _PerCPUCache.PerCPUCache(cpuinfo=cpuinfo, enable_scope=False)

    val = object()
    key = ("test", "no_scope")

    # Add with a scope (e.g., "package") but scope is disabled.
    pcache.add(key, test_cpu, val, sname="package")

    # Only the specific CPU should have the value, not siblings.
    assert pcache.is_cached(key, test_cpu), "Test CPU should be cached"
    assert pcache.get(key, test_cpu) is val, "Test CPU should have the value"

    # Other CPUs in the same package should NOT have the value.
    package_siblings = cpuinfo.get_cpu_siblings(test_cpu, "package")
    for cpu in package_siblings:
        if cpu != test_cpu:
            assert not pcache.is_cached(key, cpu), \
                   f"CPU {cpu} should not be cached when scope is disabled"

            # Testing one sibling is enough.
            break
