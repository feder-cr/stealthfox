# Source of the fixture of run 47107160488

- what: Linux, the A/B verdict (`diff.json`) of the host oracle in the candidate run
- repository: oss-invisible/firefox_antidetect_patch
- run: 47107160488

| fixture | origin file | sha256 of the origin file | sha256 of the fixture | bytes |
|---|---|---|---|---|
| diff-47107160488.json | diff.json | 571753a3327ea12be407bc19213a6b9dfdc482ecaf280bc493b7dad877bc08be (286470 bytes) | 286cd6c74c5d8c56776aa8ae3614b6617dc4bab913979af40a98daf5aa709ea5 | 286347 |

## Reduction

It is the same as for the fixtures of tests/data/ab_host_aa. Nothing else of the file changes.

- **Home folder.** The first folder under `/home/` becomes the same name under `/var/`, in every path, and the `user_root` of the file goes with it (`\home` becomes `\var`). The origin file holds no `/var/` path, so the folder is still found only through `user_root`, and the rows the script derives keep the same names.
- **Public addresses.** These become addresses of 203.0.113.0/24, one to one and in numeric order, from `.1`. There are 4 of them, all in the warm-up `net` of the two sides, and no rule reads them.

The rows of `ci/ab-host-expected.json` are the output of `scripts/ci_ab_retail.py host-only` on this fixture, so their `diff_sha256` is the fixture's.
