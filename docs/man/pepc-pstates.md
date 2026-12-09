<!--
-*- coding: utf-8 -*-
vim: ts=4 sw=4 tw=100 et ai si

This file is converted to a man page using pandoc. The ":   " prefix uses the
pandoc definition list syntax to produce proper option entries in the man output.
-->

# Command *pstates*

## General Options

**-h**

:   Show a short help message and exit.

**-q**

:   Be quiet (print only important messages like warnings).

**-d**

:   Print debugging information.

**--debug-modules** *MODNAME[,MODNAME1,...]*

:   The `-d` option enables all debug messages. This option limits them to the specified
    modules. For example, `-d --debug-modules MSR` will only show debug messages from the
    `MSR` module.

**--version**

:   Print the version number and exit.

**-H** *HOSTNAME*, **--host** *HOSTNAME*

:   Host name or IP address of the target system. The pepc command will be executed on this system
    using SSH, instead of running it locally. If not specified, the command will be run locally.

**-U** *USERNAME*, **--username** *USERNAME*

:   Name of the user to use for logging into the remote host over SSH. By default, look up the
    user name in SSH configuration files. If not found, use the current user name.

**-K** *PRIVKEY*, **--priv-key** *PRIVKEY*

:   Path to the private SSH key for logging into the remote host. If not specified, keys
    configured for the host in SSH configuration files (e.g. `~/.ssh/config`) are used. If no keys
    are configured there, standard key files (e.g. `~/.ssh/id_rsa`) and the SSH agent are tried.

**-D** *DATASET*, **--dataset** *DATASET*

:   This option is for debugging and testing. It specifies the dataset to use for emulating the host
    for running the command on. The datasets are available in `pepc` source code repository.

    The argument can be a dataset path or name. If specified by name, the following locations are
    searched for the dataset.

    1. `./tests/emul-data` in the program directory
    2. `$PEPC_DATA_PATH/tests/emul-data`
    3. `$VIRTUAL_ENV/share/pepc/tests/emul-data`
    4. `$HOME/.local/share/pepc/tests/emul-data`
    5. `/usr/local/share/pepc/tests/emul-data`
    6. `/usr/share/pepc/tests/emul-data`

**--force-color**

:   Force colorized output even if the output stream is not a terminal (adds ANSI escape codes).

**--print-man-path**

:   Print the pepc manual pages directory path and exit. Add this path to the `MANPATH`
    environment variable to make the manual pages available to the `man` tool.

**--override-cpu-model** *VFM*

:   For debugging and testing only. Override the target host CPU model and force pepc to treat
    the host as a specific CPU model. The format is `[<Vendor>:][<Family>:]<Model>`, where
    `<Vendor>` is the CPU vendor (e.g., `GenuineIntel` or `AuthenticAMD`), `<Family>` is the CPU
    family (e.g., 6), and `<Model>` is the CPU model (e.g., 0x8F). Example:
    `GenuineIntel:6:0x8F` treats the target as a Sapphire Rapids Xeon. Vendor and family are
    optional. If omitted, the target host values are used. Family and model can be specified in
    decimal or hexadecimal format.

## Target CPU Specification Options

All subcommands (`info`, `config`) support the following target CPU specification options.

**--cpus** *CPUS*

:   The list can include individual CPU numbers and CPU number ranges. For example, `1-4,7,8,10-12`
    would mean CPUs 1 to 4, CPUs 7, 8, and 10 to 12. Use the special keyword `all` to specify all
    CPUs.

**--cores** *CORES*

:   The list can include individual core numbers and core number ranges. For example,
    `1-4,7,8,10-12` would mean cores 1 to 4, cores 7, 8, and 10 to 12. Use the special keyword `all`
    to specify all cores. Core numbers are relative to the package.

**--modules** *MODULES*

:   The list can include individual module numbers and module number ranges. For example, `0,2-5`
    would mean module 0 and modules 2, 3, 4, and 5. Use the special keyword `all` to specify all
    modules. Note that unlike core and die numbers, module numbers are absolute.

**--dies** *DIES*

:   The list can include individual die numbers and die number ranges. For example, `0-3,5` would
    mean dies 0 to 3, and die 5. Use the special keyword `all` to specify all dies. On some systems,
    die numbers are globally unique, while on other systems they are relative to the package.

**--packages** *PACKAGES*

:   The list can include individual package numbers and package number ranges. For example, `0,2-4`
    would mean package 0 and packages 2 to 4. Use the special keyword `all` to specify all packages.

**--core-siblings** *CORE_SIBLINGS*

