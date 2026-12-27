# Erosion reviews

## 2026-12-24, at cac8c01d

This review covered the documentation alone.

- Fixed: six README tables repeated the details chapter per dependency type.
- Fixed: the README and the log-message index both listed why Update-time did not run a package manager, and they differed.
- Fixed: `CONTRIBUTING.md` did not say how to work on this project.
- Fixed: the changelog of 0.0.72 left out the renamed log messages.
- Fixed: `publiccode.yml` was out of date, and `pyproject.toml` said beta where the README says alpha.
- Fixed: the README explained redundant markers in too much detail.
- Fixed: `docs/architecture.md` did not draw `package_managers/python/uv` and `package_managers/python/pdm`.

## 2026-12-24, at cac8c01d

This review covered the whole code base, with v0.0.63 as the baseline.

- Fixed: Update-time did not log why a tool failed where the tool wrote to stdout as well, and Poetry ran with an option that hid why it failed.
- Fixed: the log said "Not running uv" for a project whose lock files or tables name other package managers.
- Fixed: the message `cooldown-set-by-project` also appeared for a cooldown set outside the project, so it is now `cooldown-already-set`.
- Fixed: `tools/rename.py` did by hand what ty's language server does.
- Fixed: `updaters/uv_pins.py` checked the dependencies of every Python project, so it is now `updaters/python_dependency_checks.py`.
- Fixed: `package_managers/python/pdm` was a package that held one module.
- Fixed: `Threshold` in `domain/marker.py` also held a cooldown and an update level, so it is now `Override`.
- Fixed: `by_package` in `domain/reference.py` groups by the normalized name of a Python package, so it is now `by_python_package`.
- Fixed: the `markers` layer held the parser of the marker language and the report on a reference's markers, so the parser is now in `domain` and the report in `references`.

## 2026-12-27, at f51b9148

This review covered the whole code base, with cac8c01d as the baseline.

- Fixed: a dependency that the root of a uv workspace sources was checked, and its pin updated, as a release on PyPI where a compiled requirements file involved the project.
- Fixed: 13 architecture rules would have passed without checking anything if the module they name had been renamed.
- Fixed: each marker policy with a rule for levels repeated the reason of its bound.
- Fixed: the README explained the cooldown of each Python package manager in paragraphs of its own.
- Fixed: `_update_package_jsons` updated the files, joined them to their locks, and reported on them in one function.
- Fixed: `package_managers/python/uv/uv.py` held uv's cooldown, so it is now `cooldown.py`.
- Fixed: `tests/update_time/registry.py` held the shared tests of the image updaters as well as the fake registry.
- Fixed: the pre-commit hook for the README skipped most of the files the README is generated from.
- Fixed: the repository root held a stray copy of `.claude/settings.json`.
- Fixed: 40 tests of five updaters repeated tests of the code that the updaters share.
- Fixed: 16 tests in `test_log.py` repeated the text of messages that `docs/log-messages.md` shows.
- Fixed: the updaters of `.nvmrc` and `.python-version` each kept a version within the project's range in code of their own.
- Fixed: `manifests/pom_xml.py` checked at each lookup of a child element whether the element was missing.
- Fixed: `_update_yaml_files` took a regular expression and a logger that every caller passed the same value for.
- Fixed: each marker policy had to wrap the reason of its bound in `bound_decides_nothing`.
- Fixed: this review's skill did not ask for docstrings that break the criteria in `.claude/CLAUDE.md`.
- Declined: a marker can be reported as redundant for the wrong reason where the root of its uv workspace lies outside the scan. Both reasons for not running uv are true, and the wrong reason only shows in a rare setup.
