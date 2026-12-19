# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide helper functions for managing processes.

Public functions overview.

    - 'bind_pid()' - bind a process to CPUs.
    - 'signal_pids()' - send a signal to processes with the specified PIDs.
    - 'grep_processes()' - find processes matching a regular expression.
    - 'signal_processes()' - send a signal to processes matching a regular expression.
    - 'get_argv()' - return the command line arguments of a process.
    - 'get_io_counters()' - return the I/O counters of a process.
    - 'get_wait_state()' - return what a process waits for.
    - 'get_start_time()' - return the start time of a process.

Public types overview.

    - 'ProcIOTypedDict' - the I/O counters of a process returned by 'get_io_counters()'.
    - 'ProcWaitStateTypedDict' - what a process waits for, returned by 'get_wait_state()'.
"""

from __future__ import annotations

import re
import signal
import time
import typing

from pepclibs.helperlibs import Logging, ProcessManager, Trivial
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
)

if typing.TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final, TypedDict

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    class ProcIOTypedDict(TypedDict):
        """
        The I/O counters of a process, from '/proc/<pid>/io'. Refer to 'proc_pid_io(5)'.

        Attributes:
            rchar: Bytes read by system calls, including reads served from the page cache.
            wchar: Bytes written by system calls, including writes to the page cache.
            syscr: Count of read system calls.
            syscw: Count of write system calls.
            read_bytes: Bytes fetched from the storage layer.
            write_bytes: Bytes sent to the storage layer.
            cancelled_write_bytes: Bytes that the process caused to not be written, for example by
                                   truncating dirty page cache.
        """

        rchar: int
        wchar: int
        syscr: int
        syscw: int
        read_bytes: int
        write_bytes: int
        cancelled_write_bytes: int

    class ProcWaitStateTypedDict(TypedDict):
        """
        What a process waits for.

        Attributes:
            state: The process state from the 'State:' line of '/proc/<pid>/status', such as
                   "D (disk sleep)".
            wchan: The kernel function the process waits in, from '/proc/<pid>/wchan', or an empty
                   string if the process does not wait or the kernel hides the function.
            stack: The kernel stack of the process, from '/proc/<pid>/stack', or an empty string if
                   the kernel stack is not available.
        """

        state: str
        wchan: str
        stack: str

_LOG: Final = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# The fields of '/proc/<pid>/io'.
_IO_FIELDS: Final = ("rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes",
                     "cancelled_write_bytes")

def bind_pid(pid: int, cpus: Iterable[int], pman: ProcessManagerType | None = None):
    """
    Bind a process with PID 'pid' to CPUs in 'cpus'.

    Args:
        pid: The PID of the process to bind to CPUs.
        cpus: The CPU numbers to bind the process to.
        pman: The process manager object that defines the system the 'pid' process runs on
              (local host by default).
    """

    cpus_str = ",".join(str(cpu) for cpu in cpus)
    cmd = f"taskset -pc {cpus_str} {pid}"

    with ProcessManager.pman_or_local(pman) as wpman:
        try:
            wpman.run_verify(cmd)
        except Error as err:
            raise err.wrap(f"Failed to bind PID {pid} to CPUs {cpus_str}") from err

def _get_procs_info(pman: ProcessManagerType) -> tuple[dict[int, str], dict[int, list[int]]]:
    """
    Get the states and the children of all processes.

    Args:
        pman: The process manager to use for running 'ps'.

    Returns:
        A tuple of 2 dictionaries.
          - Process states: maps PIDs to the single letter indicating the process state (e.g.,
            'R', 'S', 'Z').
          - Process children: maps PIDs to the list of PIDs of the direct children.
    """

    cmd = "ps -e -o pid=,ppid=,stat="
    lines, _ = pman.run_verify(cmd, join=False)

    states: dict[int, str] = {}
    children: dict[int, list[int]] = {}

    for line in lines:
        split = line.split()
        if len(split) != 3 or not Trivial.is_int(split[0]) or not Trivial.is_int(split[1]) or \
           not split[2][0].isalpha():
            raise Error(f"Unexpected output of the '{cmd}' command{pman.hostmsg}: "
                        f"'{line.strip()}'")

        pid, ppid = int(split[0]), int(split[1])
        states[pid] = split[2][0]
        children.setdefault(ppid, []).append(pid)

    return states, children

def _filter_pids(pids: Iterable[int],
                 pman: ProcessManagerType,
                 include_children: bool) -> list[int]:
    """
    Filter PIDs to only those that are alive and not zombies.

    Args:
        pids: The PIDs to filter.
        pman: The process manager to use for running 'ps'.
        include_children: If 'True', also include all descendants of each PID (children,
                          grandchildren, etc.).

    Returns:
        The PIDs of the processes that are alive and not zombies.
    """

    pids_list: list[int] = Trivial.list_dedup(list(pids))
    if not pids_list:
        return []

    states, children = _get_procs_info(pman)

    if include_children:
        # Walk the process tree and append all descendants of every PID.
        seen: set[int] = set(pids_list)
        queue: list[int] = list(pids_list)

        while queue:
            pid = queue.pop()
            for child in children.get(pid, ()):
                if child in seen:
                    continue
                seen.add(child)
                queue.append(child)
                pids_list.append(child)

    # Drop exited and zombie processes.
    return [pid for pid in pids_list if states.get(pid, "Z") != "Z"]

def _wait_for_pids_to_die(pids: Iterable[int],
                          pman: ProcessManagerType,
                          sig: signal.Signals,
                          include_children: bool = False,
                          timeout: int = 5,
                          interval: float = 0.1,
                          su: bool = False) -> list[int]:
    """
    Wait for processes that were sent signal 'sig' to exit.

    Args:
        pids: The PIDs of the processes to wait for.
        pman: The process manager to use for running 'ps' and 'kill'.
        sig: The signal that was sent to the processes.
        include_children: If 'True', also wait for child processes of each PID to exit, and send
                          signal 'sig' to the child processes that appear while waiting.
        timeout: Maximum number of seconds to wait before giving up.
        interval: Number of seconds to sleep between polls.
        su: If 'True', run the 'kill' command with superuser privileges.

    Returns:
        The list of PIDs that did not exit within 'timeout' seconds, empty if all processes exited.

    Notes:
        - A process that is being killed may start new child processes, for example to restart
          the child that was just killed. This is why new children are signalled while waiting.
    """

    pids_list: list[int] = list(pids)
    signalled: set[int] = set(pids_list)

    start_time = time.monotonic()
    while True:
        # Refresh the PIDs list to exclude already exited processes and zombies, and to include
        # new children.
        pids_list = _filter_pids(pids_list, pman, include_children)
        if not pids_list:
            return []

        # Check the timeout before signalling new children. A process that survives the signal may
        # restart every child that exits. Signalling a child and returning would hand the caller
        # a PID that is about to exit, and the replacement child would stay unknown.
        if time.monotonic() - start_time > timeout:
            return pids_list

        new_pids = [pid for pid in pids_list if pid not in signalled]
        if new_pids:
            signalled.update(new_pids)
            pids_space = " ".join(str(pid) for pid in new_pids)

            _LOG.debug("Sending '%s' signal to new child process%s: %s",
                       sig.name, pman.hostmsg, pids_space)

            try:
                pman.run_verify(f"kill -{sig.value} {pids_space}", su=su)
            except Error as err:
                # The process may have exited already. If it did not, the caller reports it.
                errmsg = err.indent(2)
                _LOG.debug("Sending signal '%s' failed:\n%s", sig.name, errmsg)

        time.sleep(interval)

def signal_pids(pids: Iterable[int],
                pman: ProcessManagerType | None = None,
                sig: signal.Signals = signal.SIGTERM,
                include_children: bool = False,
                must_die: bool = False,
                interval: float = 0.1,
                su: bool = False) -> None:
    """
    Send signal 'sig' to processes in 'pids'.

    Args:
        pids: The PIDs of the processes to signal.
        pman: The process manager object that defines the system to signal the processes on
              (local host by default).
        sig: The signal to send to the processes, default is 'signal.SIGTERM'.
        include_children: Also signal child processes of each PID. Only valid with 'SIGTERM' and
                          'SIGKILL'.
        must_die: Wait for the processes to exit. Only valid with 'SIGTERM' and 'SIGKILL'.
        interval: Number of seconds to sleep between polls when waiting for processes to exit.
        su: If 'True', run the 'kill' command with superuser privileges.

    Notes:
        - When 'must_die' is 'False', send the signal and return without checking whether the
          processes exited.
        - When 'must_die' is 'True' and 'sig' is 'SIGTERM', wait up to 5 seconds for the processes
          to exit, then send 'SIGKILL' to the processes that did not exit and wait up to 5 more
          seconds. Raise 'Error' if a process does not exit.
        - When 'must_die' is 'True' and 'sig' is 'SIGKILL', wait up to 5 seconds for the processes
          to exit. Raise 'Error' if a process does not exit.
    """

    pids_list: list[int] = list(pids)
    killing: bool = sig in (signal.SIGTERM, signal.SIGKILL)

    if (include_children or must_die) and not killing:
        raise Error(f"BUG: The 'include_children' and 'must_die' arguments cannot be used with "
                    f"'{sig.name}' signal")

    with ProcessManager.pman_or_local(pman) as wpman:
        pids_list = _filter_pids(pids_list, wpman, include_children)
        if not pids_list:
            return

        pids_space = " ".join(str(p) for p in pids_list)
        pids_comma = ", ".join(str(p) for p in pids_list)

        _LOG.debug("Sending '%s' signal to the following process%s: %s",
                   sig.name, wpman.hostmsg, pids_comma)

        try:
            # Do not use '--', as in 'kill -9 -- 1234', because 'dash' does not support it.
            wpman.run_verify(f"kill -{sig.value} {pids_space}", su=su)
        except Error as err:
            if not killing:
                raise err.wrap(f"Failed to send signal '{sig.name}' to the following PIDs"
                               f"{wpman.hostmsg}:\n{pids_comma}") from err

            # Do not give up when terminating processes fails. For example, one of the processes
            # may be owned by another user, so signalling it is not permitted. Killing the other
            # processes often makes that process exit too. The wait below finds the processes
            # that did not exit.
            errmsg = err.indent(2)
            _LOG.debug("Sending signal '%s' failed:\n%s", sig.name, errmsg)

        if not must_die:
            return

        # Give the processes up to 5 seconds to die.
        pids_list = _wait_for_pids_to_die(pids_list, wpman, sig, include_children=include_children,
                                          timeout=5, interval=interval, su=su)
        if not pids_list:
            return

        if sig is signal.SIGTERM:
            # Something refused to die, try 'SIGKILL'.
            try:
                pids_space = " ".join(str(p) for p in pids_list)
                # The error check below matches the English 'kill' message, so force the C locale.
                wpman.run_verify(f"kill -9 {pids_space}", env={"LC_ALL": "C"}, su=su)
            except Error as err:
                # It is fine if one of the processes exited meanwhile.
                if "No such process" not in str(err):
                    raise

            # Give the processes another 5 seconds to die.
            pids_list = _wait_for_pids_to_die(pids_list, wpman, signal.SIGKILL,
                                              include_children=include_children, timeout=5,
                                              interval=interval, su=su)
            if not pids_list:
                return

        # Something refused to die, find out what.
        pids_comma = ",".join(str(p) for p in pids_list)
        msg, _ = wpman.run_verify(f"ps -ww -fp {pids_comma} --no-headers")
        if not msg:
            msg = "PIDs " + ", ".join(str(p) for p in pids_list)

        msg = Error(msg).indent(2)
        raise Error(f"One of the following processes{wpman.hostmsg} did not die after 'SIGKILL':\n"
                    f"{msg}")

def grep_processes(regex: str | re.Pattern[str],
                   pman: ProcessManagerType | None = None) -> list[tuple[int, str]]:
    """
    Find all processes matching 'regex'.

    Args:
        regex: A regular expression (string or compiled pattern) matched against the process
               executable name and command line arguments.
        pman: The process manager object that defines the system to search for processes on
              (local host by default).

    Returns:
        A list of '(pid, command_line)' tuples for each matching process.
    """

    # Use '-ww' to disable 'ps' column width truncation so long command lines are not cut off.
    cmd = "ps -ww axo pid,args"

    with ProcessManager.pman_or_local(pman) as wpman:
        stdout, stderr = wpman.run_verify(cmd, join=False)

        if len(stdout) < 2:
            stdout_str = "".join(stdout)
            stderr_str = "".join(stderr)
            raise Error(f"No processes found at all{wpman.hostmsg}.\nExecuted this command:\n{cmd}"
                        f"\nstdout:\n{stdout_str}\nstderr:\n{stderr_str}")

        procs: list[tuple[int, str]] = []
        for line in stdout[1:]:
            pid_str, comm = line.strip().split(" ", 1)
            pid = Trivial.str_to_int(pid_str, what="PID")

            if wpman.hostname == "localhost" and pid == Trivial.get_pid():
                continue
            if re.search(regex, comm):
                procs.append((pid, comm))

    return procs

def signal_processes(regex: str | re.Pattern[str],
                     sig: signal.Signals = signal.SIGTERM,
                     include_children: bool = False,
                     must_die: bool = False,
                     interval: float = 0.1,
                     log: bool = False,
                     name: str = "",
                     pman: ProcessManagerType | None = None,
                     su: bool = False) -> list[tuple[int, str]]:
    """
    Send signal 'sig' to all processes matching 'regex'.

    Args:
        regex: A regular expression (string or compiled pattern) matched against the process
               executable name and command line arguments.
        sig: The signal to send to matching processes, default is 'signal.SIGTERM'.
        include_children: Also signal child processes of each matching PID. Only valid with
                          'SIGTERM' and 'SIGKILL'.
        must_die: Wait for processes to exit and raise 'Error' if any survive. When 'True' and
                  'sig' is 'SIGTERM', also escalates to 'SIGKILL' if processes do not exit within
                  the timeout. Only valid with 'SIGTERM' and 'SIGKILL'.
        interval: Number of seconds to sleep between polls when waiting for processes to exit.
        log: If 'True', log a message including the PIDs of the processes being signalled.
        name: A description of the processes, used in the log message when 'log' is 'True'.
              Defaults to "the following process(es)" when empty.
        pman: The process manager object that defines the system to search for processes on
              (local host by default).
        su: If 'True', run the 'kill' command with superuser privileges.

    Returns:
        A list of '(pid, command_line)' tuples for each signalled process, or an empty list if
        no matching processes were found.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        procs = grep_processes(regex, pman=wpman)
        if not procs:
            return []

        if not name:
            name = "the following process(es)"

        pids = [pid for pid, _ in procs]
        if log:
            pids_str = ", ".join(str(pid) for pid in pids)
            _LOG.info("Sending '%s' signal to %s%s, PID(s): %s",
                      sig.name, name, wpman.hostmsg, pids_str)

        signal_pids(pids, pman=wpman, sig=sig, include_children=include_children,
                    must_die=must_die, interval=interval, su=su)

        return procs

