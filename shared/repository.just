# The checks that cover the whole repository in one run. Each changes to the root of the repository first, so the root and
# every package can run them.

import 'base.just'

just_fmt := "just --unstable --fmt"

# Keep the trailing zeros of a version specifier, such as those of `==15.0.0`.
pyproject_fmt := uv_run + " pyproject-fmt --no-generate-python-version-classifiers --indent 4 --keep-full-version"

# The files to format, as paths from the root of the repository.
justfiles_to_format := "justfile shared/justfile shared/*.just packages/*/justfile"
pyprojects_to_format := "pyproject.toml shared/pyproject.toml packages/*/pyproject.toml"

# The checks of the whole repository.
[parallel]
[private]
repository-checks: pip-audit uv-audit unconditional-repository-checks

# The checks of the whole repository that run whatever changed.
[parallel]
[private]
unconditional-repository-checks: check-justfile codespell pyproject-fmt yamllint zizmor

# Run a check in the root of the repository.
[private]
repository-check name check: (py-check name f"cd {{ repository }} && {{ check }}")

# Run pip-audit to check Python dependencies for known security vulnerabilities.
[private]
pip-audit: install-py-dependencies
    {{ create_temporary_file("req") }} \
    {{ start_capture() }} cd {{ repository }} && uv export --quiet --color never --all-packages --all-extras --all-groups --no-emit-local --format requirements-txt > $req && \
    {{ uv_run }} pip-audit --requirement $req --disable-pip --progress-spinner off {{ end_capture("pip-audit") }}

# Run uv audit to check Python dependencies for known security vulnerabilities.
[private]
uv-audit: install-py-dependencies
    {{ start_capture() }} cd {{ repository }} && uv audit --locked --quiet {{ end_capture("uv-audit") }}

# Audit the Python dependencies where their inputs changed since they last passed. The advisory database is not an
# input, so `just check` and CI report a new advisory against an unchanged lock, since they audit on every run.
[private]
pip-audit-if-changed: install-py-dependencies
    cd {{ repository }} && {{ if_changed("pip-audit", "uv.lock shared/*.just", "just --no-deps pip-audit") }}

# The same for uv audit.
[private]
uv-audit-if-changed: install-py-dependencies
    cd {{ repository }} && {{ if_changed("uv-audit", "uv.lock shared/*.just", "just --no-deps uv-audit") }}

# Run codespell to check for common misspellings.
[private]
codespell: (repository-check "codespell" f"{{ uv_run }} codespell")

# Run pyproject-fmt to check the formatting of the pyproject.toml files.
[private]
pyproject-fmt: (repository-check "pyproject-fmt" f"{{ pyproject_fmt }} --check {{ pyprojects_to_format }}")

# Run yamllint to lint the YAML files, such as workflow definitions.
[private]
yamllint: (repository-check "yamllint" f"{{ uv_run }} yamllint --strict -f {{ when_color('colored', 'auto') }} .")

# Audit the GitHub Actions workflows with zizmor.
[private]
zizmor: (repository-check "zizmor" f"{{ uv_run }} zizmor --no-progress --quiet .github/workflows")

# Format each justfile, since `just --fmt` passes over the files a justfile imports.
format_justfiles(options) := "for file in " + justfiles_to_format + "; do " + just_fmt + ' --justfile "$file" ' + options + " || exit; done"

# Check the justfiles for correct formatting.
[private]
check-justfile: (repository-check "check-justfile" format_justfiles("--check --color=$_color"))

# Format the pyproject.toml files and the justfiles. Pyproject-fmt returns exit code 1 when a file needs formatting, ignore
# it when formatting.
fix_repository := "(cd " + repository + " && { " + pyproject_fmt + " --no-print-diff " + pyprojects_to_format + " || true; " + format_justfiles("") + "; })"
