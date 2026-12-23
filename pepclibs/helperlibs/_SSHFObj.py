# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'SSHFObj', the file object of a remote file opened via SFTP by 'SSHProcessManager', and
the helpers to recognize a lost SFTP session.

The module relies on the following paramiko internals, which are not public API and may change in
a new paramiko version. Each use is marked with the words "relies on paramiko internals".
    - The 'SFTPFile._read()' method, which the paramiko read methods call and whose 'EOFError'
      they take for the end of file, to report a send failure on reading as a lost connection.

Public classes overview.

    - 'SSHFObj' - a file object of a remote file, opened via SFTP by 'SSHProcessManager'.

Public functions overview.

    - 'is_sftp_lost()' - check whether an SFTP operation failed because the SSH connection or the
                         SFTP session is lost.
    - 'get_sftp_lost_msg()' - return the message about a lost SSH connection or SFTP session.
"""

from __future__ import annotations

import socket
import typing
from typing import AnyStr

try:
    import paramiko
except ImportError:
    from pepclibs.helperlibs import DummyParamiko as paramiko  # type: ignore[no-redef]
from pepclibs.helperlibs import DummyParamiko, _ProcessManagerFObjBase, _SSHCommon
from pepclibs.helperlibs.Exceptions import Error, ErrorConnect, ErrorTimeOut

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from typing import IO, Any

class _SFTPSendFailed(Exception):
    """A send failure on reading an SFTP file object, replacing the send 'EOFError' of paramiko."""

class _SFTPFile(paramiko.SFTPFile): # pyright: ignore[reportGeneralTypeIssues]
    """
    A paramiko SFTP file object that raises '_SFTPSendFailed' when a send fails on reading.

    Notes:
        - The code relies on paramiko internals: the paramiko read methods call '_read()' and take
          any 'EOFError' for the end of file, so they would return short data after a send failure.
    """

    def _read(self, size: int) -> bytes:
        """Read up to 'size' bytes from the remote file."""

        try:
            # pylint: disable-next=no-member
            return super()._read(size)  # type: ignore[misc]
        except EOFError as err:
            if _SSHCommon.is_send_eof(err):
                raise _SFTPSendFailed() from err
            raise

def is_sftp_lost(chan: paramiko.Channel, err: BaseException) -> bool:
    """
    Check whether an SFTP operation failed because the SSH connection or the SFTP session is lost.

    Args:
        chan: The channel of the SFTP session.
        err: The exception the SFTP operation raised.

    Returns:
        True if the SSH connection or the SFTP session is lost, False otherwise. False for
        exceptions that are not failures, such as 'KeyboardInterrupt'.
    """

    if not isinstance(err, Exception):
        return False
    if _SSHCommon.is_send_eof(err) or isinstance(err, _SFTPSendFailed):
        return True
    if chan.closed:
        return True

    transport = chan.get_transport()
    return transport is None or not transport.is_active()

def get_sftp_lost_msg(err: BaseException) -> str:
    """
    Return the message about a lost SSH connection or SFTP session.

    Args:
        err: The exception the SFTP operation raised.

    Returns:
        The message, followed by the message of 'err' if it is not empty.
    """

    msg = "Lost the SSH connection or the SFTP session"
    if str(err):
        msg += f":\n{Error(str(err)).indent(2)}"
    return msg

# pylint: disable-next=inherit-non-class
class SSHFObj(_ProcessManagerFObjBase.ProcessManagerFObjBase[AnyStr]):
    """
    A file object of a remote file, opened via SFTP by 'SSHProcessManager'.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.

    Notes:
        - Every method waits for the remote host at most for the default timeout of the process
          manager, and raises 'ErrorTimeOut' after that.
        - Every method raises 'ErrorConnect' when the SSH connection or the SFTP session is lost.
        - Paramiko SFTP file objects are binary. In text mode, 'read()' decodes and 'write()'
          encodes the data as UTF-8. Paramiko 'readline()' decodes the lines itself.
    """

    def __init__(self,
                 fobj: paramiko.SFTPFile | IO[bytes],
                 path: str,
                 mode: str,
                 hostmsg: str,
                 sftp: paramiko.SFTPClient | DummyParamiko.SFTPClient,
                 chan: paramiko.Channel,
                 get_timeout: Callable[[], float],
                 drop_sftp: Callable[[], None]):
        """
        Initialize a class instance.

        Args:
            fobj: The paramiko SFTP file object to wrap. Its class is replaced with '_SFTPFile'.
            path: Same as in 'ProcessManagerFObjBase.__init__()'.
            mode: Same as in 'ProcessManagerFObjBase.__init__()'.
            hostmsg: Same as in 'ProcessManagerFObjBase.__init__()'.
            sftp: The SFTP session of the file object.
            chan: The channel of the SFTP session of the file.
            get_timeout: A callable returning the timeout for the remote host replies, in seconds.
            drop_sftp: A callable closing the SFTP session of the file.
        """

        # Paramiko creates the SFTP file object, so replace its class to override '_read()'. This
        # relies on paramiko internals, see '_SFTPFile'.
        fobj.__class__ = _SFTPFile

        super().__init__(fobj, path, mode, hostmsg)

        self._sftp = sftp
        self._chan = chan
        self._get_timeout = get_timeout
        self._drop_sftp = drop_sftp

    def _is_gone(self) -> bool:
        """
        Check whether the file no longer exists, using 'lstat()' over the SFTP session.

        Returns:
            'True' if the file no longer exists, 'False' if it exists or if 'lstat()' fails for
            another reason.
        """

        try:
            self._sftp.lstat(self._path)
        except FileNotFoundError:
            return True
        except socket.timeout:
            # The remote host may reply later, and the late reply would break the SFTP session.
            self._drop_sftp()
            return False
        # pylint: disable-next=broad-except
        except Exception:
            return False
        return False

    def _translate_error(self, err: Exception, method: str) -> Error:
        """
        Translate an exception raised by the underlying file object into an 'Error' exception.

        Args:
            err: The exception raised by the underlying file object.
            method: The name of the method that raised the exception.

        Returns:
            An 'ErrorTimeOut' object for a 'socket.timeout', an 'ErrorConnect' object for a lost SSH
            connection or SFTP session, otherwise the same as in the base class.
        """

        if isinstance(err, socket.timeout):
            return ErrorTimeOut(f"{self._get_err_prefix(method)}: No reply within "
                                f"{self._get_timeout():g} seconds")
        if is_sftp_lost(self._chan, err):
            lostmsg = get_sftp_lost_msg(err)
            return ErrorConnect(f"{self._get_err_prefix(method)}: {lostmsg}")
        return super()._translate_error(err, method)

    def _call(self, method: str, func: Callable[..., Any], *args: Any) -> Any:
        """
        Call a method of the underlying file object with a timeout and translate its exceptions.

        Args:
            method: Same as in 'ProcessManagerFObjBase._call()'.
            func: Same as in 'ProcessManagerFObjBase._call()'.
            *args: Same as in 'ProcessManagerFObjBase._call()'.

        Returns:
            The value 'func' returns.

        Raises:
            ErrorTimeOut: The remote host did not reply in time.
            ErrorConnect: The SSH connection or the SFTP session is lost.
        """

        self._chan.settimeout(self._get_timeout())
        try:
            return super()._call(method, func, *args)
        except ErrorTimeOut:
            # The remote host may reply later, and the late reply would break the SFTP session.
            self._drop_sftp()
            raise
        except ErrorConnect:
            # The SFTP session does not work anymore.
            self._drop_sftp()
            raise
        except BaseException as err:
            if not isinstance(err, Exception):
                # A Ctrl-C may stop the request in the middle of an SFTP packet, which breaks the
                # SFTP session.
                self._drop_sftp()
            raise

    def read(self, size: int = -1) -> AnyStr:
        """Read and return up to 'size' bytes, or until the end of the file."""

        data = self._call("read", self._fobj.read, size)
        if "b" in self.mode:
            return data

        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as err:
            msg = Error(str(err)).indent(2)
            errmsg = self._get_err_prefix("read")
            raise Error(f"{errmsg}: Failed to decode data after reading:\n{msg}") from err

    def readlines(self, hint: int = -1) -> list[AnyStr]:
        """Read and return the lines, stop after 'hint' bytes."""

        # Paramiko stops after the first line for a negative hint, and it takes 'None' for no limit.
        sizehint = hint if hint > 0 else None
        return self._call("readlines", self._fobj.readlines, sizehint)

    def write(self, data: AnyStr) -> int:
        """Write 'data' and return the number of bytes or characters written."""

        if "b" not in self.mode:
            if not isinstance(data, str):
                errmsg = self._get_err_prefix("write")
                raise Error(f"{errmsg}: The data to write must be a string, but not "
                            f"{type(data).__name__}")

            try:
                bdata = data.encode("utf-8")
            except UnicodeEncodeError as err:
                msg = Error(str(err)).indent(2)
                errmsg = self._get_err_prefix("write")
                raise Error(f"{errmsg}:\nFailed to encode data before writing:\n{msg}") from err

            self._call("write", self._fobj.write, bdata)
        else:
            self._call("write", self._fobj.write, data)

        # Paramiko 'write()' returns 'None'. It writes all the data or raises an exception.
        return len(data)

    def seek(self, offset: int, whence: int = 0) -> int:
        """Change the file position to 'offset', relative to 'whence', and return the position."""

        # Paramiko 'seek()' returns 'None'.
        self._call("seek", self._fobj.seek, offset, whence)
        return self.tell()

    def truncate(self, size: int | None = None) -> int:
        """Truncate the file to at most 'size' bytes, the current position by default."""

        # Paramiko 'truncate()' requires the size and returns 'None'. With 'None', it silently
        # leaves the file unchanged.
        if size is None:
            size = self.tell()

        # Paramiko 'truncate()' does not flush the buffered data, which could extend the file after
        # truncating it.
        self.flush()
        self._call("truncate", self._fobj.truncate, size)
        return size