def get_argv(pid: int, pman: ProcessManagerType | None = None) -> list[str]:
    """
    Return the command line arguments of a process.

    Args:
        pid: The process PID.
        pman: The process manager object for the host the process runs on. Use the local host by
              default.

    Returns:
        The arguments, or an empty list for a kernel thread or a zombie process.

    Raises:
        ErrorNotFound: The process does not exist.

    Notes:
        - Unlike the 'ps' output, the arguments stay separate even when they contain spaces.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        cmdline = wpman.read_file(f"/proc/{pid}/cmdline")

    if not cmdline:
        return []

    # The arguments are separated and terminated by NUL bytes. A process that rewrites its command
    # line, for example with 'setproctitle()', may leave out the terminating NUL byte.
    cmdline = cmdline.removesuffix("\0")
    return cmdline.split("\0")

def _read_proc_file(pid: int, name: str, pman: ProcessManagerType, su: bool = False) -> str:
    """
    Read a file in the '/proc/<pid>' directory of a process.

    Args:
        pid: The process PID.
        name: Name of the file in the '/proc/<pid>' directory.
        pman: The process manager object for the host the process runs on.
        su: Whether to read the file with superuser privileges.

    Returns:
        The contents of the file.

    Raises:
        ErrorNotFound: The process does not exist.
        ErrorNotSupported: The process exists, but the file does not, for example because of the
                           kernel configuration.
        ErrorPermissionDenied: No permissions to read the file, or 'su' is 'True' and 'sudo'
                               cannot be used without a password.

    Notes:
        - The existence check of the process runs without superuser privileges, so a missing file
          of a process hidden by the 'hidepid=2' mount option of '/proc' gives 'ErrorNotFound'.
    """

    procdir = f"/proc/{pid}"
    path = f"{procdir}/{name}"

    try:
        if not su:
            return pman.read_file(path)
        with pman.open(path, "r", su=True) as fobj:
            return fobj.read()
    except ErrorNotFound as err:
        if pman.exists(procdir):
            raise err.wrap_as(ErrorNotSupported,
                              f"File '{path}' is not available{pman.hostmsg}") from err
        raise err.wrap(f"Process {pid} does not exist{pman.hostmsg}") from err

def get_io_counters(pid: int,
                    pman: ProcessManagerType | None = None,
                    su: bool = False) -> ProcIOTypedDict:
    """
    Return the I/O counters of a process.

    Args:
        pid: The process PID.
        pman: The process manager object for the host the process runs on. Use the local host by
              default.
        su: Whether to read the I/O counters with superuser privileges, using 'sudo' if the process
            manager does not run as the superuser.

    Returns:
        The I/O counters from '/proc/<pid>/io'.

    Raises:
        ErrorNotFound: The process does not exist.
        ErrorNotSupported: The kernel does not provide '/proc/<pid>/io'.
        ErrorPermissionDenied: No permissions to read the I/O counters, which requires being the
                               owner of the process or the superuser with 'CAP_SYS_PTRACE', or
                               'su' is 'True' and 'sudo' cannot be used without a password.
        ErrorBadFormat: The contents of '/proc/<pid>/io' are malformed.

    Notes:
        - A zombie process, which exited but was not reaped by its parent, still has the I/O
          counters, but only the superuser can read them.
        - The superuser in a container may not have 'CAP_SYS_PTRACE', for example in a Docker
          container by default.
        - With the 'hidepid=2' or 'hidepid=invisible' mount option of '/proc', a process of another
          user does not exist for a user that is not the superuser, unless 'su' is 'True'.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        contents = _read_proc_file(pid, "io", wpman, su=su)
        hostmsg = wpman.hostmsg

    vals: dict[str, int] = {}
    for line in contents.splitlines():
        key, sep, val = line.partition(":")
        if not sep:
            continue
        what = f"'/proc/{pid}/io' {key}"
        vals[key.strip()] = Trivial.str_to_int(val.strip(), base=10, what=what)

    for field in _IO_FIELDS:
        if field not in vals:
            raise ErrorBadFormat(f"No '{field}' in '/proc/{pid}/io'{hostmsg}, the contents are:\n"
                                 f"{contents}")

    counters: ProcIOTypedDict = {"rchar": vals["rchar"], "wchar": vals["wchar"],
                                 "syscr": vals["syscr"], "syscw": vals["syscw"],
                                 "read_bytes": vals["read_bytes"],
                                 "write_bytes": vals["write_bytes"],
                                 "cancelled_write_bytes": vals["cancelled_write_bytes"]}
    return counters

