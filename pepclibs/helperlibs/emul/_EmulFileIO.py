# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide 'EmulFileIO', the file object of an opened emulated file.

Public classes overview.

    - 'EmulFileIO' - an opened emulated file without special behavior.
"""

from __future__ import annotations

from typing import AnyStr

from pepclibs.helperlibs import _ProcessManagerFObjBase


# pylint: disable-next=inherit-non-class
class EmulFileIO(_ProcessManagerFObjBase.ProcessManagerFObjBase[AnyStr]):
    """
    An opened emulated file without special behavior.

    This is the file object that the emulated process manager 'open()' and 'openb()' methods
    return, the counterpart of 'LocalFObj' and 'SSHFObj'. Reads and writes go to the backing file
    of the emulated file. Subclasses add the kernel behavior of special files, for example which
    values a write accepts.

    Refer to '_ProcessManagerFObjBase.ProcessManagerFObjBase' docstring for public methods
    overview.
    """
