# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2023-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide API for reading and writing sysfs files. Implement transactions, caching, and batch I/O
operations.

Note: Despite the name, this module can be used for reading and writing any files, not just sysfs
      files.

Direct writes and batch I/O.

    'SysfsIO' writes files in one of two ways.

    - Directly, by opening each file with the process manager. This is the fastest way to write a
      single file, well under a millisecond locally and about a millisecond over SSH. But every file
      costs a separate operation, for example an SFTP request or a sudo invocation.
    - With batch I/O: a Python script on the target host writes a batch of files in one run.
      Starting Python takes tens of milliseconds, so this is slower for a single file, but faster
      for many files on remote hosts and via sudo.

    The batch write methods, 'write_paths*()' and transactions, use batch I/O on remote hosts
    and for writes via sudo. Outside a transaction, single file write methods, such as 'write()'
    and 'write_verify()', always write directly.

    The way of writing also affects write errors. Direct remote writes without sudo go via SFTP,
    which reports every error as a generic failure, so they raise 'ErrorIO'. All other writes,
    including batch I/O, report the error code of the kernel, for example 'ErrorNoSpace' for
    'ENOSPC'. So on remote hosts, use the batch write methods when the error code matters.

Public classes overview.

    - 'SysfsIO' - read and write sysfs files with transactions, caching, and batch I/O.
