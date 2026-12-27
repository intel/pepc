# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2020-2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Helpful classes extending 'argparse.ArgumentParser' class functionality.

Public classes overview.

    - 'ArgsParser': An argument parser with standard options and improved error messages.
    - 'ListCompleter': A tab completer of a comma-separated list of names and optional completer
      results.
    - 'OrderedArg': An argparse action that preserves the order of command-line arguments.

Public functions overview.

    - 'complete_list()': Yield the tab completions of a comma-separated list of names.
    - 'add_options()': Add options from option definition dictionaries to a parser.
    - 'add_ssh_options()': Add the SSH options to a parser.
    - 'format_common_args()': Verify and format the common command-line arguments.
    - 'format_ssh_args()': Verify and format the SSH command-line arguments.

Public types overview.

    - 'ArgTypedDict': An option definition dictionary.
    - 'ArgKwargsTypedDict': The keyword arguments of an option definition dictionary.
    - 'CommonArgsTypedDict': The common command-line arguments.
    - 'SSHArgsTypedDict': The SSH command-line arguments.
    - 'SubParsersType': The type returned by 'add_subparsers()'.

Public constants overview.

    - 'SSH_OPTIONS': The definitions of the SSH options.
"""

from __future__ import annotations

import argparse
import types
import typing
from pathlib import Path

try:
    argcomplete: types.ModuleType | None
    import argcomplete
except ImportError:
    # We can live without argcomplete, we only lose tab completions.
    argcomplete = None

from pepclibs.helperlibs import DamerauLevenshtein, Trivial
from pepclibs.helperlibs.Exceptions import Error

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Sequence
    from typing import Any, Final, TypedDict

    # The class type returned by the 'add_subparsers()' method of the arguments classes. Even though
    # the class is private, it is documented and will unlikely to change.
    SubParsersType = argparse._SubParsersAction # pylint: disable=protected-access

    class ArgKwargsTypedDict(TypedDict, total=False):
        """
        The type of the "kwargs" sub-dictionary of the 'ArgDictType' dictionary type. It defines the
        supported keyword arguments that are ultimately passed to the 'argparse.add_argument()'
        method.

        Attributes:
            dest: The 'argparse' attribute name where the command line argument will be stored.
            default: The default value for the argument.
            nargs: The number of command line arguments that should be consumed.
            metavar: The name of the argument in the help text.
            action: The 'argparse' action to use for the argument. For example, 'store_true' or
                    'store_const'.
            type: The function to convert the argument string with, for example 'Path'.
            help: A brief description of the argument.
        """

        dest: str
        default: str | int
        nargs: str | int
        metavar: str
        action: str | type[argparse.Action]
        type: Callable[[str], Any]
        help: str

    class ArgTypedDict(TypedDict, total=False):
        """
        A dictionary type the options definitions dictionary.

        Attributes:
            short: The short option name.
            long: The long option name.
            argcomplete: The tab completer of the option: an 'argcomplete.completers' class
                         name, such as 'FilesCompleter', or a completer object, such as a
                         'ListCompleter' object.
            kwargs: Additional keyword arguments for 'argparse.add_argument()'.
        """

        short: str | None
        long: str
        argcomplete: str | Callable[..., Iterable[str]] | None
        kwargs: ArgKwargsTypedDict

    class CommonArgsTypedDict(TypedDict, total=False):
        """
        The common command-line arguments.

        Attributes:
            quiet: Suppress non-essential output (-q option). False by default.
            force_color: Force colorized output even if the output stream is not a terminal
                        (--force-color option). False by default.
            debug: Enable debugging output (-d option). False by default.
            debug_modules: Comma-separated list modules for which to enable debugging output
                           (--debug-modules option). None by default (enable debugging for all
                           modules).
        """

        quiet: bool
        force_color: bool
        debug: bool
        debug_modules: list[str] | None

    class SSHArgsTypedDict(TypedDict, total=False):
        """
        The SSH-related command-line arguments after they have been processed and validated.

        Attributes:
            hostname: The remote host name or IP address (-H option). Default is "localhost".
            username: The user name for logging into the remote host (-U option). Default is ""
                      (empty string).
            privkey: The path to the private SSH key (-K option). Default is an empty string (no
                     private SSH key).
        """

        hostname: str
        username: str
        privkey: str | Path

SSH_OPTIONS: Final[tuple[ArgTypedDict, ...]] = (
    {
        "short": "-H",
        "long": "--host",
        "argcomplete": None,
        "kwargs": {
            "dest": "hostname",
            "default": "localhost",
            "help": "Host name or IP address of the remote host to run the command on over SSH. "
                    "Defaults to local host."
        },
    },
    {
        "short": "-U",
        "long": "--username",
        "argcomplete": None,
        "kwargs": {
            "dest": "username",
            "default": "",
            "help": "User name for logging into the remote host over SSH. By default, look "
                      "up the user name in SSH configuration files. If not found, use the "
                      "current user name."
        },
    },
    {
        "short": "-K",
        "long": "--priv-key",
        "argcomplete": "FilesCompleter",
        "kwargs": {
            "dest": "privkey",
            "default": "",
            "help": "Path to the private SSH key for logging into the remote host. If not "
                    "specified, keys configured for the host in SSH configuration files "
                    "(e.g. '~/.ssh/config') are used. If no keys are configured there, "
                    "standard key files (e.g. '~/.ssh/id_rsa') and the SSH agent are tried."
        },
    },
)

# Argcomplete does not append a space to a single completion that ends with one of these
# characters.
_CONTINUATION_CHARS: Final = ("=", "/", ":")

def complete_list(prefix: str,
                  names: Iterable[str],
                  completer: Callable[[str], Iterable[str]] | None = None) -> \
                                                                        Generator[str, None, None]:
    """
    Yield the tab completions of a comma-separated list of names.

    Args:
        prefix: The list typed so far, for example 'sw0,s'.
        names: The names to complete.
        completer: An optional function that takes the last, partly typed list element and
                   returns its completions, for example file paths.

    Yields:
        The typed list with the last, partly typed element replaced by a matching name or a
        'completer' result, for example 'sw0,sw1'. Names that the list already has are skipped,
        'completer' results are not, but a 'completer' result equal to an earlier completion is
        dropped. Whitespace around the elements is ignored in the matching and kept in the
        completions. A single match is yielded twice, as is and with a trailing comma, for
        example 'sw0,sw1' and 'sw0,sw1,', unless it ends with '/', '=' or ':', after which
        argcomplete does not append a space.
    """

    head, sep, last = prefix.rpartition(",")
    head += sep
    typed = {name.strip() for name in head.split(",")}

    # A completion must start with the typed list, so keep the whitespace before the last element.
    stripped = last.lstrip()
    space = last[:len(last) - len(stripped)]

    completions: list[str] = []
    for name in names:
        if name.startswith(stripped) and name not in typed:
            completions.append(f"{head}{space}{name}")

    if completer is not None:
        for result in completer(stripped):
            # Argcomplete drops duplicate completions, so a 'completer' result equal to a name
            # must not count as a second match.
            completion = f"{head}{space}{result}"
            if completion not in completions:
                completions.append(completion)

    # Argcomplete appends a space to a single completion, which ends the list. Two completions
    # make the shell insert only their common part, the match, so the user can type a comma to
    # continue the list or a space to end it.
    if len(completions) == 1 and not completions[0].endswith(_CONTINUATION_CHARS):
        completions.append(f"{completions[0]},")

    yield from completions

class ListCompleter:
    """
    A tab completer of a comma-separated list of names and optional completer results, for the
    'argcomplete' key of an option definition dictionary.

    Public methods overview.

    - '__call__()': Yield the tab completions of the typed list.
    """

    def __init__(self, names: Iterable[str], completer: Callable[..., Iterable[str]] | None = None):
        """
        Initialize a class instance.

        Args:
            names: The names to complete.
            completer: An optional 'argcomplete' completer of the last list element, for example
                       an 'argcomplete.completers.FilesCompleter' object.
        """

        self._names = tuple(names)
        self._completer = completer

    def __call__(self, prefix: str, **kwargs: Any) -> Generator[str, None, None]:
        """
        Yield the tab completions of the typed list.

        Args:
            prefix: The list typed so far, for example 'sw0,s'.
            **kwargs: The other arguments that 'argcomplete' passes to completers, passed on to
                      'completer'.

        Yields:
            The same completions as 'complete_list()' yields for the names and the completer.
        """

        if self._completer is None:
            yield from complete_list(prefix, self._names)
            return

        completer = self._completer

        def complete_last(last: str) -> Iterable[str]:
            """Return the 'completer' completions of the last list element."""

            return completer(prefix=last, **kwargs)

        yield from complete_list(prefix, self._names, completer=complete_last)

def add_options(parser: argparse.ArgumentParser | ArgsParser, options: Iterable[ArgTypedDict]):
    """
    Add command-line options to the argument parser.

    Args:
        parser: Argument parser to add options to.
        options: Iterable of option definition dictionaries.
    """

    for opt in options:
        args: tuple[str, ...]

        if opt["short"] is None:
            args = (opt["long"], )
        else:
            args = (opt["short"], opt["long"])

        arg = parser.add_argument(*args, **opt["kwargs"])
        if not opt["argcomplete"] or argcomplete is None:
            continue

        if isinstance(opt["argcomplete"], str):
            completer = getattr(argcomplete.completers, opt["argcomplete"])()
        else:
            completer = opt["argcomplete"]
        setattr(arg, "completer", completer)  # noqa: B010

def add_ssh_options(parser: argparse.ArgumentParser | ArgsParser):
    """
    Add SSH-related command-line options to the argument parser.

    Args:
        parser: Argument parser to add SSH options to.
    """

    add_options(parser, SSH_OPTIONS)

def format_common_args(args: argparse.Namespace) -> CommonArgsTypedDict:
    """
    Verify and format common command-line arguments.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Dictionary containing the common options.
    """

    cmdl: CommonArgsTypedDict = {}

    cmdl["quiet"] = getattr(args, "quiet", False)
    cmdl["debug"] = getattr(args, "debug", False)
    if cmdl["quiet"] and cmdl["debug"]:
        raise Error("The '-q' and '-d' options cannot be used together")

    debug_modules: str | None = getattr(args, "debug_modules", None)
    if debug_modules:
        if cmdl["quiet"]:
            raise Error("The '-q' and '--debug-modules' options cannot be used together")
        if not cmdl["debug"]:
            raise Error("The '--debug-modules' option requires the '-d' option to be used")
        cmdl["debug_modules"] = Trivial.split_csv_line(debug_modules)
    else:
        cmdl["debug_modules"] = None

    cmdl["force_color"] = getattr(args, "force_color", False)
    if cmdl["force_color"]:
        try:
            # pylint: disable-next=unused-import,import-outside-toplevel
            import colorama
        except ImportError as err:
            raise Error("The '--force-color' option requires the 'colorama' python package to be "
                        "installed") from err
    return cmdl

def format_ssh_args(args: argparse.Namespace) -> SSHArgsTypedDict:
    """
    Verify and format SSH-related command-line arguments.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Dictionary containing the SSH-related options.
    """

    hostname: str = getattr(args, "hostname", "localhost")
    username: str = getattr(args, "username", "")
    privkey: str | Path = getattr(args, "privkey", "")

    if hostname == "localhost":
        if username:
            raise Error("The '--username' option requires the '--host' option")
        if privkey:
            raise Error("The '--priv-key' option requires the '--host' option")

    cmdl: SSHArgsTypedDict = {"hostname": hostname,
                              "username": username,
                              "privkey": privkey}
    return cmdl

class OrderedArg(argparse.Action):
    """
    Argparse action that preserves the order of command-line arguments.

    This action stores arguments and their values in the 'oargs' attribute, maintaining the order
    in which they are parsed. Use this when argument order matters.

    Examples:
        parser.add_argument("--foo", action=OrderedArg)
        parser.add_argument("--bar", action=OrderedArg)
        args = parser.parse_args()
        print(args.oargs)  # {'foo': 'foo_value', 'bar': 'bar_value'}
    """

    def __call__(self,
                 parser: argparse.ArgumentParser,
                 namespace: argparse.Namespace,
                 values: str | Sequence[Any] | None,
                 option_string: str | None = None):
        """
        Store the argument in the ordered 'oargs' dictionary.

        Args:
            parser: The argument parser instance.
            namespace: The namespace object where parsed arguments are stored.
            values: The value(s) for the argument.
            option_string: The option string that triggered this action.
        """

        oargs: dict[str, Any]
        if not hasattr(namespace, "oargs"):
            oargs = {}
            namespace.oargs = oargs
        else:
            oargs = namespace.oargs

        oargs[self.dest] = values

        # Also add the standard attribute for compatibility.
        setattr(namespace, self.dest, values)

def _add_parser(subparsers: SubParsersType, *args: Any, **kwargs: Any) -> argparse.ArgumentParser:
    """
    Wrap 'add_parser()' to normalize the 'description' argument.

    Remove all newlines and extra whitespace from the 'description' keyword argument before calling
    the original 'add_parser()' method.

    Args:
        subparsers: Subparsers action object returned by 'add_subparsers()'.
        *args: Positional arguments for the original 'add_parser()' method.
        **kwargs: Keyword arguments for the original 'add_parser()' method.

    Returns:
        ArgumentParser instance created by the original 'add_parser()' method.

    Examples:
        subparsers = parser.add_subparsers()
        descr = "Long description\n   With newlines and white-spaces and possibly tabs."
        subparsers.add_parser("subcommand", help="help", description=descr)

        Without this function, the 'description' would be displayed with newlines and extra spaces.
    """

    if "description" in kwargs:
        kwargs["description"] = " ".join(kwargs["description"].split())

    orig_add_parser = getattr(subparsers, "__orig_add_parser")
    return orig_add_parser(*args, **kwargs)

class ArgsParser(argparse.ArgumentParser):
    """
    Enhanced ArgumentParser with standard options and improved usability.

    Notes:
      - Adds and validates standard options like '-h', '-q', '-d', and '--force-color'.
      - Removes extra whitespace and newlines from 'description' in 'add_parser()'.
      - Overrides 'error()' to suggest '-h' for help and provide typo suggestions.

    Public methods overview.

    The class overrides the following 'argparse.ArgumentParser' methods.

    - 'parse_args()': Parse command-line arguments and configure debug logging.
    - 'add_subparsers()': Create subparsers with normalized description formatting.
    - 'error()': Raise 'Error' with help and typo suggestions, instead of exiting.
    """

    def __init__(self, *args: Any, **kwargs: Any):
        """
        Initialize the parser with standard options. Arguments are the same as in
        'ArgumentParser.__init__()', plus the 'ver' keyword argument.

        The 'ver' argument is the version to print for the '--version' option. Without 'ver', or
        with an empty 'ver', there is no '--version' option. The 'add_help' argument is ignored,
        because the parser always adds its own '-h' option.
        """

        if "ver" in kwargs:
            version = kwargs["ver"]
            del kwargs["ver"]
        else:
            version = None

        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)

        text = "Show this help message and exit."
        self.add_argument("-h", "--help", dest="help", action="help", help=text)

        text = "Be quiet (print only important messages like warnings)."
        self.add_argument("-q", "--quiet", dest="quiet", action="store_true", help=text)

        text = """Force colorized output even if the output stream is not a terminal (adds ANSI
                  escape codes)."""
        self.add_argument("--force-color", action="store_true", help=text)

        text = "Print debugging information."
        self.add_argument("-d", "--debug", dest="debug", action="store_true", help=text)

        text = "Print debugging information only from the specified modules."
        self.add_argument("--debug-modules", action="store", metavar="MODNAME[,MODNAME1,...]",
                          help=text)

        if version:
            text = "Print the version number and exit."
            self.add_argument("--version", action="version", help=text, version=version)

    def parse_args(self, *args: Any, **kwargs: Any) -> argparse.Namespace: # type: ignore[override]
        """
        Parse command-line arguments and configure debug logging. Arguments are the same as in
        'ArgumentParser.parse_args()'.
        """

        _args = super().parse_args(*args, **kwargs)
        format_common_args(_args)
        return _args

    def add_subparsers(self, *args: Any, **kwargs: Any) -> SubParsersType:
        """
        Create subparsers with normalized description formatting. Arguments are the same as in
        'ArgumentParser.add_subparsers()'.

        Returns:
            Subparsers action object.
        """

        subparsers = super().add_subparsers(*args, **kwargs)
        setattr(subparsers, "__orig_add_parser", subparsers.add_parser)
        setattr(subparsers, "add_parser", types.MethodType(_add_parser, subparsers))  # noqa: B010

        return subparsers

    def error(self, message: str):
        """
        Provide improved error messages with helpful suggestions.

        Args:
            message: Original error message from argparse.
        """

        if "invalid choice: " not in message:
            message += "\nUse -h for help."
        else:
            offending, opts = message.split(" (choose from ")
            offending = offending.split("invalid choice: ")[1].strip("'")
            options = [opt.strip(")'") for opt in opts.split(", ")]
            suggestion = DamerauLevenshtein.closest_match(offending, options)
            if suggestion:
                message = f"bad argument '{offending}', use '{self.prog} -h'.\n\nThe most " \
                          f"similar argument is\n  {suggestion}"

        # Raise an error instead of calling the superclass method, because it exits the program.
        raise Error(message)
