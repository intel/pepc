# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Niklas Neronin <niklas.neronin@intel.com>

"""
Provide the base class for the 'CPUInfo.CPUInfo' class.

Public classes overview.

    - 'CPUInfoBase' - the base class for 'CPUInfo.CPUInfo'.
"""

from __future__ import annotations

import contextlib
import typing
from pathlib import Path

from pepclibs import CPUInfoVars, CPUModels, ProcCpuinfo
from pepclibs.helperlibs import ClassHelpers, LocalProcessManager, Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound, ErrorNotSupported

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Literal

    from pepclibs import _DieInfo, _SysfsIO
    from pepclibs.CPUInfoTypes import AbsNumsType, HybridCPUKeyType, ScopeNameType
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepclibs.ProcCpuinfo import ProcCpuinfoPerCPUTypedDict, ProcCpuinfoTypedDict

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class CPUInfoBase(ClassHelpers.SimpleCloseContext):
    """
    Base class for 'CPUInfo.CPUInfo'. Provide low-level functionality, while 'CPUInfo' implements
    the public API.

    Refer to 'CPUInfo.CPUInfo' docstring for public methods overview, which includes the public
    methods of this class.
    """

    def __init__(self,
                 pman: ProcessManagerType | None = None,
                 dieinfo: _DieInfo.DieInfo | None = None):
        """
        Initialize a class instance.

        Args:
            pman: Process manager object that defines the target host. If not provided, a local
                  process manager is created.
            dieinfo: An instance of the '_DieInfo' class. If not provided, a new instance is
                     created.
        """

        _LOG.debug("Initializing the '%s' class object", self.__class__.__name__)

        self._cpudescr = ""
        self._is_hybrid: bool | None = None
        self._hybrid_cpus: dict[HybridCPUKeyType, list[int]] = {}

        self._close_pman = pman is None
        self._close_dieinfo = dieinfo is None

        # Online CPU numbers sorted in ascending order.
        self._cpus: list[int] = []

        # Set of online CPU numbers.
        self._cpus_set: set[int] = set()

        # List of online and offline CPUs sorted in ascending order.
        self._all_cpus: list[int] = []

        # Set of online and offline CPUs.
        self._all_cpus_set: set[int] = set()

        self._dieinfo = dieinfo
        self._dieinfo_errmsg = ""

        self._cpu_sysfs_base = Path("/sys/devices/system/cpu")
        self._sysfs_io: _SysfsIO.SysfsIO | None = None

        # The topology dictionary.
        self._topology: dict[ScopeNameType, list[dict[ScopeNameType, int]]] = {}

        # Topology scopes that have been already initialized.
        self._initialized_snames: set[ScopeNameType] = set()

        # CPU to topology line cache for O(1) lookups.
        self._cpu_to_tline: dict[int, dict[ScopeNameType, int]] = {}

        # Sibling index caches: CPU -> sibling index within core/module.
        self._cpu_to_core_index: dict[int, int] = {}
        self._cpu_to_module_index: dict[int, int] = {}

        # Core and die to CPU numbers caches: package -> core/die -> frozenset of CPU numbers.
        # Core and die numbers are not globally unique, they are per-package.
        self._core_to_cpus: dict[int, dict[int, frozenset[int]]] = {}
        self._die_to_cpus: dict[int, dict[int, frozenset[int]]] = {}

        # Module, node, and package to CPU numbers caches: module/node/package -> frozenset of
        # CPU numbers. Module, node, and package numbers are globally unique.
        self._module_to_cpus: dict[int, frozenset[int]] = {}
        self._node_to_cpus: dict[int, frozenset[int]] = {}
        self._package_to_cpus: dict[int, frozenset[int]] = {}

        # Scope name to its index number.
        self._sname2idx: dict[ScopeNameType, int]
        self._sname2idx = {sname: idx for idx, sname in enumerate(CPUInfoVars.SCOPE_NAMES)}

        # A cache for '_get_scope_nums()' results. Stores parent-to-children mappings and ordered
        # child lists to avoid repeated topology walks.
        # Structure: _scope_nums_cache[sname][parent_sname][order] =
        #   (parent_to_child_dict, all_nums_list)
        # Example: _scope_nums_cache["CPU"]["package"]["CPU"] could be:
        #   ({0: [0, 2, 4, 6], 1: [1, 3, 5, 7]}, [0, 1, 2, 3, 4, 5, 6, 7])
        # The dict groups children by parent, the list preserves overall topology order.
        # Note: list ≠ concatenating dict values when order != parent_sname.
        self._scope_nums_cache: dict[ScopeNameType,
                                     dict[ScopeNameType,
                                          dict[ScopeNameType,
                                               tuple[dict[int, list[int]], list[int]]]]] = {}

        # The topology dictionary is a dictionary of lists where keys are scope names. The values
        # are lists of topology lines (tlines) sorted in the key order (or more precisely, in the
        # order specified by the sorting map).
        #
        # Note, core and die numbers are relative to the package. For this reason, the die and core
        # topology lines are sorted by package first, then by die/core.
        self._sorting_map: dict[ScopeNameType, tuple[ScopeNameType, ...]] = \
            {"CPU":     ("CPU",),
             "core":    ("package", "core", "CPU"),
             "module":  ("module", "CPU"),
             "die":     ("package", "die", "CPU"),
             "node":    ("node", "CPU"),
             "package": ("package", "CPU")}

        if pman:
            self._pman = pman
        else:
            self._pman = LocalProcessManager.LocalProcessManager()

        self._proc_cpuinfo: ProcCpuinfoTypedDict = {}
        self._proc_percpuinfo: ProcCpuinfoPerCPUTypedDict = {}

    def close(self):
        """Uninitialize the class instance."""

        _LOG.debug("Closing the '%s' class object", self.__class__.__name__)

        close_attrs = {"_sysfs_io": True, "_dieinfo": self._close_dieinfo,
                       "_pman": self._close_pman}
        ClassHelpers.close(self, close_attrs=close_attrs)

    def _validate_sname(self, sname: ScopeNameType, name: str = "scope name"):
        """
        Check that the provided scope name is valid.

        Args:
            sname: Scope name to validate.
            name: Label to use in the error message.
        """

        if sname not in self._sname2idx:
            snames = ", ".join(CPUInfoVars.SCOPE_NAMES)
            raise Error(f"Bad {name} name '{sname}', use: {snames}")

    def _get_sysfs_io(self) -> _SysfsIO.SysfsIO:
        """
        Return an instance of '_SysfsIO.SysfsIO'.

        Returns:
            An instance of '_SysfsIO.SysfsIO'.
        """

        if not self._sysfs_io:
            # pylint: disable-next=import-outside-toplevel
            from pepclibs import _SysfsIO

            # No writes are expected, and reads do not need caching because every file is read at
            # most once.
            self._sysfs_io = _SysfsIO.SysfsIO(self._pman, enable_cache=False, read_only=True)

        return self._sysfs_io

    def get_proc_cpuinfo(self) -> ProcCpuinfoTypedDict:
        """
        Return the general '/proc/cpuinfo' information dictionary.

        Returns:
            The general '/proc/cpuinfo' information dictionary.
        """

        if not self._proc_cpuinfo:
            self._proc_cpuinfo = ProcCpuinfo.get_proc_cpuinfo(self._pman)
        return self._proc_cpuinfo

    def get_proc_percpuinfo(self) -> ProcCpuinfoPerCPUTypedDict:
        """
        Return the per-CPU '/proc/cpuinfo' topology information dictionary.

        Returns:
            The per-CPU '/proc/cpuinfo' topology information dictionary.
        """

        if not self._proc_percpuinfo:
            self._proc_percpuinfo = ProcCpuinfo.get_proc_percpuinfo(self._pman)
        return self._proc_percpuinfo

    def get_dieinfo(self) -> _DieInfo.DieInfo:
        """
        Return or create an instance of '_DieInfo.DieInfo' object.

        Returns:
            An instance of '_DieInfo.DieInfo' object.
        """

        if self._dieinfo:
            return self._dieinfo

        if self._dieinfo_errmsg:
            raise ErrorNotSupported(self._dieinfo_errmsg)

        _LOG.debug("Creating an instance of '_DieInfo.DieInfo'")

        # pylint: disable-next=import-outside-toplevel
        from pepclibs import _DieInfo

        proc_cpuinfo = self.get_proc_cpuinfo()

        try:
            self._dieinfo = _DieInfo.DieInfo(pman=self._pman, proc_cpuinfo=proc_cpuinfo)
        except Exception as err:
            self._dieinfo_errmsg = str(err)
            _LOG.debug(self._dieinfo_errmsg)
            raise

        return self._dieinfo

    def _add_cores_and_packages(self,
                                cpu_tdict: dict[int, dict[ScopeNameType, int]],
                                cpus: AbsNumsType):
        """
        Add core and package numbers for the specified CPUs to the CPU topology dictionary.

        Args:
            cpu_tdict: CPU topology dictionary to update with core and package information.
            cpus: CPU numbers for which to add core and package numbers.
        """

        cpus_set = set(cpus)

        proc_percpuinfo = self.get_proc_percpuinfo()
        for package, pkg_cores in proc_percpuinfo["topology"].items():
            for core, core_cpus in pkg_cores.items():
                for cpu in core_cpus:
                    if cpu in cpus_set:
                        cpu_tdict[cpu]["package"] = package
                        cpu_tdict[cpu]["core"] = core

    @staticmethod
    def _add_fake_modules(cpu_tdict: dict[int, dict[ScopeNameType, int]], cpus: AbsNumsType):
        """
        Add fake module numbers for the specified CPUs to the CPU topology dictionary. Use this when
        the L2 cache topology information, which provides the real module numbers, is not
        available.

        Treat every core as a module, and number the modules by enumerating the (package, core)
        pairs in sorted order. Module numbers must be globally unique, but core numbers are unique
        only within a package, so the core numbers cannot be used as module numbers.

        Args:
            cpu_tdict: CPU topology dictionary to update with module information. Must include core
                       and package numbers.
            cpus: CPU numbers for which to add module numbers.
        """

        pairs = sorted({(cpu_tdict[cpu]["package"], cpu_tdict[cpu]["core"]) for cpu in cpus})
        pair_to_module = {pair: module for module, pair in enumerate(pairs)}

        for cpu in cpus:
            pair = (cpu_tdict[cpu]["package"], cpu_tdict[cpu]["core"])
            cpu_tdict[cpu]["module"] = pair_to_module[pair]

    def _add_modules_remote(self,
                            cpu_tdict: dict[int, dict[ScopeNameType, int]],
                            cpus: AbsNumsType) -> None:
        """
        Add module numbers for the specified CPUs to the CPU topology dictionary (remote hosts).

        Args:
            cpu_tdict: CPU topology dictionary to update with module information.
            cpus: CPU numbers for which to add module numbers.

        Notes:
            - Module numbers are read from the sysfs files under
              '/sys/devices/system/cpu/cpu<cpu>/cache/index2/'.
            - This implementation uses bulk I/O for efficiency on remote hosts.
        """

        sysfs_io = self._get_sysfs_io()

        # Filter CPUs that need module info.
        cpus_to_read = [cpu for cpu in cpus if "module" not in cpu_tdict[cpu]]

        if not cpus_to_read:
            return

        # Generate paths for module IDs and shared CPU lists.
        id_paths: list[Path] = []
        shared_paths: list[Path] = []
        for cpu in cpus_to_read:
            cache_path = self._cpu_sysfs_base / f"cpu{cpu}" / "cache/index2"
            id_paths.append(cache_path / "id")
            shared_paths.append(cache_path / "shared_cpu_list")

        # Read module IDs and shared CPU lists in bulk. A missing file is read as an empty string,
        # which means that the CPU has no cache topology info.
        modules_iter = sysfs_io.read_paths(id_paths, what="module number", val_if_not_found="")
        siblings_iter = sysfs_io.read_paths(shared_paths, what="shared CPU list",
                                            val_if_not_found="")

        for cpu, (id_path, module_str), (shared_path, siblings_str) in zip(cpus_to_read,
                                                                           modules_iter,
                                                                           siblings_iter):
            if not module_str:
                if cpu != cpus_to_read[0]:
                    # Cache topology info was found for some CPUs but not this one.
                    raise Error(f"CPU cache topology info is inconsistent{self._pman.hostmsg}: "
                                f"Found for some CPUs but not for CPU {cpu}")

                # First CPU failure: cache topology info not available system-wide.
                _LOG.debug("No CPU cache topology info found%s, using fake module numbers, "
                           "one per core", self._pman.hostmsg)
                self._add_fake_modules(cpu_tdict, cpus)
                return

            what = f"contents of file at '{id_path}'{self._pman.hostmsg}"
            module = Trivial.str_to_int(module_str, what=what)

            what = f"contents of file at '{shared_path}'{self._pman.hostmsg}"
            siblings = Trivial.split_csv_line_int(siblings_str.strip(), what=what)

            for sibling in siblings:
                # Suppress 'KeyError' in case the 'shared_cpu_list' file included an offline CPU.
                with contextlib.suppress(KeyError):
                    cpu_tdict[sibling]["module"] = module

    def _add_modules(self, cpu_tdict: dict[int, dict[ScopeNameType, int]], cpus: AbsNumsType):
        """
        Add module numbers for the specified CPUs to the CPU topology dictionary.

        Args:
            cpu_tdict: CPU topology dictionary to update with module information.
            cpus: CPU numbers for which to add module numbers.

        Notes:
            - Module numbers are read from the sysfs files under
              '/sys/devices/system/cpu/cpu<cpu>/cache/index2/'.
        """

        _LOG.debug("Reading CPU module information from sysfs")

        # For remote hosts, use bulk I/O for efficiency. For local hosts, use a loop-based
        # approach instead. Reading the 'shared_cpu_list' file for one CPU reveals module
        # information for multiple CPUs at once (all siblings in the module). This allows early
        # termination, often reading significantly fewer files than the bulk I/O approach would.
        if self._pman.is_remote:
            self._add_modules_remote(cpu_tdict, cpus)

        # Whether the L2 cache topology information is available in sysfs.
        cache_info_available = False

        for cpu in cpus:
            if "module" in cpu_tdict[cpu]:
                continue

            base = Path(f"{self._cpu_sysfs_base}/cpu{cpu}")
            try:
                data = self._pman.read_file(base / "cache/index2/id")
            except ErrorNotFound as err:
                if cache_info_available:
                    raise err.copy_as(Error, f"CPU cache topology info is inconsistent"
                                             f"{self._pman.hostmsg}: Found for some CPUs but not "
                                             f"for CPU {cpu}") from err

                # First CPU failure: cache topology info not available system-wide.
                _LOG.debug("No CPU cache topology info found%s, using fake module numbers, "
                           "one per core:\n%s", self._pman.hostmsg, err.indent(2))
                self._add_fake_modules(cpu_tdict, cpus)
                break

            cache_info_available = True
            module = Trivial.str_to_int(data, what="module number")
            siblings = self._read_range(base / "cache/index2/shared_cpu_list")
            for sibling in siblings:
                # Suppress 'KeyError' in case the 'shared_cpu_list' file included an offline CPU.
                with contextlib.suppress(KeyError):
                    cpu_tdict[sibling]["module"] = module

    def _add_compute_dies(self, cpu_tdict: dict[int, dict[ScopeNameType, int]]):
        """
        Add compute die numbers for the CPUs in the CPU topology dictionary.

        Args:
            cpu_tdict: CPU topology dictionary to update with compute die information.
        """

        dieinfo = self.get_dieinfo()
        proc_percpuinfo = self.get_proc_percpuinfo()
        compute_dies_cpus = dieinfo.get_compute_dies_cpus(proc_percpuinfo)

        for pkg_dies in compute_dies_cpus.values():
            for die, die_cpus in pkg_dies.items():
                for cpu in die_cpus:
                    cpu_tdict.setdefault(cpu, {})
                    cpu_tdict[cpu]["die"] = die

    def _add_nodes(self, cpu_tdict: dict[int, dict[ScopeNameType, int]]) -> None:
        """
        Add NUMA node numbers for CPUs in the CPU topology dictionary.

        Args:
            cpu_tdict: CPU topology dictionary to update with NUMA node information.

        Notes:
            - NUMA node numbers are read from the sysfs files under
              '/sys/devices/system/node/node<node>/cpulist'.
        """

        _LOG.debug("Reading NUMA node information from sysfs")

        try:
            nodes = self._read_range("/sys/devices/system/node/online")
        except ErrorNotFound:
            # No NUMA information in sysfs, assume a single NUMA node.
            for tdict in cpu_tdict.values():
                tdict["node"] = 0
            return

        sysfs_io = self._get_sysfs_io()

        # Generate paths for all node cpulist files.
        node_paths = (Path(f"/sys/devices/system/node/node{node}/cpulist") for node in nodes)

        # Read all cpulist files in bulk.
        cpulists_iter = sysfs_io.read_paths(node_paths, what="node cpulist")

        for node, (path, cpulist_str) in zip(nodes, cpulists_iter):
            what = f"contents of file at '{path}'{self._pman.hostmsg}"
            cpus = Trivial.split_csv_line_int(cpulist_str.strip(), what=what)

            for cpu in cpus:
                # Suppress 'KeyError' in case the 'cpulist' file included an offline CPU.
                with contextlib.suppress(KeyError):
                    cpu_tdict[cpu]["node"] = node

    def _sort_topology(self, tlines: Iterable[dict[ScopeNameType, int]], order: ScopeNameType):
        """
        Sort and save the topology list by 'order' in sorting map.

        Args:
            tlines: List of topology line dictionaries to sort.
            order: Scope name to use for sorting order.
        """

        skeys = self._sorting_map[order]
        self._topology[order] = sorted(tlines, key=lambda tline: tuple(tline[s] for s in skeys))

    def _get_topology(self,
                      snames: Iterable[ScopeNameType],
                      order: ScopeNameType = "CPU") -> list[dict[ScopeNameType, int]]:
        """
        Build and return the topology table for the specified scopes, sorted in the specified order.

        Args:
            snames: Scope names to include in the topology table.
            order: Topology table sorting order. Defaults to "CPU".

        Returns:
            The topology table for the specified scopes and order.

        Notes:
            - The topology table is a list of topology lines.
            - Each topology line is a dictionary where keys are scope names and values are the
              corresponding scope numbers (e.g., CPU numbers, core numbers, etc.).
        """

        snames_set = set(snames)
        snames_set.update(set(self._sorting_map[order]))
        snames_set -= self._initialized_snames

        if not snames_set:
            # The topology for the necessary scopes has already been built.
            return self._topology[order]

        _LOG.debug("Building CPU topology for scopes %s, order '%s'", ", ".join(snames), order)

        # A preliminary CPU topology dictionary. The keys are CPU numbers, and the values are the
        # topology lines.
        cpu_tdict: dict[int, dict[ScopeNameType, int]]

        cpus = self._get_online_cpus()

        if not self._topology:
            cpu_tdict = {cpu: {"CPU": cpu} for cpu in cpus}
        else:
            cpu_tdict = {}
            for tline in self._topology["CPU"]:
                cpu_tdict[tline["CPU"]] = tline

        tlines = list(cpu_tdict.values())

        if "CPU" not in self._initialized_snames or "core" not in self._initialized_snames or \
           "package" not in self._initialized_snames:
            self._add_cores_and_packages(cpu_tdict, cpus)
            snames_set.update({"CPU", "core", "package"})

        if "module" in snames_set:
            self._add_modules(cpu_tdict, cpus)
        if "die" in snames_set:
            self._add_compute_dies(cpu_tdict)
        if "node" in snames_set:
            self._add_nodes(cpu_tdict)

        self._initialized_snames.update(snames_set)
        for level in self._initialized_snames:
            self._sort_topology(tlines, level)

        return self._topology[order]

    def _get_scope_nums_cache(self,
                              sname: ScopeNameType,
                              parent_sname: ScopeNameType,
                              order: ScopeNameType) -> tuple[dict[int, list[int]], list[int]]:
        """
        Get parent-to-child mapping and ordered list of all children for the given parameters.

        Args:
            sname: Scope name to retrieve numbers for.
            parent_sname: Parent scope name.
            order: Scope name to sort results by.

        Returns:
            Tuple containing:
                - Dictionary mapping parent numbers to lists of child numbers.
                - List of all child numbers in topology order (deduplicated).

        Examples:
            _get_scope_nums_cache("CPU", "package", "CPU") might return:
                ({0: [0, 2, 4, 6], 1: [1, 3, 5, 7]}, [0, 1, 2, 3, 4, 5, 6, 7])
            The dict groups children by parent, the list preserves overall topology order.
            When order="package", the list would be [0, 2, 4, 6, 1, 3, 5, 7] instead.
        """

        if sname in self._scope_nums_cache and \
           parent_sname in self._scope_nums_cache[sname] and \
           order in self._scope_nums_cache[sname][parent_sname]:
            # Already cached.
            return self._scope_nums_cache[sname][parent_sname][order]

        # Build the cache by walking topology once.
        parent_to_child_dict: dict[int, dict[int, None]] = {}

        # Use a dictionary to deduplicate while preserving order.
        all_nums_dict: dict[int, None] = {}

        for tline in self._get_topology((parent_sname, sname), order=order):
            parent_num = tline[parent_sname]
            child_num = tline[sname]

            if parent_num not in parent_to_child_dict:
                parent_to_child_dict[parent_num] = {}
            parent_to_child_dict[parent_num][child_num] = None
            all_nums_dict[child_num] = None

        # Convert to final format.
        parent_to_child: dict[int, list[int]] = {}
        for parent_num, children_dict in parent_to_child_dict.items():
            parent_to_child[parent_num] = list(children_dict.keys())

        all_nums = list(all_nums_dict.keys())

        if sname not in self._scope_nums_cache:
            self._scope_nums_cache[sname] = {}
        if parent_sname not in self._scope_nums_cache[sname]:
            self._scope_nums_cache[sname][parent_sname] = {}
        self._scope_nums_cache[sname][parent_sname][order] = (parent_to_child, all_nums)

        return (parent_to_child, all_nums)

    def _get_scope_nums(self,
                        sname: ScopeNameType,
                        parent_sname: ScopeNameType,
                        nums: AbsNumsType | Literal["all"],
                        order: ScopeNameType | None = None) -> list[int]:
        """
        Return a list of "scope" numbers (e.g., CPU numbers or core numbers) for specified parent
        scope numbers (e.g., get a list of CPU numbers for specified cores, or get a list of core
        numbers for specified packages).

        Args:
            sname: Scope name to retrieve the numbers for (e.g., "CPU", "core", "die").
            parent_sname: Parent scope used for selecting scope numbers (e.g., "core",
                          "package").
            nums: Iterable of parent scope numbers for selecting scope numbers, or "all" for all
                  parent scope numbers.
            order: Scope name to sort the result by. Defaults to 'sname'.

        Returns:
            List of scope numbers corresponding to the specified parent scope numbers.

        Notes:
            - This method only returns compute dies (dies with CPUs). Non-compute dies are ignored.

        Examples:
            1. Get CPU numbers in cores 1 and 3.
               _get_scope_nums("CPU", "core", (1, 3))
            2. Get node numbers in package 1.
               _get_scope_nums("node", "package", (1,))
            3. Get all core numbers.
               _get_scope_nums("core", "package", "all")
               _get_scope_nums("core", "node", "all")
               _get_scope_nums("core", "core", "all")

            Assume a system with 2 packages, 1 die per package, 2 cores per package, and 2 CPUs per
            core:
                - Package 0 includes die 0.
                - Package 1 includes die 1.
                - Die 0 includes cores 0 and 1.
                - Die 1 includes cores 2 and 3.
                - Core 0 includes CPUs 0 and 4
                - Core 1 includes CPUs 1 and 5
                - Core 3 includes CPUs 2 and 6
                - Core 4 includes CPUs 3 and 7

                1. _get_scope_nums("CPU", "core", "all") returns:
                   [0, 1, 2, 3, 4, 5, 6, 7]
                2. _get_scope_nums("CPU", "core", "all", order="core") returns:
                   [0, 4, 1, 5, 2, 6, 3, 7]
                3. _get_scope_nums("CPU", "core", (1,3), order="core") returns:
                   [1, 5, 2, 6]
        """

        if order is None:
            order = sname

        self._validate_sname(sname)
        self._validate_sname(parent_sname)
        self._validate_sname(order, name="order")

        if self._sname2idx[parent_sname] < self._sname2idx[sname]:
            raise Error(f"Cannot get {sname}s for '{parent_sname}', {sname} is not a child of "
                        f"{parent_sname}")

        parent_to_child, all_nums = self._get_scope_nums_cache(sname, parent_sname, order)

        parent_nums: set[int]
        if nums == "all":
            return all_nums

        parent_nums = set(nums)
        valid_nums = set(parent_to_child.keys())

        if not parent_nums.issubset(valid_nums):
            # If these are dies, account for non-compute dies as well. They do not have (or have
            # zero) CPUs, cores, modules or nodes. Add them to the valid numbers set. This
            # ensures that if the caller included I/O dies, they are ignored, rather than cause
            # an error.
            if parent_sname == "die":
                dieinfo = self.get_dieinfo()
                proc_percpuinfo = self.get_proc_percpuinfo()
                noncomp_dies_info = dieinfo.get_noncomp_dies_info(proc_percpuinfo)
                for pkg_dies in noncomp_dies_info.values():
                    valid_nums.update(pkg_dies.keys())

            if not parent_nums.issubset(valid_nums):
                valid = Trivial.rangify(valid_nums)
                invalid = Trivial.rangify(parent_nums - valid_nums)
                raise Error(f"{parent_sname} {invalid} do not exist{self._pman.hostmsg}, valid "
                            f"{parent_sname} numbers are: {valid}")

        # Build result from cached all_nums, filtering by parent_nums.
        # Create a set of valid children based on requested parents.
        valid_children: set[int] = set()
        for parent_num in parent_nums:
            if parent_num in parent_to_child:
                valid_children.update(parent_to_child[parent_num])

        # Filter all_nums to only include valid children (preserves order).
        return [num for num in all_nums if num in valid_children]

    def _get_cpu_to_core_index_cache(self) -> dict[int, int]:
        """
        Get or build the CPU-to-core-sibling-index cache.

        Returns:
            Dictionary mapping CPU numbers to their core sibling index.
        """

        if self._cpu_to_core_index:
            return self._cpu_to_core_index

        self._get_topology(("CPU", "core", "package"), order="core")

        core = pkg = index = -1

        for tline in self._topology["core"]:
            cpu = tline["CPU"]
            if tline["core"] != core or tline["package"] != pkg:
                core = tline["core"]
                pkg = tline["package"]
                index = 0
            self._cpu_to_core_index[cpu] = index
            index += 1

        return self._cpu_to_core_index

    def _get_cpu_to_module_index_cache(self) -> dict[int, int]:
        """
        Get or build the CPU-to-module-sibling-index cache.

        Returns:
            Dictionary mapping CPU numbers to their module sibling index.
        """

        if self._cpu_to_module_index:
            return self._cpu_to_module_index

        self._get_topology(("CPU", "module", "package"), order="module")

        module = pkg = index = -1

        for tline in self._topology["module"]:
            cpu = tline["CPU"]
            if tline["module"] != module or tline["package"] != pkg:
                module = tline["module"]
                pkg = tline["package"]
                index = 0
            self._cpu_to_module_index[cpu] = index
            index += 1

        return self._cpu_to_module_index

    def _get_core_to_cpus_cache(self) -> dict[int, dict[int, frozenset[int]]]:
        """
        Get or build the core-to-CPU-numbers cache.

        Returns:
            Dictionary mapping package numbers to dictionaries that map core numbers to
            frozensets of CPU numbers.
        """

        if self._core_to_cpus:
            return self._core_to_cpus

        self._get_topology(("CPU", "core", "package"), order="core")

        for tline in self._topology["core"]:
            pkg = tline["package"]
            core = tline["core"]
            if pkg not in self._core_to_cpus:
                self._core_to_cpus[pkg] = {}
            if core not in self._core_to_cpus[pkg]:
                self._core_to_cpus[pkg][core] = frozenset()
            self._core_to_cpus[pkg][core] |= {tline["CPU"]}

        return self._core_to_cpus

    def _get_die_to_cpus_cache(self) -> dict[int, dict[int, frozenset[int]]]:
        """
        Get or build the die-to-CPU-numbers cache.

        Returns:
            Dictionary mapping package numbers to dictionaries that map die numbers to
            frozensets of CPU numbers.
        """

        if self._die_to_cpus:
            return self._die_to_cpus

        self._get_topology(("CPU", "die", "package"), order="die")

        for tline in self._topology["die"]:
            pkg = tline["package"]
            die = tline["die"]
            if pkg not in self._die_to_cpus:
                self._die_to_cpus[pkg] = {}
            if die not in self._die_to_cpus[pkg]:
                self._die_to_cpus[pkg][die] = frozenset()
            self._die_to_cpus[pkg][die] |= {tline["CPU"]}

        return self._die_to_cpus

    def _get_module_to_cpus_cache(self) -> dict[int, frozenset[int]]:
        """
        Get or build the module-to-CPU-numbers cache.

        Returns:
            Dictionary mapping module numbers to frozensets of CPU numbers.
        """

        if self._module_to_cpus:
            return self._module_to_cpus

        self._get_topology(("CPU", "module"), order="module")

        for tline in self._topology["module"]:
            module = tline["module"]
            if module not in self._module_to_cpus:
                self._module_to_cpus[module] = frozenset()
            self._module_to_cpus[module] |= {tline["CPU"]}

        return self._module_to_cpus

    def _get_node_to_cpus_cache(self) -> dict[int, frozenset[int]]:
        """
        Get or build the node-to-CPU-numbers cache.

        Returns:
            Dictionary mapping node numbers to frozensets of CPU numbers.
        """

        if self._node_to_cpus:
            return self._node_to_cpus

        self._get_topology(("CPU", "node"), order="node")

        for tline in self._topology["node"]:
            node = tline["node"]
            if node not in self._node_to_cpus:
                self._node_to_cpus[node] = frozenset()
            self._node_to_cpus[node] |= {tline["CPU"]}

        return self._node_to_cpus

    def _get_package_to_cpus_cache(self) -> dict[int, frozenset[int]]:
        """
        Get or build the package-to-CPU-numbers cache.

        Returns:
            Dictionary mapping package numbers to frozensets of CPU numbers.
        """

        if self._package_to_cpus:
            return self._package_to_cpus

        self._get_topology(("CPU", "package"), order="package")

        for tline in self._topology["package"]:
            package = tline["package"]
            if package not in self._package_to_cpus:
                self._package_to_cpus[package] = frozenset()
            self._package_to_cpus[package] |= {tline["CPU"]}

        return self._package_to_cpus

    def _read_range(self, path: Path | str) -> list[int]:
        """
        Read a file containing a comma-separated list of integers or integer ranges, and return a
        list of integers.

        Args:
            path: Path to the file to read.

        Returns:
            A list of integers parsed from the file.
        """

        str_of_ranges = self._pman.read_file(path).strip()

        _LOG.debug("Read CPU numbers from '%s'%s: %s", path, self._pman.hostmsg, str_of_ranges)

        what = f"contents of file at '{path}'{self._pman.hostmsg}"
        return Trivial.split_csv_line_int(str_of_ranges, what=what)

    def _get_online_cpus(self) -> list[int]:
        """
        Return a list of online CPU numbers.

        Returns:
            A list containing the online CPU numbers sorted in ascending order.
        """

        if not self._cpus:
            self._cpus = self._read_range(f"{self._cpu_sysfs_base}/online")

        return self._cpus

    def _get_online_cpus_set(self) -> set[int]:
        """
        Return a set of online CPU numbers.

        Returns:
            A set containing the online CPU numbers.
        """

        if not self._cpus_set:
            self._cpus_set = set(self._get_online_cpus())

        return self._cpus_set

    def _get_all_cpus(self) -> list[int]:
        """
        Return a list of all CPU numbers, including both online and offline CPUs.

        Returns:
            A list containing all CPU numbers present in the system, sorted in ascending order.
        """

        if not self._all_cpus:
            self._all_cpus = self._read_range(f"{self._cpu_sysfs_base}/present")

        return self._all_cpus

    def _get_all_cpus_set(self) -> set[int]:
        """
        Return a set of all CPU numbers, including both online and offline CPUs.

        Returns:
            A set containing all CPU numbers present in the system.
        """

        if not self._all_cpus_set:
            self._all_cpus_set = set(self._get_all_cpus())

        return self._all_cpus_set

    def _probe_lpe_cores_l3(self) -> None:
        """
        Look for LPE (Low Power Efficiency) cores on a hybrid system.

        Notes:
            - LPE cores are not necessarily enumerated in the sysfs.
            - They are identified by the fact that they do not have the L3 cache.
        """

        # No bulk I/O optimization for remote hosts here. Hybrid platforms are currently only
        # client systems with low CPU counts (big servers are not hybrid). The L3 cache hierarchy
        # typically has only one or a few levels, so the loop terminates after one or a few
        # iterations. Bulk I/O would read all files instead of benefiting from early termination.
        cpus = self._get_online_cpus_set()

        has_l3: set[int] = set()
        no_l3: set[int] = set()

        for cpu in cpus:
            if cpu in has_l3:
                # Already known to share an L3 cache with a previously checked CPU, skip the read.
                continue

            base = Path(f"{self._cpu_sysfs_base}/cpu{cpu}")

            try:
                l3_cpus = self._read_range(base / "cache/index3/shared_cpu_list")
            except ErrorNotFound:
                no_l3.add(cpu)
            else:
                has_l3.update(l3_cpus)

            if cpus == has_l3 | no_l3:
                # All online CPUs have been accounted for, no need to continue.
                break

        if not no_l3 or not has_l3:
            return

        self._hybrid_cpus["lpecore"] = sorted(no_l3)

        if "ecore" not in self._hybrid_cpus:
            return

        # Make sure LPE cores are not in the E-core list.
        ecores = [cpu for cpu in self._hybrid_cpus["ecore"] if cpu not in no_l3]
        self._hybrid_cpus["ecore"] = ecores

    def get_cpudescr(self) -> str:
        """
        Build and return a human-readable string describing the processor.

        Returns:
            A string describing the processor.

        Notes:
            - For supported Intel CPUs, includes the codename.
        """

        if not self._cpudescr:
            proc_cpuinfo = self.get_proc_cpuinfo()
            vendor, _, _ = CPUModels.split_vfm(proc_cpuinfo["vfm"])
            if vendor == CPUModels.VENDOR_INTEL:
                cpudescr = f"Intel processor model {proc_cpuinfo['model']:#x}"
                for info in CPUModels.MODELS.values():
                    if info["vfm"] == proc_cpuinfo["vfm"]:
                        cpudescr += f" (codename: {info['codename']})"
                        break
            else:
                cpudescr = proc_cpuinfo["modelname"]
            self._cpudescr = cpudescr
        return self._cpudescr

    def is_hybrid(self) -> bool:
        """
        Check if the CPU is a hybrid processor.

        Returns:
            True if the CPU is a hybrid processor, False otherwise.
        """

        if self._is_hybrid is None:
            self._is_hybrid = self._pman.exists("/sys/devices/cpu_atom/cpus")
        return self._is_hybrid

    def _get_hybrid_cpus(self) -> dict[HybridCPUKeyType, list[int]]:
        """
        Build and return a dictionary mapping hybrid CPU types to their corresponding CPU numbers.

        Returns:
            A dictionary mapping hybrid CPU types to CPU numbers.

        Notes:
            - Dictionary keys are hybrid CPU types (such as 'ecore' and 'pcore').
            - Dictionary values are the corresponding CPU numbers.
        """

        if self._hybrid_cpus:
            return self._hybrid_cpus

        _LOG.debug("Reading hybrid CPUs information from sysfs")

        iterator: dict[HybridCPUKeyType, str] = {"ecore": "atom", "pcore": "core",
                                                 "lpecore": "lowpower"}
        for hybrid_type, arch in iterator.items():
            with contextlib.suppress(ErrorNotFound):
                self._hybrid_cpus[hybrid_type] = self._read_range(f"/sys/devices/cpu_{arch}/cpus")

        if "lpecore" not in self._hybrid_cpus:
            self._probe_lpe_cores_l3()

        return self._hybrid_cpus

    def cpus_hotplugged(self):
        """
        Handle CPU hotplug events by updating internal state.

        Call this method whenever a CPU is brought online or taken offline. This ensures that the
        internal CPU information remains accurate after hotplug events.

        Notes:
            This is a coarse-grained implementation that clears all cached information. Ideally,
            only the affected parts should be updated.
        """

        _LOG.debug("Clearing cached CPU information")
        self._cpus = []
        self._cpus_set = set()
        self._hybrid_cpus = {}
        self._initialized_snames = set()
        self._topology = {}
        self._cpu_to_tline = {}
        self._cpu_to_core_index = {}
        self._cpu_to_module_index = {}
        self._core_to_cpus = {}
        self._die_to_cpus = {}
        self._module_to_cpus = {}
        self._node_to_cpus = {}
        self._package_to_cpus = {}
        self._scope_nums_cache = {}
        self._proc_percpuinfo = {}

        if self._dieinfo:
            self._dieinfo.cpus_hotplugged()