def _read_optional_proc_file(pid: int, name: str, pman: ProcessManagerType, su: bool) -> str:
    """
    Read a file in the '/proc/<pid>' directory of a process, if the file is available.

    Args:
        pid: The process PID.
        name: Name of the file in the '/proc/<pid>' directory.
        pman: The process manager object for the host the process runs on.
        su: Whether to read the file with superuser privileges.

    Returns:
        The contents of the file with surrounding whitespace removed, or an empty string if the
        kernel does not provide the file or there are no permissions to read it.

    Raises:
        ErrorNotFound: The process does not exist.
    """

    try:
        return _read_proc_file(pid, name, pman, su=su).strip()
    except (ErrorNotSupported, ErrorPermissionDenied):
        return ""

def get_wait_state(pid: int,
                   pman: ProcessManagerType | None = None,
                   su: bool = False) -> ProcWaitStateTypedDict:
    """
    Return what a process waits for, for example to report why a process makes no progress.

    Args:
        pid: The process PID.
        pman: The process manager object for the host the process runs on. Use the local host by
              default.
        su: Whether to read '/proc/<pid>/wchan' and '/proc/<pid>/stack' with superuser
            privileges, using 'sudo' if the process manager does not run as the superuser. Only
            the superuser can read the stack, and the wait function of a process of another user.
            '/proc/<pid>/status' is read without superuser privileges.

    Returns:
        The process state, the kernel function the process waits in, and the kernel stack.

    Raises:
        ErrorNotFound: The process does not exist.
        ErrorPermissionDenied: No permissions to read '/proc/<pid>/status'.
        ErrorBadFormat: '/proc/<pid>/status' has no 'State:' line.

    Notes:
        - Reading the kernel stack requires superuser privileges with 'CAP_SYS_ADMIN', and the
          kernel provides it only with 'CONFIG_STACKTRACE'. The 'stack' value is an empty string
          when the stack is not available, for example in a Docker container by default.
        - The kernel shows "0" in '/proc/<pid>/wchan' when the process runs or when it hides the
          function from the user. Depending on the kernel version, a kernel without
          'CONFIG_KALLSYMS' shows "0" or does not provide the file. The 'wchan' value is an empty
          string then.
        - When 'su' is 'True' and 'sudo' cannot be used without a password, the 'wchan' and
          'stack' values are empty strings.
        - A zombie process, which exited but was not reaped by its parent, exists, and its 'state'
          value is "Z (zombie)".
        - With the 'hidepid=2' or 'hidepid=invisible' mount option of '/proc', a process of another
          user does not exist for a user that is not the superuser. With 'hidepid=1' or
          'hidepid=noaccess', the process exists, but reading '/proc/<pid>/status' fails with
          'ErrorPermissionDenied'.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        status = _read_proc_file(pid, "status", wpman)
        wchan = _read_optional_proc_file(pid, "wchan", wpman, su)
        stack = _read_optional_proc_file(pid, "stack", wpman, su)
        hostmsg = wpman.hostmsg

    for line in status.splitlines():
        if line.startswith("State:"):
            state = line.removeprefix("State:").strip()
            break
    else:
        raise ErrorBadFormat(f"No 'State:' line in '/proc/{pid}/status'{hostmsg}, the contents "
                             f"are:\n{status}")

    if wchan == "0":
        wchan = ""

    wait_state: ProcWaitStateTypedDict = {"state": state, "wchan": wchan, "stack": stack}
    return wait_state

def get_start_time(pid: int, pman: ProcessManagerType | None = None) -> int:
    """
    Return the start time of a process.

    Args:
        pid: The process PID.
        pman: The process manager object for the host the process runs on. Use the local host by
              default.

    Returns:
        The start time of the process in clock ticks since boot, from field 22 of
        '/proc/<pid>/stat'.

    Raises:
        ErrorNotFound: The process does not exist.
        ErrorPermissionDenied: No permissions to read '/proc/<pid>/stat', for example with the
                               'hidepid=1' mount option of '/proc'.
        ErrorBadFormat: The contents of '/proc/<pid>/stat' are malformed.

    Notes:
        - The start time and the PID together identify a process, because the kernel may reuse the
          PID after the process exits. The start time is comparable only within one boot of the
          host.
    """

    with ProcessManager.pman_or_local(pman) as wpman:
        stat = _read_proc_file(pid, "stat", wpman)
        hostmsg = wpman.hostmsg

    # The line starts with the PID (field 1) and the command name in parentheses (field 2). The
    # command name may contain spaces and parentheses, so split the line after the last ')'. The
    # remaining fields start with field 3, so field 22 has index 19.
    #
    # For example, process 1234 with command name "a) b" has the following line:
    #
    #   1234 (a) b) S 1 1234 ...
    #
    # Field 1 is "1234", field 2 is "(a) b)", field 3 is "S", and field 4 is "1".
    _, sep, rest = stat.rpartition(")")
    fields = rest.split()
    if not sep or len(fields) < 20:
        raise ErrorBadFormat(f"Bad contents of '/proc/{pid}/stat'{hostmsg}:\n{stat}")

    what = f"start time in '/proc/{pid}/stat'{hostmsg}"
    return Trivial.str_to_int(fields[19], base=10, what=what)