:   Core siblings are CPUs sharing the same core. The list can include individual core sibling
    indices or index ranges. For example, if a core includes CPUs 3 and 4, index 0 would mean CPU 3
    and index 1 would mean CPU 4. This option can only be used to reference online CPUs, because
    Linux does not provide topology information for offline CPUs. In the example with CPUs 3 and 4,
    if CPU 3 was offline, then index 0 would mean CPU 4.

**--module-siblings** *MODULE_SIBLINGS*

:   Module siblings are CPUs sharing the same module. The list can include individual module sibling
    indices or index ranges. For example, if a module includes CPUs 3, 4, 5, and 6, index 0 would
    mean CPU 3, index 1 would mean CPU 4, index 2 would mean CPU 5, and index 3 would mean CPU 6.
    This option can only be used to reference online CPUs, because Linux does not provide topology
    information for offline CPUs. In the example with CPUs 3, 4, 5, and 6, if CPU 4 was offline,
    then index 1 would mean CPU 5, index 2 would mean CPU 6, and index 3 would be invalid.

## Subcommand *info*

Retrieve CPU P-states information for specified CPUs. By default, display all details for all CPUs.
Use target CPU specification options to define a subset of CPUs, cores, dies, or packages.

**-m** *MECHANISMS*, **--mechanisms** *MECHANISMS*

:   A comma-separated list of mechanisms for retrieving information. Use `--list-mechanisms` to view
    available mechanisms. Many options support only one mechanism (e.g., `sysfs`), while others may
    support multiple (e.g., `sysfs` and `msr`). Mechanisms are tried in the specified order. By
    default, all mechanisms are allowed, and the most preferred ones are tried first.

**--list-mechanisms**

:   Display available mechanisms for retrieving CPU P-states information.

**--min-freq**

:   Retrieve the minimum CPU frequency from
    `/sys/devices/system/cpu/cpu<N>/cpufreq/scaling_min_freq`.

**--max-freq**

:   Retrieve the maximum CPU frequency from
    `/sys/devices/system/cpu/cpu<N>/cpufreq/scaling_max_freq`.

**--min-freq-limit**

:   Retrieve the minimum supported CPU frequency from
    `/sys/devices/system/cpu/cpu<N>/cpufreq/cpuinfo_min_freq`.

**--max-freq-limit**

:   Retrieve the maximum supported CPU frequency from
    `/sys/devices/system/cpu/cpu<N>/cpufreq/cpuinfo_max_freq`.

**--hwp**

:   Check if hardware power management is enabled. When enabled, CPUs can scale their frequency
    automatically without OS involvement. Mechanism: `msr`, reads `MSR_PM_ENABLE` (0x770), bit 0.
    This setting has global scope.

**--frequencies**

:   List CPU frequencies supported by the Linux kernel for `--min-freq` and `--max-freq` options. If
    `/sys/devices/system/cpu/cpufreq/policy<N>/scaling_available_frequencies` is available
    (usually the case with the `acpi_cpufreq` driver), retrieve the data from there. Otherwise, in
    the case of an Intel platform, assume that all frequencies from `--min-freq-limit` to
    `--max-freq-limit` are available with a step equal to `--bus-clock`.

**--base-freq**

:   Retrieve the base CPU frequency from
    `/sys/devices/system/cpu/cpu<N>/cpufreq/base_frequency`. If the file is unavailable, it
    falls back to `/sys/devices/system/cpu/cpu<N>/cpufreq/bios_limit`.

**--fixed-base-freq**

:   Retrieve the CPU fixed base frequency from `MSR_PLATFORM_INFO` (0xCE), bits 15:8.

**--bus-clock**

:   Retrieve the bus clock frequency, one of the CPU reference clocks. The `msr` mechanism reads
    `MSR_FSB_FREQ` (0xCD), bits 2:0, for legacy Intel platforms. For modern Intel platforms, the
    `doc` mechanism assumes a 100MHz bus clock.

**--turbo**

:   Check if turbo is enabled or disabled. When enabled, CPUs can run at frequencies above the base
    frequency if allowed by the OS and thermal conditions. Reads the sysfs file of the CPU
    frequency driver: `/sys/devices/system/cpu/intel_pstate/no_turbo` for `intel_pstate`, and
    `/sys/devices/system/cpu/cpufreq/boost` for `acpi-cpufreq`. The setting has global scope.

**--epp**