"""

from __future__ import annotations

import re
import shlex
import time
import typing
from pathlib import Path

from pepclibs.helperlibs import ClassHelpers, LocalProcessManager, Logging, Trivial
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorBadFormat,
    ErrorIO,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorNotSupported,
    ErrorPermissionDenied,
    ErrorVerifyFailed,
)

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence
    from typing import IO, Final, TypedDict

    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

    class _TransactionItemTypedDict(TypedDict, total=False):
        """
        A typed dictionary for a single item in the transaction buffer.

        Attributes:
            val: The value to write.
            what: A description of the write operation.
            verify: Whether to verify the write operation after execution.
            retries: Number of verification retries.
            sleep: Sleep duration between retries.
            su: If 'True', write as superuser (root).
        """

        val: str
        what: str
        verify: bool
        retries: int
        sleep: int | float
        su: bool

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# The maximum total length of file paths for the batch I/O operations.
_MAX_PATHS_LEN: Final = 32000

class SysfsIO(ClassHelpers.SimpleCloseContext):
    """
    Provide API for reading and writing sysfs files with transactions, caching, and batch I/O.

    Public methods overview.

    1. Read and write a single file.
        - 'read()' - read a string.
        - 'read_int()' - read an integer.
        - 'write()' - write a string.
        - 'write_int()' - write an integer.
        - 'write_verify()' - write a string and verify.
        - 'write_verify_int()' - write an integer and verify.
    2. Read multiple files.
        - 'read_paths()' - read multiple files, return strings.
        - 'read_paths_int()' - read multiple files, return integers.
    3. Write multiple files.
        - 'write_paths()' - write a string to multiple files.
        - 'write_paths_int()' - write an integer to multiple files.
        - 'write_paths_verify()' - write a string to multiple files and verify.
        - 'write_paths_verify_int()' - write an integer to multiple files and verify.
    4. Cache operations.
        - 'cache_add()' - add data to the cache.
        - 'cache_remove()' - remove data from the cache.
        - 'cache_flush()' - flush the cache.
    5. Transactions support.
        - 'start_transaction()' - start a transaction.
        - 'flush_transaction()' - flush the transaction buffer.
        - 'commit_transaction()' - commit the transaction.
    6. Miscellaneous.
        - 'close()' - uninitialize the class instance.

    Notes:
        - Methods do not normalize input paths. The caller should normalize paths for efficient
          caching (cache is indexed by file path).
        - Despite the name, this class can be used for reading and writing any files, not just
          sysfs files.
        - Batch I/O: bulk read/write operations run a small Python script that reads or writes
          all files in a single operation, rather than opening each file individually. This is used
          for remote hosts (fewer SSH round-trips) and for the sudo case (fewer sudo invocations).
        - Transactions are not atomic. Their purpose is I/O optimization: multiple writes to
          distinct paths are batched into a single command, and repeated writes to the same path
          within a transaction collapse to a single write (only the last value is written).
        - Within a transaction, writes are executed in the order the path was first written. For
          example, writing A then C to 'min_freq' and B to 'max_freq' results in one write of C to
          'min_freq' followed by one write of B to 'max_freq' ('min_freq' first because it was
          written first).
        - Values written during a transaction are immediately visible to subsequent reads via the
          cache.
    """

    def __init__(self,
                 pman: ProcessManagerType | None = None,
                 enable_cache: bool = True,
                 read_only: bool = False):
        """
        Initialize a class instance.

        Args:
            pman: The process manager object that defines the target host. Use a local process
                  manager if not provided.
            enable_cache: Enable caching if True, disable if False.
            read_only: If True, any write operation will raise an error. Read-only mode is mutually
                       exclusive with transactions.
        """

        self._enable_cache = enable_cache
        self._read_only = read_only
        self._close_pman = pman is None

        self._pman: ProcessManagerType
        if not pman:
            self._pman = LocalProcessManager.LocalProcessManager()
        else:
            self._pman = pman

        if self._pman.is_emulated:
            self._batch_io = False
        else:
            self._batch_io = self._pman.is_remote

        # The write-through data cache, indexed by the file path.
        self._cache: dict[Path, str] = {}

        # Stores new values to be written when 'commit_transaction()' is called.
        self._transaction_buffer: dict[Path, _TransactionItemTypedDict] = {}

        # Whether there is an ongoing transaction.
        self._in_transaction = False

    def close(self):
        """Uninitialize the class instance."""

        ClassHelpers.close(self, close_attrs={"_pman": self._close_pman})

    def cache_add(self, path: Path, val: str) -> str:
        """
        Add a value to the cache for a given sysfs file path.

        Args:
            path: Path of the sysfs file to cache.
            val: Value to cache.

        Returns:
            The cached value.
        """

        if not self._enable_cache:
            return val

        self._cache[path] = val
        return val

    def cache_remove(self, path: Path) -> None:
        """
        Remove the cached value for the specified sysfs file path. Do nothing if caching is disabled
        or if there is no cached value for the specified path.

        Args:
            path: Path of the sysfs file whose cached value should be removed.
        """

        if not self._enable_cache:
            return

        if path in self._cache:
            del self._cache[path]

    def cache_flush(self) -> None:
        """Flush the entire cache, removing all cached values."""

        if not self._enable_cache:
            return

        if self._in_transaction:
            raise Error("Cannot flush cache while a transaction is in progress")

        self._cache.clear()

    def _add_for_transaction(self,
                             path: Path,
                             val: str,
                             what: str,
                             verify: bool = True,
                             retries: int = 0,
                             sleep: float = 0,
                             su: bool = False):
        """
        Add a write operation to the transaction buffer for later execution.

        Args:
            path: The file path to write to.
            val: The value to write.
            what: A description of the write operation.
            verify: Whether to verify the write operation after execution.
            retries: Number of verification retries.
            sleep: Sleep duration between retries.
            su: If 'True', write as superuser (root).
        """

        if not self._enable_cache:
            raise Error("Transactions support requires caching to be enabled")

        if path not in self._transaction_buffer:
            self._transaction_buffer[path] = {}

        _LOG.debug("Adding for transaction: path='%s', val='%s', what='%s', verify='%s', "
                   "retries='%d', sleep='%s'", path, str(val), what, verify, retries, sleep)

        tinfo = self._transaction_buffer[path]

        if "what" in tinfo and tinfo["what"] != what:
            raise Error(f"BUG: Inconsistent description for file '{path}':\n"
                        f"  old: {tinfo['what']}, new: {what}.")

        if "verify" in tinfo and tinfo["verify"] != verify:
            raise Error(f"BUG: Inconsistent verification flag value for file '{path}':\n"
                        f"  old: {tinfo['verify']}, new: {verify}.")

        if "retries" in tinfo and tinfo["retries"] != retries:
            raise Error(f"BUG: Inconsistent verification re-tries count for file '{path}':\n"
                        f"  old: {tinfo['retries']}, new: {retries}.")

        if "sleep" in tinfo and tinfo["sleep"] != sleep:
            raise Error(f"BUG: Inconsistent verification sleep value for file '{path}':\n"
                        f"  old: {tinfo['sleep']}, new: {sleep}.")

        if "su" in tinfo and tinfo["su"] != su:
            raise Error(f"BUG: Inconsistent 'su' flag value for file '{path}':\n"
                        f"  old: {tinfo['su']}, new: {su}.")

        tinfo["val"] = val
        tinfo["what"] = what
        tinfo["verify"] = verify
        tinfo["retries"] = retries
        tinfo["sleep"] = sleep
        tinfo["su"] = su

    def start_transaction(self) -> None:
        """
        Begin a new transaction for sysfs file writes.

        When a transaction is active, all writes to sysfs files are cached and only written to the
        filesystem upon calling 'commit_transaction()' or 'flush_transaction()'. This reduces I/O
        operations by buffering writes and merging multiple writes to the same file into a single
        operation.
        """

        if self._read_only:
            raise Error("Cannot start a transaction in read-only mode")

        if not self._enable_cache:
            _LOG.debug("Transactions support requires caching to be enabled")
            return

        if self._in_transaction:
            raise Error("Cannot start a transaction, it has already started")

        self._in_transaction = True

    def _use_batch_io(self, su: bool) -> bool:
        """
        Check whether to write multiple files with batch I/O.

        Args:
            su: Whether the files are written with superuser privileges.

        Returns:
            'True' to write the files with batch I/O, 'False' to write each file directly.
        """

        if self._batch_io:
            return True

        # One sudo invocation for all files is faster than one per file.
        return su and not self._pman.is_superuser() and self._pman.has_passwdless_sudo()

    def _write(self, path: Path, val: str, what: str, su: bool = False):
        """
        Write a value to a sysfs file at the specified path.

        Args:
            path: Path to the sysfs file to write to.
            val: Value to write to the file.
            what: Optional description of what is being written, used for logging and error
                  messages.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to write to the sysfs file.
            ErrorNotSupported: The file is not found.
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
            ErrorIO: Opening or writing the sysfs file failed for another reason.
        """

        _LOG.debug("Writing value '%s' to%s sysfs file '%s'%s",
                   val, "" if not what else f" {what}", path, self._pman.hostmsg)

        what = "" if not what else f" {what}"
        val_str = str(val)
        if len(val_str) > 24:
            val_str = f"{val_str[:23]}...snip..."

        fobj: IO[str] | None = None
        try:
            fobj = self._pman.open(path, "r+", su=su)
            # The written data may reach the kernel only when the file is closed, so errors from
            # closing the file are write errors too.
            with fobj:
                fobj.write(val)
        except ErrorNotFound as err:
            msg = f"Failed to write value '{val_str}' to{what} sysfs file '{path}'" \
                  f"{self._pman.hostmsg}"
            raise err.wrap_as(ErrorNotSupported, msg, path=path) from err
        except ErrorPermissionDenied as err:
            raise err.wrap(f"No permissions to write value '{val_str}' to{what} sysfs file "
                           f"'{path}'{self._pman.hostmsg}", path=path) from err
        except ErrorNoSpace as err:
            raise err.wrap(f"Failed to write value '{val_str}' to{what} sysfs file '{path}'"
                           f"{self._pman.hostmsg}", path=path) from err
        except Error as err:
            # pylint: disable-next=unidiomatic-typecheck
            if fobj is None and type(err) is not Error:
                # A specific error from opening the file is about reaching the file, such as a
                # lost connection or a sudo failure, not about the file itself, so keep its type.
                raise err.copy(path=path) from err
            msg = f"Failed to write value '{val_str}' to{what} sysfs file '{path}'" \
                  f"{self._pman.hostmsg}"
            raise err.wrap_as(ErrorIO, msg, path=path) from err

    def _verify(self,
                path: Path,
                val: str,
                what: str = "",
                retries: int = 0,
                sleep: float = 0) -> str:
        """
        Verify that the specified sysfs file contains the expected value.

        If the value does not match, retry the verification up to 'retries' times, sleeping for
        'sleep' seconds between attempts. Remove any cached value before each read.

        Args:
            path: Path to the sysfs file to verify.
            val: Expected value to verify in the file.
            what: Optional description of what is being verified (used in error messages).
            retries: Number of times to retry verification if the value does not match.
            sleep: Number of seconds to sleep between retries.

        Returns:
            The value read from the sysfs file if verification succeeds.

        Raises:
            ErrorPermissionDenied: No permissions to read the sysfs file.
            ErrorNotSupported: The sysfs file does not exist.
            ErrorIO: Reading the sysfs file failed.
            ErrorVerifyFailed: The value in the file does not match 'val' after all retries.
        """

        while True:
            # Read CPU frequency back and verify that it was set correctly.
            self.cache_remove(path)
            new_val = self.read(path, what=what)
            _LOG.debug("Verifying %s value '%s' in sysfs file '%s'%s: Read back '%s'",
                       what, val, path, self._pman.hostmsg, new_val)
            if val == new_val:
                return new_val

            retries -= 1
            if retries < 0:
                break

            time.sleep(sleep)

        what = "" if not what else f" {what}"
        val_str = str(val)
        if len(val_str) > 24:
            val_str = f"{val_str[:23]}...snip..."
        raise ErrorVerifyFailed(f"Failed to write value '{val_str}' to{what} sysfs file "
                                f"'{path}'{self._pman.hostmsg}:\n  Wrote '{val}', but read "
                                f"'{new_val}' back", expected=val, actual=new_val, path=path)

    def _write_paths_vals_batch_helper(self,
                                       batch_info: dict[Path, _TransactionItemTypedDict],
                                       winfo: str,
                                       su: bool = False) -> None:
        """
        Write multiple paths and values using batch I/O.

        Args:
            batch_info: The batch write information dictionary, same format as the transaction
                        buffer.
            winfo: The formatted write information string for the Python script.
            su: If 'True', run the script as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to write to a sysfs file.
            ErrorNotSupported: A sysfs file to write does not exist.
            ErrorIO: Writing or reading back a sysfs file failed.
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
            ErrorVerifyFailed: Verification of any write operation fails.
        """

        python_path = self._pman.get_python_path()

        _LOG.debug("Batch: Write: %d sysfs files with verification%s",
                   len(batch_info), self._pman.hostmsg)

        script = f"""
