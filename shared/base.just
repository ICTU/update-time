# The settings and functions that the recipes of the packages and of the whole repository use. A justfile that imports this
# file defines `repository`, the path of the root of the repository, and `prose`, the files and folders holding prose.

set guards
set positional-arguments
set quiet
set unstable # for user-defined functions

[default]
_default:
    @just --list

# List all recipes, or show usage (options and arguments) for one recipe, e.g. `just help check`.
help recipe="":
    @if [ -z "{{ recipe }}" ]; then just --list; \
    else just --usage {{ recipe }}; \
    if just --show {{ recipe }}-help > /dev/null 2>&1; then just {{ recipe }}-help; fi; fi

# Enable uv's malware check on every sync (it can't be enabled via pyproject.toml). The experimental-feature
# warning is suppressed by the --quiet flag on `uv sync`. See https://astral.sh/blog/uv-audit.
export UV_MALWARE_CHECK := "1"

# Run a tool from the environment without syncing it first, since the malware check makes every sync ask a server.
# So every recipe running it depends on `install-py-dependencies`, which syncs where the environment is out of date.
uv_run := "uv run --quiet --no-sync"
python_m := uv_run + " python -m"

# Create a temporary file under TMPDIR, store its path in the shell variable, and remove it when the shell exits.
# Without a template, the mktemp of macOS ignores TMPDIR and writes to the per-user temporary directory instead, which
# a sandbox may not let it write to.
create_temporary_file(variable) := variable + '=$(mktemp "${TMPDIR:-/tmp}/tmp.XXXXXX"); trap "rm -f $' + variable + '" EXIT;'

# The folder of the package as a path from the root of the repository, such as `packages/update-time/`, and empty in the
# root. It precedes the name of a step in the output, so steps of several packages can run at the same time.
folder := trim_start_match(canonicalize(module_directory()) + "/", canonicalize(module_directory() / repository) + "/")

# Run a Python check.
[private]
py-check name check: install-py-dependencies
    {{ start_capture() }} {{ check }} {{ end_capture(folder + name) }}

# The exit status `run_if_changed` gives where it skips a command. A command it runs that exits with this status makes
# the tool exit with 1, so the failure never reads as a skip.
skipped_status := "99"

# Run the command where the inputs changed since it last passed, keeping their fingerprints under the step's name without
# its folder, and say the step was skipped where they did not. A command running a nested `just` passes it `--no-deps`
# where the recipe needs none of its dependencies, since this `just` installed them already.
# The tool reads the standard library alone, so it runs outside the project's environment, which it may be installing.
if_changed(name, inputs, command) := 'status=0; uv run --no-project --quiet python -m shared.tools.run_if_changed --skipped-status ' + skipped_status + ' --record ' + file_name(name) + ' --inputs ' + inputs + ' -- ' + command + ' || status=$?; if [ "$status" -eq ' + skipped_status + ' ]; then ' + skipped(name, "its inputs did not change since it last passed") + '; else exit "$status"; fi'

# === Install dependencies ===

# Install Python dependencies from the lock file, where their inputs changed since they last synced. The malware check
# asks a server on every sync, so skipping an unchanged one saves a request each time. The packages share the
# environment, so they share the record of its last sync as well, in the root of the repository.
[private]
install-py-dependencies:
    cd {{ repository }} && {{ if_changed("install-py-dependencies", environment_inputs, "just --justfile \"" + module_file() + "\" --no-deps uv-sync") }}

# Sync the environment with the lock file.
[private]
uv-sync:
    {{ start_capture() }} uv sync --no-progress --locked --all-packages --all-extras --all-groups {{ end_capture("install-py-dependencies") }}

# === Install data ===

# The files the readability check reads from the nltk datasets, as paths from the root of the repository. Git ignores them,
# so each is named by its path.
nltk_data_files := "shared/.nltk/taggers/averaged_perceptron_tagger_eng/averaged_perceptron_tagger_eng.classes.json shared/.nltk/taggers/averaged_perceptron_tagger_eng/averaged_perceptron_tagger_eng.tagdict.json shared/.nltk/taggers/averaged_perceptron_tagger_eng/averaged_perceptron_tagger_eng.weights.json shared/.nltk/tokenizers/punkt_tab/english/abbrev_types.txt shared/.nltk/tokenizers/punkt_tab/english/collocations.tab shared/.nltk/tokenizers/punkt_tab/english/ortho_context.tab shared/.nltk/tokenizers/punkt_tab/english/sent_starters.txt"