:   Retrieve EPP (Energy Performance Preference) using `sysfs` (preferred) or `msr` mechanisms. EPP
    is a hint to the CPU on energy efficiency versus performance. On Intel CPUs, both `msr` and
    `sysfs` mechanisms are supported with values ranging from 0-255 (maximum energy efficiency to
    maximum performance) or policy names (`sysfs` mechanism only). On AMD CPUs, only `sysfs` is
    supported with policy names only. The `sysfs` mechanism reads
    `/sys/devices/system/cpu/cpufreq/policy<N>/energy_performance_preference`, while the `msr`
    mechanism reads `MSR_HWP_REQUEST` (0x774), bits 31:24.

**--epb**

:   Retrieve EPB (Energy Performance Bias) using `sysfs` (preferred) or `msr` mechanisms. EPB is a
    hint to the CPU on energy efficiency versus performance. The value ranges from 0-15 (maximum
    performance to maximum energy efficiency) or can be a policy name (supported by `sysfs` only).
    The `sysfs` mechanism reads `/sys/devices/system/cpu/cpu<N>/power/energy_perf_bias`, while
    the `msr` mechanism reads `MSR_ENERGY_PERF_BIAS` (0x1B0), bits 3:0.

**--driver**

:   Retrieve the CPU frequency driver name. The driver enumerates and manages CPU P-states on the
    platform. The name is read from `/sys/devices/system/cpu/cpufreq/policy<N>/scaling_driver`.
    While sysfs provides a per-CPU API, Intel platforms use a single driver.

**--intel-pstate-mode**

:   Retrieve the `intel_pstate` driver mode: `active`, `passive`, or `off`. In `active` mode, custom
    `intel_pstate` governors are used. In `passive` mode, generic Linux governors are employed. The
    mode is read from `/sys/devices/system/cpu/intel_pstate/status`.

**--governor**

:   Retrieve the CPU frequency governor, which determines the P-state based on CPU load and other
    factors. The governor name is read from
    `/sys/devices/system/cpu/cpufreq/policy<N>/scaling_governor`.

**--governors**

:   Retrieve the list of available CPU frequency governors. Governors determine the P-state of a CPU
    based on its activity and other factors, each implementing a unique selection policy. Available
    governors are listed in
    `/sys/devices/system/cpu/cpufreq/policy<N>/scaling_available_governors`.

**--cppc-lowest-perf**

:   Retrieve the ACPI CPPC lowest performance level value for specified CPUs from
    `/sys/devices/system/cpu/cpu<N>/acpi_cppc/lowest_perf`.

**--cppc-lowest-nonlinear-perf**

:   Retrieve the ACPI CPPC lowest nonlinear performance level value for specified CPUs from
    `/sys/devices/system/cpu/cpu<N>/acpi_cppc/lowest_nonlinear_perf`.

**--cppc-guaranteed-perf**

:   Retrieve the ACPI CPPC guaranteed performance level value for specified CPUs from
    `/sys/devices/system/cpu/cpu<N>/acpi_cppc/guaranteed_perf`.

**--cppc-nominal-perf**

:   Retrieve the ACPI CPPC nominal performance level value for specified CPUs from
    `/sys/devices/system/cpu/cpu<N>/acpi_cppc/nominal_perf`.

**--cppc-highest-perf**

:   Retrieve the ACPI CPPC highest performance level value for specified CPUs from
    `/sys/devices/system/cpu/cpu<N>/acpi_cppc/highest_perf`.

**--cppc-nominal-freq**

:   Retrieve the ACPI CPPC nominal frequency for specified CPUs from
    `/sys/devices/system/cpu/cpu<N>/acpi_cppc/nominal_freq`.

**--hwp-lowest-perf**

:   Retrieve the HWP lowest performance level for specified CPUs. Reads `MSR_HWP_CAPABILITIES`
    (0x771), bits 31:24.

**--hwp-efficient-perf**

:   Retrieve the HWP most efficient performance level for specified CPUs. Reads
    `MSR_HWP_CAPABILITIES` (0x771), bits 23:16.

**--hwp-guaranteed-perf**

:   Retrieve the HWP guaranteed performance level for specified CPUs. Reads `MSR_HWP_CAPABILITIES`
    (0x771), bits 15:8.

**--hwp-highest-perf**

:   Retrieve the HWP highest performance level for specified CPUs. Reads `MSR_HWP_CAPABILITIES`
    (0x771), bits 7:0.

**--hwp-min-perf**

:   Retrieve the minimum HWP performance level for specified CPUs. Reads `MSR_HWP_REQUEST`
    (0x774), bits 7:0. If package-level control is enabled, reads from `MSR_HWP_REQUEST_PKG`
    (0x772) instead.

**--hwp-max-perf**

