# wrapper-16: a narrow public surface, and the core is the one implementation

**Rule.** The wrapper exports a short list of names, and everything else lives in `invisible_core`.
- `__init__.py` re-exports `InvisiblePlaywright`, `launch_server`, `launch_server_async`, `RemoteServer`, `ensure_binary`, `ensure_geoip_mmdb`, `get_default_stealth_prefs`, `get_default_args`, `GeoTimezoneError`, `BINARY_VERSION`, `FIREFOX_UPSTREAM_VERSION`, `__version__` and `__install_record_version__`.
- The rest of the geo and language surface is imported from `invisible_core`.
- The modules `_geo`, `_headless`, `_proxy`, `_webgl_personas`, `config`, `constants`, `download` and `prefs` do not exist in the wrapper. They are imported from `invisible_core`, so there is one implementation. Copying the bindings would duplicate the classes and break `isinstance`.

**Enforced by.** `tests/test_no_legacy_in_the_wrapper.py::test_a_module_that_only_forwarded_to_the_core_is_not_back` fails when one of those modules comes back. `::test_no_module_of_the_package_hands_its_name_to_another_module` fails when a module of the wrapper replaces itself with a module of the core. `::test_the_package_root_does_not_re_export_what_the_core_dropped` fails when the root of the package exports `resolve_session_timezone`, a name the core dropped. `::test_no_file_of_the_wrapper_imports_a_name_the_core_removed` fails when a file of the wrapper imports such a name. `tests/test_imports.py::test_dunder_all_is_complete` fails when a name of `__all__` is missing from the package.

**Why.** Whoever needs the full geo surface imports the core directly. Geo and language functions stay in one place, the core. A second copy of a class in the wrapper is a different class, so `isinstance` against the one of the core fails.

**Files.** `src/invisible_playwright/__init__.py`.

**Don't.**
- Add a geo or a language symbol to the wrapper.
- Recreate the removed modules in the wrapper, or copy the bindings of `invisible_core`.
