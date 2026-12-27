# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Common trivial helpers.

Public functions overview.

1. Users, groups, and processes.
    - 'is_root()': Check if the current process has superuser privileges.
    - 'get_pid()': Return the current process ID.
    - 'get_pgid()': Return the process group ID of a process.
    - 'get_username()': Return the user name for a UID or for the current process.
    - 'get_groupname()': Return the group name for a GID or for the current process.
    - 'get_uid()': Return the user ID for a user name or for the current process.
    - 'get_gid()': Return the group ID for a group name or for the current process.
2. Converting and checking numbers.
    - 'str_to_int()': Convert a string to an integer.
    - 'str_to_float()': Convert a string to a floating point number.
    - 'str_to_num()': Convert a string to an integer or a floating point number.
    - 'str_to_int_in_range()': Convert a string to an integer and validate its range.
    - 'is_int()': Check if a value can be converted to an integer.
    - 'is_float()': Check if a value can be converted to a floating point number.
    - 'is_num()': Check if a value can be converted to an integer or a floating point number.
    - 'validate_value_in_range()': Validate that a value is in a range.
    - 'validate_range()': Validate a range.
3. Collections and comma-separated values.
    - 'is_iterable()': Check if a value is an iterable collection, other than a string.
    - 'list_dedup()': Return a list of unique elements.
    - 'split_csv_line()': Split a comma-separated values line.
    - 'split_csv_line_int()': Split a comma-separated values line of integers.
    - 'parse_int_list()': Same as 'split_csv_line_int()', but also accept non-strings.
    - 'rangify()': Convert a list of numbers into a comma-separated string of ranges.
4. Text.
    - 'natural_sort_key()': Return a sort key for natural sorting of strings with numbers.
    - 'extract_full_lines()': Split text into full lines and the last partial line.
5. Paths.
    - 'realpath()': Resolve all symlinks in a local path, without failing on a symlink loop.
