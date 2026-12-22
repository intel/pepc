# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
A dummy 'paramiko' module for systems where 'paramiko' is not available. This allows the tools to
function correctly on the local host, where 'paramiko' is not required.

Provide dummy implementations of the classes and methods used by the project. All dummy versions
raise an exception if called.

Public classes overview.

    Each class is a dummy version of the 'paramiko' class with the same name.

    - 'SSHClient', 'SSHConfig', 'SFTPClient' - the SSH client, configuration, and SFTP client.
    - 'SFTPFile' - the SFTP file object.
    - 'MissingHostKeyPolicy', 'AutoAddPolicy' - the host key policies.
    - 'AuthenticationException', 'ChannelException', 'ConfigParseError' - the exceptions.
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from typing import IO, Any

class AuthenticationException(Exception):
    """A dummy version of 'paramiko.AuthenticationException'."""

class ChannelException(Exception):
    """A dummy version of 'paramiko.ChannelException'."""

    text = ""

class ConfigParseError(Exception):
    """A dummy version of 'paramiko.ConfigParseError'."""

class SFTPClient:
    """A dummy version of 'paramiko.SFTPClient'."""

    def __init__(self, _: Any):
        """A dummy version of 'paramiko.SFTPClient.__init__()'."""
        raise NotImplementedError("paramiko is not available")

    def file(self, path: str, mode: str) -> IO:
        """A dummy version of 'paramiko.SFTPClient.file()'."""
        raise NotImplementedError("paramiko is not available")

    def lstat(self, path: str) -> Any:
        """A dummy version of 'paramiko.SFTPClient.lstat()'."""
        raise NotImplementedError("paramiko is not available")

class SFTPFile:
    """A dummy version of 'paramiko.SFTPFile'."""

class MissingHostKeyPolicy:
    """A dummy version of 'paramiko.MissingHostKeyPolicy'."""

class AutoAddPolicy(MissingHostKeyPolicy):
    """A dummy version of 'paramiko.AutoAddPolicy'."""

    def __init__(self):
        """A dummy version of 'paramiko.AutoAddPolicy.__init__()'."""
        raise NotImplementedError("paramiko is not available")

class SSHConfig:
    """A dummy version of 'paramiko.SSHConfig'."""

    def __init__(self):
        """A dummy version of 'paramiko.SSHConfig.__init__()'."""
        raise NotImplementedError("paramiko is not available")

    def from_path(self, _: str) -> SSHConfig:
        """A dummy version of 'paramiko.SSHConfig.from_path()'."""
        raise NotImplementedError("paramiko is not available")

    def lookup(self, _: str) -> dict:
        """A dummy version of 'paramiko.SSHConfig.lookup()'."""
        raise NotImplementedError("paramiko is not available")

class SSHClient:
    """A dummy version of 'paramiko.SSHClient'."""

    def __init__(self):
        """A dummy version of 'paramiko.SSHClient.__init__()'."""
        raise NotImplementedError("paramiko is not available")

    def close(self):
        """A dummy version of 'paramiko.SSHClient.close()'."""
        raise NotImplementedError("paramiko is not available")

    def set_missing_host_key_policy(self, _: Any):
        """A dummy version of 'paramiko.SSHClient.set_missing_host_key_policy()'."""
        raise NotImplementedError("paramiko is not available")

    def connect(self, **kwargs: Any):
        """A dummy version of 'paramiko.SSHClient.connect()'."""
        raise NotImplementedError("paramiko is not available")

    def get_transport(self):
        """A dummy version of 'paramiko.SSHClient.get_transport()'."""
        raise NotImplementedError("paramiko is not available")
