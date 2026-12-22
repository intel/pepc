# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide the helpers and constants that the SSH process manager modules share.

The module relies on the following paramiko internals, which are not public API and may change in
a new paramiko version. Each use is marked with the words "relies on paramiko internals".
    - The 'EOFError' that operations raise on a lost connection before 'Transport.is_active()'
      returns 'False', and its arguments, to detect a lost connection early and to tell it from the
      SFTP end of file status.

Public functions overview.

    - 'is_send_eof()' - check whether an exception is the paramiko send 'EOFError'.

Public constants overview.

    - 'FAKE_EXIT_CODE' - the placeholder exit code in the stderr marker of an interactive shell
                         command.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from typing import Final

# The interactive shell prints a marker with the exit code to stdout and a marker with this
# placeholder to stderr after each command.
FAKE_EXIT_CODE: Final = 69696969

def is_send_eof(err: BaseException) -> bool:
    """
    Check whether an exception is the 'EOFError' that paramiko raises when a send fails on a lost
    SSH connection.

    Args:
        err: The exception to check.

    Returns:
        True if 'err' is that 'EOFError', False otherwise.

    Notes:
        - The code relies on paramiko internals: paramiko raises 'EOFError' without arguments when
          a send fails on a lost connection, and 'EOFError' with the status text for the SFTP end
          of file status. The transport may stay active for a while after the send failed.
    """

    return isinstance(err, EOFError) and not err.args
