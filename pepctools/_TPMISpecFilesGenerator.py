# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2025-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
tpmi-spec-files-generator - generate pepc TPMI spec files from Intel proprietary TPMI XML files.

Public functions overview.

    - 'main()': Run the 'tpmi-spec-files-generator' tool.
"""

from __future__ import annotations

import contextlib
import typing
from pathlib import Path

try:
    argcomplete: types.ModuleType | None
    import argcomplete
except ImportError:
    # We can live without argcomplete, we only lose tab completions.
    argcomplete = None

from pepclibs.helperlibs import ArgParse, Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error
from pepctools import _TPMIXMLConvert

if typing.TYPE_CHECKING:
    import argparse
    import types
    from collections.abc import Sequence
    from typing import Final, TypedDict

    class _CmdlineArgsTypedDict(TypedDict, total=False):
        """
        Typed dictionary for command-line arguments dictionary.

        Attributes:
            input_dir: Path to the input directory with TPMI XML files.
            output_dir: Path to the output directory for the generated spec files.
            feature_names: TPMI features to include. If empty, include all features.
            include_intelrsvd: Whether to include TPMI registers marked as "IntelRsvd".
            include_nonos: Whether to include TPMI features that are not supposed to be used by the
                           OS.
        """

        input_dir: Path
        output_dir: Path
        feature_names: Sequence[str]
        include_intelrsvd: bool
        include_nonos: bool

_VERSION: Final = "1.0"
_TOOLNAME: Final = "tpmi-spec-files-generator"

# Note, logger name is the project name, not the tool name.
_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")

_DIR_OPTIONS: Final[tuple[ArgParse.ArgTypedDict, ...]] = (
    {
        "short": "-i",
        "long": "--input-dir",
        "argcomplete": "DirectoriesCompleter",
        "kwargs": {
            "type": Path,
            "help": "Path to the input directory with TPMI XML files.",
        },
    },
    {
        "short": "-o",
        "long": "--output-dir",
        "argcomplete": "DirectoriesCompleter",
        "kwargs": {
            "type": Path,
            "help": "Path to the output directory for the generated pepc TPMI spec files.",
        },
    },
)

def _build_arguments_parser() -> ArgParse.ArgsParser:
    """
    Build and return the command-line arguments parser.

    Returns:
        An initialized command-line arguments parser object.
    """

    text = f"{_TOOLNAME} - Generate pepc TPMI spec files from Intel proprietary TPMI XML files"
    parser = ArgParse.ArgsParser(description=text, prog=_TOOLNAME, ver=_VERSION)

    ArgParse.add_options(parser, _DIR_OPTIONS)

    text = "Comma-separated list of TPMI features to include (all features by default)."
    parser.add_argument("--include-features", type=str, help=text, default="")

    text = """Include TPMI registers marked as "IntelRsvd" (excluded by default)."""
    parser.add_argument("--include-intelrsvd", action="store_true", help=text)

    text = "Include TPMI features that are not supposed to be used by the OS (excluded by default)."
    parser.add_argument("--include-nonos", action="store_true", help=text)

    if argcomplete is not None:
        argcomplete.autocomplete(parser)

    return parser

def _parse_arguments() -> argparse.Namespace:
    """
    Parse the command-line arguments.

    Returns:
        argparse.Namespace: The parsed arguments.
    """

    parser = _build_arguments_parser()
    args = parser.parse_args()

    return args

def _get_cmdline_args(args: argparse.Namespace) -> _CmdlineArgsTypedDict:
    """
    Format command-line arguments into a typed dictionary.

    Args:
        args: Command-line arguments namespace.

    Returns:
        A dictionary containing the parsed command-line arguments.
    """

    cmdl: _CmdlineArgsTypedDict = {}

    input_dir = args.input_dir
    if not input_dir:
        raise Error("Please, specify the input XML directory path using '--input-dir'")
    output_dir = args.output_dir
    if not output_dir:
        raise Error("Please, specify the output directory path using '--output-dir'")

    if typing.TYPE_CHECKING:
        input_dir = typing.cast(Path, input_dir)
        output_dir = typing.cast(Path, output_dir)

    if not input_dir.is_dir():
        raise Error(f"Input XML directory '{input_dir}' does not exist or is not a directory")
    if not output_dir.is_dir():
        output_dir.mkdir(parents=True, exist_ok=True)

    cmdl["input_dir"] = input_dir
    cmdl["output_dir"] = output_dir

    feature_names = Trivial.split_csv_line(getattr(args, "include_features", ""))
    cmdl["feature_names"] = feature_names

    cmdl["include_intelrsvd"] = args.include_intelrsvd
    cmdl["include_nonos"] = args.include_nonos

    return cmdl

def main() -> int:
    """
    Run the 'tpmi-spec-files-generator' tool.

    Returns:
        The program exit code.
    """

    try:
        _LOG.configure(prefix=_TOOLNAME)
        args = _parse_arguments()
        cmdl = _get_cmdline_args(args)

        with contextlib.ExitStack() as stack:
            conv = _TPMIXMLConvert.TPMIXMLConvert(cmdl["input_dir"])
            stack.enter_context(conv)

            conv.convert(feature_names=cmdl["feature_names"],
                         include_intelrsvd=cmdl["include_intelrsvd"],
                         include_nonos=cmdl["include_nonos"])
            conv.generate_spec_files(cmdl["output_dir"])
    except KeyboardInterrupt:
        _LOG.info("\nInterrupted, exiting")
        return 130
    except Error as err:
        _LOG.debug_print_stacktrace()
        _LOG.error(str(err))
        return 1

    return 0