:   Retrieve the maximum HWP performance level for specified CPUs. Reads `MSR_HWP_REQUEST`
    (0x774), bits 15:8. If package-level control is enabled, reads from `MSR_HWP_REQUEST_PKG`
    (0x772) instead.

**--yaml**

:   Display output in YAML format.

## Subcommand *config*

Configure CPU P-states for specified CPUs. If no parameter is provided, the current value(s) will be
displayed. Use target CPU specification options to define the subset of CPUs, cores, dies, or
packages.

**-m** *MECHANISMS*, **--mechanisms** *MECHANISMS*

:   A comma-separated list of mechanisms allowed for configuring CPU P-states. Use
    `--list-mechanisms` to view available mechanisms. Many options support only one mechanism (e.g.,
    `sysfs`), while some support multiple (e.g., `sysfs` and `msr`). Mechanisms are tried in the
    specified order. By default, all mechanisms are allowed, and the most preferred ones are tried
    first.

**--list-mechanisms**

:   Display available mechanisms for configuring CPU P-states.

**--min-freq** *[MIN_FREQ]*

:   Set the minimum CPU frequency via
    `/sys/devices/system/cpu/cpu<N>/cpufreq/scaling_min_freq`. The default unit is `Hz`, but
    `kHz`, `MHz`, and `GHz` can also be used (for example "900MHz").

    The following special values can also be used.

    - **min**: Minimum frequency supported by the Linux CPU frequency driver (see
      `--min-freq-limit`).
    - **max**: Maximum frequency supported by the Linux CPU frequency driver (see
      `--max-freq-limit`).
    - **base**, **hfm**: Base CPU frequency (see `--base-freq`).

**--max-freq** *[MAX_FREQ]*

:   Similar to `--min-freq`, but sets the maximum CPU frequency via
    `/sys/devices/system/cpu/cpu<N>/cpufreq/scaling_max_freq`.

**--turbo** *[on|off]*

:   Toggle turbo mode globally via sysfs. When enabled, CPUs can exceed the base frequency if
    allowed by the OS and thermal conditions. In the case of the `intel_pstate` driver, use
    `/sys/devices/system/cpu/intel_pstate/no_turbo`. In the case of the `acpi-cpufreq` driver, use
    `/sys/devices/system/cpu/cpufreq/boost`.

**--epp** *[EPP]*

:   Set EPP (Energy Performance Preference) using `sysfs` (preferred) or `msr` mechanisms. EPP is a
    hint to the CPU on energy efficiency versus performance. The value ranges from 0-255 (maximum
    energy efficiency to maximum performance) or can be a policy name (supported by `sysfs` only).
    The `sysfs` mechanism writes to
    `/sys/devices/system/cpu/cpufreq/policy<N>/energy_performance_preference`, while the `msr`
    mechanism writes to `MSR_HWP_REQUEST` (0x774), bits 31:24.

**--epb** *[EPB]*

:   Set EPB (Energy Performance Bias) using `sysfs` (preferred) or `msr` mechanisms. EPB is a hint
    to the CPU on energy efficiency versus performance. The value ranges from 0-15 (maximum
    performance to maximum energy efficiency) or can be a policy name (supported by `sysfs` only).
    The `sysfs` mechanism writes to `/sys/devices/system/cpu/cpu<N>/power/energy_perf_bias`,
    while the `msr` mechanism writes to `MSR_ENERGY_PERF_BIAS` (0x1B0), bits 3:0.

**--intel-pstate-mode** *[INTEL_PSTATE_MODE]*

:   Set the `intel_pstate` driver mode: `active`, `passive`, or `off`. In `active` mode, custom
    `intel_pstate` governors are used. In `passive` mode, generic Linux governors are employed.
    Writes to `/sys/devices/system/cpu/intel_pstate/status`.

**--governor** *[GOVERNOR]*

:   Set the CPU frequency governor, which determines the P-state based on CPU load and other
    factors. Writes to `/sys/devices/system/cpu/cpufreq/policy<N>/scaling_governor`.

**--hwp-min-perf** *[HWP_MIN_PERF]*

:   Set the minimum HWP performance level for specified CPUs. Writes to `MSR_HWP_REQUEST` (0x774),
    bits 7:0. If package-level control is enabled, it is overridden to allow per-CPU control.

**--hwp-max-perf** *[HWP_MAX_PERF]*

:   Set the maximum HWP performance level for specified CPUs. Writes to `MSR_HWP_REQUEST` (0x774),
    bits 15:8. If package-level control is enabled, it is overridden to allow per-CPU control.
