<!--
-*- coding: utf-8 -*-
vim: ts=4 sw=4 tw=100 et ai si

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause

Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>
-->

# Pepc Tests Guide

- Author: Artem Bityutskiy <dedekind1@gmail.com>

## Table of Contents

- [Pepc Tests Guide](#pepc-tests-guide)
  - [Table of Contents](#table-of-contents)
  - [Overview](#overview)
    - [Test Categories](#test-categories)
    - [Targets](#targets)
    - [Privilege Levels](#privilege-levels)
  - [Running Tests](#running-tests)
    - [Default: Emulation](#default-emulation)
    - [All Emulation Datasets](#all-emulation-datasets)
    - [Specific Emulation Dataset](#specific-emulation-dataset)
    - [Against a Local Host](#against-a-local-host)
    - [In a Container](#in-a-container)
    - [Against a Remote Host](#against-a-remote-host)
    - [Testing the Sudo Code Paths](#testing-the-sudo-code-paths)
    - [Combining a Real Host and Emulation](#combining-a-real-host-and-emulation)
    - [Comprehensive Test Run](#comprehensive-test-run)
  - [GitHub CI](#github-ci)
  - [No-Emulation Tests](#no-emulation-tests)
  - [Debug Messages](#debug-messages)
  - [Special Dataset Notes](#special-dataset-notes)

## Overview

The tests differ in three ways: the test category, the target they run on, and, on a real host, the
privilege level.

### Test Categories

- **Host-free tests**: Do not use a host. They test code directly, some of them with fake objects
  instead of a host. They always run exactly once, regardless of `-H` or `-D`. Examples:
  `test_yaml.py`, `test_human.py`.
- **Emulation-capable tests**: Use a host to test host features such as C-states, P-states, or
  ASPM, either on emulation datasets or on a real host. Examples: `test_cstates_cmdl.py`,
  `test_aspm_cmdl.py`.
- **No-emulation tests**: Use a host to test how `pepc` runs commands, manages processes, and
  installs itself. They need a real host and never run on emulation. Examples:
  `test_process_manager.py`, `test_python_prj_installer.py`.

A test module may contain host-free tests together with tests of one of the other categories.

### Targets

The target option decides where the tests that use a host run.

| Option          | Emulation-capable tests | No-emulation tests | Safe outside a lab machine |
|-----------------|-------------------------|--------------------|----------------------------|
| No option       | Emulation datasets      | Local host         | Yes                        |
| `-D <dataset>`  | Emulation datasets      | Skipped            | Yes                        |
| `-H localhost`  | Local host              | Local host         | No                         |
| `-H <hostname>` | Remote host             | Remote host        | No                         |

On a real host, the emulation-capable tests change power management settings, take CPUs offline,
and otherwise modify the host, so only use `-H` with a dedicated lab machine. The no-emulation
tests only start and kill their own processes, create temporary files and directories, and install
`pepc` into a temporary virtual environment with `pip`. They do not change power management
settings or the host configuration.

Emulation uses data recorded on real systems. The `pepc` repository includes emulation datasets in
the `tests/emul-data/` subdirectory, one per recorded system. For general information about
emulation and the `-D` option, refer to the
[Pepc User Guide: Emulation Data](guide-main.md#emulation-data) section.

### Privilege Levels

On a real host, the tests run with one of the following privilege levels.

- **Normal user**: Run as a user without superuser privileges. The no-emulation tests work and
  skip the parts that need superuser privileges. Many emulation-capable tests fail.
- **Root**: Log in as root, for example with `-U root` for a remote host, or run `pytest` as root
  on the local host. This tests the normal code paths.
- **Passwordless sudo**: Run as a non-root user with passwordless sudo. This tests the `sudo` code
  paths, because `pepc` never uses `sudo` as root. For a remote host, `--sudo-user` creates such a
  user and runs the tests as that user. On the local host, run `pytest` as such a user.

## Running Tests

**Warning**: With `-H`, the emulation-capable tests run on a real host (local or remote). They
change power management settings, take CPUs offline, and otherwise actively modify system state.
Only run them on a dedicated lab machine, never on a production system.

### Default: Emulation

Running `pytest` with no options uses the default dataset selection policy. For most
emulation-capable tests this means all available datasets, but some tests run on a smaller
representative set when broader coverage adds little value.

With no options, the no-emulation tests run on the local host, because they cannot use emulation
(see [Targets](#targets)).

Running all datasets takes a long time, so parallel execution with `pytest-xdist` is recommended:

```shell
pytest -n 8
```

Do not use too many parallel workers. Each worker creates temporary files in `/tmp` for emulation,
so with too many workers the tests may fail with I/O errors or run out of space. `-n 8` is a
reasonable default. Do not exceed the number of CPUs on the machine.

### All Emulation Datasets

To force all emulation-capable tests to run on every available dataset regardless of any per-test
default, use `-D all`:

```shell
pytest -D all
pytest -n 8 -D all
```

### Specific Emulation Dataset

To run against a single named dataset:

```shell
pytest -D spr0
```

To list available datasets, look in the `tests/emul-data/` directory.

### Against a Local Host

To run tests on the local host instead of emulation, pass `localhost` as the hostname:

```shell
pytest -H localhost
```

Without root access or passwordless sudo, many emulation-capable tests will fail due to insufficient
permissions.

Do not use `-n` for parallel execution against a real host, as tests will interfere with each
other by modifying shared system state.

### In a Container

`pepc` runs commands through `/bin/sh`, which is `dash` on some Linux distributions, such as
Ubuntu, and `bash` on others. The two shells differ in ways that matter for `pepc`. The
`tools/test-in-container` tool runs the tests with `dash` on any host, in a `podman` container with
Ubuntu 24.04. Inside the container, the tests run as a non-root user with passwordless sudo, and an
`sshd` serves SSH tests on `127.0.0.1`, so the sudo and SSH code paths also run with `dash`. The
container is removed after the run.

```shell
# The default tests, then the process tests over SSH to 127.0.0.1.
tools/test-in-container

# Only the given pytest arguments.
tools/test-in-container -- -H 127.0.0.1 tests/test_proc_helpers.py
```

The tool copies its source tree into the container, including uncommitted changes. It installs the
packages with `apt-get` on every run, so it needs network access. The `--image` option selects
another Debian-based image.

### Against a Remote Host

To run tests on a remote host over SSH:

```shell
pytest -H my-server
pytest -H my-server -U username
```

The hostname is resolved using SSH configuration files (`~/.ssh/config`), so user name, SSH key,
port, and other settings defined there are picked up automatically. The `-U` option overrides the
user name if needed.

Do not use `-n` for parallel execution against a real host.

### Testing the Sudo Code Paths

When `pepc` runs as root, it never uses `sudo`. To test the code paths that use `sudo`, run the
tests on a remote host as a non-root user with passwordless sudo:

```shell
pytest -H my-server -U root --sudo-user
```

Before the tests, `--sudo-user` prepares the host. It logs in as root, so use `-U root` unless the
SSH configuration already logs in as root. Then it creates whatever is missing: the non-root user
`pepc_testuser`, passwordless sudo for it, and a copy of the root SSH authorized keys, so the SSH
key that logs in as root logs in as `pepc_testuser` too. Then the tests run as `pepc_testuser`. The
user is not removed after the tests.

The `--sudo-user` option requires a remote host and key-based root SSH access to it. It does not
work with `-H localhost`. To test the sudo code paths on the local host, run `pytest -H localhost`
as a non-root user with passwordless sudo.

### Combining a Real Host and Emulation

For emulation-capable tests, `-H` and `-D` can be combined. The test runs on the real host and
also on the specified emulation dataset selection in the same pytest session:

```shell
# Run on my-server and also on the cpx0 emulation dataset.
pytest -H my-server -D cpx0

# Run on my-server and also on all emulation datasets.
pytest -H my-server -D all
```

This is useful for comparing the behavior on a real host against emulation in a single run.

For no-emulation tests `-D` is silently ignored when `-H` is also provided, because those tests
never run on emulation.

### Comprehensive Test Run

A full test of a change covers emulation, the local host, a real host as root, and a real host
through sudo. Run the four steps below. The first two steps use parallel workers (`-n 8`), the other
two run serially on a dedicated lab machine.

```shell
# All emulation datasets and the host-free tests. No-emulation tests are skipped.
pytest -n 8 -D all

# The no-emulation tests on the local host, and the default emulation datasets again.
pytest -n 8

# A real host, logged in as root.
pytest -H my-server -U root

# The same host, as a non-root user with passwordless sudo.
pytest -H my-server -U root --sudo-user
```

The last two steps change the host state, for example take CPUs offline. Use a host that no
one else uses at the same time.

## GitHub CI

CI here refers to GitHub Actions, the automated workflows in `.github/workflows/`. The main test
workflow is `.github/workflows/pytest.yml`, triggered by two orchestrating workflows on pushes and
pull requests to the `main` branch. The innersource workflow also runs on pushes to `feature/**`
branches.

- `.github/workflows/ci-public.yml`: Runs on the public GitHub repository (`intel/pepc`).
- `.github/workflows/ci-innersource.yml`: Runs on the innersource (Intel-internal) repository
  (`intel-innersource/applications.validation.server-powerlab.pepc`).

The CI test run uses emulation datasets for the emulation-capable tests. It does not have access to
real hardware. The no-emulation tests run on the CI machine as the local host. Then the
`test_process_manager.py`, `test_detached_process.py`, and `test_proc_helpers.py` tests run again
with `-H 127.0.0.1`, over SSH to an `sshd` on the CI machine.

## No-Emulation Tests

The following test modules require a real host and cannot run on emulation:

- `test_detached_process.py`
- `test_proc_helpers.py`
- `test_process_manager.py`
- `test_python_prj_installer.py`

When no `-H` option is given, these tests run on `localhost` by default. When `-D` is given
without `-H`, these tests are skipped.

## Debug Messages

To enable debug log output during a test run, use `--log-cli-level`:

```shell
pytest --log-cli-level=DEBUG
```

To disable stdout/stderr capturing and see all output written to stdout/stderr directly on the
console:

```shell
pytest -s
```

## Special Dataset Notes

Some datasets record systems with non-default kernel boot parameters that affect test behavior:

- `spr-nomwait`: Has the `idle=nomwait` boot parameter.
- `bdwex0-nocpuidle`: Has the `cpuidle.off=1` boot parameter.
