# Run a recipe of a package with `just PACKAGE RECIPE`, such as `just update-time verify`.

set positional-arguments

# Update the dependencies of a software repository.
mod update-time 'packages/update-time'

# Check that the tests of a Python project guard its behaviour.
mod mutation-time 'packages/mutation-time'

# Refactor Python code.
mod refactor-time 'packages/refactor-time'

# Test and check the code the packages share.
mod shared

_default:
    @just --list

# List all recipes, or show usage (options and arguments) for one recipe, e.g. `just help rename`.
help recipe="":
    @if [ -z "{{ recipe }}" ]; then just --list; \
    else just --usage {{ recipe }}; \
    if just --show {{ recipe }}-help > /dev/null 2>&1; then just {{ recipe }}-help; fi; fi

# Run a tool from the environment the packages share, which `install-py-dependencies` of any package syncs.
uv_run := "uv run --quiet --no-sync"

# Report where the packages use a name, and how many usages it has. See `just help usages`.
usages name: update-time::install-py-dependencies
    @{{ uv_run }} refactor-time usages "$@"

[private]
usages-help: update-time::install-py-dependencies
    @{{ uv_run }} refactor-time usages --help

# Rename a name everywhere the packages use it. See `just help rename`.
rename old new: update-time::install-py-dependencies
    @{{ uv_run }} refactor-time rename "$@"

[private]
rename-help: update-time::install-py-dependencies
    @{{ uv_run }} refactor-time rename --help

# Update direct and indirect dependencies in the whole repository, with Update-time from the working tree. Set GITHUB_TOKEN, DOCKER_HUB_USERNAME, and DOCKER_HUB_TOKEN to prevent hitting rate limits. Without Maven on the path, the run reports an error for each pom.xml it finds and leaves that pom as it is.
update-dependencies *args: update-time::install-py-dependencies
    @{{ uv_run }} update-time "$@"

alias update-deps := update-dependencies

# Format the Python code and report what the linter finds, which the hook in `.claude/settings.json` runs after an edit.
[parallel]
[private]
format-after-edit: update-time::format-after-edit mutation-time::format-after-edit refactor-time::format-after-edit shared::format-after-edit

# Audit the GitHub Actions workflows with zizmor.
zizmor: update-time::install-py-dependencies
    @{{ uv_run }} zizmor --no-progress --quiet .github/workflows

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
    echo "=== zizmor ===" >&2
    just zizmor || status=1
    echo "=== check-wheels ===" >&2
    just check-wheels || status=1
    for justfile in packages/*/justfile shared/justfile; do
        folder=$(basename "$(dirname "$justfile")")
        echo "=== $folder ===" >&2
        just "$folder" _ci || status=1
    done
    exit $status
