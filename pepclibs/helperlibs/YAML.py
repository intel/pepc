# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2025 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Provide YAML file reading and writing capabilities with extended functionality. For the loading,
support "include" statements and pre-rendering.

Public functions overview.

    - 'load()' - load a YAML file, with "include" statements and optional pre-rendering.
    - 'dump()' - dump a dictionary to a YAML file.

Public types overview.

    - 'RenderTypedDict' - the type of the 'render' argument of 'load()'.
"""

from __future__ import annotations

import typing
from pathlib import Path, PosixPath

import yaml

from pepclibs.helperlibs import Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import IO, Any, TypedDict, cast

    class RenderTypedDict(TypedDict):
        """
        A dictionary type for the 'render' argument in the 'load()' function.

        Attributes:
            func: The function to call for rendering the file. It accepts the following arguments.
                    - 'path': The path to the file to render, used for logging, messages, may be
                              resolving some relative paths, but not for reading the contents.
                    - 'fobj': A file object of the file to render, will be used for reading the
                              contents of the file.
                  The function returns a tuple containing the following:
                    - 'path': The path to the rendered file.
                    - 'fobj': An optional file object of the rendered file. If provided, it will be
                              used for reading the contents of the rendered file, and 'path' will
                              not be used for reading the contents (will only be used for logging
                              and resolving relative 'include' paths) If not provided (None value),
                              'path' will be used for reading the contents of the rendered file.
            args: The arguments to pass to the 'func' function.
        """

        func: Callable[[Path, IO[str], Any], tuple[Path, IO[str] | None]]
        args: tuple[Any, ...] | list[Any]

_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc.{__name__}")

def _drop_none(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """
    Create a copy of the input dictionary, excluding keys with 'None' values.

    Args:
        data: The input dictionary to process.

    Returns:
        A new dictionary without keys that had 'None' values.
    """

    copy = {}
    for key, val in data.items():
        if val is None:
            continue
        if isinstance(val, dict):
            copy[key] = _drop_none(val)
        else:
            copy[key] = val

    return copy

def _represent_none(dumper: yaml.Dumper, _) -> yaml.ScalarNode:
    """
    Represent 'None' values as empty strings in YAML output.

    Args:
        dumper: The YAML dumper instance used for serialization.
        _: The value to be represented (ignored in this case).

    Returns:
        A YAML scalar node representing an empty string.
    """

    return dumper.represent_scalar("tag:yaml.org,2002:null", "")

def _represent_posixpath(dumper: yaml.Dumper, value: PosixPath) -> yaml.ScalarNode:
    """
    Represent a 'PosixPath' object as a YAML scalar node.

    Args:
        dumper: The YAML dumper instance used to serialize the object.
        value: The 'PosixPath' object to be converted and represented.

    Returns:
        A YAML scalar node representing the 'PosixPath' object as a string.
    """

    return dumper.represent_scalar("tag:yaml.org,2002:str", str(value))

class _Dumper(yaml.Dumper): # pylint: disable=too-many-ancestors
    """A YAML dumper that writes 'None' as an empty value and 'PosixPath' objects as strings."""

_Dumper.add_representer(type(None), _represent_none)
_Dumper.add_representer(PosixPath, _represent_posixpath)

def dump(data: Mapping[Any, Any],
         path: Path | IO[str],
         float_format: str = "",
         int_format: str = "",
         skip_none: bool = False):
    """
    Dump a dictionary to a YAML file.

    Args:
        data: The dictionary to dump.
        path: The file path or file object to write the YAML data to.
        float_format: The floating-point output format. For example, if set to '%.2f', only two
                      decimal places will be used for floating-point numbers. Use Python 'yaml'
                      module default format if an empty string.
        int_format: The integer output format. For example, if set to '%#x', integers will be
                    written in hexadecimal. Use Python 'yaml' module default format if an empty
                    string.
        skip_none: If True, exclude keys with 'None' values from the output.
    """

    def _represent_float(dumper: yaml.Dumper, data: float) -> yaml.ScalarNode:
        """
        Represent a floating-point number in YAML format using format in 'float_format'.

        Args:
            dumper: The YAML dumper instance used to serialize the data.
            data: The floating-point number to be formatted and represented.

        Returns:
            A YAML scalar node representing the formatted floating-point number.
        """

        _data = float_format % data
        return dumper.represent_scalar("tag:yaml.org,2002:float", _data)

    def _represent_int(dumper: yaml.Dumper, data: int) -> yaml.ScalarNode:
        """
        Represent an integer in YAML format using format in 'int_format'.

        Args:
            dumper: The YAML dumper instance used to serialize the data.
            data: The integer to be formatted and represented.

        Returns:
            A YAML scalar node representing the formatted integer.
        """

        _data = int_format % data
        return dumper.represent_scalar("tag:yaml.org,2002:int", _data)

    if skip_none:
        data = _drop_none(data)

    class _FormatDumper(_Dumper): # pylint: disable=too-many-ancestors
        """A '_Dumper' that writes numbers using the formats of this 'dump()' call."""

    if float_format:
        _FormatDumper.add_representer(float, _represent_float)

    if int_format:
        _FormatDumper.add_representer(int, _represent_int)

    try:
        if isinstance(path, Path):
            with open(path, "w", encoding="utf-8") as fobj:
                yaml.dump(data, fobj, Dumper=_FormatDumper, default_flow_style=False,
                          sort_keys=False)

            _LOG.debug("Wrote YAML file at '%s'", path)
        else:
            yaml.dump(data, path, Dumper=_FormatDumper, default_flow_style=False,
                      sort_keys=False)
            if hasattr(path, "name"):
                _LOG.debug("Wrote YAML file at '%s'", path.name)
    except OSError as err:
        msg = Error(str(err)).indent(2)
        raise Error(f"Failed to write YAML file '{path}':\n{msg}") from err

def _dict_constructor(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    """
    Process a YAML mapping node, reject duplicate keys, rename 'include' keys to ensure
    uniqueness, and apply merge keys ('<<').

    Args:
        loader: The YAML loader instance.
        node: The YAML node representing the mapping.

    Returns:
        A dictionary with modified "include" keys.

    Notes:
        - The value of a merge key is a mapping or a list of mappings. Keys of the mapping take
          precedence over merged keys, and earlier mappings in the list take precedence over
          later ones.
    """

    merged: dict[Any, Any] = {}
    pairs: list[tuple[Any, Any]] = []
    includes = 0
    # Map keys to their line number and the way they are written in the YAML stream.
    seen: dict[Any, tuple[int, str]] = {}

    # The 'node.value' list holds '(key_node, value_node)' pairs. The 'start_mark' attribute of a
    # node is the position in the YAML stream where the node starts, and its 'line' attribute is
    # the 0-based line number.
    for key_node, value_node in node.value:
        line = key_node.start_mark.line + 1

        # The merge key has a tag without a constructor, so handle it before constructing keys.
        if key_node.tag == "tag:yaml.org,2002:merge":
            key: Any = "<<"
        else:
            key = loader.construct_object(key_node)

        # The 'include' key may repeat.
        if key != "include":
            if isinstance(key_node, yaml.ScalarNode):
                text = key_node.value
            else:
                text = str(key)

            # Python treats some different YAML keys as equal, for example '1' and 'true'.
            if key in seen:
                first_line, first_text = seen[key]
                if text == first_text:
                    raise Error(f"Duplicate key '{text}' at line {line}, first defined at line "
                                f"{first_line}")
                raise Error(f"Duplicate key '{text}' at line {line}, equal to key '{first_text}' "
                            f"at line {first_line}")
            seen[key] = (line, text)

        if key_node.tag == "tag:yaml.org,2002:merge":
            # Construct the value fully, because lists are otherwise filled in later.
            value = loader.construct_object(value_node, deep=True)
            sources = value if isinstance(value, list) else [value]
            for source in reversed(sources):
                if not isinstance(source, dict):
                    raise Error(f"Bad merge key value at line {line}: Expected a mapping or a "
                                f"list of mappings")
                merged.update(source)
            continue

        value = loader.construct_object(value_node)

        # Rename 'include' keys to be unique so they don't overwrite each other in the dictionary.
        if key == "include":
            key = f"__include_{includes}"
            includes += 1
        elif str(key).startswith("__include_"):
            raise Error(f"Illegal key '{key}', keys beginning with '__include_' are reserved "
                        f"for internal functions")

        pairs.append((key, value))

    merged.update(pairs)
    return merged

def _path_constructor(_, node: yaml.ScalarNode) -> Path:
    """
    Convert a YAML scalar node with the '!path' tag to a pathlib.Path object.

    Args:
        _: The YAML loader or dumper instance (unused).
        node: The YAML scalar node containing the string to convert.

    Returns:
        A pathlib.Path object representing the path from the node's value.
    """

    return Path(node.value)

class _SafeLoader(yaml.SafeLoader): # pylint: disable=too-many-ancestors
    """
    A safe YAML loader with duplicate key checks, merge keys, "include" keys, and the '!path' tag.
    """

_SafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _dict_constructor)
_SafeLoader.add_constructor("!path", _path_constructor)

def _check_no_include(data: Any, path: Path, keypath: str):
    """
    Raise an error if any mapping in 'data' contains an "include" statement.

    Args:
        data: The loaded YAML data to check.
        path: The path to the YAML file, used for error messages.
        keypath: The '/'-separated keys leading to 'data', used for error messages.
    """

    # YAML anchors and aliases may make a mapping or a list contain itself, so remember the
    # visited ones to avoid infinite recursion.
    visited: set[int] = set()

    def _check(data: Any, keypath: str):
        """
        Check 'data' and everything it contains. Arguments are the same as in
        '_check_no_include()'.
        """

        if not isinstance(data, (dict, list)) or id(data) in visited:
            return
        visited.add(id(data))

        if isinstance(data, dict):
            for key, val in data.items():
                if str(key).startswith("__include_"):
                    raise Error(f"Bad 'include' statement under key '{keypath}' in YAML file "
                                f"'{path}': Only top-level 'include' statements are supported")
                _check(val, f"{keypath}/{key}")
        elif isinstance(data, list):
            for idx, val in enumerate(data):
                _check(val, f"{keypath}/{idx}")

    _check(data, keypath)

def _merge_dicts(dict1: dict[str, Any], dict2: dict[str, Any]):
    """
    Merge two dictionaries recursively.

    Args:
        dict1: The dictionary to merge into.
        dict2: The dictionary to merge from.
    """

    for key2, val2 in dict2.items():
        if isinstance(val2, dict) and key2 in dict1 and isinstance(dict1[key2], dict):
            _merge_dicts(dict1[key2], val2)
        else:
            dict1[key2] = val2

def _load(fobj: IO[str],
          path: Path,
          included: dict[Path, Path | str],
          render: RenderTypedDict | None = None) -> dict[str, Any]:
    """
    Load and parse a YAML file.

    Args:
        fobj: The file object to read the YAML content from.
        path: The path to the YAML file, used for error messages and resolving relative "include"
              paths. Not used for reading the contents.
        included: A dictionary with keys being the paths of the YAML files in the current chain of
                  "include" statements, and values being the paths to the YAML files that included
                  them. This dictionary is used to detect circular dependencies.
        render: Optional dictionary containing a rendering function and its arguments. If provided,
                the rendering function is used to preprocess the file contents before parsing.

    Returns:
        A dictionary representing the loaded YAML content.
    """

    _LOG.debug("Loading YAML file at '%s'", path)

    close_fobj = False

    if render:
        func = render["func"]
        args = render["args"]
        path, rendered_fobj = func(path, fobj, *args)
        if rendered_fobj is None:
            try:
                # pylint: disable=consider-using-with
                fobj = open(path, "r", encoding="utf-8")
            except OSError as err:
                errmsg = Error(str(err)).indent(2)
                raise Error(f"Failed to open rendered YAML file '{path}':\n{errmsg}") from None
            close_fobj = True
        else:
            fobj = rendered_fobj

    try:
        loaded: dict[str, Any] = yaml.load(fobj, Loader=_SafeLoader)
    except (Error, TypeError, ValueError, yaml.YAMLError) as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to parse YAML file {path}:\n{errmsg}") from None
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to read YAML file {path}:\n{errmsg}") from None
    finally:
        if close_fobj:
            fobj.close()

    if not loaded:
        return {}

    result = {}
    incl_values: list[Any] = []

    for key, value in loaded.items():
        # Keep in mind that "include" keys are renamed to "__include_0", "__include_1", etc, because
        # there may be multiple of them in the same file.
        if str(key).startswith("__include_"):
            incl_values.append(value)
        else:
            _check_no_include(value, path, str(key))
            result[key] = value

    # Merge the included files after all the other keys, so that the result does not depend on
    # where the "include" statements are in the file.
    for value in incl_values:
        try:
            incl_path = Path(value)
        except TypeError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Bad 'include' statement in YAML file '{path}':\n{errmsg}") from None

        try:
            if not incl_path.is_absolute():
                incl_path = Trivial.realpath(path.parent / incl_path)
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            raise Error(f"Failed to resolve 'include' path '{incl_path}' in YAML file '{path}':\n"
                        f"{errmsg}") from None

        if incl_path in included:
            raise Error(f"Circular dependency found:\n"
                        f"  * {path} includes {incl_path}\n"
                        f"  * {included[incl_path]} includes {incl_path}")

        included[incl_path] = path
        try:
            incl_fobj = open(incl_path, "r", encoding="utf-8")
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            msg = f"Failed to open included YAML file '{incl_path}':\n{errmsg}"
            if isinstance(err, FileNotFoundError):
                raise ErrorNotFound(msg) from None
            raise Error(msg) from None

        with incl_fobj:
            contents = _load(incl_fobj, incl_path, included, render=render)

        # A file may be included more than once, as long as it does not include itself.
        del included[incl_path]
        _merge_dicts(result, contents)

    return result

def load(path: str | Path,
         fobj: IO[str] | None = None,
         render: RenderTypedDict | None = None) -> dict[str, Any]:
    """
    Load a YAML file. Extend the standard YAML loader by adding support for the 'include'
    statements, which allows YAML files including other YAML files. Optionally, render the file
    using a custom function before loading it as YAML (e.g., the YAML file can be a Jinja2 template,
    which will be pre-rendered before YAML parser reads it).

    If file YAML file A includes file B, the contents of file B will be merged into file A. For
    example, if file A has a key "key1" and file B has a key "key2", the resulting dictionary will
    contain both keys. If file A has a key "key1" and file B has a sub-dictionary with the same key,
    the sub-dictionary will be merged into the "key1" dictionary in file A. If file A has a key
    "key1" and file B has a key "key1", and they are leaf nodes (not dictionaries), then the value
    from file B will override the value in file A. The position of the 'include' statements in
    file A does not matter: the included files are merged after all the other keys of file A, in
    the order of the 'include' statements.

    Args:
        path: The path to the YAML file to load.
        fobj: Optional file object to read the YAML contents from. If provided, the data will be
              read from this object instead of the file at 'path', and 'path' will be used for
              resolving relative "include" paths.
        render: Optional argument for rendering the file before loading it.

    Returns:
        A dictionary representing the contents of the loaded YAML file.

    Raises:
        ErrorNotFound: The YAML file or an included file at any nesting level does not exist.
    """

    path = Path(path)

    try:
        path = Trivial.realpath(path)
    except OSError as err:
        errmsg = Error(str(err)).indent(2)
        raise Error(f"Failed to resolve path '{path}':\n{errmsg}") from None

    included: dict[Path, str | Path] = {path: "the original (top level) YAML file"}
    if not fobj:
        try:
            load_fobj = open(path, "r", encoding="utf-8")
        except OSError as err:
            errmsg = Error(str(err)).indent(2)
            msg = f"Failed to open YAML file '{path}':\n{errmsg}"
            if isinstance(err, FileNotFoundError):
                raise ErrorNotFound(msg) from None
            raise Error(msg) from None

        with load_fobj:
            return _load(load_fobj, path, included, render=render)

    return _load(fobj, path, included, render=render)
