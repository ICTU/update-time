# Run a recipe of a package with `just PACKAGE RECIPE`, such as `just update-time verify`.

# Update the dependencies of a software repository.
mod update-time 'packages/update-time'

# Check that the tests of a Python project guard its behaviour.
mod mutation-time 'packages/mutation-time'

# Refactor Python code.
mod refactor-time 'packages/refactor-time'

_default:
    @just --list

# Format the Python code and report what the linter finds, which the hook in `.claude/settings.json` runs after an edit.
[parallel]
[private]
format-after-edit: update-time::format-after-edit mutation-time::format-after-edit refactor-time::format-after-edit

# Audit the GitHub Actions workflows with zizmor, which Update-time's environment provides as the root has none.
zizmor: update-time::install-py-dependencies
    @uv run --quiet --no-sync --project packages/update-time zizmor --no-progress --quiet .github/workflows

# Run everything in CI, for the repository and for each package, also after one of them fails.
_ci:
    #!/usr/bin/env bash
    status=0
    echo "=== zizmor ===" >&2
    just zizmor || status=1
    for justfile in packages/*/justfile; do
        package=$(basename "$(dirname "$justfile")")
        echo "=== $package ===" >&2
        just "$package" _ci || status=1
    done
    exit $status
