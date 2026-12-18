# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'SudoFObj', a file object implementing file I/O via sudo shell commands.

The current implementation is primitive and inefficient. Each read or write operation spawns a
separate sudo shell command ('cat' or 'printf'), which involves significant overhead. A more
efficient implementation would run an agent process on the SUT, which could receive commands such as
open, read, and write via stdin and return results via stdout and errors via stderr, avoiding the
per-operation process creation cost.

Public classes overview.

    - 'SudoFObj' - a file object implementing file I/O via sudo shell commands.
"""

from __future__ import annotations

import collections
import shlex
import typing
from typing import AnyStr

from pepclibs.helperlibs import ClassHelpers, Logging, _ProcessManagerFObjBase
from pepclibs.helperlibs.Exceptions import (
    Error,
    ErrorNoSpace,
    ErrorNotFound,
    ErrorPermissionDenied,
)

if typing.TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Final, cast

    from pepclibs.helperlibs._ProcessManagerTypes import ProcessManagerProtocol

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

# The exit code of the file existence check when the file does not exist.
_GONE_EXITCODE: Final = 3

# pylint: disable-next=inherit-non-class
class SudoFObj(_ProcessManagerFObjBase.ProcessManagerFObjBase[AnyStr]):
    """
    A file object providing read, write, and seek operations via sudo shell commands.

    Instead of opening the file directly, each I/O operation runs a shell command with sudo
    privileges via the process manager.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview. Unlike in the base class, there is no underlying file object, and the 'IO' methods
    run sudo shell commands.

    Notes:
        - Binary mode ('b' in 'mode') is supported only for UTF-8 encoded text files. Arbitrary
          binary data (e.g., executables) is not supported, because all I/O goes through a shell,
          which operates on text.
        - File positions count characters, in binary mode too.
        - Iteration reads all the remaining lines with one sudo command and returns them one by
          one. Other I/O methods drop the lines that are not returned yet.
        - A failed sudo command raises 'ErrorPermissionDenied' or 'ErrorNotFound' when its
          standard error says so. It raises 'ErrorNotFound' also when the file no longer exists,
          for example, a '/proc/<pid>' file after the process exits.
    """

    def __init__(self, pman: ProcessManagerProtocol, path: str | Path, mode: str):
        """
        Initialize a class instance.

        Args:
            pman: The process manager to use for running sudo commands.
            path: The path to the file to access.
            mode: The file mode (e.g., "r", "r+", "rb"). Determines whether the file is accessed
                  in text or binary mode.
        """

        # Pass 'None' as the underlying file object, because there is none. The methods of this
        # class run sudo shell commands instead.
        super().__init__(None, str(path), mode, pman.hostmsg)

        self._pman = pman
        self._offset = 0
        self._closed = False
        self._lines: collections.deque[str] = collections.deque()

        _LOG.debug(f"Opening file '{path}' with mode '{mode}' via sudo{self._hostmsg}")

        if "w" in mode:
            # The "w" mode always assumes truncation.
            self._run("open", f"true > {shlex.quote(self._path)}")

    def close(self):
        """Close the file."""

        self._closed = True
        ClassHelpers.close(self, unref_attrs=("_pman",))

    @property
    def closed(self) -> bool:
        """Whether the file is closed."""
        return self._closed

    def _is_gone(self) -> bool:
        """
        Check whether the file no longer exists, using 'test' with sudo.

        Run the check with sudo, because the file may be in a directory that only the superuser
        can list. Treat a dangling symlink as existing, like 'lstat()' does.

        Returns:
            'True' if the file no longer exists, 'False' if it exists or if the check fails.
        """

        # Exit with a code that 'sudo' does not use, because 'sudo' exits with 1 when it fails.
        path_quoted = shlex.quote(self._path)
        cmd = f"test -e {path_quoted} || test -L {path_quoted} || exit {_GONE_EXITCODE}"

        try:
            _, _, exitcode = self._pman.run(cmd, su=True)
        except Error:
            return False
        return exitcode == _GONE_EXITCODE

    def _run(self, method: str, cmd: str) -> str:
        """
        Run a shell command with sudo and raise an error with the file path if the command fails.

        Pick the error class from the standard error of the command. Check whether the file still
        exists if the standard error does not say what is wrong.

        Args:
            method: The name of the method that runs the command, for error messages.
            cmd: The shell command to run.

        Returns:
            The standard output of the command.

        Raises:
            ErrorPermissionDenied: Permission denied to access the file, or no superuser access.
            ErrorNotFound: The file does not exist.
            ErrorNoSpace: No space left, for example on the device of the file.
            ErrorTimeOut: The command did not finish within the process manager default timeout.
        """

        # The error checks below match English messages, so force the C locale.
        stdout, stderr, exitcode = self._pman.run(cmd, env={"LC_ALL": "C"}, su=True)
        if exitcode == 0:
            return stdout

        cmd_msg = self._pman.get_cmd_failure_msg(cmd, stdout, stderr, exitcode)
        msg = f"{self._get_err_prefix(method)}:\n{Error(cmd_msg).indent(2)}"

        # Drop the path from the standard error, so that a path such as '/a/permission denied'
        # does not look like an error message.
        errmsg = stderr.replace(self._path, "").lower()
        if "permission denied" in errmsg or "operation not permitted" in errmsg:
            raise ErrorPermissionDenied(msg)
        if "no space left on device" in errmsg:
            raise ErrorNoSpace(msg)
        if "no such file or directory" in errmsg or self._is_gone():
            raise ErrorNotFound(msg)
        raise Error(msg)

    @staticmethod
    def _format_write_cmd(data: str, path_quoted: str, append: bool = False) -> str:
        """
        Format a shell command that writes data to a file.

        Args:
            data: The data to write.
            path_quoted: The shell-quoted file path.
            append: Append the data to the file instead of overwriting the file.

        Returns:
            The shell command.

        Notes:
            - The 'printf' built-in of some shells, such as 'dash', reports every write error as an
              "I/O error" instead of the actual error, such as "No space left on device". The 'cat'
              tool reports the actual error, so 'cat' writes the data to the file.
        """

        redirect = ">>" if append else ">"
        return f"printf '%s' {shlex.quote(data)} | cat {redirect} {path_quoted}"

    @staticmethod
    def _split_lines(data: str) -> list[str]:
        """
        Split data into lines at newline characters, like 'readline()' does.

        Args:
            data: The data to split.

        Returns:
            The lines, each including its trailing newline, apart from a last line without one.
        """

        lines = data.split("\n")
        result = [line + "\n" for line in lines[:-1]]
        if lines[-1]:
            result.append(lines[-1])
        return result

    def _read_from_pos(self, method: str) -> str:
        """
        Emulate reading from the current file position to the end of the file.

        Read the whole file via 'cat' and drop the data before the current file position. Do not
        move the file position. Drop the lines that iteration buffered, because the returned data
        replaces them.

        Args:
            method: The name of the method that reads, for error messages.

        Returns:
            The data from the current file position to the end of the file.
        """

        self._lines.clear()

        stdout = self._run(method, f"cat {shlex.quote(self._path)}")
        return stdout[self._offset:]

    def _to_mode_type(self, data: str) -> AnyStr:
        """
        Convert data read from the file to the type of the file mode.

        The sudo commands return the file data as a string. Encode it to UTF-8 bytes in binary mode,
        and return it unchanged in text mode.

        Args:
            data: The data read from the file.

        Returns:
            The data as bytes in binary mode, or as a string in text mode.
        """

        result: str | bytes = data
        if "b" in self._mode:
            try:
                result = data.encode("utf-8")
            except UnicodeEncodeError as err:
                raise Error(f"Failed to encode data read from '{self._path}' as UTF-8") from err

        if typing.TYPE_CHECKING:
            return cast(AnyStr, result)
        return result

    def read(self, size: int = -1) -> AnyStr:
        """
        Read data from the file via sudo.

        Read the entire file via 'cat', then return the portion starting at the current file
        position, optionally limited to 'size' bytes or characters.

        Args:
            size: Maximum number of bytes or characters to read. If negative, read until the end of
                  the file.

        Returns:
            The data read from the file. Return bytes in binary mode, or a string in text mode.
        """

        _LOG.debug(f"Reading from file '{self._path}' with size {size} and mode '{self._mode}' "
                   f"via sudo{self._hostmsg}")

        data = self._read_from_pos("read")
        if size >= 0:
            data = data[:size]

        self._offset += len(data)
        return self._to_mode_type(data)

    def readline(self, size: int = -1) -> AnyStr:
        """
        Read and return one line from the current file position via sudo.

        Args:
            size: Maximum number of bytes or characters to read. If negative, read until the end of
                  the line.

        Returns:
            The line, including the trailing newline if there is one. Return bytes in binary mode,
            or a string in text mode.
        """

        data = self._read_from_pos("readline")

        line, newline, _ = data.partition("\n")
        line += newline
        if size >= 0:
            line = line[:size]

        self._offset += len(line)
        return self._to_mode_type(line)

    def readlines(self, hint: int = -1) -> list[AnyStr]:
        """
        Read and return the lines from the current file position via sudo.

        Args:
            hint: Stop after the lines read so far have 'hint' bytes or characters in total. If zero
                  or negative, read until the end of the file.

        Returns:
            A list of lines. Return a list of 'bytes' objects in binary mode, or a list of strings
            in text mode.
        """

        data = self._read_from_pos("readlines")

        lines: list[AnyStr] = []
        total = 0
        for line in self._split_lines(data):
            lines.append(self._to_mode_type(line))
            total += len(line)
            if 0 < hint <= total:
                break

        self._offset += total
        return lines

    def __iter__(self) -> Iterator[AnyStr]:
        """Return an iterator over the lines of the file, starting at the current file position."""

        data = self._read_from_pos("__iter__")
        self._lines.extend(self._split_lines(data))
        return self

    def __next__(self) -> AnyStr:
        """Return the next line, raising 'StopIteration' at the end of the file."""

        if self._lines:
            line = self._lines.popleft()
            self._offset += len(line)
            return self._to_mode_type(line)

        next_line = self.readline()
        if not next_line:
            raise StopIteration
        return next_line

    def write(self, data: AnyStr) -> int:
        """
        Write data to the file via sudo.

        Args:
            data: The data to write. Must be a string in text mode or bytes in binary mode.

        Returns:
            The number of characters or bytes written.
        """

        self._lines.clear()

        _LOG.debug(f"Writing to file '{self._path}' with mode '{self._mode}' via sudo"
                   f"{self._hostmsg}. Data length: {len(data)}")

        path_quoted = shlex.quote(self._path)

        if isinstance(data, bytes):
            try:
                str_data = data.decode("utf-8")
            except UnicodeDecodeError as err:
                raise Error(f"Failed to decode data to write to '{self._path}' as UTF-8") from err
        else:
            str_data = data

        write_len = len(str_data)

        if "a" in self._mode:
            # Append mode: always write after the end of the file.
            cmd = self._format_write_cmd(str_data, path_quoted, append=True)
        elif self._path.startswith("/sys"):
            # Sysfs files are not seekable and always expect writes from the beginning.
            cmd = self._format_write_cmd(str_data, path_quoted)
        else:
            # All other modes: write at the current offset.
            #
            # Read the current content, insert the new data at the current offset, and write the
            # full modified content back. Do not read existing files that are not regular files,
            # such as devices: they are not seekable, and some never end, such as '/dev/zero'.
            read_cmd = f"if [ -e {path_quoted} ] && [ ! -f {path_quoted} ]; then :; " \
                       f"else cat {path_quoted}; fi"
            stdout = self._run("write", read_cmd)
            end = self._offset + write_len
            file_content = stdout[:self._offset] + str_data + stdout[end:]
            cmd = self._format_write_cmd(file_content, path_quoted)

        self._run("write", cmd)
        self._offset += write_len
        return len(data)

    def flush(self):
        """Do nothing, because every 'write()' call writes the data to the file right away."""

    def truncate(self, size: int | None = None) -> int:
        """
        Truncate the file to at most 'size' characters or bytes via sudo.

        Read the full file content and write back only the first 'size' characters. If 'size' is
        None, truncate at the current file position. The file position is not changed.

        Args:
            size: The new file length. If None, use the current file position.

        Returns:
            The new file size.

        Notes:
            - Extending the file size is not supported.
        """

        self._lines.clear()

        if size is None:
            size = self._offset

        _LOG.debug(f"Truncating file '{self._path}' to size {size} with mode '{self._mode}' via "
                   f"sudo{self._hostmsg}")

        path_quoted = shlex.quote(self._path)

        if self._path.startswith("/sys"):
            raise Error(f"Truncating sysfs files is not supported, file '{self._path}'"
                        f"{self._hostmsg}")

        stdout = self._run("truncate", f"cat {path_quoted}")

        if size > len(stdout):
            raise Error(f"Extending file size is not supported: Requested size {size}, current "
                        f"file size {len(stdout)}, file '{self._path}'{self._hostmsg}")

        if size == len(stdout):
            return size

        new_content = stdout[:size]
        cmd = self._format_write_cmd(new_content, path_quoted)
        self._run("truncate", cmd)

        return size

    def seek(self, offset: int, whence: int = 0) -> int:
        """
        Move the file position to the given offset.

        Args:
            offset: The new file position, interpreted according to 'whence'.
            whence: How to interpret 'offset': 0 for absolute positioning (SEEK_SET), 1 for
                    relative to the current position (SEEK_CUR). SEEK_END (2) is not supported.

        Returns:
            The new file position.
        """

        self._lines.clear()

        if whence == 0:
            self._offset = offset
        elif whence == 1:
            self._offset += offset
        else:
            raise NotImplementedError(f"'whence={whence}' is not supported")

        _LOG.debug(f"Seeking to offset {self._offset} in file '{self._path}' with mode "
                   f"'{self._mode}' via sudo{self._hostmsg}")

        return self._offset

    def tell(self) -> int:
        """Return the current file position."""
        return self._offset

    def readable(self) -> bool:
        """Whether the file is readable."""
        return "r" in self._mode or "+" in self._mode

    def writable(self) -> bool:
        """Whether the file is writable."""
        return any(char in self._mode for char in "wax+")

    def seekable(self) -> bool:
        """Whether the file supports seeking."""
        return True
