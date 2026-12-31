# Run a recipe of a package with `just PACKAGE RECIPE`, such as `just update-time verify`.

# Update the dependencies of a software repository.
mod update-time 'packages/update-time'

_default:
    @just --list

# Format the Python code and report what the linter finds, which the hook in `.claude/settings.json` runs after an edit.
[private]
format-after-edit: update-time::format-after-edit
