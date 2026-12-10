# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Types for property modules (e.g., 'PStates'). Includes only API types. Internal types are in
'_PropsClassBase'. However, this module is not supposed to be imported directly by property module
users. They should use 'PropsTypes', which re-exports all types of this module.

Public types overview.

    1. Mechanisms.
        - 'MechanismTypedDict' - a mechanism description.
        - 'MechanismNameType' - a mechanism name, such as "sysfs" or "msr".
    2. Properties.
        - 'PropertyTypedDict' - a property description.
        - 'PropertyTypeType' - a property value type name, such as "int" or "bool".
        - 'PropertyValueType' - a property value.
    3. Property values.
        - 'PVInfoTypedDict' - a property value dictionary (pvinfo).
        - 'PVInfoTypedDictInt' - a pvinfo with an integer value.
        - 'PVInfoTypedDictFloat' - a pvinfo with a float value.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from typing import Literal, TypedDict, Union

    from pepclibs.CPUInfoTypes import ScopeNameType

    class MechanismTypedDict(TypedDict):
        """
        Type for the mechanism description dictionary.

        Attributes:
            short: A short name or identifier for the mechanism.
            long: A more descriptive name for the mechanism (but still a one-liner).
            writable: Whether the mechanism property is writable.
        """

        short: str
        long: str
        writable: bool

    MechanismNameType = Literal["sysfs", "tpmi", "cdev", "msr", "cppc", "doc"]

    PropertyTypeType = Literal["int", "float", "bool", "str", "list[str]", "list[int]"]

    class PropertyTypedDict(TypedDict, total=False):
        """
        Type for the property description dictionary.

        Attributes:
            name: The name of the property.
            unit: The unit of the property value (e.g., "Hz", "W").
            type: The type of the property value (e.g., "int", "float", "bool").
            sname: The scope name of the property (e.g., "CPU", "core", "package").
            mnames: A tuple of mechanism names supported by the property.
            writable: Whether the property is writable.
            special_vals: A frozenset of special values for the property.
            subprops: A tuple of sub-properties related to this property.
        """

        name: str
        unit: str
        type: PropertyTypeType
        sname: ScopeNameType | None
        mnames: tuple[MechanismNameType, ...]
        writable: bool
        special_vals: frozenset[str]
        subprops: tuple[str, ...]

    PropertyValueType = Union[int, float, bool, str, list[str], list[int]]

    class _PVInfoTypedDictBase(TypedDict, total=False):
        """
        Base type for the property value dictionary (pvinfo).

        Attributes:
            cpu: The CPU number.
            die: The die number.
            package: The package number.
            pname: The name of the property.
            mname: The name of the mechanism used to retrieve the property.
        """

        cpu: int
        die: int
        package: int
        pname: str
        mname: MechanismNameType

    class PVInfoTypedDict(_PVInfoTypedDictBase, total=False):
        """
        Type for the property value dictionary (pvinfo).

        Attributes:
            val: The value of the property.
        """

        val: PropertyValueType

    class PVInfoTypedDictInt(_PVInfoTypedDictBase, total=False):
        """
        Type for the property value dictionary (pvinfo) with integer value.

        Attributes:
            val: The value of the property.
        """

        val: int

    class PVInfoTypedDictFloat(_PVInfoTypedDictBase, total=False):
        """
        Type for the property value dictionary (pvinfo) with float value.

        Attributes:
            val: The value of the property.
        """

        val: float