import errno
import time
winfo = {{{winfo}}}
for path, (val, verify, retries, sleep) in winfo.items():
    try:
        with open(path, "r+") as fobj:
            fobj.write(val)
    except PermissionError as err:
        print("ERROR: Permission: Path: %s: Error: %s" % (path, err))
        raise SystemExit(0)
    except FileNotFoundError as err:
        print("ERROR: NotFound: Path: %s: Error: %s" % (path, err))
        raise SystemExit(0)
    except Exception as err:
        kind = "NoSpace" if getattr(err, "errno", None) == errno.ENOSPC else "Write"
        print("ERROR: %s: Path: %s: Error: %s" % (kind, path, err))
        raise SystemExit(0)

    if not verify:
        continue

    while True:
        try:
            with open(path, "r") as fobj:
                new_val = fobj.read().strip()
        except PermissionError as err:
            print("ERROR: Permission: Path: %s: Error: %s" % (path, err))
            raise SystemExit(0)
        except Exception as err:
            print("ERROR: Read: Path: %s: Error: %s" % (path, err))
            raise SystemExit(0)

        if val == new_val:
            break

        retries -= 1
        if retries < 0:
            print("ERROR: Verify: Path: %s: Expected: %s: Got: %s" % (path, val, new_val))
            raise SystemExit(0)

        time.sleep(sleep)
