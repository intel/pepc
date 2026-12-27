# Changelog

Changelog practices: [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
Versioning practices: [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [ADD NEW VERSION HERE] - ADD DATE HERE

### Fixed

### Added

### Removed

### Changed

## [2.0.15] - 2026-12-27

### Fixed

- Fix `pepc pstates info`, `pepc cstates info`, `pepc uncore info`, and
  `pepc pmqos info` silently hiding properties that cannot be read because of
  denied permissions, or saying "No properties supported" when all of them were
  denied. Now they say how many properties were not shown and why.
- Fix `pepc pstates info`, `pepc cstates info`, `pepc uncore info`, and
  `pepc pmqos info` with `--yaml` printing the "No properties supported"
  message to standard output, which made the output not valid YAML data.
- Fix `pepc pstates`, `pepc cstates`, and `pepc uncore` `--mechanisms`,
  `pepc cstates info --cstates`, `pepc topology info --columns`, and the
  `pepc tpmi` list options, such as `--features` and `--packages`, accepting a
  list without values, such as `,`. Depending on the option, pepc used all
  values, the default ones, or none, instead of failing.
- Fix `pepc cstates config --enable ,` and `--disable ,` failing with the
  misleading "This system does not support C-states" error.
- Fix `pepc pmqos info` and `pepc pmqos config` ignoring the `--mechanisms`
  option.

## [2.0.14] - 2026-12-18

### Fixed

- Fix `pepc aspm config --l1-aspm` failing with "permission denied" instead of
  "not supported" for PCI devices without the `l1_aspm` sysfs file.
- Fix `pepc tpmi` commands using the Granite Rapids TPMI spec files on all
  platforms, instead of the spec files of the target platform, for example
  Diamond Rapids.
- Fix `pepc uncore` failing with "die 0 in package 0 has no TPMI information"
  when TPMI is not supported, for example without debugfs, on platforms with the
  new `uncoreXX` sysfs API, such as Granite Rapids. The sysfs uncore frequency
  mechanism is reported as not supported then.
- Fix `pepc topology info` failing for non-root users without passwordless
  `sudo`. It now shows the topology without non-compute dies. On Granite
  Rapids, Sierra Forest, and Clearwater Forest, die discovery still needs MSR
  access.
- Fix the `tools/make-standalone` executable failing with "No module named
  'yaml'" on systems where the Python virtual environment keeps packages with
  compiled modules in a separate `lib64` directory, such as Fedora.
- Fix the `tools/make-standalone` executable crashing with a traceback when
  used with `-H`. It now reports that the `paramiko` module is not available.
- Fix `pepc` failing to load the `msr` and uncore frequency kernel drivers when
  run by a non-root user with passwordless `sudo`.
- Fix writes via `sudo` reporting "I/O error" instead of the actual error, such
  as "No space left on device" or "Invalid argument", on systems where `/bin/sh`
  is `dash`, such as Ubuntu.
- Fix TPMI-based `pepc` features failing for a non-root user with passwordless
  `sudo` when debugfs is not mounted: `pepc` now mounts and unmounts debugfs via
  `sudo`.
- Fix `pepc topology info` and other commands failing when debugfs cannot be
  mounted, for example in a container without the `CAP_SYS_ADMIN` capability.
  They now work without TPMI information.

### Added

- Add the `--epb` option to `pepc cstates info` and `pepc cstates config`. It is
  the same setting as `--epb` in `pepc pstates`. On CPUs with EPP, EPB affects
  mostly C-states.

### Changed

- Improve MSR access error messages. Mention containers when
  `/dev/cpu/<cpu>/msr` is missing. Mention the `CAP_SYS_RAWIO` capability and
  the container device cgroup in MSR permission errors of the superuser, and
  kernel lockdown and `msr.allow_writes=off` for writes.
- Exit with code 130 on Ctrl-C, instead of 0.
- Improve the `pepc cpu-hotplug offline` error when the kernel refuses to
  offline a CPU, for example because the online CPUs do not have enough free IRQ
  vectors. Name the CPU, the likely reason, and the CPUs that went offline.
- `pepc cpu-hotplug` prints one line for all CPUs, such as "Offlining CPUs
  5-8,87", instead of one line per CPU. On remote hosts and via `sudo`, it
  toggles all CPUs with one command.
- `pepc` fails with an error instead of asking for a `sudo` password when the
  `sudo` credentials expire during a run.
- `pepc` fails with an error instead of asking for an SSH password or key
  passphrase when it copies files to or from a remote host with the `scp` or
  `rsync` tools.

## [2.0.13] - 2026-12-16

### Fixed

- Fix `pepc aspm config --l1-aspm` via `sudo` reporting a failed command instead
  of "not found" or "not supported" for a missing PCI device or `link`
  directory.

## [2.0.12] - 2026-12-15

### Fixed

- Fix YAML files with an `include` statement before other keys losing the
  included values of those keys.
- Fix `pepc pstates info --frequencies` reporting "not supported" with the
  `intel_pstate` driver. Also list the frequencies between the frequency limits,
  as documented, not between the current minimum and maximum frequencies.
- Fix `pepc pstates` and `pepc cstates config` failing on systems without MSR
  access, even for properties that do not use MSRs, such as `min_freq` and
  `governor`.
- Fix `pepc pstates config --epp <policy>` failing with "No EPP policies
  supported" when CPU 0 is offline. Check the policy name against the policies
  of the CPUs being configured.
- Fix `pepc pstates info` reporting ACPI CPPC properties as "not supported" on
  errors such as missing permissions or a lost SSH connection, instead of
  reporting the error.
- Fix `pepc pstates config` accepting `--hwp-min-perf` and `--hwp-max-perf`
  values outside the HWP lowest and highest performance levels, or a minimum
  above the maximum. Setting both options now works in any order, as with
  `--min-freq` and `--max-freq`.
- Fix stale MSR values in the pepc library cache after a failed batched MSR
  write, and fix a failed batched MSR or sysfs write leaving the batch open, so
  that starting a new batch failed.
- Fix `msr-ioscope --cpu` writing the test value to CPU 0 as well, which made
  the detection fail for CPUs that do not share the MSR with CPU 0.
- Fix `pepc cstates info` printing differing C-state latency, residency, or
  description values without the CPUs they belong to.
- Fix `pepc pstates config`, `pepc cstates config`, and other `config` commands
  silently dropping the changes of earlier options when a later option fails.
  Apply them, and name the properties that were set and those that were not.
- Fix C-state information silently missing CPUs without a `cpuidle` sysfs
  directory, which made `pepc cstates config` skip such CPUs without an error.
- Fix parsing durations such as "1d 5ms" or "1m 5us", where a prefixed unit
  follows days, hours, or minutes. Reject durations with units out of order or
  repeated, such as "1ms 1s" or "1m 1M", which were summed before.
- Fix the pepc library returning mount points with spaces or other special
  characters in the escaped form of `/proc/mounts`, such as `/mnt/my\040disk`.
- Fix the pepc library process managers succeeding in `mkdir(exist_ok=True)`
  when the path exists but is not a directory, such as a regular file.
- Fix the pepc library local process manager failing in `rmtree()` on a symlink
  to a directory. Remove the symlink, as the SSH process manager does.
- Fix the pepc library local process manager failing to copy directories in
  `get()` and `put()`. Copy them as the SSH process manager does.
- Fix the pepc library local process manager `which()` finding programs in the
  current directory by name, and returning relative paths such as "./tool" as
  a bare "tool" name. Return an absolute path for such relative paths.
- Fix the pepc library SSH process manager `mkdir()` and `mkfifo()` raising a
  generic error instead of `ErrorExists` when the path is a dangling symlink.
- Fix `pepc pstates config --epp` crashing with `AssertionError` instead of
  explaining that the `performance` governor of the `intel_pstate` driver does
  not allow for changing EPP. Other error paths that add context to sysfs or
  MSR errors crashed the same way.
- Fix sysfs write errors on the local host, such as `pepc pstates config --epp`
  failing with the `performance` governor, reported as "Method '__exit__()'
  failed" without the hint about the governor.
- Fix `pepc pstates config --min-freq` and `--max-freq` crashing with
  `TypeError` when the frequency does not read back as written and turbo is
  disabled. Also show the hint with the supported frequencies, which was never
  shown.
- Fix pepc leaving the `msr` kernel driver loaded on the target host when the
  SSH connection fails right after pepc loaded the driver.
- Fix pepc crashing with `ValueError` when a `/proc/cpuinfo` line has more than
  one colon, for example a CPU model name with a colon.
- Fix `pepc pstates config` failing with an I/O error on remote hosts without
  the sysfs file of a property, such as `--epb` on AMD systems. Report the
  property as not supported, as on the local host.

### Changed

- Explain in the `pepc uncore config` error that the `min`, `max`, and `mdl`
  special frequency values need the uncore frequency sysfs driver.

## [2.0.11] - 2026-12-12

### Fixed

- Fix `pepc tpmi read` and `pepc tpmi write` not validating package 0. Asking
  for package 0 on a system without TPMI devices in package 0 printed nothing
  instead of an "Invalid package number" error.
- Fix `pepc cstates info --cstates all` failing with "Bad C-state name 'ALL'".
- Fix `msr-ioscope` finding no MSRs to test when run outside the pepc source
  directory.
- Fix `pepc uncore info --dies-info` ignoring the `--cpus`, `--cores`,
  `--modules`, `--core-siblings`, `--module-siblings`, and
  `--override-cpu-model` options.
- Fix `pepc` failing on remote hosts without L2 cache topology information in
  sysfs, such as some virtual machines, when it needs CPU module numbers.
- Fix `pepc` failing with `KeyError: 'die'` on Granite Rapids and similar CPUs
  when MSR access is not available. It now reports why the compute dies cannot
  be discovered.
- Fix die information being silently empty after a failed die discovery, for
  example because of a permission error. Later attempts now report the error.
- Fix `pepc` leaving debugfs mounted on Intel systems without TPMI when debugfs
  was not mounted before. Also fix leaving the `msr` or uncore frequency driver
  loaded when the driver does not create its device files.
- Fix TPMI uncore frequency (UFS) cluster accesses using a partial or invalid
  cluster map after a failed cluster map read. Later attempts now report the
  error.
- Fix stale minimum and maximum CPU frequencies after toggling turbo. Values
  read before the toggle were reused, even though the kernel changes them.
- Fix `pepc cstates config` and other `config` commands failing with
  `AttributeError: 'CPUInfo' object has no attribute 'package_to_cores'` when
  `--cpus` does not include all CPUs of a core, for example
  `--cpus 0,13 --c1-demotion off`. They now report which CPUs do not form full
  cores.

### Removed

- Remove the `run_join()`, `run_nojoin()`, `run_verify_join()`,
  `run_verify_nojoin()`, `wait_join()`, and `wait_nojoin()` process manager
  methods. Use `run()`, `run_verify()`, and `wait()` with the `join` argument,
  the return type now follows its value.
- Remove `Human.parse_human_float()` and `Human.parse_human_range_float()`. Use
  `parse_human()` and `parse_human_range()` with `integer=False`, the return
  type now follows its value.

## [2.0.10] - 2026-12-10

### Fixed

- Fix `run_detached()` commands ignoring SIGINT and SIGQUIT. Commands now start
  with the default action for all signals.

### Added

- Add the `levels` argument to `Dmesg`, to get only the kernel log messages of
  some log levels, such as errors and warnings.
- Add the `Dmesg.ERROR_LEVELS` and `Dmesg.WARNING_LEVELS` constants, the kernel
  log levels of errors and of warnings and errors, for the `levels` argument.
- Add the `wait_exitcode()` detached process method, which waits for the exit
  code and fails right away if it will never be written.
- Add the `ProcHelpers` module, moved from stats-collect: bind processes to
  CPUs, find processes by a regular expression, and signal processes.

### Changed

- Make `SSHProcessManager.time_time()` return the time with sub-second
  precision, like `LocalProcessManager.time_time()`.
- Keep the exit code of a detached process stopped with `signal()`, including
  SIGKILL. The detached process now leads its own process group.

## [2.0.9] - 2026-12-09

### Fixed

- Fix `SSHProcessManager` `scp` and `rsync` connecting to `hostname` instead of
  `ipaddr`.
- Fix `LocalProcessManager` run methods replacing the whole environment with the
  `env` argument, instead of adding `env` to the environment.
- Fix `SSHProcessManager` sometimes reporting a lost connection as a generic
  error instead of `ErrorConnect`.

### Added

- Add the `jump_pman` argument to `SSHProcessManager` for connecting through a
  jump host.
- Add the `run_detached()` process manager method for running a command that
  keeps running after the process manager is closed or the SSH connection
  breaks. The method either returns the detached process or leaves nothing
  running, also on Ctrl-C.

### Changed

- Do not verify host keys in `SSHProcessManager` local `ssh`, `scp`, and `rsync`
  commands. The `SSHProcessManager` SSH connection already does not verify them.

## [2.0.8] - 2026-10-20

### Added

- Improve shared library range verify function to allow for equal ranges.
  Needed for the wult project.

## [2.0.7] - 2026-09-28

### Fixed

- DMR TPMI files update.

## [2.0.6] - 2026-09-26

### Added

- Add DMR TPMI files.
- Add more GNR TPMI files.

## [2.0.5] - 2026-07-29

### Changed

- Accept hexadecimal --vfm values in `pepc tpmi` commands.

## [2.0.4] - 2026-06-02

### Fixed

- Fix installation on RHEL.

## [2.0.3] - 2026-06-01

### Fixed

- Fix `num2si()` function, which lead to incorrect units conversion in some
  cases.

## [2.0.2] - 2026-05-11

### Added

- Add `--hwp-min-perf` and `--hwp-max-perf` options for reading and setting
  HWP min/max performance levels via MSR.

## [2.0.1] - 2026-04-20

### Fixed

- Fix crash with python 3.10 due to missing import.

## [2.0.0] - 2026-04-20

### Fixed

- Handle HWP systems without EPP support more gracefully.
- Fix a crash when uncore commands are used for a single CPU.

### Added

- Fix Grand Ridge TPMI support.
- Add `install-pepc` tool, replacing old script.
- Add `make-standalone` tool.
- Add built-in sudo support.

### Changed

- Improve speed in case of remote systems.
- Improve documentation.

## [1.6.26] - 2026-03-04

### Changed

- Greatly improve operations by improving MSR I/O speed.

## [1.6.25] - 2026-03-03

### Fixed

- pepc installation: Fix TPMI spec files installation issue.

## [1.6.24] - 2026-02-09

### Fixed

- pepc pstates: Support --epp option on AMD CPUs.

## [1.6.23] - 2026-02-04

### Fixed

- Fix sysfs uncore directories matching to die IDs.

### Changed

- Move `--dies-info` option to `pepc uncore info`.
- Improve users guide.

## [1.6.22] - 2026-01-30

### Fixed

- Re-add accidentally removed `pepc topology` documentation.

## [1.6.21] - 2026-01-30

### Added

- pepc topology: Add --die-info option.

## [1.6.20] - 2026-01-26

### Fixed

- pepc tpmi * --base: Do not fail when `tpmi_info` feature (0x81) is missing.
- pepc: Fix regression in 1.6.19: MSR modules did not work.

## [1.6.19] - 2026-01-25

### Added

- pepc tpmi * --base option support.

## [1.6.18] - 2026-01-23

### Added

- pepc tpmi ls --list-specs.

### Changed

- Improved tpmi command documentation.

## [1.6.17] - 2026-01-19

### Added

- Add a new article about base frequency.

### Changed

- Extend and improve documentation and man pages.

## [1.6.16] - 2026-01-14

### Fixed

- pepc tpmi read: Do not read unimplemented instances.

## [1.6.15] - 2026-01-14

### Fixed

- pepc tpmi read: Fix bit-fields print format.

## [1.6.14] - 2026-01-14

### Added

- `pepc pstates info --fixed-base-perf`.
- `pepc pstates info --cppc-nominal-perf` and other CPPC performance levels
  support.
- `pepc pstates info --hwp-guaranteed-perf` and other HWP performance levels
  support.

### Removed

- Stop trying to mimic sysfs frequency via MSRs.

## [1.6.13] - 2026-01-08

### Fixed

- Fix `pepc pstates` crash on Lunar Lake.

### Added

- Make `info` commands (e.g. pepc pstates info) not fail when permission is
  denied to read certain properties. Instead, print "Permission denied" for
  such properties and continue.

## [1.6.12] - 2025-12-22

### Fixed

- Multiple minor bug fixes in `pepc tpmi`.

## [1.6.11] - 2025-12-20

### Added

- Refresh TPMI spec files.
- Add a mechanism for per-platform TPMI spec files.

## [1.6.10] - 2025-10-22

### Fixed

- Fix remote mode (-H) crash on some Ubuntu systems.

## [1.6.9] - 2025-10-09

### Added

- Add package C-states limit support for Panther Lake.

## [1.6.8] - 2025-10-02

### Fixed

- Fix --c1-demotion/undemotion for ICX, SPR, and EMR.

## [1.6.7] - 2025-09-30

### Fixed

- Fix C-states detection on systems with only 1 C-state.
- Bugfixes in --core-siblings option handling.

## [1.6.6] - 2025-09-22

### Fixed

- Fix 1.6.1 regression: Failure to enable/disable C-states.

## [1.6.5] - 2025-09-21

### Fixed

- Fix minor regression since v1.6.3: junk traceback on errors.

## [1.6.4] - 2025-09-19

### Fixed

- Add a crash in `KernelVersion.py` introduced in v1.6.3.

## [1.6.3] - 2025-09-19

### Fixed

- Fix 1.6.1 regression: C-states were always reported as disabled.
- Fix `pepc pmqos config --latency-limit`, which always crashed.

## [1.6.2] - 2025-09-16

### Fixed

- Improve `importlib_resources` failure message in case of python 3.9.

## [1.6.1] - 2025-09-10

### Fixed

- Fix Arrow Lake frequency reading with the `msr` method.
- Fix base frequency reading on some systems using `acpi-cpufreq`.

## [1.6.0] - 2025-09-05

### Fixed

- Fix crashes with python 3.9.

### Added

- Uncore ELC options and user document.

### Removed

- Remove the `--max-eff-freq` option.

### Changed

- Separate out uncore options from `pepc pstates` to `pepc uncore`.

## [1.5.44] - 2025-08-27

### Fixed

- Fix `pepc pstates info` broken since version 1.5.42.

## [1.5.43] - 2025-08-27

### Fixed

- Fixes for the newly added "tpmi" uncore frequency mechanism.

### Changed

- Improve uncore frequency documentation sections.

## [1.5.42] - 2025-08-26

### Fixed

- Fix the `--debug-modules` option, which printed every message twice.

### Added

- Add uncore frequency support via TPMI.
- Add an article about CPU frequency and C1E.

## [1.5.41] - 2025-08-19

### Changed

- Just minor helper module improvements to support derived projects.
- Add an article about C6P C-state.

## [1.5.40] - 2025-07-14

### Added

- Add Clearwater Forest support.

## [1.5.39] - 2025-06-06

### Fixed

- Fix hybrid core type detection in `pepc topology info`.
- Fix `pepc print pstates --mechanisms msr,cppc` and similar use-cases.

### Added

- Add LPE cores support.
- Improve output on hybrid systems: specify core types.

### Removed

- Remove `pepc power` command.
- Remove package C-state aliases output.

## [1.5.38] - 2025-05-28

### Fixed

- Fix searching for data files. This fixes a wult regression.

## [1.5.37] - 2025-05-27

### Fixed

- Fix crash because of unimported `PropertyTypedDict` symbol.

## [1.5.36] - 2025-05-22

### Fixed

- Fix versioning bug that made anything newer than 1.5.32 install incorrectly
  in some scenarios.
- Fix failures with python 3.9.

### Added

- New `--debug-modules` option to limit debug prints to certain modules list.
- New `--print-man-path` to print the path to man pages.

### Changed

- Rework packaging: switch from setup.py to pyproject.toml.
- Install pepc data (man pages, TPMI files) to "../site-packages/pepcdata".

## [1.5.35] - 2025-05-16

### Fixed

- Remove forgotten debug print.

## [1.5.34] - 2025-05-16

### Fixed

- Fix `pepc cstates info --min-oper-freq` reporting incorrect numbers.

### Removed

- Changed `--frequencies` mechanism from docs to sysfs.

## [1.5.33] - 2025-05-06

### Changed

- Improve man pages, documentation, add a couple of new documents about
  C-states and MSR scope.

## [1.5.32] - 2025-04-07

### Changed

- Fixes in SSH process manager library that affect the `wult` project.

## [1.5.31] - 2025-03-25

### Added

- Support python "VIRTUAL_ENV" environment variable in `wult deploy`.

## [1.5.30] - 2025-03-14

### Changed

- Minor changes to support dependent projects.

## [1.5.29] - 2025-03-11

### Changed

- Minor changes to support dependent projects.

## [1.5.28] - 2025-03-05

### Fixed

- Fix crash when paramiko and colorama packages are not installed.

## [1.5.27] - 2025-02-27

### Changed

- No functional changes, improvements to support dependent projects.

## [1.5.26] - 2025-01-27

### Fixed

- Fix compatibility with python <= 3.10.

## [1.5.25] - 2025-01-16

### Fixed

- Fix another crash caused by a typo in v1.5.23.

## [1.5.24] - 2025-01-16

### Fixed

- Fix crashes caused by typos in v1.5.23.

## [1.5.23] - 2025-01-15

### Fixed

- Fix frequency reporting via MSR on Meteor Lake and Lunar Lake.

### Added

- Add PM QoS support.
- Require python version 3.9 (was 3.8).

## [1.5.22] - 2025-01-05

### Fixed

- Fix min. and max. uncore frequency support on Granite Rapids and Sierra
  Forest Xeons.

## [1.5.21] - 2024-11-29

### Fixed

- Fix the `--list-mechanisms` option.
- Fix `pepc topology info` crash on multi-package systems with all CPUs
  offline on one or more packages.

### Added

- Add Clearwater Forest Xeon support.

## [1.5.20] - 2024-09-16

### Changed

- Improve error message for `pepc pstates config --epp=<value>` failing with
  the performance governor.

## [1.5.19] - 2024-08-29

- Minor change required to support the `wult` project. No `pepc` tool
  functionality changes.

## [1.5.18] - 2024-08-16

### Changed

- Minor change required to support the `stats-collect` project. No `pepc` tool
  functionality changes.

## [1.5.17] - 2024-07-24

### Fixed

- Fix failure when `--dies all` or `--cores all` is specified without
  specifying package numbers.

## [1.5.16] - 2024-06-19

### Changed

- Update the uncore TPMI spec file to include UFS latency control registers.

## [1.5.15] - 2024-06-05

### Removed

- Remove the `pepc cstates --pch-negotiation` option.

### Changed

- Improve `pepc topology info` output and avoid printing identical lines many
  times.
- Improve `--cores` and `--dies` options handling: do not require `--packages`
  option if there is no ambiguity.

## [1.5.14] - 2024-04-25

### Changed

- Misc. changes in shared modules to support dependent projects, such as
  `stats-collect`. No `pepc` tool functional changes.

## [1.5.13] - 2024-04-11

### Fixed

- Critical fix: address incorrect `pepc pstates config --min-uncore-freq`
  behavior on Grand Ridge, Sierra Forest and Granite Rapids platforms.

## [1.5.12] - 2024-04-09

### Fixed

- Critical fix: address the issue of the `pepc tpmi write` operation writing
  incorrect values in some cases.

## [1.5.11] - 2024-04-09

### Changed

- Minor change: do not print a message about missing package C-states table.
  Often it is missing for a good reason, like on the Snow Ridge or Grand
  Ridge.

## [1.5.10] - 2024-03-27

### Fixed

- Fix TPMI spec files loading defect to ensure `PEPC_TPMI_DATA_PATH` mechanism
  works.

## [1.5.9] - 2024-03-19

### Fixed

- Fix the following options of `pepc pstates info` on some systems:
  `--base-freq`, `--max-eff-freq`, `--min-oper-freq`, `--max-turbo-freq`.

## [1.5.8] - 2024-03-08

### Changed

- Dummy release, no changes compared to 1.5.7.

## [1.5.7] - 2024-03-08

### Added

- Add `pepc tpmi read` and `pepc tpmi write` commands.

## [1.5.6] - 2024-02-19

### Fixed

- Workaround for connecting to remote hosts because of paramiko failing in
  Fedora 39.

## [1.5.5] - 2024-02-09

### Added

- New command: pepc tpmi. Only the "ls" sub-command is implemented so far.

### Changed

- Improve multi-CPU MSR read speed for the remote usage scenario.

## [1.5.4] - 2024-01-22

### Fixed

- Fix incorrect uncore frequency configure result on systems that use the TPMI
  uncore frequency driver (regression since v1.5.0).

## [1.5.3] - 2024-01-22

### Fixed

- Fix uncore frequency configuration failure (regression since v1.5.0).

### Added

- Add the `--l1-aspm` option to `pepc aspm` to get/set L1 ASPM for
  individual PCI devices.

## [1.5.2] - 2024-01-11

### Fixed

- Improve formatting of values in `pepc info` commands.
- Fix warning when using the `--pkg-cstate-limit` option (regression
  introduced in v1.5.1).

## [1.5.1] - 2024-01-08

### Fixed

- Fix a crash when user specifies certain incorrect CPU frequency values
  (regression introduced in v1.5.0).

## [1.5.0] - 2024-01-07

### Added

- Support setting uncore frequency for I/O dies.

## [1.4.45] - 2023-12-22

### Added

- Improve `pepc topology info` to include I/O dies to the output.

## [1.4.44] - 2023-12-21

### Fixed

- Fix multiple bugs on systems that have I/O dies.

## [1.4.43] - 2023-12-20

### Fixed

- Fix C-state printing with `--yaml` option.
- Fix `pepc pstates config` failing with `mdl` CPU and uncore frequency value.

### Changed

- Refer to packages and dies when printing about per-package and per-die
  properties, instead for referring to CPU numbers.

## [1.4.42] - 2023-11-24

### Added

- Minor logger improvement to satisfy `wult` project needs.

## [1.4.41] - 2023-11-22

### Fixed

- Fix `pepc power config --ppl2` failing on some system with a "PPL2 value out
  of range" error message.

## [1.4.40] - 2023-11-20

### Fixed

- Fix uncore module probing on non-Intel systems.

## [1.4.39] - 2023-11-19

### Added

- Add `--modules` and `--dies` options to all commands that support `--cores` option. The new
  options allow for specifying module and die numbers.

### Changed

- `pepc * info` commands do not print CPU numbers when a property has the same
  value for all CPUs. Instead, just "all CPUs" is printed. This makes output
  less cluttered.

## [1.4.38] - 2023-11-07

### Added

- Add `--mechanism` option, which can be used for specifying the mechanism for
  getting and setting pepc C-states, P-states, and Power options.
- Add `--list-mechanisms` option for listing all the available mechanisms.
- Add new `--frequencies` option for listing CPU frequencies acceptable but
  the Linux driver.
- Add new `cppc` mechanism, which can read ACPI CPPC CPU frequency data.

### Removed

- Remove `--epb-hw` and `--epp-hw` options. They are replaced with `--epb` and
  `-epp` plus the `--mechanism msr` options combination.
- Remove `--min-freq-hw` and `--max-freq-hw` options. They are replaced with
  `--min-freq` and `-max-freq` plus the `--mechanism msr` options combination.

### Changed

- The `pepc aspm info` command now has separate `--policy` and `--policies`
  options.

## [1.4.37] - 2023-10-25

### Fixed

- Fix regression in v1.4.36: `pepc cstates|pstates|power config` does not print
  information about changed options.

### Added

- Add `--pch-negotiation` option for `pepc cstates` command.

## [1.4.36] - 2023-10-18

### Fixed

- pepc cstates: when system has no C-states (e.g., booted with idle=poll), do
  not error out, just print that there are no C-states.

### Added

- pepc pstates: add "mdl" special uncore frequency value support.

## [1.4.35] - 2023-10-04

### Added

- Add `base_frequency` support for AMD systems.

## [1.4.34] - 2023-09-28

### Changed

- Improve scaling printed values with SI prefixes (e.g., print 2.44ms instead
  of 0.00244140625s.
- Improve readability by printing numeric values without using quotes.

## [1.4.33] - 2023-09-08

### Fixed

- Fix `pepc pstates info` output, group the properties by source.

### Added

- Add new methods to `CPUInfo` module to support `wult` project needs.

## [1.4.32] - 2023-08-17

### Removed

- pepc cstates info: remove `--pkg-cstate-limits`, `--pkg-cstate-limit-lock`,
  and `--pkg-cstate-limit-aliases` options. Now this information is printed
  with `--pkg-cstate-limit` option. This effectively reverts the corresponding
  change in v1.4.29.

## [1.4.31] - 2023-08-16

### Fixed

- Fix `pepc cstates config --cstates all` printing output.

## [1.4.30] - 2023-08-14

### Fixed

- Prevent `pepc pstates info` and `pepc power info` from printing unsupported
  properties when no properties are specified.

## [1.4.29] - 2023-07-31

### Fixed

- Fix a typo in the `pepc` `config` and `info` subcommands help text.

### Changed

- Group properties by source only when printing all properties. This
  partially reverts grouping introduced in version 1.4.28.
- Change `--cstates` option output format, the properties are now
  grouped by their source.
- Move "governors" from `--governor` option, to it own option `--governors`.
- Move package C-state limit lock, limits and aliases from option
  `--pkg-cstate-limit`, to their own options: `--pkg-cstate-limit-lock`,
  `--pkg-cstate-limits` and `--pkg-cstate-limit-aliases`.

## [1.4.28] - 2023-07-14

### Changed

- Change `info` sub-command output format, the properties are now
  grouped by their source.

## [1.4.27] - 2023-07-06

### Fixed

- Fix crash introduced in v1.4.26, which occurred when running `pepc`
  commands on hybrid CPUs.

## [1.4.26] - 2023-07-06

### Fixed

- Fix `--min-freq-hw` and `--max-freq-hw` options on hybrid CPUs.

## [1.4.25] - 2023-06-28

### Added

- Add `pepc topology --hybrid` option.

## [1.4.24] - 2023-06-23

### Changed

- Improve error messages about unsupported features.
- Add Niklas Neronin to project maintainers.

## [1.4.23] - 2023-06-16

### Changed

- Minor changes to support `wult` project.

## [1.4.22] - 2023-06-15

### Changed

- Minor changes to support `stats-collect` project.

## [1.4.21] - 2023-06-12

### Changed

- Minor updates in self-tests.

## [1.4.20] - 2023-06-07

### Fixed

- Fix scope for CStates properties `cstate_prewake`, `c1e_autopromote`.
  The scope for these properties is die on Cascade Lake AP.

## [1.4.19] - 2023-05-30

### Fixed

- Fix `--cstate-prewake` and `--c1e-autopromote` options scope: was "core",
  should be "package".

## [1.4.18] - 2023-05-25

### Added

- Add `--override-cpu-model` option to `pepc power/pstates/cstates`.
  This options can be used for overriding the CPU model.

## [1.4.17] - 2023-05-17

### Fixed

- Add workaround for inconsistent CPU frequency driver behavior on AMD
  systems. This fixes `pepc pstates config --max-freq max` failure on AMD
  systems.

## [1.4.16] - 2023-05-12

### Added

- Add `--tdp` option to `pepc power info`, for reading CPU package TDP.
- Add `pepc power` manual page.

### Changed

- Rename `pepc power` options by removing the `-hw` part from them.
- Install manual pages when using `pip install`.

## [1.4.15] - 2023-05-03

### Added

- New `pepc power` command. Currently supports only RAPL package power.

## [1.4.14] - 2023-04-27

### Changed

- Minor change related to process output parsing. Needed for the `wult`
  project.

## [1.4.13] - 2023-04-21

### Added

- Initial (may be not fully correct) Sierra Forest platform support.

## [1.4.12] - 2023-04-17

### Fixed

- Fix Debian build dependency for pytests to run in build environment
  (take 2).

## [1.4.11] - 2023-04-17

### Fixed

- Fix Debian build dependency for pytests to run in build environment.

## [1.4.10] - 2023-04-14

### Fixed

- Fix a crash in RHEL, caused by an empty line in `/etc/release`.

## [1.4.9] - 2023-04-11

### Fixed

- Fix scope for PStates properties `epb_hw`, `bus_clock` and CStates
  properties `c1_demotion`, `c1_undemotion`, `pkg_cstate_limit`. The scope
  for these properties is different on different systems.
- Fix scope for various MSR-based features, such as EPB, and C1 demotion:
  it is platform-dependent and was incorrect for some platforms
  (e.g., Knights Landing).

### Added

- Add `--bus-clock` option to `pepc pstates info` command.
- Extend split_csv_line() in Trivial.py.

## [1.4.8] - 2023-03-19

### Fixed

- Fixed Denverton and Snow Ridge package C-state limits.

### Changed

- Split `pepc` manual page on multiple per-command pages.
- Improve manual pages.
- Simplify `--help` output.

## [1.4.7] - 2023-03-16

### Changed

- pepc cstates info: print C-state description in addition to latency and
  target residency.

## [1.4.6] - 2023-03-15

- No user-visible changes. Technical release.

## [1.4.5] - 2023-03-15

- No user-visible changes. Technical release.

## [1.4.4] - 2023-03-15

### Changed

- Refine package C-states support for Granite Rapids Xeon.

## [1.4.3] - 2023-03-15

### Added

- Add package C-states support for Granite Rapids Xeon.

## [1.4.2] - 2023-03-15

### Fixed

- Fix errors handling regression introduced in v1.4.1.

## [1.4.1] - 2023-03-10

### Fixed

- Fix `pepc pstates` crash on old, pre-HWP systems.

## [1.4.0] - 2023-02-23

### Fixed

- When reading unsupported MSRs `pepc` tool will treat them as "not supported",
  instead of erroring.

### Changed

- Column `Die` is excluded from `pepc pstates info` default columns, on one
  die per package systems.
- Column `Module` is excluded from `pepc pstates info` default columns, on one
  core per module systems.

## [1.3.46] - 2023-02-06

### Fixed

- Fix `pepc [pc]states config` failure on systems that do not have the
  `systemctl` tool installed (e.g., some Yocto-based systems).

### Added

- Add `--core-siblings` option to all `pepc` commands.

### Removed

- Remove the `--ht-siblings` option of `pepc cpu-hotplug offline`. The
  `--core-siblings` option should be used instead.

## [1.3.45] - 2023-02-03

### Added

- Add partial Granite Rapids Xeon support.

## [1.3.44] - 2023-02-02

### Changed

- Improve `Systemctl` module to check if the `systemctl` tool is installed.

## [1.3.43] - 2023-01-27

### Fixed

- Fix `pepc cstates config --pkg-cstate-limit` option, take 2. The fix in
  version 1.3.42 did not work in some cases.

## [1.3.42] - 2023-01-20

### Fixed

- Fix `pepc cstates config --pkg-cstate-limit` option, it did not work
  correctly in some cases because we made wrong assumptions about MSR scope.

## [1.3.41] - 2023-01-09

### Added

- Add `-D`/`--dataset` option to `pepc`, it defines the dataset that will be
  used to emulate a host for running the command on.

## [1.3.40] - 2022-12-23

### Changed

- Minor changes required for the `wult` project.

## [1.3.39] - 2022-12-16

### Fixed

- Fix `pepc` crash on some system when it is run without arguments.

## [1.3.38] - 2022-12-16

### Fixed

- Revert changes in 1.3.37 due to them breaking dependent projects.

## [1.3.37] - 2022-12-16

### Fixed

- Fix `pepc` crash on some system when it is run without arguments.

## [1.3.36] - 2022-12-15

### Fixed

- Fix self-tests: they used real sysfs instead of emulated data in some cases.

## [1.3.35] - 2022-12-14

### Fixed

- Fix regression introduced in 1.3.34: `pepc cstates info` and
  `pepc pstates info` crashed with `ValueError` in some cases.
- Fix error when the `--epb` option is used on a system that does not support
  EPB.

### Added

- Add Grand Ridge SoC support.
- Add `--epb-hw` and `--epp-hw` options of `pepc pstates`, they can be used to
  access EPB/EPP via the MSR registers (instead of accessing via sysfs).

### Removed

- Remove the `--epb-policy` and `--epp-policy` options of `pepc pstates`. Now
  policy can be specified using the `--epb` and `--epp` options.

### Changed

- Change `--epb` and `--epp` options of `pepc pstates`: use sysfs instead of
  MSR. Access via MSR is now done using the `--epb-hw` and `--epp-hw` options.

## [1.3.34] - 2022-12-09

### Fixed

- pepc cstates: do not fail on systems that have no C-states.

## [1.3.33] - 2022-12-02

### Added

- Add `--online-only` option to `pepc topology info` command.
- Add `--columns` option to `pepc topology info` command.
- Add `module` level support to the `CPUInfo.py` module.
- Add Raptor and Meteor Lake support.

### Changed

- Change `pepc topology info` option `--order` to be case insensitive.

## [1.3.32] - 2022-11-29

### Fixed

- Fix regression introduced in 1.3.29: `pepc cstates config --pkg-cstate-limit`
  did not print anything on some systems.

## [1.3.31] - 2022-11-28

### Fixed

- Fix regression introduced in 1.3.29: `pepc cstates info --pkg-cstate-limit`
  did not print anything on some systems.

### Added

- Add `--cpus`, `--cores` and `--packages` options to `pepc topology info`
  command.

## [1.3.30] - 2022-11-25

### Fixed

- Fix regression introduced in 1.3.29: setting CPU frequency sometimes fails.

## [1.3.29] - 2022-11-23

### Fixed

- Fix `pepc pstates config/info --epp` option: it incorrectly assumed that EPP
  is per-package, even though it is per-CPU.
- Fix kernel `DEBUG_LOCKS_WARN_ON` warning caused by wult drivers.

### Added

- Add `pepc [pc]state info --yaml` option.
- Add `topology info` command that prints CPU topology information.

### Changed

- Remove `--save` and `--restore` option, add `pepc [pc]states save/restore`
  sub-commands instead.

## [1.3.28] - 2022-11-11

### Added

- Add `--save` -option to `pepc pstates info` and `pepc cstates info` commands.
- Add `--restore` -option to `pepc pstates config` and `pepc cstates config`
  commands.
- Add Emerald Rapids support.

## [1.3.27] - 2022-11-07

### Added

- Add options `--min-freq-hw` and `--max-freq-hw` to `pepc pstate info` command.
- pepc pstates: add "Pm" special frequency value support.

## [1.3.26] - 2022-11-02

### Changed

- minor changes needed to support the `wult` project.

## [1.3.25] - 2022-10-31

### Added

- pepc pstates: add "P1" and "Pn" special frequency values support. Now they
  can be used with `--min-freq` and `--max-freq` options.

### Changed

- pepc cpu-hotplug online/offline: rename the `--siblings` to `--ht-siblings`.

## [1.3.24] - 2022-10-28

### Added

- Add the `cstates config --intel-pstate-mode` option.

## [1.3.22] - 2022-10-12

### Fixed

- Do not try to read HWP-related features (like EPP) on non-HWP systems.

### Added

- Add and `intel_pstate` driver operation mode support (passive, active).

### Changed

- The "pepc [pc]state info" does not print information about unsupported
  commands any longer.

## [1.3.21] - 2022-09-29

### Fixed

- Fix bugs in tests.

### Added

- Add a couple of helper functions to the `Trivial` module, they are needed
  for the dependent `wult` project.

## [1.3.20] - 2022-09-21

### Added

- Add scope awareness to the `MSR.py` module. This speeds `pepc` commands that
  end up accessing MSR registers which have, say, package scope.

## [1.3.19] - 2022-09-19

### Added

- Alder Lake mobile support (CPU model 0xBE).

## [1.3.18] - 2022-09-16

### Changed

- Another minor update in `Exceptions.py` to satisfy `wult` project needs.

## [1.3.17] - 2022-09-08

### Added

- A minor update in `Exceptions.py` to satisfy `wult` project needs.

## [1.3.16] - 2022-09-07

### Added

- Added OS package information for the `libbpf` library.

## [1.3.15] - 2022-09-01

### Fixed

- Fix ASPM-related tests failures when they run on real HW (vs emulated).

### Added

- Add `cstates config --governor` option.

## [1.3.14] - 2022-08-16

### Fixed

- Fix `cpu info --turbo` failure on turbo-less systems.

## [1.3.13] - 2022-08-10

### Added

- Add Knights Landing/Mill package C-state limit table.

## [1.3.12] - 2022-08-01

### Added

- Add idle driver and governor options to `cstates info`.

## [1.3.11] - 2022-07-15

### Fixed

- Changed Sapphire Rapids PC6 limits: support retention and non-retention
  variants.

## [1.3.10] - 2022-07-06

### Changed

- Minor improvements required for RPM packaging.

## [1.3.9] - 2022-06-24

### Changed

- Add RPM packaging support.

## [1.3.8] - 2022-06-09

### Changed

- pepc: provide a python interpreter search capability dependent projects.

## [1.3.7] - 2022-06-03

### Changed

- pepc: fix in `abspath()`, which fixes the `wult` tool using pepc libraries.

## [1.3.6] - 2022-05-25

### Changed

- pepc: fix running commands in Ubuntu/`dash` (regression in 1.3.5)

## [1.3.5] - 2022-05-25

### Changed

- pepc: add per-property options to `cstates info` and `pstates info`.

## [1.3.4] - 2022-04-08

### Changed

- pepc cstates config: fix "bad C-state name" failures.
- pepc: improve error message if sub-command was not specified.

## [1.3.3] - 2022-04-08

### Changed

- pepc cstates config --pkg-cstate-limit: fix failures on some systems.

## [1.3.2] - 2022-04-07

### Changed

- pepc cstates config --epp <policy_name>: now fixed and works.
- pepc: fix EPP support on Broadwell-based systems.

## [1.3.1] - 2022-03-22

### Changed

- pepc: do not fail when used in `dash`.
- pepc: fix crash introduced in version 1.3.0.

## [1.3.0] - 2022-03-18

### Changed

- pepc pstates: re-implemented.
- pepc pstates: command-line options made consistent with `pepc cstates`.
- pepc cstates: added Alder Lake package C-state limits support.

## [1.2.4] - 2022-03-02

### Changed

- pepc: fix `pepc cstates config` crash in Ubuntu 20.04.3 LTS.

## [1.2.3] - 2022-02-19

### Changed

- pepc: fix errors on remote systems not using `intel_pstate` driver.

## [1.2.2] - 2022-02-18

### Changed

- pepc: fix crash on systems for which there are no package C-states aliases.

## [1.2.1] - 2022-02-14

### Changed

- pepc: fix case-sensitivity bugs.

## [1.2.0] - 2022-02-11

### Changed

- Merge the `cstate set` command into `cstate config`.
- Rename `aspm set` command to `aspm config`.
- Improve C-states information printing.
- Fixed `--cores` and `--packages` dependency for C-state commands.
- Fix and improve CPU onlining/offlining.

## [1.1.4] - 2022-01-28

### Changed

- pepc: fix file type markers in `lsdir()`, which fixes `wult scan`.

## [1.1.3] - 2021-11-12

### Changed

- pepc: python 3.8 crash fix.

## [1.1.2] - 2021-11-12

### Changed

- pepc: speed-up the C-state validation, required for wult tool.

## [1.1.1] - 2021-11-03

### Changed

- pepc: start tagging new releases, otherwise only very minor changes.

## [1.1.0] - 2021-10-29

### Changed

- pepc: first release.
