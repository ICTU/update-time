# Run a recipe of a package with `just PACKAGE RECIPE`, such as `just update-time verify`.

import 'shared/repository.just'

# The root of the repository.
repository := "."

# The prose that no package holds: the Markdown files in the root, the guidelines, and the skills.
prose := "*.md .claude/CLAUDE.md .claude/skills"

# Update the dependencies of a software repository.
mod update-time 'packages/update-time'

# Check that the tests of a Python project guard its behaviour.
mod mutation-time 'packages/mutation-time'

# Refactor Python code.
mod refactor-time 'packages/refactor-time'

# Test and check the code the packages share.
mod shared

# Report where the packages use a name, and how many usages it has. See `just help usages`.
usages name: install-py-dependencies
    {{ uv_run }} refactor-time usages "$@"

[private]
usages-help: install-py-dependencies
    {{ uv_run }} refactor-time usages --help

# Rename a name everywhere the packages use it. See `just help rename`.
rename old new: install-py-dependencies
    {{ uv_run }} refactor-time rename "$@"

[private]
rename-help: install-py-dependencies
    {{ uv_run }} refactor-time rename --help

# Update direct and indirect dependencies in the whole repository, with Update-time from the working tree. Set GITHUB_TOKEN, DOCKER_HUB_USERNAME, and DOCKER_HUB_TOKEN to prevent hitting rate limits. Without Maven on the path, the run reports an error for each pom.xml it finds and leaves that pom as it is.
update-dependencies *args: install-py-dependencies
    {{ uv_run }} update-time "$@"

alias update-deps := update-dependencies

# Format the Python code and report what the linter finds, which the hook in `.claude/settings.json` runs after an edit.
[parallel]
[private]
format-after-edit: update-time::format-after-edit mutation-time::format-after-edit refactor-time::format-after-edit shared::format-after-edit

# Run the checks of the whole repository, without the ones of each package.
check: repository-checks

# Format the code of each package and the code they share, then run the tests, and the checks of those and of the repository.
verify: install-nltk-data install-vale-styles format test-and-check

# Format and lint-fix the Python code.
[parallel]
[private]
format: update-time::format mutation-time::format refactor-time::format shared::format

# Run the tests and the checks at the same time, also after one of them fails.
[parallel]
[private]
test-and-check: repository-checks-if-changed update-time::test-and-check mutation-time::test-and-check refactor-time::test-and-check shared::test-and-check

# Format the pyproject.toml files and the justfiles.
fix: install-py-dependencies
    {{ fix_repository }}

# Check that the modules of each package import where only the package is installed. The environment the packages share hides a dependency that a package does not declare.
[parallel]
check-wheels: (check-wheel "mutation-time" "[audit]") (check-wheel "refactor-time") (check-wheel "update-time")

# Build the wheel of a package, install it with its extras in an environment of its own, and import every module it holds.
# This doesn't use `uv_run`, since the environment the packages share holds the dependencies of all of them. The check
# misses a dependency that another one brings in, and a module that needs an extra without saying so.
[private]
check-wheel package extras="":
    #!/usr/bin/env bash
    set -euo pipefail
    wheels=$(mktemp -d "${TMPDIR:-/tmp}/wheels.XXXXXX"); trap 'rm -rf "$wheels"' EXIT
    uv build --quiet --wheel --package "{{ package }}" --out-dir "$wheels"
    uv run --quiet --isolated --no-project --with "{{ package }}{{ extras }} @ file://$(echo "$wheels"/*.whl)" python -I -c '
    import importlib, pkgutil, sys
    package = importlib.import_module(sys.argv[1].replace("-", "_"))
    modules = [importlib.import_module(module.name) for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")]
    for module in modules:
        for name in list(vars(module)):
            getattr(module, name)  # Loads what a lazy import names
    modules or sys.exit(f"Error: the wheel of {sys.argv[1]} holds no modules")
    print(f"check-wheel {sys.argv[1]} PASS ({len(modules)} modules)")
    ' "{{ package }}"

# Run everything in CI, for the repository, for each package, and for the code they share, also after one of them fails.
_ci:
    #!/usr/bin/env bash
    status=0
    echo "=== check ===" >&2
    just check || status=1
    echo "=== check-wheels ===" >&2
    just check-wheels || status=1
    for justfile in packages/*/justfile shared/justfile; do
        folder=$(basename "$(dirname "$justfile")")
        echo "=== $folder ===" >&2
        just "$folder" _ci || status=1
    done
    exit $status
