#
# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#         Antti Laakso <antti.laakso@linux.intel.com>

"""Common functions for pepc tests."""

from __future__ import annotations

import typing
from pathlib import Path

from pepclibs import CPUInfo, CPUOnline
from pepclibs.helperlibs import EmulProcessManager, FSHelpers, KernelModule, ProcessManager
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotFound,
    ErrorPermissionDenied,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any, Final, TypedDict, cast

    import pytest

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    class CommonTestParamsTypedDict(TypedDict):
        """
        A dictionary of common test parameters.

        Attributes:
            hostname: The hostname of the target system.
            pman: The process manager instance for managing processes on the target system.
        """

        hostname: str
        pman: ProcessManagerType

    class CommonTestParamsAndCPUInfoTypedDict(CommonTestParamsTypedDict, total=False):
        """
        A dictionary of common test parameters and a 'CPUInfo' object.

        Attributes:
            cpuinfo: A 'CPUInfo.CPUInfo' object.
        """

        cpuinfo: CPUInfo.CPUInfo

# The non-root user with passwordless sudo, which runs the tests via sudo.
SUDO_USER: Final = "pepc_testuser"

# The SSH authorized keys of root, which 'SUDO_USER' gets a copy of.
_ROOT_KEYS_PATH: Final = Path("/root/.ssh/authorized_keys")

def get_prj_src_path() -> Path:
    """
    Return the path to the pepc project source tree root directory.

    Returns:
        Path to the project source tree root directory.
    """

    return Path(__file__).parent.parent.resolve()

def get_test_data_base() -> Path:
    """
    Return the path to the test data base directory. Test data are not the same as emulation
    datasets.

    Returns:
        Path to the test data base directory.
    """

    return get_prj_src_path() / "tests" / "test-data"

def get_emul_data_path(dataset: str) -> Path:
    """
    Get the path to the emulation data for the specified dataset.

    Args:
        dataset: Name of the dataset for which to retrieve the path.

    Returns:
        Path to the emulation data directory for the specified dataset.
    """

    return Path(__file__).parent.resolve() / "emul-data" / dataset

def get_pman(hostspec: str, username: str = "") -> ProcessManagerType:
    """
    Create and return a process manager for the specified host.

    Args:
        hostspec: The host specification/name to create a process manager for. If the hostspec
                  starts with "emulation:", it indicates an emulated environment.
        username: Name of the user to use for logging into the remote host over SSH.

    Returns:
        A process manager instance for the specified host. 'EmulProcessManager' in case of
        emulation, 'LocalProcessManager' for the localhost, and 'SSHProcessManager' for remote
        hosts.
    """

    dspath: Path | None = None
    if hostspec.startswith("emulation:"):
        dataset = hostspec.split(":", maxsplit=2)[1]
        dspath = get_emul_data_path(dataset)

    pman = ProcessManager.get_pman(hostspec, username=username)

    if dspath:
        if typing.TYPE_CHECKING:
            pman = cast(EmulProcessManager.EmulProcessManager, pman)
        try:
            pman.init_emul_data(dspath)
        except:
            pman.close()
            raise

    return pman