# Fetch the nltk datasets the readability check reads, where their inputs changed since they were last fetched. The
# packages share the datasets, so they share the record of the last fetch as well, in the root of the repository.
[private]
install-nltk-data: install-py-dependencies
    cd {{ repository }} && {{ if_changed("install-nltk-data", "shared/tools/readability_check.py shared/base.just uv.lock " + nltk_data_files, "just --justfile \"" + module_file() + "\" --no-deps nltk-data") }}

# Fetch the nltk datasets.
[private]
nltk-data:
    {{ start_capture() }} {{ python_m }} shared.tools.readability_check --install-data {{ end_capture("install-nltk-data") }}

# Fetch the styles that `.vale.ini` names, where that file changed since they were last fetched. The packages share the
# styles and the record of the last fetch, as they share the nltk datasets. Git ignores the styles, so one file of each is
# named by its path.
[private]
install-vale-styles: install-py-dependencies
    cd {{ repository }} && {{ if_changed("install-vale-styles", ".vale.ini shared/base.just .vale/Google/meta.json .vale/proselint/meta.json", "just --justfile \"" + module_file() + "\" --no-deps vale-styles") }}

# Fetch the styles in the root of the repository, where vale looks for them.
[private]
vale-styles:
    {{ start_capture() }} cd {{ repository }} && {{ uv_run }} vale sync {{ end_capture("install-vale-styles") }}

# === Check the prose ===

# The sentences the readability check passes over, in the prose of the whole repository.
prose_whitelist := repository + "/shared/tools/prose-whitelist.txt"

# Run vale to check the prose of the Markdown files for style.
[private]
vale: install-vale-styles generate-prose (py-check "vale" f"{{ uv_run }} vale --no-wrap --glob '*.md*' {{ prose }}")

# Write the prose that a build generates. A package that generates any replaces this recipe.
[private]
generate-prose:

# === Files ===

# The lock of the uv workspace.
lock_file := repository + "/uv.lock"

# What the environment the packages share depends on, as paths from the root of the repository.
environment_inputs := "uv.lock pyproject.toml 'packages/*/pyproject.toml' .venv/pyvenv.cfg shared/pyproject.toml shared/base.just"

# === Output functions ===

# Pick a tool-flag value based on `$_color` set by `start_capture`. Useful for tools whose color flag values aren't `auto`/`always`/`never` (e.g. bandit's `screen`/`txt`).
when_color(yes, no) := f'$([ "$_color" = always ] && echo {{ yes }} || echo {{ no }})'

# Prefix and suffix that wrap a command (such as a check): `{{ start_capture() }} <cmd> {{ end_capture(name) }}` captures stdout+stderr, prints `<recipe-name> PASS` or `FAIL`, and replays the captured output on failure. These lines, the SKIP line, and the spinner go to stderr, so stdout holds only what a recipe's command writes, such as the output of `just py`. Neither token contains the other, so a run's outcome cannot be misread by matching on a substring. The word is colored only on a terminal, so a run whose output is piped or captured is plain throughout and a reader of it needs no escape codes stripped.
start_capture() := f'_color=auto; _green=; _red=; _normal=; [ -t 2 ] && { _color=always; _green="{{ GREEN }}"; _red="{{ RED }}"; _normal="{{ NORMAL }}"; export FORCE_COLOR=1; }; output=$({'
end_capture(name) := f'; } 2>&1) || { status=$?; printf "%s ${_red}FAIL${_normal}\n%s\n" {{ name }} "$output" >&2; exit "$status"; }; printf "%s ${_green}PASS${_normal}\n" {{ name }} >&2'

# A line saying the step was skipped, and why. The word is colored only on a terminal, as PASS and FAIL are.
skipped(name, reason) := f'if [ -t 2 ]; then _yellow="{{ YELLOW }}"; _normal="{{ NORMAL }}"; else _yellow=; _normal=; fi; printf "%s ${_yellow}SKIP${_normal} (%s)\n" {{ name }} "{{ reason }}" >&2'