"""

from __future__ import annotations

import grp
import itertools
import os
import pwd
import re
import typing
from pathlib import Path

from pepclibs.helperlibs.Exceptions import Error, ErrorBadFormat, ErrorOutOfRange

if typing.TYPE_CHECKING:
    from collections.abc import Iterable

def is_root() -> bool:
    """
    Check if the current process has superuser (root) privileges.

    Returns:
        True if the current process has superuser privileges, False otherwise.
    """

    try:
        return os.getuid() == 0 or os.geteuid() == 0
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get process UID:\n{errmsg}") from None

def get_pid() -> int:
    """
    Return the current process ID.

    Returns:
        The current process ID.
    """

    try:
        return os.getpid()
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get own PID:\n{errmsg}") from None

def get_pgid(pid: int) -> int:
    """
    Return the group ID of a process with the given PID.

    Args:
        pid: The process ID to return the process group ID for.

    Returns:
        The group ID of the specified process.
    """

    try:
        return os.getpgid(pid)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get process group ID for PID {pid}:\n{errmsg}") from None

def get_username(uid: int = -1) -> str:
    """
    Return the username of the current process or by UID.

    Args:
        uid: The user ID to return the username for. Use the UID of the current process if
             negative.

    Returns:
        The username of the specified UID.
    """

    try:
        if uid < 0:
            uid = os.getuid()
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to detect username of current process:\n{errmsg}") from None

    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get username for UID {uid}:\n{errmsg}") from None

def get_groupname(gid: int = -1) -> str:
    """
    Return the group name for a given group ID (GID) or for the current process.

    Args:
        gid: The group ID to get the group name for. Use the GID of the current process if
             negative.

    Returns:
        The name of the group associated with the specified GID or the GID of the current process.
    """

    try:
        if gid < 0:
            gid = os.getgid()
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get group name of the current process:\n{errmsg}") from None

    try:
        return grp.getgrgid(gid).gr_name
    except KeyError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get group name for GID {gid}:\n{errmsg}") from None

def get_uid(username: str = "") -> int:
    """
    Return the user ID for the specified username or the current process.

    Args:
        username: The username to get the user ID for. If empty, the user ID of the current
                  process is returned.

    Returns:
        The UID associated with the specified username or the current process.
    """

    if not username:
        username = get_username()

    try:
        return pwd.getpwnam(username).pw_uid
    except KeyError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get UID for user '{username}':\n{errmsg}") from None

def get_gid(groupname: str = "") -> int:
    """
    Return the group ID for a specified group name or for the group of the current process.

    Args:
        groupname: The name of the group to return the GID for. If empty, the group of the
                   current process is used.

    Returns:
        The GID corresponding to the specified or current group.
    """

    if not groupname:
        groupname = get_groupname()

    try:
        return grp.getgrnam(groupname).gr_gid
    except KeyError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to get GID for group '{groupname}':\n{errmsg}") from None

def str_to_int(snum: str | int, base: int = 0, what: str = "") -> int:
    """
    Convert a string to an integer value.

    Args:
        snum: The value to convert to 'int'.
        base: Base of 'snum'. Defaults to auto-detect based on the prefix.
        what: A string describing the value to convert, for the possible error message.

    Returns:
        The converted integer value.

    Raises:
        ErrorBadFormat: 'snum' cannot be converted to an integer.
    """

    try:
        num = int(str(snum), base)
    except (ValueError, TypeError):
        if not what:
            what = "value"
        try:
            base = int(str(base))
        except (ValueError, TypeError) as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"BUG: Bad base value {base} when converting bad {what} '{snum}':\n"
                        f"{errmsg}") from err

        if base != 0 and base < 2:
            raise Error(f"BUG: Bad base value {base} when converting bad {what} '{snum}': Must be "
                        f"at least 2, or 0") from None

        if base:
            errmsg = f"a base {base} integer"
        else:
            errmsg = "an integer"
        raise ErrorBadFormat(f"Bad {what} '{snum}': Should be {errmsg}") from None

    return num

def str_to_float(snum: str | float, what: str = "") -> float:
    """
    Convert a string to a floating point number.

    Args:
        snum: The value to convert to 'float'.
        what: A string describing the value to convert, for the possible error message.

    Returns:
        The converted floating point value.

    Raises:
        ErrorBadFormat: 'snum' cannot be converted to a floating point value.
    """

    try:
        return float(str(snum))
    except (ValueError, TypeError):
        if not what:
            what = "value"
        pfx = f"Bad {what} '{snum}'"
        raise ErrorBadFormat(f"{pfx}: Should be a floating point number") from None

def str_to_num(snum: str | int, what: str = "") -> int | float:
    """
    Convert a string to a numeric value, either 'int' or 'float'.

    Args:
        snum: The value to convert to 'int' or 'float'.
        what: A string describing the value to convert, for the possible error message.

    Returns:
        int or float: The converted numeric value.

    Raises:
        ErrorBadFormat: 'snum' cannot be converted to a numeric value.
    """

    try:
        return int(str(snum), 0)
    except (ValueError, TypeError):
        try:
            return float(str(snum))
        except (ValueError, TypeError):
            if not what:
                what = "value"
            pfx = f"Bad {what} '{snum}'"
            raise ErrorBadFormat(f"{pfx}: Should be an integer or floating point number") from None

def is_int(value: str | float, base: int = 0) -> bool:
    """
    Check if 'value' can be converted to 'int' type'.

    Args:
        value: The value to check.
        base: Base of the value. Defaults to auto-detect based on the prefix.

    Returns:
        True if 'value' can be converted to 'int' type, False otherwise.
    """

    try:
        int(str(value), base)
    except (ValueError, TypeError):
        try:
            int(value)
        except (ValueError, TypeError):
            return False
    return True

def is_float(value: str | float) -> bool:
    """
    Check if 'value' can be converted to 'float' type'.

    Args:
        value: The value to check.

    Returns:
        True if 'value' can be converted to 'float' type, False otherwise.
    """

    try:
        float(str(value))
    except (ValueError, TypeError):
        return False
    return True

def is_num(value: str | float) -> bool:
    """
    Check if 'value' can be converted to 'int' or 'float' types.

    Args:
        value: The value to check.

    Returns:
        True if 'value' can be converted to 'int' or 'float' types, False otherwise.
    """

    try:
        int(str(value))
    except (ValueError, TypeError):
        try:
            float(str(value))
        except (ValueError, TypeError):
            return False

    return True

def natural_sort_key(name: str) -> list[int | str]:
    """
    Generate a sort key for natural (human-friendly) sorting of strings with numbers.

    Splits the input string into alternating text and numeric parts. Numeric parts are converted to
    integers for proper comparison.

    Args:
        name: The string to generate a sort key for.

    Returns:
        A list of alternating strings and integers suitable for sorting.

    Examples:
        "state2" -> ["state", 2]
        "state10" -> ["state", 10]
        "row5col7" -> ["row", 5, "col", 7]
        "row52col7" -> ["row", 52, "col", 7]
        "z" -> ["z"]
    """

    parts: list[int | str] = []
    for match in re.finditer(r'(\d+|\D+)', name):
        part = match.group(0)
        parts.append(int(part) if part.isdigit() else part)
    return parts

def validate_value_in_range(value: float, minval: float, maxval: float, what: str = ""):
    """
    Validate that 'value' is in the ['minval', 'maxval'] range.

    Args:
        value: The value to validate.
        minval: The minimum allowed value for 'value'.
        maxval: The maximum allowed value for 'value'.
        what: A string describing the value that is being validated, for the possible error message.

    Raises:
        ErrorOutOfRange: The value is outside the ['minval', 'maxval'] range.
    """

    if value < minval or value > maxval:
        if not what:
            what = "value"
        what = what[:1].upper() + what[1:]
        raise ErrorOutOfRange(f"{what} '{value}' is out of range, should be within "
                              f"[{minval},{maxval}]")

def str_to_int_in_range(snum: str | int,
                        minval: int,
                        maxval: int,
                        base: int = 0,
                        what: str = "") -> int:
    """
    Convert a string to an integer and validate that it is in the ['minval', 'maxval'] range.

    Args:
        snum: The value to convert to 'int'.
        minval: The minimum allowed value.
        maxval: The maximum allowed value.
        base: Base of 'snum'. Defaults to auto-detect based on the prefix.
        what: A string describing the value to convert, for the possible error messages.

    Returns:
        The converted integer value.

    Raises:
        ErrorBadFormat: The value cannot be converted to an integer.
        ErrorOutOfRange: The converted value is outside the ['minval', 'maxval'] range.
    """

    num = str_to_int(snum, base=base, what=what)
    validate_value_in_range(num, minval, maxval, what=what)
    return num

def validate_range(minval: float,
                   maxval: float,
                   min_limit: float | None = None,
                   max_limit: float | None = None,
                   what: str = ""):
    """
    Validate correctness of range ['minval', 'maxval'].

    Args:
        minval: The minimum value (first number in the range).
        maxval: The maximum value (second number in the range).
        min_limit: The minimum allowed value for 'minval'.
        max_limit: The maximum allowed value for 'maxval'.
        what: A string describing the range that is being validated, for the possible error
              messages.
    """

    if not what:
        what = "range"
    pfx = f"Bad {what} '[{minval},{maxval}]'"

    if minval > maxval:
        raise Error(f"{pfx}: Min. value '{minval}' should not be greater than max. value "
                    f"'{maxval}'")

    if min_limit is not None:
        if max_limit is not None:
            assert max_limit >= min_limit
        if minval < min_limit:
            if max_limit is not None:
                raise Error(f"{pfx}: Should be within '[{min_limit},{max_limit}]'")
            raise Error(f"{pfx}: Min. value should be at least {min_limit}")

    if max_limit is not None and maxval > max_limit:
        if min_limit is not None:
            raise Error(f"{pfx}: Should be within '[{min_limit},{max_limit}]'")
        raise Error(f"{pfx}: Max. value should be at most {max_limit}")

def is_iterable(value: str | Iterable) -> bool:
    """
    Check if 'value' is an iterable collection. The 'str' type is not considered to be an iterable
    collection.

    Args:
        value: The value to check.

    Returns:
        True if 'value' is an iterable collection, False otherwise.
    """

    try:
        iter(value)
    except TypeError:
        return False
    return not isinstance(value, str)

def list_dedup(elts: Iterable) -> list:
    """
    Return a list of unique elements in 'elts'.

    Args:
        elts: The list of elements.

    Returns:
        A list of unique elements.
    """

    return list(dict.fromkeys(elts))

def split_csv_line(csv_line: str,
                   sep: str = ",",
                   dedup: bool = False,
                   keep_empty: bool = False,
                   allow_empty: bool = True,
                   allow_blank: bool = True,
                   what: str = "") -> list[str]:
    """
    Split a comma-separated values line and return the list of whitespace-stripped values.

    Args:
        csv_line: The comma-separated line to split.
        sep: The separator character. Defaults to comma.
        dedup: If True, remove duplicated elements from the returned list.
        keep_empty: If True, keep empty and whitespace-only values as empty strings.
        allow_empty: If False, refuse any line without values, such as an empty line, ' ', or ','.
        allow_blank: If False, refuse a non-empty line without values, such as ' ' or ','. Has no
                     effect if 'allow_empty' is False.
        what: A string describing the values in 'csv_line', for the possible error message.

    Returns:
        A list of values.

    Raises:
        ErrorBadFormat: 'csv_line' has no values, and 'allow_empty' or 'allow_blank' refuses it.
    """

    result = []
    for val in csv_line.split(sep):
        val = val.strip()
        if not val and not keep_empty:
            continue
        result.append(val)

    if not result and (not allow_empty or (not allow_blank and csv_line)):
        if not what:
            what = "value"
        raise ErrorBadFormat(f"Bad {what} '{csv_line}': No values")

    if dedup:
        return list_dedup(result)
    return result

def split_csv_line_int(csv_line: str,
                       sep: str = ",",
                       dedup: bool = False,
                       base: int = 0,
                       allow_empty: bool = True,
                       allow_blank: bool = True,
                       what: str = "") -> list[int]:
    """
    Split a comma-separated values line consisting of integers return the list of integer values.

    Args:
        csv_line: The comma-separated line to split.
        sep: The separator character. Defaults to comma.
        dedup: If True, remove duplicated elements from the returned list.
        base: Base of the values in 'csv_line'. Defaults to auto-detect based on the prefix.
        allow_empty: If False, refuse any line without values, such as an empty line, ' ', or ','.
        allow_blank: If False, refuse a non-empty line without values, such as ' ' or ','. Has no
                     effect if 'allow_empty' is False.
        what: A string describing the values in 'csv_line', for the possible error message.

    Returns:
        A list of integer values.

    Raises:
        ErrorBadFormat: 'csv_line' cannot be converted to a list of integers, or it has no values,
                        and 'allow_empty' or 'allow_blank' refuses it.

    Examples:
        Input: csv_line = "0,1-3,7"
        Output: [0, 1, 2, 3, 7].
    """

    vals = split_csv_line(csv_line, sep=sep, allow_empty=allow_empty, allow_blank=allow_blank,
                          what=what)
    if not what:
        what = "value"

    result = []
    for val in vals:
        if "-" not in val:
            result.append(str_to_int(val, base=base, what=what))
            continue

        range_vals = [range_val for range_val in val.split("-") if range_val]
        if len(range_vals) != 2:
            raise ErrorBadFormat(f"Bad {what} '{csv_line}': Error in '{val}': Should be two "
                                 f"integers separated by '-'")

        rvals = [str_to_int(rval, base=base, what=what) for rval in range_vals]
        if rvals[0] > rvals[1]:
            raise ErrorBadFormat(f"Bad {what} '{csv_line}': Error in range '{val}': The first "
                                 f"number should be smaller than the second")

        result += range(rvals[0], rvals[1] + 1)

    if dedup:
        return list_dedup(result)
    return result

def parse_int_list(nums: str | int | Iterable[str | int],
                   sep: str = ",",
                   dedup: bool = False,
                   base: int = 0,
                   allow_empty: bool = True,
                   allow_blank: bool = True,
                   what: str = "") -> list[int]:
    """
    Same as 'split_csv_line_int()', but also accepts non-strings on input.

    Args:
        nums: The numbers to parse.
        sep: The possible separator character. Defaults to comma.
        dedup: If True, remove duplicated elements from the returned list.
        base: Base of the values in 'nums'. Defaults to auto-detect based on the prefix.
        allow_empty: If False, refuse any 'nums' without values, such as [], ' ', or ','.
        allow_blank: If False, refuse non-empty 'nums' without values, such as ' ' or ','. Has no
                     effect if 'allow_empty' is False.
        what: A string describing the values in 'nums', for the possible error message.

    Returns:
        A list of integer values.

    Raises:
        ErrorBadFormat: 'nums' cannot be converted to a list of integers, or it has no values, and
                        'allow_empty' or 'allow_blank' refuses it.

    Examples:
        Input: nums = "0,1-3,7"
        Output: [0, 1, 2, 3, 7].
        Input: nums = ["1", "4-7"]
        Output: [1, 4, 5, 6, 7].
    """

    if isinstance(nums, (int, str)):
        nums = [nums]

    nums = sep.join([str(num) for num in nums])

    return split_csv_line_int(nums, sep=sep, dedup=dedup, base=base, allow_empty=allow_empty,
                              allow_blank=allow_blank, what=what)

def rangify(numbers: Iterable[int | str]) -> str:
    """
    Convert a list of numbers into a comma-separated string of ranges. Consecutive numbers are
    represented as ranges (e.g., "0-2"), while non-consecutive numbers are listed individually.

    Args:
        numbers: List of numbers to convert, as integers or strings.

    Returns:
        A string representing the input numbers as comma-separated ranges.
    """

    try:
        numbers_int = [int(number) for number in numbers]
    except (ValueError, TypeError) as err:
        raise Error(f"Failed to translate numbers to ranges, expected list of numbers, got "
                    f"'{numbers}'") from err

    range_strs = []
    numbers_int = sorted(numbers_int)
    for _, pairs in itertools.groupby(enumerate(numbers_int), lambda x: x[0] - x[1]):
        # The 'pairs' is an iterable of tuples (enumerate value, number). E.g. 'numbers_int'
        # [5,6,7,8,10,11,13] would result in three iterable groups:
        # ((0, 5), (1, 6), (2, 7), (3, 8)), ((4, 10), (5, 11)), and (6, 13).
        nums = [val for _, val in pairs]
        if len(nums) > 2:
            range_strs.append(f"{nums[0]}-{nums[-1]}")
        else:
            for num in nums:
                range_strs.append(str(num))

    return ",".join(range_strs)

def extract_full_lines(text: str, keepends: bool = True) -> tuple[list[str], str]:
    """
    Extract full lines and the last partial line from a piece of text.

    Args:
        text: The input string to process.
        keepends: If True (default), each returned full line includes its line terminator. If
                  False, line terminators are stripped from the returned full lines.

    Returns:
        A tuple containing:
        - A list of full lines extracted from the input string.
        - A string representing the last partial line (no line terminator), or an empty string if
          there is no partial line.
    """

    lines = text.splitlines(keepends=True)
    if not lines or lines[-1].endswith(("\n", "\r")):
        full, partial = lines, ""
    else:
        full, partial = lines[:-1], lines[-1]

    if not keepends:
        full = [line.rstrip("\r\n") for line in full]

    return (full, partial)

def realpath(path: str | Path) -> Path:
    """
    Return the absolute local path with all symlinks resolved.

    Use it instead of 'Path.resolve()', which raises 'RuntimeError' on a symlink loop before
    Python 3.13, so callers that expect 'Error' exceptions would get a 'RuntimeError'.

    Args:
        path: The path to resolve.

    Returns:
        The resolved path. For a symlink loop, the path resolved up to the loop.

    Notes:
        - Do not raise an exception on a symlink loop or a missing path.
    """

    # Switch to 'Path.resolve()' when the minimum Python version is 3.13.
    return Path(os.path.realpath(path))
