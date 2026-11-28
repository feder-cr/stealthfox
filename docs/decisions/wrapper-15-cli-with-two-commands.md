# wrapper-15: the CLI has two commands, and no cache management

**Rule.** The command line has `fetch` and `version`, and says the truth about the engine and the core in use.
- The only subcommands are `fetch` and `version`. The CLI has no `--deep` on `fetch`, and no `doctor`, `path`, `clear-cache` or `--force`. A removed subcommand fails with a nonzero exit code and is not ignored.
- `fetch` checks every cached engine against the seal and prints the ones that do not match on stderr. It then calls `ensure_binary`, asks the core for a newer security state, and prints the path of the engine as its last line. A failure of the security state is a warning: it changes neither the exit code nor the last line.
- `version` prints the version of the wrapper, the version of the core read from the live seal, the tag, the Firefox version, the build id, the digest of the seal, and the two roots on disk, the engines and the state. When the install record of the core differs from the live one, it adds `STALE RECORD`.
- The version of the wrapper is the one of the code. A normal install shows the version of the install record. An editable install shows the version of its source tree with the segment `+editable`. The two are told apart by `direct_url.json`, not by `__file__`. The CLI uses the same rule for the version of the wrapper.

**Enforced by.** `tests/test_cli.py::test_the_cli_offers_exactly_two_commands` and `::test_a_removed_subcommand_is_refused_rather_than_silently_ignored` fail when a command is added, or a removed one is accepted. `::test_fetch_takes_no_arguments` fails when `fetch` gets an argument. `::test_fetch_prints_the_path_as_its_last_line`, `::test_a_failing_security_state_is_a_warning_and_changes_neither_the_exit_nor_the_last_line` and `::test_a_mismatching_cached_tree_is_reported_but_does_not_stop_the_fetch` fail when the output or the exit code of `fetch` changes. `tests/test_version.py::test_version_subcommand_prints_real_version` fails when `version` stops printing the wrapper, the core, the engine and the seal. `tests/test_the_version_describes_the_code.py::test_an_editable_install_reports_what_its_tree_says`, `::test_an_editable_tree_is_never_mistaken_for_the_release` and `::test_a_normal_install_is_not_second_guessed` fail when the version of an install is read from the wrong source. `::test_no_module_in_this_package_types_a_version` fails when a version is typed in a module of the package.

**Why.** The cache of the engine is shared with other consumers of the core, so the wrapper has no command that prunes it. The version a bug report carries has to describe the code that ran, and an install record freezes at install time while an editable tree keeps moving.

**Files.** `src/invisible_playwright/cli.py`, `src/invisible_playwright/_version.py`.

**Don't.**
- Add `doctor`, `path`, `clear-cache`, `--force` or a `--deep` option.
- Use `__file__` to tell whether an install is editable.
- Print a version of the wrapper that comes from the install record of an editable install.
