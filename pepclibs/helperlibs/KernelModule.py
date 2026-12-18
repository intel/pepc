# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide API for loading and unloading Linux kernel modules (drivers).

Public classes overview.

    - 'KernelModule' - a Linux kernel module that can be loaded and unloaded.
"""

from __future__ import annotations

import typing

from pepclibs.helperlibs import ClassHelpers, Dmesg, LocalProcessManager, Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

class KernelModule(ClassHelpers.SimpleCloseContext):
    """
    Represent a Linux kernel module.

    Public methods overview.

    - 'is_loaded()' - check if the module is loaded.
    - 'load()' - load the module with 'modprobe', optionally unloading it first.
    - 'unload()' - unload the module if it is loaded.
    - 'close()' - uninitialize the class instance.
    """

    def __init__(self,
                 name: str,
                 pman: ProcessManagerType | None = None,
                 dmesg: Dmesg.Dmesg | bool = True):
        """
        Initialize a class instance.

        Args:
            name: Kernel module name.
            pman: The process manager object that defines the target host.
            dmesg: 'True' to enable 'dmesg' output checks (default), 'False' to disable them.
                   Can also be a 'Dmesg' object.

        Notes:
            - By default, objects of this class capture 'dmesg' output on the host defined by
              'pman'. The first 'dmesg' snapshot is taken before loading/unloading the driver.
              The second snapshot is taken only if an error happens. This allows to extract new
              'dmesg' lines, which are potentially related to the kernel module. These lines are
              then included to the error message, which is very helpful for diagnosing the error.
            - If you already have a 'Dmesg' object with the first snapshot captured, you can pass
              it via the 'dmesg' argument, in which case the 'dmesg' tool will be invoked one less
              time, which is more optimal.
            - Loading and unloading the module requires superuser privileges, so the 'modprobe' and
              'rmmod' commands, and the 'dmesg' command of the 'Dmesg' object created by this
              class, run with superuser privileges.
        """

        if not name:
            raise Error("BUG: No driver name provided")

        self._pman: ProcessManagerType
        if not pman:
            self._pman = LocalProcessManager.LocalProcessManager()
        else:
            self._pman = pman

        self.name = name
        self._dmesg_obj: Dmesg.Dmesg | None

        self._close_pman = pman is None
        self._close_dmesg_obj = dmesg is True

        if self._pman.is_emulated:
            # Emulated environment is used for testing, and it doesn't support 'dmesg'.
            dmesg = False

        if dmesg is False:
            self._dmesg_obj = None
        elif isinstance(dmesg, Dmesg.Dmesg):
            self._dmesg_obj = dmesg
        else:
            self._dmesg_obj = Dmesg.Dmesg(pman=self._pman, su=True)

    def close(self):
        """Uninitialize the class instance."""

        close_attrs = {"_dmesg_obj": self._close_dmesg_obj, "_pman": self._close_pman}
        ClassHelpers.close(self, close_attrs=close_attrs)

    def _get_usage_count(self) -> int:
        """
        Return the module usage count, or '-1' if the module is not loaded.

        Returns:
            The module usage count, or '-1' if the module is not loaded.
        """

        with self._pman.open("/proc/modules", "r") as fobj:
            for line in fobj:
                line = line.strip()
                if not line:
                    continue
                name, _, usecnt, _ = line.split(maxsplit=3)
                if name == self.name:
                    return Trivial.str_to_int(usecnt, what="module usage count")

        return -1

    def _get_new_dmesg(self) -> str:
        """
        Return new dmesg messages if available.

        Returns:
            New dmesg messages, or an empty string if none are available.
        """

        if not self._dmesg_obj:
            return ""
        new_msgs = self._dmesg_obj.get_new_messages(join=True)
        if new_msgs:
            return f"New kernel messages{self._pman.hostmsg}:\n{new_msgs}"
        return ""

    def _run_mod_cmd(self, cmd: str):
        """
        Run module load/unload command.

        Args:
            cmd: The command to run.

        Raises:
            ErrorPermissionDenied: There is no superuser access and 'sudo' cannot be used without a
                                   password.
        """

        if self._dmesg_obj:
            if not self._dmesg_obj.captured:
                self._dmesg_obj.run(capture=True)

            try:
                self._pman.run_verify(cmd, su=True)
            except Error as err:
                raise err.copy(f"{err}\n{self._get_new_dmesg()}") from err

            if _LOG.getEffectiveLevel() == Logging.DEBUG:
                _LOG.debug("The following command finished: %s\n%s", cmd, self._get_new_dmesg())
        else:
            self._pman.run_verify(cmd, su=True)

    def is_loaded(self) -> bool:
        """
        Check if the module is loaded.

        Returns:
            'True' if the module is loaded, 'False' otherwise.
        """

        if self._pman.is_emulated:
            # Assume any module is loaded in the emulated environment.
            return True

        return self._get_usage_count() != -1

    def _unload(self):
        """Unload the module if it is loaded."""

        if self.is_loaded():
            self._run_mod_cmd(f"rmmod {self.name}")

    def unload(self) -> None:
        """
        Unload the module if it is loaded.

        Raises:
            ErrorPermissionDenied: There is no superuser access and 'sudo' cannot be used without a
                                   password.
        """

        if self._pman.is_emulated:
            return

        self._unload()

    def load(self, opts: str = "", unload: bool = False) -> None:
        """
        Load the module.

        Args:
            opts: Options to pass to 'modprobe'. No extra options by default.
            unload: If 'True', unload the module first before loading.

        Raises:
            ErrorPermissionDenied: There is no superuser access and 'sudo' cannot be used without a
                                   password.
        """

        if self._pman.is_emulated:
            return

        if unload:
            self._unload()
        elif self.is_loaded():
            return

        cmd = f"modprobe {self.name}"
        if opts:
            cmd += f" {opts}"
        if _LOG.getEffectiveLevel() == Logging.DEBUG:
            cmd += " dyndbg=+pf"
        self._run_mod_cmd(cmd)