def _create_sudo_user(pman: ProcessManagerType):
    """
    Create the user that runs the tests via sudo: 'SUDO_USER', its sudoers file, and its SSH
    authorized keys, each only if it does not exist. The keys are a copy of the root keys, so the
    SSH key of root logs in as 'SUDO_USER' too.

    Args:
        pman: The process manager of the host, logged in as root.

    Raises:
        ErrorNotFound: Root has no SSH authorized keys.
        ErrorBadFormat: The 'SUDO_USER' entry in the user database has no home directory.
    """

    if not pman.is_file(_ROOT_KEYS_PATH):
        raise ErrorNotFound(f"No root SSH authorized keys{pman.hostmsg}: '{_ROOT_KEYS_PATH}' "
                            f"does not exist")

    if pman.run(f"id -u {SUDO_USER}").exitcode != 0:
        pman.run_verify(f"useradd -m {SUDO_USER}")

    stdout, _ = pman.run_verify(f"id -gn {SUDO_USER}")
    group = stdout.strip()

    # Write new files to a '.tmp' file first and then rename them, so that an interrupted run
    # leaves no partial file. 'sudo' ignores the '.tmp' file, because its name has a dot.
    sudoers_path = Path("/etc/sudoers.d") / SUDO_USER
    if not pman.exists(sudoers_path):
        tmp_path = f"{sudoers_path}.tmp"
        with pman.open(tmp_path, "w") as fobj:
            fobj.write(f"{SUDO_USER} ALL=(ALL) NOPASSWD: ALL\n")
        pman.run_verify(f"chmod 0440 {tmp_path} && visudo -cf {tmp_path} && "
                        f"mv {tmp_path} {sudoers_path}")

    stdout, _ = pman.run_verify(f"getent passwd {SUDO_USER}")
    fields = stdout.strip().split(":")
    if len(fields) < 6 or not fields[5].startswith("/"):
        raise ErrorBadFormat(f"No home directory for user '{SUDO_USER}'{pman.hostmsg} in the user "
                             f"database entry:\n  {stdout.strip()}")

    ssh_dir = Path(fields[5]) / ".ssh"
    keys_path = ssh_dir / "authorized_keys"
    if not pman.exists(keys_path):
        pman.mkdir(ssh_dir, exist_ok=True)
        pman.run_verify(f"chown {SUDO_USER}:{group} {ssh_dir} && chmod 0700 {ssh_dir}")

        tmp_path = f"{keys_path}.tmp"
        pman.run_verify(f"install -m 0600 -o {SUDO_USER} -g {group} {_ROOT_KEYS_PATH} "
                        f"{tmp_path} && mv {tmp_path} {keys_path}")

def prepare_host_for_sudo_tests(hostspec: str, username: str = ""):
    """
    Prepare a remote host for running the tests via sudo, as the non-root user 'SUDO_USER'. Create
    the user if it does not exist, then check that it logs in over SSH, is not root, and can use
    'sudo' without a password.

    Args:
        hostspec: The name of the remote host.
        username: Name of the root user to log in as for preparing the host. Same as in
                  'get_pman()'.

    Raises:
        ErrorPermissionDenied: The 'username' login is not root.
    """

    with get_pman(hostspec, username=username) as pman:
        if not pman.is_remote:
            raise Error(f"BUG: Only remote hosts can be prepared for sudo tests, not '{hostspec}'")
        if not pman.is_superuser():
            raise ErrorPermissionDenied(f"Cannot prepare{pman.hostmsg} for sudo tests: The "
                                        f"login user is not root")

        _create_sudo_user(pman)

    with get_pman(hostspec, username=SUDO_USER) as pman:
        if pman.is_superuser():
            raise Error(f"BUG: User '{SUDO_USER}'{pman.hostmsg} is root")
        if not pman.has_passwdless_sudo():
            raise Error(f"User '{SUDO_USER}'{pman.hostmsg} exists and logs in, but has no "
                        f"passwordless sudo")

def build_params(pman: ProcessManagerType) -> CommonTestParamsTypedDict:
    """
    Build and return a dictionary containing common test parameters.

    Args:
        pman: The process manager object that defines the host where the tests will be run.

    Returns:
        A 'CommonTestParams' object initialized with the hostname and process manager.
    """

    return {"hostname": pman.hostname, "pman": pman}

def fake_driver_without_path(monkeypatch: pytest.MonkeyPatch,
                             pman: ProcessManagerType,
                             path: Path,
                             unload_fails: bool = False) -> list[str]:
    """
    Make every kernel driver look not loaded, and make 'path' never appear after a driver is
    loaded.

    Args:
        monkeypatch: The pytest monkeypatch object to patch with.
        pman: The process manager object that defines the target host.
        path: The path that does not exist and does not appear after loading a driver.
        unload_fails: Make unloading a driver fail if 'True'.

    Returns:
        A list that records "load" and "unload" for every driver load and unload attempt.
    """

    calls: list[str] = []
    exists = pman.exists

    def _is_loaded(*_args: Any, **_kwargs: Any) -> bool:
        """Report that the driver is not loaded."""

        return False

    def _load(*_args: Any, **_kwargs: Any):
        """Record a driver load attempt."""

        calls.append("load")

    def _unload(*_args: Any, **_kwargs: Any):
        """Record a driver unload attempt, and fail if 'unload_fails' is 'True'."""

        calls.append("unload")
        if unload_fails:
            raise Error("Fake driver unload failure")

    def _exists(fpath: Path | str, su: bool = False) -> bool:
        """Report that 'path' does not exist."""

        if Path(fpath) == path:
            return False
        return exists(fpath, su=su)

    def _wait_for_a_file(fpath: Path, *_args: Any, **_kwargs: Any):
        """Fail as if 'fpath' did not appear."""

        raise Error(f"File '{fpath}' did not appear")

    monkeypatch.setattr(KernelModule.KernelModule, "is_loaded", _is_loaded)
    monkeypatch.setattr(KernelModule.KernelModule, "load", _load)
    monkeypatch.setattr(KernelModule.KernelModule, "unload", _unload)
    monkeypatch.setattr(pman, "exists", _exists)
    monkeypatch.setattr(FSHelpers, "wait_for_a_file", _wait_for_a_file)

    return calls

