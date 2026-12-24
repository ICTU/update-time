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
