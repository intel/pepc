# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2024-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Adam Hawley <adam.james.hawley@intel.com>

"""
Provide the factory function to create emulated file objects.

Public functions overview.

    - 'get_emul_file()' - create an emulated file object for a path.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs.helperlibs.emul import (
    _ASPMPolicyEmulFile,
    _CPUFreqEmulFile,
    _CPUOnlineEmulFile,
    _DevMSREmulFile,
    _EmulFileBase,
    _EmulFileIO,
    _EPBEmulFile,
    _GeneralRWSysfsEmulFile,
    _TPMIEmulFile,
)

if typing.TYPE_CHECKING:
    from typing import Any

def _get_fileio_cls(path: str) -> type[_EmulFileIO.EmulFileIO[Any]]:
    """
    Return the 'EmulFileIO' class for an emulated file without state across 'open()' calls.

    Args:
        path: Path to the file to emulate.

    Returns:
        The 'EmulFileIO' subclass that models the kernel behavior of the file, or 'EmulFileIO' for
        a regular file.
    """

    if path.endswith("/energy_perf_bias"):
        return _EPBEmulFile.EPBFileIO
    if path.endswith("pcie_aspm/parameters/policy"):
        return _ASPMPolicyEmulFile.ASPMPolicyFileIO
    if path.startswith("/sys/devices/system/cpu/cpufreq/policy"):
        if path.endswith("/scaling_governor"):
            return _CPUFreqEmulFile.ScalingGovernorFileIO
        if path.endswith("/energy_performance_preference"):
            return _CPUFreqEmulFile.EPPFileIO
    if path.startswith("/sys/"):
        return _GeneralRWSysfsEmulFile.SysfsFileIO
    return _EmulFileIO.EmulFileIO

def get_emul_file(path: str,
                  basepath: Path,
                  data: Any = "",
                  readonly: bool = False) -> _EmulFileBase.EmulFileBase:
    """
    Create and return an emulated file object for the specified path.

    Args:
        path: Path to the file to emulate.
        basepath: Directory where emulated files should be created.
        data: Data to populate the emulated file with.
        readonly: Whether the emulated file should be read-only.

    Returns:
        An emulated file object representing the specified file.
    """

    if path == "/proc/cpuinfo" or path.endswith("/sys/devices/system/cpu/online"):
        return _CPUOnlineEmulFile.CPUOnlineEmulFile(Path(path), basepath, readonly=readonly,
                                                    data=data)
    if path.endswith("mem_write") and path.startswith("/sys/kernel/debug/tpmi-"):
        return _TPMIEmulFile.TPMIEmulFile(Path(path), basepath, readonly=readonly, data=data)

    # Sysfs files named 'msr' are regular sysfs files, not MSR device files.
    if not path.startswith("/sys/") and path.endswith("/msr"):
        return _DevMSREmulFile.DevMSREmulFile(Path(path), basepath, readonly=readonly, data=data)

    fileio_cls = _get_fileio_cls(path)
    return _EmulFileBase.EmulFileBase(Path(path), basepath, readonly=readonly, data=data,
                                      fileio_cls=fileio_cls)