"""
        cmd = f"{python_path} -c {shlex.quote(script)}"

        try:
            stdout, stderr = self._pman.run_verify(cmd, su=su)
        except Error as err:
            raise err.wrap(f"Failed to write sysfs files{self._pman.hostmsg}") from err

        if stderr:
            # Nothing is expected on stderr, if there is any output, treat it as an error.
            raise Error(f"Failed to write sysfs files{self._pman.hostmsg}:\n"
                        f"Unexpected output on stderr:\n{stderr}")

        if not stdout:
            # All files flushed and verified successfully.
            return

        generic_errmsg = f"Failed to write sysfs files{self._pman.hostmsg}:\n{stdout}"

        if not stdout.startswith("ERROR: "):
            raise Error(generic_errmsg)

        # Only one line of output is expected, if there are multiple lines, something is wrong with
        # the output format.
        stdout_lines = stdout.splitlines()
        if len(stdout_lines) != 1:
            raise Error(generic_errmsg)

        stdout = stdout_lines[0].strip()

        mobj = re.match(r"ERROR: Permission: Path: ([^:]+): Error: (.+)", stdout)
        if mobj:
            path = Path(mobj.group(1))
            if path not in batch_info:
                raise Error(f"Unexpected path '{path}' in the error message:\n{stdout}")
            val_info = batch_info[path]
            val = val_info["val"]
            what = val_info["what"]
            what = "" if not what else f" {what}"
            raise ErrorPermissionDenied(f"No permissions to access{what} sysfs file '{path}'"
                                        f"{self._pman.hostmsg}:\n{stdout}", path=path)

        mobj = re.match(r"ERROR: (NotFound|NoSpace|Write|Read): Path: ([^:]+): Error: (.+)",
                        stdout)
        if mobj:
            error_type = mobj.group(1)
            path = Path(mobj.group(2))
            if path not in batch_info:
                raise Error(f"Unexpected path '{path}' in the error message:\n{stdout}")
            val_info = batch_info[path]
            val = val_info["val"]
            what = val_info["what"]
            what = "" if not what else f" {what}"
            if error_type == "NotFound":
                raise ErrorNotSupported(f"Failed to write value '{val}' to{what} sysfs file "
                                        f"'{path}'{self._pman.hostmsg}:\n{stdout}", path=path)
            if error_type == "NoSpace":
                raise ErrorNoSpace(f"Failed to write value '{val}' to{what} sysfs file '{path}'"
                                   f"{self._pman.hostmsg}:\n{stdout}", path=path)
            if error_type == "Write":
                raise ErrorIO(f"Failed to write value '{val}' to{what} sysfs file '{path}'"
                              f"{self._pman.hostmsg}:\n{stdout}", path=path)
            raise ErrorIO(f"Failed to read back value from{what} sysfs file '{path}'"
                          f"{self._pman.hostmsg}:\n{stdout}", path=path)

        regex = re.compile(r"ERROR: Verify: Path: ([^:]+): Expected: ([^:]+): Got: (.+)")
        mobj = regex.match(stdout)
        if not mobj:
            raise Error(generic_errmsg)

        _path = mobj.group(1)
        if _path not in batch_info:
            raise Error(f"Unexpected path '{_path}' in the error message:\n{stdout}")

        path = Path(_path)
        val_info = batch_info[path]
        val = val_info["val"]
        what = val_info["what"]
        what = "" if not what else f" {what}"
        expected_val = mobj.group(2)
        actual_val = mobj.group(3)
        raise ErrorVerifyFailed(f"Failed to write value '{val}' to{what} sysfs file "
                                f"'{path}'{self._pman.hostmsg}:\n  Wrote '{expected_val}', "
                                f"but read '{actual_val}' back",
                                expected=expected_val, actual=actual_val, path=path)

    def _write_paths_vals_batch(self, batch_info: dict[Path, _TransactionItemTypedDict]):
        """
        Write multiple paths and values using batch I/O.

        The input argument is the batch write information dictionary in the same format as the
        transaction buffer.

        Args:
            batch_info: The batch write information dictionary.

        Raises:
            ErrorPermissionDenied: No permissions to write to a sysfs file.
            ErrorNotSupported: A sysfs file to write does not exist.
            ErrorIO: Writing or reading back a sysfs file failed.
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
            ErrorVerifyFailed: Verification of any write operation fails.
        """

        # Format a dictionary of write operations as a string for the Python script: winfo, which
        # stands for "write information". Writes are batched by 'su' value: a change in 'su' flushes
        # the current batch, because 'su=True' writes are executed via sudo, and mixing them with
        # 'su=False' writes in a single batch would lead to performing non-privileged writes via
        # sudo, which is not desirable.
        winfo = ""
        current_su: bool | None = None

        for path, val_info in batch_info.items():
            val = val_info["val"]
            verify = val_info["verify"]
            retries = val_info["retries"]
            sleep = val_info["sleep"]
            su = val_info["su"]

            # Use 'repr()' ('!r') to embed the path and the value as Python string literals, so
            # that quotes and backslashes in them do not break the script.
            winfo_line = f"{str(path)!r}: ({val!r}, {verify}, {retries}, {sleep})"

            if len(winfo_line) > _MAX_PATHS_LEN:
                raise Error(f"Write line '{winfo_line}' is too long for batch writing (length "
                            f"{len(winfo_line)}: It exceeds the limit of {_MAX_PATHS_LEN} "
                            f"characters)")

            if current_su is None:
                current_su = su

            if len(winfo) + len(winfo_line) < _MAX_PATHS_LEN and su == current_su:
                winfo += f"{winfo_line},\n"
                continue

            # Either the batch is full, or there is a change in 'su' value. Flush the current batch
            # and start a new one.
            self._write_paths_vals_batch_helper(batch_info, winfo, su=current_su)
            current_su = su
            winfo = f"{winfo_line},\n"

        if winfo:
            if typing.TYPE_CHECKING:
                assert current_su is not None
            self._write_paths_vals_batch_helper(batch_info, winfo, su=current_su)

    def flush_transaction(self) -> None:
        """
        Flush the transaction buffer and write all buffered data to sysfs files.

        Raises:
            ErrorPermissionDenied: No permissions to write to a sysfs file.
            ErrorNotSupported: A sysfs file does not exist.
            ErrorIO: Writing or reading back a sysfs file failed.
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
            ErrorVerifyFailed: Verification of a write operation failed.
        """

        if not self._enable_cache:
            return
        if not self._in_transaction:
            return

        if self._transaction_buffer:
            _LOG.debug("Flushing SysfsIO transaction buffer")

        for path in self._transaction_buffer:
            self.cache_remove(path)

        su_operations_present = any(item["su"] for item in self._transaction_buffer.values())
        use_batch = self._use_batch_io(su_operations_present)
        if use_batch:
            self._write_paths_vals_batch(self._transaction_buffer)
        else:
            for path, val_info in self._transaction_buffer.items():
                val = val_info["val"]
                su = val_info["su"]

                self._write(path, val, val_info["what"], su=su)

                if val_info["verify"]:
                    what = val_info["what"]
                    retries = val_info["retries"]
                    sleep = val_info["sleep"]
                    self._verify(path, val, what, retries=retries, sleep=sleep)

        for path, val_info in self._transaction_buffer.items():
            self.cache_add(path, val_info["val"])

        self._transaction_buffer.clear()

    def commit_transaction(self):
        """
        Commit the current transaction by writing all buffered data to the sysfs files and closing
        the transaction, even if writing fails. On failure, discard the buffered data.

        This operation does not provide atomicity. It is intended as an optimization to reduce the
        number of sysfs I/O operations.

        Raises:
            Error: No transaction is in progress.
            ErrorPermissionDenied: No permissions to write to a sysfs file.
            ErrorNotSupported: A sysfs file does not exist.
            ErrorIO: Writing or reading back a sysfs file failed.
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
            ErrorVerifyFailed: Verification of a write operation failed.
        """

        if not self._in_transaction:
            raise Error("Cannot commit a transaction, it did not start")

        try:
            self.flush_transaction()
        finally:
            self._transaction_buffer.clear()
            self._in_transaction = False

        _LOG.debug("Transaction in SysfsIO has been committed")

    def read(self,
             path: Path,
             what: str = "",
             val_if_not_found: str | None = None,
             su: bool = False) -> str:
        """
        Read the contents of a sysfs file at the specified path.

        Args:
            path: Path to the sysfs file to read.
            what: Optional short description of what is being read, included in exception messages.
            val_if_not_found: Value to return if the file is not found instead of raising an
                              exception.
            su: If 'True', read as superuser (root).

        Returns:
            The contents of the file as a string.

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorIO: An I/O error occurred while reading the file (includes path information).
        """

        if path in self._cache:
            _LOG.debug("Cached: Read: Sysfs file '%s'%s", path, self._pman.hostmsg)
            return self._cache[path]

        if _LOG.getEffectiveLevel() == Logging.DEBUG:
            if isinstance(self._pman, LocalProcessManager.LocalProcessManager):
                msg_prefix = "Local"
            elif self._pman.is_emulated:
                msg_prefix = "Emulation"
            else:
                msg_prefix = "Remote"
            _LOG.debug("%s: Read: Sysfs file '%s'%s", msg_prefix, path, self._pman.hostmsg)

        what = "" if not what else f" {what}"

        fobj: IO[str] | None = None
        try:
            fobj = self._pman.open(path, "r", su=su)
            with fobj:
                val = fobj.read().strip()
        except ErrorNotFound as err:
            if val_if_not_found is not None:
                return val_if_not_found
            msg = f"Failed to read{what} from '{path}'{self._pman.hostmsg}"
            raise err.wrap_as(ErrorNotSupported, msg, path=path) from err
        except ErrorPermissionDenied as err:
            raise err.wrap(f"No permissions to read{what} from '{path}'"
                           f"{self._pman.hostmsg}", path=path) from err
        except Error as err:
            # pylint: disable-next=unidiomatic-typecheck
            if fobj is None and type(err) is not Error:
                # A specific error from opening the file is about reaching the file, such as a
                # lost connection or a sudo failure, not about the file itself, so keep its type.
                raise err.copy(path=path) from err
            msg = f"Failed to read{what} from '{path}'{self._pman.hostmsg}"
            raise err.wrap_as(ErrorIO, msg, path=path) from err

        return self.cache_add(path, val)

    def read_int(self,
                 path: Path,
                 what: str = "",
                 val_if_not_found: str | None = None,
                 su: bool = False) -> int:
        """
        Read a sysfs file and return its contents as an integer.

        Args:
            path: Path to the sysfs file to read.
            what: Optional short description of what is being read, included in exception messages.
            val_if_not_found: Value to return if the file is not found instead of raising an
                              exception.
            su: If 'True', read as superuser (root).

        Returns:
            The integer value read from the file.

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorBadFormat: The file contents cannot be parsed as an integer.
            ErrorIO: An I/O error occurred while reading the file (includes path information).
        """

        val = self.read(path, what=what, val_if_not_found=val_if_not_found, su=su)

        try:
            return Trivial.str_to_int(val, what=what)
        except Error as err:
            what = "" if not what else f" {what}"
            msg = f"Bad contents of{what} sysfs file '{path}'{self._pman.hostmsg}"
            raise err.wrap_as(ErrorBadFormat, msg, path=path) from err

    def _read_paths_batch_helper(self,
                                 paths: Sequence[Path],
                                 what: str = "",
                                 val_if_not_found: str | None = None,
                                 su: bool = False) -> Generator[tuple[Path, str], None, None]:
        """
        Read the specified list of paths in a single batch I/O operation. The arguments are
        the same as for 'read_paths()'.

        Yields:
            Tuples of (path, value) for each successfully read path.
        """

        _file_not_found_val = "pepc_file_not_found"
        python_path = self._pman.get_python_path()

        read_paths = [path for path in paths if path not in self._cache]

        if read_paths:
            if _LOG.getEffectiveLevel() == Logging.DEBUG:
                paths_range = Trivial.rangify(list(range(len(read_paths))))
                _LOG.debug("Batch: Read: %d sysfs files (indices %s)%s",
                           len(read_paths), paths_range, self._pman.hostmsg)

            # Use 'repr()' to embed the paths as Python string literals, so that quotes and
            # backslashes in them do not break the script.
            paths_str = ",\n".join(repr(str(path)) for path in read_paths)

            script = f"""
