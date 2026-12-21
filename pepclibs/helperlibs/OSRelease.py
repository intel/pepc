# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Authors: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
#          Antti Laakso <antti.laakso@intel.com>

"""
Provide a function for reading the OS identification data from the 'os-release' file.

Public functions overview.

    - 'read_os_release()' - read and parse the 'os-release' file.
"""

from __future__ import annotations

import re
import typing
from pathlib import Path

from pepclibs.helperlibs import Logging
from pepclibs.helperlibs.Exceptions import ErrorNotFound

if typing.TYPE_CHECKING:
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def _unquote(value: str, path: Path, pman: ProcessManagerType) -> str:
    """
    Remove the shell quotes and backslash escapes from an 'os-release' value.

    Args:
        value: The value as written in the 'os-release' file, for example '"Fedora Linux"'.
        path: Path to the 'os-release' file.
        pman: The process manager object that defines the host of the 'os-release' file.

    Returns:
        The value without quotes and escapes, for example 'Fedora Linux'. The value as written if
        it is neither one quoted string nor one unquoted word.
    """

    # For example, "A \"b\" \$c" gives: A "b" $c
    # The group captures the text inside the double quotes. Only '$', '"', '\' and '`' are
    # escaped, a backslash before another character is kept.
    match = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', value)
    if match:
        return re.sub(r'\\([$"\\`])', r"\1", match.group(1))

    # For example, 'A \b' gives: A \b
    # The group captures the text inside the single quotes, which have no escapes.
    match = re.fullmatch(r"'([^']*)'", value)
    if match:
        return match.group(1)

    # For example, fedora gives: fedora
    # A backslash escapes any character, for example, a\;b gives: a;b
    if re.fullmatch(r"(?:[^\s\"'\\]|\\.)*", value):
        return re.sub(r"\\(.)", r"\1", value)

    _LOG.warning("Unexpected value in '%s'%s:\n%s\nExpected one quoted string or one unquoted "
                 "word, using the value as written.", path, pman.hostmsg, value)
    return value

def read_os_release(pman: ProcessManagerType, sysroot: str | Path = "/") -> dict[str, str]:
    """
    Read and parse the 'os-release' file, and return its contents as a dictionary.

    Args:
        pman: The process manager object that defines the host to read the 'os-release' file on.
        sysroot: The system root directory to look for the 'os-release' file in.

    Returns:
        The 'os-release' keys and values, for example '{"ID": "fedora", "VERSION_ID": "44"}'.

    Raises:
        ErrorNotFound: No 'os-release' file exists.
    """

    # The '/etc/os-release' file takes precedence. Use only its data if it exists, and fall back
    # to '/usr/lib/os-release' only if it does not exist.
    path_strs = ("/etc/os-release", "/usr/lib/os-release")
    paths = [Path(sysroot) / path.lstrip("/") for path in path_strs]

    for path in paths:
        try:
            fobj = pman.open(path, "r")
        except ErrorNotFound:
            continue

        osinfo: dict[str, str] = {}

        with fobj:
            for line in fobj:
                line = line.strip()
                if not line:
                    continue
                if line.startswith("#"):
                    continue

                split_line = line.split("=", 1)
                if len(split_line) != 2:
                    _LOG.warning("Unexpected line in '%s'%s:\n%s\nExpected lines have "
                                 "'key=value' format.", path, pman.hostmsg, line)
                    continue

                osinfo[split_line[0]] = _unquote(split_line[1], path, pman)

        return osinfo

    files = "\n".join([str(path) for path in paths])
    raise ErrorNotFound(f"Cannot discover OS information{pman.hostmsg}, none of these files "
                        f"exist:\n{files}")