def get_cpuinfo_params(hostspec: str,
                       username: str) -> Generator[CommonTestParamsAndCPUInfoTypedDict, None, None]:
    """
    Establish a connection to the host described by 'hostspec' and yield a dictionary with common
    test parameters and a 'CPUInfo' object.

    Args:
        hostspec: Host specification used to establish the connection.
        username: The username to use when connecting to a remote host.

    Yields:
        A dictionary containing test parameters.
    """

    with get_pman(hostspec, username=username) as pman, CPUInfo.CPUInfo(pman=pman) as cpuinfo:
        params: CommonTestParamsAndCPUInfoTypedDict = {**build_params(pman), "cpuinfo": cpuinfo}
        yield params

def get_cpuinfos(pman: ProcessManagerType) -> Generator[CPUInfo.CPUInfo, None, None]:
    """
    Yield 'CPUInfo' objects for testing based on the host type.

    Args:
        pman: Process manager object that defines the target host.

    Yields:
        'CPUInfo' objects configured according to the host type for use in tests.
    """

    # Ensure that all CPUs are online.
    with CPUInfo.CPUInfo(pman=pman) as cpuinfo, \
         CPUOnline.CPUOnline(pman=pman, cpuinfo=cpuinfo) as cpuonline:
        cpuonline.online()

        # Pattern 0: All CPUs online.
        yield cpuinfo

        # Pattern 1: Take odd-numbered CPUs offline.
        all_cpus = cpuinfo.get_cpus()
        odd_cpus = [cpu for cpu in all_cpus if cpu % 2 == 1]

        if odd_cpus:
            cpuonline.offline(cpus=odd_cpus)
            yield cpuinfo
            cpuonline.online(cpus=odd_cpus)

        # Pattern 2: Take even-numbered CPUs offline, excluding CPU 0, which can't be offlined.
        even_cpus = [cpu for cpu in all_cpus if cpu % 2 == 0 and cpu != 0]
        if even_cpus:
            cpuonline.offline(cpus=even_cpus)
            yield cpuinfo
            cpuonline.online(cpus=even_cpus)

        # Pattern 3: Take the second core offline.
        cores = cpuinfo.get_package_cores(package=0)
        if len(cores) > 1:
            cpus = cpuinfo.cores_to_cpus(cores=(cores[1],), packages=(0,))
            cpuonline.offline(cpus=cpus)
            yield cpuinfo
            cpuonline.online(cpus=cpus)

        # Pattern 4: Take the second module offline.
        modules = cpuinfo.get_modules()
        if len(modules) > 1:
            cpus = cpuinfo.modules_to_cpus(modules=(modules[1],))
            cpuonline.offline(cpus=cpus)
            yield cpuinfo
            cpuonline.online(cpus=cpus)

        # Pattern 4: Take the second die offline.
        dies = cpuinfo.get_package_dies(package=0)
        if len(dies) > 1:
            cpus = cpuinfo.dies_to_cpus(dies=(dies[1],), packages=(0,))
            cpuonline.offline(cpus=cpus)
            yield cpuinfo
            cpuonline.online(cpus=cpus)

        # Pattern 5: Take the second package offline.
        packages = cpuinfo.get_packages()
        if len(packages) > 1:
            cpus = cpuinfo.packages_to_cpus(packages=(packages[1],))
            cpuonline.offline(cpus=cpus)
            yield cpuinfo
            cpuonline.online(cpus=cpus)