paths = [{paths_str}]
for path in paths:
    try:
        with open(path, "r") as fobj:
            val = fobj.read().strip()
    except FileNotFoundError:
        val = "{_file_not_found_val}"
    except PermissionError as err:
        print("ERROR: Permission: Path: %s: Error: %s" % (path, err))
        raise SystemExit(0)
    except Exception as err:
        print("ERROR: General: Read: Path: %s: Error: %s" % (path, err))
        raise SystemExit(0)
    print(val)
"""
            cmd = f"{python_path} -c {shlex.quote(script)}"

            try:
                stdout, stderr = self._pman.run_verify(cmd, join=False, su=su)
            except Error as err:
                raise err.wrap(f"Failed to read sysfs files{self._pman.hostmsg}") from err

            if stderr:
                stderr_str = "".join(stderr)
                raise Error(f"Unexpected output on stderr while reading sysfs files"
                            f"{self._pman.hostmsg}:\n{stderr_str}")

            if len(stdout) > len(read_paths):
                raise Error(f"BUG: Unexpected number of lines from the batch read command:\n"
                            f"- Expected: {len(read_paths)}\n"
                            f"- Actual: {len(stdout)}")

            read_results = {}
            for path, val in zip(read_paths, stdout):
                val = val.strip()
                if val == _file_not_found_val:
                    if val_if_not_found is not None:
                        read_results[path] = val_if_not_found
                    else:
                        what = "" if not what else f" {what}"
                        raise ErrorNotSupported(f"Failed to read{what} from '{path}'"
                                                f"{self._pman.hostmsg}", path=path)
                elif val.startswith("ERROR: "):
                    what_str = "" if not what else f" {what}"
                    generic_errmsg = (f"Failed to read{what_str} from '{path}'"
                                      f"{self._pman.hostmsg}:\n  {val}")
                    regex = re.compile(r"ERROR: (Permission|Read): Path: ([^:]+): Error: (.+)")
                    mobj = regex.match(val)
                    if not mobj:
                        raise ErrorIO(generic_errmsg, path=path)
                    if mobj.group(1) == "Permission":
                        raise ErrorPermissionDenied(f"No permissions to read{what_str} from "
                                                    f"'{path}'{self._pman.hostmsg}:\n  {val}",
                                                    path=path)
                    raise ErrorIO(generic_errmsg, path=path)
                else:
                    self.cache_add(path, val)
                    read_results[path] = val
        else:
            read_results = {}

        # Yield all paths in order, from read_results or cache.
        for path in paths:
            if path in read_results:
                yield path, read_results[path]
            else:
                yield path, self._cache[path]

    def _read_paths_batch(self,
                          paths: Iterable[Path],
                          what: str = "",
                          val_if_not_found: str | None = None,
                          su: bool = False) -> Generator[tuple[Path, str], None, None]:
        """
        Implement 'read_paths()' with batch I/O. The arguments are the same as for
        'read_paths()'.

        Instead of opening each sysfs file individually, read multiple files in a single operation
        by running a Python script that reads all the specified files and prints their contents.

        Yields:
            Tuples of (path, value) for each successfully read path.
        """

        _LOG.debug("Reading multiple sysfs files with batch I/O")

        read_paths: list[Path] = []
        read_paths_len = 0

        for path in paths:
            if path in self._cache:
                read_paths.append(path)
                continue

            path_len = len(str(path))
            if path_len > _MAX_PATHS_LEN:
                raise Error(f"Path '{path}' is too long for batch reading (length {path_len}: "
                            f"It exceeds the limit of {_MAX_PATHS_LEN} characters)")

            if read_paths_len + path_len < _MAX_PATHS_LEN:
                read_paths_len += path_len
                read_paths.append(path)
                continue

            yield from self._read_paths_batch_helper(read_paths, what=what,
                                                     val_if_not_found=val_if_not_found, su=su)

            read_paths = [path]
            read_paths_len = path_len

        if read_paths:
            yield from self._read_paths_batch_helper(read_paths, what=what,
                                                     val_if_not_found=val_if_not_found, su=su)

    def _read_paths(self,
                    paths: Iterable[Path],
                    what: str = "",
                    val_if_not_found: str | None = None,
                    su: bool = False) -> Generator[tuple[Path, str], None, None]:
        """
        Implement 'read_paths()' without batch I/O. The arguments are the same as for
        'read_paths()'.

        Yields:
            Tuples of (path, value) for each successfully read path.
        """

        for path in paths:
            val = self.read(path, what=what, val_if_not_found=val_if_not_found, su=su)
            yield path, val

    def read_paths(self,
                   paths: Iterable[Path],
                   what: str = "",
                   val_if_not_found: str | None = None,
                   su: bool = False) -> Generator[tuple[Path, str], None, None]:
        """
        Read multiple sysfs files and yield their paths and contents.

        Args:
            paths: Paths to the sysfs files to read.
            what: Optional short description of what is being read, included in exception messages.
            val_if_not_found: Value to return for missing files instead of raising an exception.
            su: If 'True', read as superuser (root).

        Yields:
            Tuples of (path, value) for each file read.

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorIO: An I/O error occurred while reading files (includes path information).

        Notes:
            - The order of yielded results matches the order of input paths.
        """

        use_sudo = not self._pman.is_superuser() and self._pman.has_passwdless_sudo()
        use_batch = self._batch_io or (su and use_sudo)

        if use_batch:
            yield from self._read_paths_batch(paths, what=what,
                                              val_if_not_found=val_if_not_found, su=su)
        else:
            yield from self._read_paths(paths, what=what, val_if_not_found=val_if_not_found,
                                        su=su)

    def read_paths_int(self,
                       paths: Iterable[Path],
                       what: str = "",
                       val_if_not_found: str | None = None,
                       su: bool = False) -> Generator[tuple[Path, int], None, None]:
        """
        Read multiple sysfs files and yield their paths and contents as integers.

        Args:
            paths: Paths to the sysfs files to read.
            what: Optional short description of what is being read, included in exception messages.
            val_if_not_found: Value to return for missing files instead of raising an exception.
            su: If 'True', read as superuser (root).

        Yields:
            Tuples of (path, value) for each file read, where value is an integer.

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorBadFormat: The file contents cannot be parsed as an integer.
            ErrorIO: An I/O error occurred while reading files (includes path information).

        Notes:
            - The order of yielded results matches the order of input paths.
        """

        for path, val in self.read_paths(paths, what=what, val_if_not_found=val_if_not_found,
                                         su=su):
            try:
                intval = Trivial.str_to_int(val, what=what)
            except Error as err:
                what = "" if not what else f" {what}"
                raise err.wrap_as(ErrorBadFormat, f"Bad contents of{what} sysfs file '{path}'"
                                                  f"{self._pman.hostmsg}", path=path) from err
            yield path, intval

    def write(self, path: Path, val: str, what: str = "", su: bool = False):
        """
        Write a value to a sysfs file and update the cache.

        If a transaction is in progress, the write operation is queued for the transaction,
        otherwise, the value is written immediately.

        Args:
            path: Path to the sysfs file to write to.
            val: Value to write to the file.
            what: Optional short description of what is being written, included in exception
                  messages.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorIO: An I/O error occurred while writing to the file (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
                          Outside a transaction on remote hosts, 'ErrorIO' instead, unless 'su'
                          is 'True' and the user is not the superuser. See the module docstring.
        """

        if self._read_only:
            raise Error("Cannot write in read-only mode")

        self.cache_remove(path)
        if self._in_transaction:
            self._add_for_transaction(path, val, what, su=su)
        else:
            self._write(path, val, what, su=su)
        self.cache_add(path, val)

    def write_int(self, path: Path, val: str | int, what: str = "", su: bool = False):
        """
        Write an integer value to a sysfs file.

        Args:
            path: Path to the sysfs file to write to.
            val: Value to write to the file.
            what: Optional short description of what is being written, included in exception
                  messages.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorIO: An I/O error occurred while writing to the file (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
                          Outside a transaction on remote hosts, 'ErrorIO' instead, unless 'su'
                          is 'True' and the user is not the superuser. See the module docstring.
        """

        int_val = Trivial.str_to_int(val, what=what)
        self.write(path, str(int_val), what=what, su=su)

    def write_verify(self,
                     path: Path,
                     val: str,
                     what: str = "",
                     retries: int = 0,
                     sleep: float = 0,
                     su: bool = False):
        """
        Write a value to a sysfs file and verify that the kernel accepted it.

        Write the specified value to the sysfs file, then read it back to ensure it matches what
        was written. If the verification fails, retry the operation.

        Args:
            path: Path to the sysfs file to write to.
            val: Value to write to the file.
            what: Optional short description of what is being written, included in exception
                  messages.
            retries: Number of times to retry verification if it fails.
            sleep: Number of seconds to sleep between verification retries.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The file does not exist.
            ErrorVerifyFailed: The value read from the file does not match the value written
                               (includes path information).
            ErrorIO: An I/O error occurred while writing to the file (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
                          Outside a transaction on remote hosts, 'ErrorIO' instead, unless 'su'
                          is 'True' and the user is not the superuser. See the module docstring.
        """

        if self._read_only:
            raise Error("Cannot write in read-only mode")

        self.cache_remove(path)

        # In case of an ongoing transaction, skip the verification, it'll be done at the end of the
        # transaction.
        if self._in_transaction:
            self._add_for_transaction(path, val, what, verify=True, retries=retries, sleep=sleep,
                                      su=su)
        else:
            self._write(path, val, what, su=su)
            self._verify(path, val, what, retries, sleep)

        self.cache_add(path, val)

    @staticmethod
    def _verify_error_vals_to_int(err: ErrorVerifyFailed):
        """
        Convert the expected and actual values of a verification error to integers.

        Args:
            err: The verification error object. Its values that are not integer strings stay
                 unchanged.
        """

        for key in ("expected", "actual"):
            val = err.attrs.get(key)
            if val is not None and Trivial.is_int(str(val)):
                err.attrs[key] = int(str(val))

    def write_verify_int(self,
                         path: Path,
                         val: str | int,
                         what: str = "",
                         retries: int = 0,
                         sleep: float = 0,
                         su: bool = False):
        """
        Same as 'write_verify()', but write an integer value 'val'.

        Args:
            path: Path to the sysfs file to write to.
            val: Integer value to write (can be provided as string or int).
            what: Optional description of what is being written (used in error messages).
            retries: Number of times to retry verification if the value does not match.
            sleep: Number of seconds to sleep between retries.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: The sysfs file does not support the requested value.
            ErrorVerifyFailed: Verification failed after all retries (includes path information).
            ErrorIO: An I/O error occurred while writing to the file (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
                          Outside a transaction on remote hosts, 'ErrorIO' instead, unless 'su'
                          is 'True' and the user is not the superuser. See the module docstring.
        """

        intval = Trivial.str_to_int(val, what=what)
        try:
            self.write_verify(path, str(intval), what=what, retries=retries, sleep=sleep, su=su)
        except ErrorVerifyFailed as err:
            self._verify_error_vals_to_int(err)
            raise

    def _write_paths_batch_helper(self,
                                  paths: Sequence[Path],
                                  val: str,
                                  what: str = "",
                                  su: bool = False) -> None:
        """
        Write a value to multiple sysfs files using batch I/O.

        Args:
            paths: List of file paths to write to.
            val: The value to write to the files.
            what: Optional short description of what is being written, included in exception
                  messages.
            su: If 'True', run the script as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access a sysfs file.
            ErrorNotSupported: A sysfs file does not exist.
            ErrorIO: Writing a sysfs file failed.
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
        """

        python_path = self._pman.get_python_path()

        _LOG.debug("Batch: Write: Value '%s' to %d sysfs files%s",
                   val, len(paths), self._pman.hostmsg)

        # Use 'repr()' ('!r') to embed the paths and the value as Python string literals, so that
        # quotes and backslashes in them do not break the script.
        paths_str = ",\n".join(repr(str(path)) for path in paths)
        script = f"""
import errno
paths = [{paths_str}]
for path in paths:
    try:
        with open(path, "r+") as fobj:
            fobj.write({val!r})
    except PermissionError as err:
        print("ERROR: Permission: Path: %s: Error: %s" % (path, err))
        break
    except FileNotFoundError as err:
        print("ERROR: NotFound: Path: %s: Error: %s" % (path, err))
        break
    except Exception as err:
        kind = "NoSpace" if getattr(err, "errno", None) == errno.ENOSPC else "Write"
        print("ERROR: %s: Path: %s: Error: %s" % (kind, path, err))
        break
"""
        cmd = f"{python_path} -c {shlex.quote(script)}"

        try:
            stdout, stderr = self._pman.run_verify(cmd, su=su)
        except Error as err:
            what = "" if not what else f" {what}"
            raise err.wrap(f"Failed to write to{what} sysfs file(s){self._pman.hostmsg}") from err

        if stderr:
            # Nothing is expected on stderr, if there is any output, treat it as an error.
            what = "" if not what else f" {what}"
            raise Error(f"Failed to write to{what} sysfs file(s){self._pman.hostmsg}:\nUnexpected "
                        f"output on stderr:\n{stderr}")

        if not stdout:
            # All files written successfully.
            return

        generic_errmsg = f"Failed to flush transaction for sysfs files{self._pman.hostmsg}:\n" \
                         f"{stdout}"

        if not stdout.startswith("ERROR: "):
            raise Error(generic_errmsg)

        # Only one line of output is expected, if there are multiple lines, something is wrong with
        # the output format.
        stdout_lines = stdout.splitlines()
        if len(stdout_lines) != 1:
            raise Error(generic_errmsg)
        stdout = stdout_lines[0].strip()

        regex = re.compile(r"ERROR: (Permission|NotFound|NoSpace|Write): Path: ([^:]+): "
                           r"Error: (.+)")
        mobj = regex.match(stdout)
        if not mobj:
            raise Error(generic_errmsg)

        errtype = mobj.group(1)
        path = Path(mobj.group(2))
        if path not in paths:
            raise Error(f"Unexpected path '{path}' in the error message:\n{stdout}")

        what = "" if not what else f" {what}"
        if errtype == "Permission":
            raise ErrorPermissionDenied(f"No permissions to access{what} sysfs file '{path}'"
                                        f"{self._pman.hostmsg}:\n{stdout}", path=path)
        if errtype == "NotFound":
            raise ErrorNotSupported(f"Failed to write value '{val}' to{what} sysfs file '{path}'"
                                    f"{self._pman.hostmsg}:\n{stdout}", path=path)
        if errtype == "NoSpace":
            raise ErrorNoSpace(f"Failed to write value '{val}' to{what} sysfs file '{path}'"
                               f"{self._pman.hostmsg}:\n{stdout}", path=path)
        raise ErrorIO(f"Failed to write value '{val}' to{what} sysfs file '{path}'"
                      f"{self._pman.hostmsg}:\n{stdout}", path=path)

    def _write_paths_batch(self,
                           paths: Iterable[Path],
                           val: str,
                           what: str = "",
                           su: bool = False):
        """
        Implement 'write_paths()' with batch I/O. The arguments are the same as for
        'write_paths()'.

        Instead of opening each sysfs file individually, write to multiple files in a single
        operation by running a Python script.
        """

        _LOG.debug("Writing to multiple sysfs files with batch I/O")

        write_paths: list[Path] = []
        paths_len = 0

        for path in paths:
            path_len = len(str(path))
            if path_len > _MAX_PATHS_LEN:
                raise Error(f"Path '{path}' is too long for batch writing (length {path_len}: "
                            f"It exceeds the limit of {_MAX_PATHS_LEN} characters)")

            if paths_len + path_len < _MAX_PATHS_LEN:
                write_paths.append(path)
                paths_len += path_len
                continue

            self._write_paths_batch_helper(write_paths, val, what=what, su=su)
            write_paths = [path]
            paths_len = path_len

        self._write_paths_batch_helper(write_paths, val, what=what, su=su)

    def write_paths(self, paths: Iterable[Path], val: str, what: str = "", su: bool = False):
        """
        Write a value to multiple sysfs files and update the cache.

        If a transaction is in progress, the write operations are queued for the transaction,
        otherwise, the value is written immediately.

        Args:
            paths: Paths to the sysfs files to write to.
            val: The value to write to the files.
            what: Optional short description of what is being written, included in exception
                  messages.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: Any file does not exist.
            ErrorIO: An I/O error occurred while writing to files (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
        """

        if self._read_only:
            raise Error("Cannot write in read-only mode")

        paths_list = list(paths)

        for path in paths_list:
            self.cache_remove(path)

        use_batch = self._use_batch_io(su)

        if self._in_transaction:
            for path in paths_list:
                self._add_for_transaction(path, val, what, su=su)
        elif use_batch:
            self._write_paths_batch(paths_list, val, what=what, su=su)
        else:
            for path in paths_list:
                self._write(path, val, what, su=su)

        for path in paths_list:
            self.cache_add(path, val)

    def write_paths_int(self,
                        paths: Iterable[Path],
                        val: str | int,
                        what: str = "",
                        su: bool = False):
        """
        Write an integer value to multiple sysfs files.

        If a transaction is in progress, the write operations are queued for the transaction,
        otherwise, the value is written immediately.

        Args:
            paths: Paths to the sysfs files to write to.
            val: The integer value to write to the files.
            what: Optional short description of what is being written, included in exception
                  messages.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorNotSupported: Any file does not exist.
            ErrorIO: An I/O error occurred while writing to files (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
        """

        intval = Trivial.str_to_int(val, what=what)
        self.write_paths(paths, str(intval), what=what, su=su)

    def write_paths_verify(self,
                           paths: Iterable[Path],
                           val: str,
                           what: str = "",
                           retries: int = 0,
                           sleep: float = 0,
                           su: bool = False):
        """
        Write a value to multiple sysfs files and verify that the kernel accepted it.

        Write the specified value to the sysfs files, then read them back to ensure they match what
        was written. If the verification fails, retry the operation.

        If a transaction is in progress, the write operations are queued for the transaction,
        otherwise, the value is written immediately.

        Args:
            paths: Paths to the sysfs files to write to.
            val: The value to write to the files.
            what: Optional short description of what is being written, included in exception
                  messages.
            retries: Number of times to retry verification if it fails.
            sleep: Number of seconds to sleep between verification retries.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorVerifyFailed: Verification of a write operation failed (includes path information).
            ErrorIO: An I/O error occurred while writing to files (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
        """

        if self._read_only:
            raise Error("Cannot write in read-only mode")

        paths_list = list(paths)

        if self._in_transaction:
            for path in paths_list:
                self.cache_remove(path)
                self._add_for_transaction(path, val, what, verify=True, retries=retries,
                                          sleep=sleep, su=su)
                self.cache_add(path, val)
        else:
            for path in paths_list:
                self.cache_remove(path)

            if self._use_batch_io(su):
                # Prepare the batch buffer.
                batch_info: dict[Path, _TransactionItemTypedDict] = {}
                for path in paths_list:
                    batch_info[path] = {
                        "val": val,
                        "what": what,
                        "verify": True,
                        "retries": retries,
                        "sleep": sleep,
                        "su": su
                    }
                self._write_paths_vals_batch(batch_info)
            else:
                for path in paths_list:
                    self._write(path, val, what, su=su)
                    self._verify(path, val, what, retries, sleep)

            for path in paths_list:
                self.cache_add(path, val)

    def write_paths_verify_int(self,
                               paths: Iterable[Path],
                               val: str | int,
                               what: str = "",
                               retries: int = 0,
                               sleep: float = 0,
                               su: bool = False):
        """
        Write an integer value to multiple sysfs files and verify that the kernel accepted it.

        Write the specified integer value to the sysfs files, then read them back to ensure they
        match what was written. If the verification fails, retry the operation.

        If a transaction is in progress, the write operations are queued for the transaction,
        otherwise, the value is written immediately.

        Args:
            paths: Paths to the sysfs files to write to.
            val: The integer value to write to the files.
            what: Optional short description of what is being written, included in exception
                  messages.
            retries: Number of times to retry verification if it fails.
            sleep: Number of seconds to sleep between verification retries.
            su: If 'True', write as superuser (root).

        Raises:
            ErrorPermissionDenied: No permissions to access the sysfs file.
            ErrorVerifyFailed: Verification of a write operation failed (includes path information).
            ErrorIO: An I/O error occurred while writing to files (includes path information).
            ErrorNoSpace: The kernel or the device has no space for the write ('ENOSPC').
        """

        intval = Trivial.str_to_int(val, what=what)
        try:
            self.write_paths_verify(paths, str(intval), what=what, retries=retries, sleep=sleep,
                                    su=su)
        except ErrorVerifyFailed as err:
            self._verify_error_vals_to_int(err)
            raise
