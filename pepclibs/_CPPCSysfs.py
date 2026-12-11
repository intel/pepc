# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2023-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide a capability for reading ACPI CPPC properties via Linux sysfs.

Public classes overview.

    - 'CPPCSysfs' - read ACPI CPPC performance levels and frequencies.
"""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs import CPUInfo, _SysfsIO
from pepclibs.helperlibs import ClassHelpers, LocalProcessManager, Logging, Trivial
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotSupported,
    ErrorPath,
    ErrorPerCPUPath,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from typing import Final, Literal

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    _PerfLevelNameType = Literal["lowest", "lowest_nonlinear", "guaranteed", "nominal", "highest"]

_PERF_LEVEL_NAMES: Final[frozenset[_PerfLevelNameType]] = frozenset({
    "lowest",
    "lowest_nonlinear",
    "guaranteed",
    "nominal",
    "highest",
})

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class CPPCSysfs(ClassHelpers.SimpleCloseContext):
    """
    Provide a capability to read CPU frequency and performance information from ACPI CPPC via Linux
    sysfs.

    Public methods overview.

    1. Performance levels.
        - 'get_lowest_perf()' - get the lowest performance level.
        - 'get_lowest_nonlinear_perf()' - get the lowest nonlinear performance level.
        - 'get_guaranteed_perf()' - get the guaranteed performance level.
        - 'get_nominal_perf()' - get the nominal performance level.
        - 'get_highest_perf()' - get the highest performance level.
    2. Frequencies.
        - 'get_nominal_freq()' - get the nominal frequency.
    3. Miscellaneous.
        - 'close()' - uninitialize the class instance.

    Notes:
        - Methods do not validate the 'cpus' argument. The caller must validate CPU numbers.
    """

    def __init__(self,
                 pman: ProcessManagerType | None = None,
                 cpuinfo: CPUInfo.CPUInfo | None = None,
                 sysfs_io: _SysfsIO.SysfsIO | None = None,
                 enable_cache: bool = True):
        """
        Initialize a class instance.

        Args:
            pman: Process manager for the target host. The local host will be used if not provided.
            cpuinfo: The CPU information object for the target system. Will be created if not
                     provided.
            sysfs_io: A '_SysfsIO.SysfsIO' object for sysfs access. Will be created if not provided.
            enable_cache: Enable or disable caching for sysfs access, used only when 'sysfs_io' is
                          not provided. If 'sysfs_io' is provided, this argument is ignored.
        """

        self._pman: ProcessManagerType
        self._cpuinfo: CPUInfo.CPUInfo
        self._sysfs_io: _SysfsIO.SysfsIO

        self._close_pman = pman is None
        self._close_cpuinfo = cpuinfo is None
        self._close_sysfs_io = sysfs_io is None

        self._sysfs_base = Path("/sys/devices/system/cpu")

        if not pman:
            self._pman = LocalProcessManager.LocalProcessManager()
        else:
            self._pman = pman

        if not cpuinfo:
            self._cpuinfo = CPUInfo.CPUInfo(pman=self._pman)
        else:
            self._cpuinfo = cpuinfo

        if not sysfs_io:
            self._sysfs_io = _SysfsIO.SysfsIO(pman=self._pman, enable_cache=enable_cache)
        else:
            self._sysfs_io = sysfs_io

    def close(self):
        """Uninitialize the class instance."""

        close_attrs = {"_sysfs_io": self._close_sysfs_io, "_cpuinfo": self._close_cpuinfo,
                       "_pman": self._close_pman}
        ClassHelpers.close(self, close_attrs=close_attrs)

    def _extract_cpu_from_path(self, path: Path) -> int:
        """
        Extract CPU number from an ACPI CPPC sysfs path.

        Args:
            path: The sysfs path (e.g., /sys/.../cpu42/acpi_cppc/...).

        Returns:
            The CPU number extracted from the path.
        """

        # e.g., /sys/.../cpu42/acpi_cppc/... -> cpu42
        cpu_dir = path.parent.parent.name
        cpu_str = cpu_dir.replace("cpu", "")
        return Trivial.str_to_int(cpu_str, what=f"CPU number from path '{path}'")

    def _get_sysfs_path(self, cpu: int, fname: str) -> Path:
        """
        Construct and return full sysfs path for a given CPU and file name under the 'acpi_cppc'
        sysfs sub-directory.

        Args:
            cpu: CPU number for which to construct the path.
            fname: Name of the sysfs file under the 'acpi_cppc' sysfs sub-directory.

        Returns:
            The full path to the requested sysfs file.
        """

        return self._sysfs_base / f"cpu{cpu}/acpi_cppc" / fname

    def __read_cppc_sysfs_file(self,
                               cpus: Sequence[int],
                               fname: str,
                               what: str) -> Generator[tuple[int, int], None, None]:
        """Implement '_read_cppc_sysfs_file()'. Arguments are the same."""

        # Build paths for all CPUs.
        paths = [self._get_sysfs_path(cpu, fname) for cpu in cpus]

        try:
            read_paths_iter = self._sysfs_io.read_paths_int(paths, what=what)
            for cpu, (path, val) in zip(cpus, read_paths_iter):
                if val == 0:
                    _LOG.debug("ACPI CPPC sysfs file '%s' contains 0%s", path, self._pman.hostmsg)
                    raise ErrorNotSupported(f"Read '0' for {what} from '{path}'")

                self._sysfs_io.cache_add(path, str(val))
                yield cpu, val
        except ErrorBadFormat:
            raise
        except ErrorNotSupported:
            raise
        except Error as err:
            # On some platforms reading CPPC sysfs files always fails. So treat these errors as if
            # the sysfs file was not even available and raise 'ErrorNotSupported'.
            _LOG.debug("ACPI CPPC sysfs files are not readable%s", self._pman.hostmsg)
            raise ErrorNotSupported(str(err)) from err

    def _read_cppc_sysfs_file(self,
                              cpus: Sequence[int],
                              fname: str,
                              what: str) -> Generator[tuple[int, int], None, None]:
        """
        Read the specified ACPI CPPC sysfs file for a sequence of CPUs and gracefully handle errors.
        This method uses bulk I/O operations when reading from remote hosts. Cache the values read
        from the sysfs files to avoid repeated reads.

        Args:
            cpus: CPU numbers for which to read the sysfs file.
            fname: Name of the sysfs file under the 'acpi_cppc' sysfs sub-directory to read.
            what: Description of the value being read, used for logging and error messages.

        Yields:
            Tuple (cpu, value), where 'cpu' is the CPU number and 'value' is the value read from
            the sysfs file.

        Raises:
            ErrorNotSupported: The ACPI CPPC sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        try:
            yield from self.__read_cppc_sysfs_file(cpus, fname, what)
        except ErrorPath as err:
            cpu = self._extract_cpu_from_path(err.path)
            raise ErrorPerCPUPath(str(err), cpu=cpu, path=err.path) from err

    def _get_perf_level(self,
                        plname: _PerfLevelNameType,
                        cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the performance level value for specified CPUs and performance level
        name.

        Args:
            plname: Name of the performance level to retrieve (e.g., "nominal").
            cpus: CPU numbers to get the performance level value for.

        Yields:
            Tuple of (cpu, value), where 'cpu' is the CPU number and 'value' is the performance
            level.
        """

        if plname not in _PERF_LEVEL_NAMES:
            raise Error(f"BUG: Unknown performance level name '{plname}'")

        fname = f"{plname}_perf"
        what = f"{plname} performance"

        yield from self._read_cppc_sysfs_file(cpus, fname, what)

    def get_lowest_perf(self, cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the lowest performance level value for specified CPUs.

        Args:
            cpus: CPU numbers to get the lowest performance level value for.

        Yields:
            Tuple (cpu, value), where 'cpu' is the CPU number and 'value' is the lowest performance
            level.

        Raises:
            ErrorNotSupported: The ACPI CPPC sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        yield from self._get_perf_level("lowest", cpus)

    def get_lowest_nonlinear_perf(self,
                                  cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the lowest_nonlinear performance level value for specified CPUs.

        Args:
            cpus: CPU numbers to get the lowest_nonlinear performance level value for.

        Yields:
            Tuple (cpu, value), where 'cpu' is the CPU number and 'value' is the lowest nonlinear
            performance level.

        Raises:
            ErrorNotSupported: The ACPI CPPC sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        yield from self._get_perf_level("lowest_nonlinear", cpus)

    def get_guaranteed_perf(self, cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the guaranteed performance level value for specified CPUs.

        Args:
            cpus: CPU numbers to get the guaranteed performance level value for.

        Yields:
            Tuple (cpu, value), where 'cpu' is the CPU number and 'value' is the guaranteed
            performance level.

        Raises:
            ErrorNotSupported: The ACPI CPPC sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        yield from self._get_perf_level("guaranteed", cpus)

    def get_nominal_perf(self, cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the nominal performance level value for specified CPUs.

        Args:
            cpus: CPU numbers to get the nominal performance level value for.

        Yields:
            Tuple (cpu, value), where 'cpu' is the CPU number and 'value' is the nominal performance
            level.

        Raises:
            ErrorNotSupported: The ACPI CPPC sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        yield from self._get_perf_level("nominal", cpus)

    def get_highest_perf(self, cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the highest performance level value for specified CPUs.

        Args:
            cpus: CPU numbers to get the highest performance level value for.

        Yields:
            Tuple (cpu, value), where 'cpu' is the CPU number and 'value' is the highest performance
            level.

        Raises:
            ErrorNotSupported: The ACPI CPPC sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        yield from self._get_perf_level("highest", cpus)

    def _get_freq(self,
                  cpus: Sequence[int],
                  plname: _PerfLevelNameType) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the frequency for specified CPUs and performance level name.

        Args:
            cpus: CPU numbers to get the frequency limit for.
            plname: Name of the performance level to retrieve (e.g., "nominal").

        Yields:
            Tuple of (cpu, frequency), where 'cpu' is the CPU number and 'frequency' is the
            frequency in Hz.
        """

        if plname not in _PERF_LEVEL_NAMES:
            raise Error(f"BUG: Unknown performance level name '{plname}'")

        fname = f"{plname}_freq"
        what = f"{plname} frequency"

        for cpu, val in self._read_cppc_sysfs_file(cpus, fname, what):
            yield cpu, val * 1000 * 1000

    def get_nominal_freq(self, cpus: Sequence[int]) -> Generator[tuple[int, int], None, None]:
        """
        Retrieve and yield the nominal frequency for specified CPUs.

        Args:
            cpus: CPU numbers to get the nominal frequency for.

        Yields:
            Tuple (cpu, frequency), where 'cpu' is the CPU number and 'frequency' is the nominal
            frequency in Hz.

        Raises:
            ErrorNotSupported: The ACPI CPPC CPU frequency sysfs file does not exist.
            ErrorPerCPUPath: An I/O error occurred. The exception includes the CPU number and the
                             sysfs path that caused the error.
        """

        yield from self._get_freq(cpus, "nominal")
