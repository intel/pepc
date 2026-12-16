# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
Implement the 'install-pepc' tool and provide a public 'install_pepc()' API.

The 'install_pepc()' function can be imported by other projects that depend on 'pepc' (e.g.
'stats-collect') to install 'pepc' as part of their own installation flow.

Public functions overview.

    - 'install_pepc()' - install pepc on the target host into a Python virtual environment.
    - 'main()' - run the 'install-pepc' tool.

Public constants overview.

    - 'PEPC_GIT_INSTALL_SRC' - the upstream pepc Git URL and branch.
    - 'PEPC_DEPENDENCIES' - the tools pepc needs to be installed and to operate.
    - 'PEPC_COPY_EXCLUDE' - paths to exclude when copying pepc sources to a remote host.
"""

from __future__ import annotations

import typing
from pathlib import Path

try:
    argcomplete: types.ModuleType | None
    import argcomplete
except ImportError:
    # We can live without argcomplete, we only lose tab completions.
    argcomplete = None

from pepclibs.helperlibs import ArgParse, Logging, ProcessManager, Trivial
from pepclibs.helperlibs.Exceptions import Error
from pepctools import PythonPrjInstaller

if typing.TYPE_CHECKING:
    import argparse
    import types
    from typing import Final

    from pepclibs.helperlibs.ArgParse import SSHArgsTypedDict
    from pepclibs.helperlibs.ProcessManager import ProcessManagerType
    from pepctools.PythonPrjInstaller import SudoAliasStyleType

    class _CmdlineArgsTypedDict(SSHArgsTypedDict, total=False):
        """
        A typed dictionary for command-line arguments of this tool.

        Attributes:
            install_path: The path to install 'pepc' to.
            src_path: The path to install 'pepc' from (a filesystem path or a Git URL).
            no_pkg_install: Do not install missing OS packages.
            no_rcfile: Do not modify the user's shell RC file (e.g. '.bashrc').
            no_sudo_alias: Prevent adding the 'sudo' alias to the shell RC file.
            sudo_alias_style: The style of the 'sudo' alias to add. One of 'refresh' or 'wrap'.
        """

        install_path: Path
        src_path: str
        no_pkg_install: bool
        no_rcfile: bool
        no_sudo_alias: bool
        sudo_alias_style: SudoAliasStyleType

_VERSION: Final = "0.1"
_TOOLNAME: Final = "install-pepc"

# Note, logger name is the project name, not the tool name.
_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")

# The upstream 'pepc' project Git URL and branch.
PEPC_GIT_INSTALL_SRC: Final = "git+https://github.com/intel/pepc.git@release"

# The tools pepc relies on to be installed and to operate.
PEPC_DEPENDENCIES: Final = (
    "pip3",
    "cat",
    "dmesg",
    "id",
    "kill",
    "pkill",
    "uname",
    "modprobe")

# Directories and files to exclude when copying pepc project sources to a remote host.
PEPC_COPY_EXCLUDE: Final = ("/tests", "/docs", "**/*.md", ".*")

def _build_arguments_parser() -> ArgParse.ArgsParser:
    """
    Build and return the command-line arguments parser.

    Returns:
        An initialized command-line arguments parser object.
    """

    text = f"""{_TOOLNAME} - install 'pepc' on the local or a remote host into a Python virtual
               environment."""
    parser = ArgParse.ArgsParser(description=text, prog=_TOOLNAME, ver=_VERSION)
    ArgParse.add_ssh_options(parser)

    text = f"""Installation directory on the target host
               (default: '{PythonPrjInstaller.DEFAULT_INSTALL_PATH}')."""
    parser.add_argument("-p", "--install-path", type=Path, help=text)

    text = f"""Installation source: a local directory path or a Git URL
               (default: '{PEPC_GIT_INSTALL_SRC}')."""
    parser.add_argument("-s", "--src-path", help=text)

    text = """Do not install missing OS packages required for 'pepc' to work."""
    parser.add_argument("--no-pkg-install", action="store_true", help=text)

    text = """Do not modify the user's shell RC file (e.g. '.bashrc'). By default, the installer
              adds a line to the shell RC file to set up the 'pepc' environment."""
    parser.add_argument("--no-rcfile", action="store_true", help=text)

    text = """By default, the installer adds 'alias pepc="sudo -v && pepc"' to the shell RC file
              so that 'pepc' commands always run with the required privileges. Use this option to
              prevent adding the alias."""
    parser.add_argument("--no-sudo-alias", action="store_true", help=text)

    text = """The style of the 'sudo' alias to add when one is needed. 'refresh' pre-authorizes
              'sudo' credentials before each invocation and lets 'pepc' escalate privileges
              internally as needed ('alias pepc="sudo -v && pepc"'). 'wrap' runs the entire
              'pepc' process under 'sudo' ('alias pepc="sudo ... pepc"'). This requires virtual
              environment configuration to be preserved across 'sudo'. Default: 'refresh'."""

    parser.add_argument("--sudo-alias-style", choices=["refresh", "wrap"], default="",
                        help=text)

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

    cmdl: _CmdlineArgsTypedDict = {**ArgParse.format_ssh_args(args)}

    install_path = args.install_path
    cmdl["install_path"] = install_path if install_path else PythonPrjInstaller.DEFAULT_INSTALL_PATH

    src_path = args.src_path
    cmdl["src_path"] = src_path if src_path else PEPC_GIT_INSTALL_SRC

    cmdl["no_pkg_install"] = args.no_pkg_install
    cmdl["no_rcfile"] = args.no_rcfile
    cmdl["no_sudo_alias"] = args.no_sudo_alias

    sudo_alias_style = args.sudo_alias_style
    if sudo_alias_style and cmdl["no_sudo_alias"]:
        raise Error("The '--no-sudo-alias' and '--sudo-alias-style' options are mutually "
                    "exclusive")

    if cmdl["no_rcfile"] and cmdl["no_sudo_alias"]:
        raise Error("The '--no-sudo-alias' and '--no-rcfile' options are mutually exclusive")

    cmdl["sudo_alias_style"] = sudo_alias_style or "refresh"

    return cmdl

def install_pepc(pman: ProcessManagerType,
                 src: str,
                 install_path: Path = PythonPrjInstaller.DEFAULT_INSTALL_PATH,
                 no_pkg_install: bool = False,
                 no_rcfile: bool = False,
                 no_sudo_alias: bool = False,
                 sudo_alias_style: SudoAliasStyleType = "refresh",
                 min_version: str = ""):
    """
    Install 'pepc' on the target host into a Python virtual environment.

    Args:
        pman: The process manager object that defines the target host.
        src: Installation source: a local directory path or a Git URL.
        install_path: Installation directory on the target host.
        no_pkg_install: Do not install missing OS packages.
        no_rcfile: Do not modify the user's shell RC file.
        no_sudo_alias: Prevent adding a 'sudo' alias to the RC file.
        sudo_alias_style: The style of the 'sudo' alias ('refresh' or 'wrap').
        min_version: Minimum required pepc version (e.g. '2.0.4').
    """

    installer = PythonPrjInstaller.PythonPrjInstaller("pepc", src, pman=pman,
                                                      install_path=install_path, logging=True)
    if not no_pkg_install:
        installer.install_dependencies(PEPC_DEPENDENCIES)

    installer.install(exclude=PEPC_COPY_EXCLUDE)

    if min_version:
        pepc_bin = installer.install_path / "bin" / "pepc"
        stdout, _ = pman.run_verify(f"'{pepc_bin}' --version")
        installed_version = stdout.strip()
        what = "pepc version component"
        installed_nums = Trivial.split_csv_line(installed_version, sep=".")
        installed_ver = tuple(Trivial.str_to_int(num, what=what) for num in installed_nums)

        min_nums = Trivial.split_csv_line(min_version, sep=".")
        min_ver = tuple(Trivial.str_to_int(num, what=what) for num in min_nums)

        if installed_ver < min_ver:
            raise Error(f"Installed pepc version is {installed_version}, but minimum required "
                        f"version is {min_version}")

    installer.create_rc_file()

    if not no_rcfile and not no_sudo_alias:
        installer.add_sudo_aliases(("pepc",), style=sudo_alias_style)

    if not no_rcfile:
        installer.hookup_rc_file()
    else:
        _LOG.info("Skipping shell RC file hookup%s, run '. %s' to configure "
                  "the 'pepc' environment manually", pman.hostmsg, installer.rcfile_path)

def _main(pman: ProcessManagerType, cmdl: _CmdlineArgsTypedDict):
    """
    Install 'pepc' as specified by the command-line arguments.

    Args:
        pman: The process manager object that defines the target host.
        cmdl: The command-line arguments description dictionary.
    """

    install_pepc(pman, cmdl["src_path"], install_path=cmdl["install_path"],
                 no_pkg_install=cmdl["no_pkg_install"],
                 no_rcfile=cmdl["no_rcfile"],
                 no_sudo_alias=cmdl["no_sudo_alias"],
                 sudo_alias_style=cmdl["sudo_alias_style"])

def main() -> int:
    """
    Run the 'install-pepc' tool.

    Returns:
        The program exit code.
    """

    try:
        _LOG.configure(prefix=_TOOLNAME)
        args = _parse_arguments()
        cmdl = _get_cmdline_args(args)

        with ProcessManager.get_pman(cmdl["hostname"], username=cmdl["username"],
                                     privkeypath=cmdl["privkey"]) as pman:
            _main(pman, cmdl)
    except KeyboardInterrupt:
        _LOG.info("\nInterrupted, exiting")
        return 130
    except Error as err:
        _LOG.debug_print_stacktrace()
        _LOG.error(str(err))
        return 1

    return 0
