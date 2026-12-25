# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
test-in-container - run the 'pepc' tests in a 'podman' container.

Public functions overview.

    - 'main()': Run the 'test-in-container' tool.
"""

from __future__ import annotations

import contextlib
import shlex
import sys
import typing
from pathlib import Path

try:
    argcomplete: types.ModuleType | None
    import argcomplete
except ImportError:
    # We can live without argcomplete, we only lose tab completions.
    argcomplete = None

from pepclibs.helperlibs import ArgParse, LocalProcessManager, Logging, Trivial
from pepclibs.helperlibs.Exceptions import Error, ErrorNotFound

if typing.TYPE_CHECKING:
    import argparse
    import types
    from typing import Final

    class _CmdlineArgsTypedDict(typing.TypedDict, total=False):
        """
        A typed dictionary for command-line arguments of this tool.

        Attributes:
            src_path: Path to the 'pepc' source tree to test.
            image: The container image to run the tests in.
            pytest_args: The 'pytest' arguments, empty for the default test run.
        """

        src_path: Path
        image: str
        pytest_args: list[str]

_VERSION: Final = "0.1"
_TOOLNAME: Final = "test-in-container"

_DEFAULT_IMAGE: Final = "docker.io/library/ubuntu:24.04"

# The source tree that contains this module.
_SRC_PATH: Final = Path(__file__).parent.parent

# The script that runs in the container as root, with the 'pytest' arguments as its arguments.
#
# On Ubuntu, '/bin/sh' is 'dash'. To run the 'sudo' and SSH code paths with 'dash' too, the
# container gets a non-root user 'u' with passwordless sudo and an 'sshd' with a key login for 'u'
# to 127.0.0.1.
#
# Without 'pytest' arguments, run the default test run, then the no-emulation process tests over
# SSH.
_SCRIPT: Final = r"""
set -e
export DEBIAN_FRONTEND=noninteractive
echo "Installing packages"
apt-get -qq update >/dev/null
apt-get -qq -y install sudo procps rsync file make openssh-server python3-pytest \
        python3-pytest-xdist python3-yaml python3-paramiko python3-colorama python3-venv \
        python3-pip >/dev/null

useradd -m u
echo "u ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/u
cp -a /src /home/u/pepc
chown -R u: /home/u/pepc

mkdir -p /run/sshd
ssh-keygen -A
/usr/sbin/sshd -o ListenAddress=127.0.0.1
sudo -u u -H sh -e -c '
    mkdir -p ~/.ssh
    chmod 700 ~/.ssh
    ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/id_ed25519
    cat ~/.ssh/id_ed25519.pub >> ~/.ssh/authorized_keys
    chmod 600 ~/.ssh/authorized_keys
    ssh-keyscan -H 127.0.0.1 >> ~/.ssh/known_hosts 2>/dev/null
    ssh -o BatchMode=yes -o ConnectTimeout=10 127.0.0.1 true'

cd /home/u/pepc
if [ "$#" -gt 0 ]; then
    exec sudo -u u -H python3 -m pytest "$@"
fi

# Use at most 8 workers, refer to 'docs/guide-tests.md'.
nproc=$(nproc)
[ "$nproc" -le 8 ] || nproc=8

rc=0
sudo -u u -H python3 -m pytest -q -n "$nproc" tests || rc=1
sudo -u u -H python3 -m pytest -q -H 127.0.0.1 tests/test_process_manager.py \
        tests/test_detached_process.py tests/test_proc_helpers.py || rc=1
exit "$rc"
"""

# Note, logger name is the project name, not the tool name.
_LOG = Logging.getLogger(f"{Logging.MAIN_LOGGER_NAME}.pepc")

def _build_arguments_parser() -> ArgParse.ArgsParser:
    """
    Build and return the command-line arguments parser.

    Returns:
        An initialized command-line arguments parser object.
    """

    text = f"""{_TOOLNAME} - run the 'pepc' tests with 'dash' as '/bin/sh', in a 'podman'
               container with Ubuntu. The tests run as a non-root user with passwordless sudo, and
               an 'sshd' serves the SSH tests on 127.0.0.1. Without 'pytest' arguments, run the
               default tests, then the process tests over SSH. Requires 'podman' and network
               access."""
    parser = ArgParse.ArgsParser(description=text, prog=_TOOLNAME, ver=_VERSION)

    text = """Path to the 'pepc' source tree to test (default is the source tree of this tool)."""
    parser.add_argument("-s", "--src-path", help=text, type=Path, default=_SRC_PATH)

    text = f"""The container image (default is '{_DEFAULT_IMAGE}')."""
    parser.add_argument("--image", help=text, default=_DEFAULT_IMAGE)

    text = """The 'pytest' arguments, after '--', for example '-- -H 127.0.0.1 tests/test_foo.py'.
              Paths are relative to the source tree."""
    parser.add_argument("pytest_args", nargs="*", help=text)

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

    Raises:
        ErrorNotFound: The source path is not a 'pepc' source tree.
    """

    cmdl: _CmdlineArgsTypedDict = {}

    src_path: Path = args.src_path
    cmdl["src_path"] = Trivial.realpath(src_path)
    if not (cmdl["src_path"] / "tests" / "conftest.py").is_file():
        raise ErrorNotFound(f"'{cmdl['src_path']}' is not a 'pepc' source tree, use '--src-path'")

    cmdl["image"] = args.image
    cmdl["pytest_args"] = args.pytest_args
    return cmdl

def _main(cmdl: _CmdlineArgsTypedDict):
    """
    Run the tests in a container.

    Args:
        cmdl: The command-line arguments description dictionary.
    """

    name = f"pepc-test-in-container-{Trivial.get_pid()}"

    # Do not relabel the source tree for SELinux, disable labeling for the container instead.
    # '--init' forwards Ctrl-C to the script.
    cmd = ["podman", "run", "--rm", "--name", name, "--init", "--security-opt", "label=disable",
           "-v", f"{cmdl['src_path']}:/src:ro", cmdl["image"], "sh", "-c", _SCRIPT, "sh"]
    cmd += cmdl["pytest_args"]

    _LOG.info("Running the tests from '%s' in a '%s' container", cmdl["src_path"], cmdl["image"])

    with LocalProcessManager.LocalProcessManager() as pman:
        try:
            exitcode = pman.run(shlex.join(cmd), capture_output=False, mix_output=True,
                                output_fobjs=(sys.stdout, None)).exitcode
        except BaseException:
            # Killing the 'podman' client does not stop the container. Remove the container on
            # every failure, Ctrl-C included.
            rm_cmd = ["podman", "rm", "--force", "--time", "0", "--ignore", name]
            with contextlib.suppress(Exception):
                pman.run_verify(shlex.join(rm_cmd))
            raise

    if exitcode != 0:
        raise Error(f"'podman run' failed with exit code {exitcode}")

def main() -> int:
    """
    Run the 'test-in-container' tool.

    Returns:
        The program exit code.
    """

    try:
        _LOG.configure(prefix=_TOOLNAME)
        args = _parse_arguments()
        cmdl = _get_cmdline_args(args)
        _main(cmdl)
    except KeyboardInterrupt:
        _LOG.info("\nInterrupted, exiting")
        return 130
    except Error as err:
        _LOG.debug_print_stacktrace()
        _LOG.error(str(err))
        return 1

    return 0
