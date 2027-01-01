# The recipes that the packages and the shared code have in common. They use two variables, which
# `publish.just` defines for the packages: `repository`, the path of the root of the repository, and `code`, the folders
# holding Python code.

import 'base.just'

# Let Python import the tools and the test helpers in the `shared` folder, in the root of the repository. The root itself
# leaves this out: with it, the language server that `just usages` and `just rename` ask misses usages of the shared tools.
export PYTHONPATH := module_directory() + "/" + repository

# Mypy does not follow the imports it finds through PYTHONPATH, so name the root for it as well.
export MYPYPATH := module_directory() + "/" + repository

# Coverage looks for its settings in the current folder alone, so name the file that holds them.
export COVERAGE_RCFILE := module_directory() + "/" + settings_file

coverage := uv_run + " coverage"
fixit := uv_run + " fixit --quiet"
mypy := uv_run + " mypy --exclude " + vulture_whitelist
ruff := uv_run + " ruff --quiet"
simplint := uv_run + " simplint"
troml := uv_run + " troml"
ty := uv_run + ' ty check --no-progress --error-on-warning --color=${_color:-auto} --exclude ' + vulture_whitelist
vulture := uv_run + " vulture --config " + settings_file + " --exclude " + vulture_exclusions + " --min-confidence 0"
vulture_exclusions := ".venv"

# The dead code vulture passes over. Vulture writes it as bare names, which are not code to type check.
vulture_whitelist := "tools/vulture-whitelist.py"

# The files and folders holding prose: the code, and the Markdown files beside it.
prose := code + " *.md"

# === Run tests ===

# The variable `mutation_time.mutation` reads to make the registered mutations stand aside.
mutation_checks_off := "_MUTATION_TIME_CHECKS_OFF"

# Switch the registered mutations off for a command, and tell whether a caller switched them off. Both spell the
# value 1 that `mutation_time.mutation` reads.
switch_mutations_off := "env " + mutation_checks_off + "=1"
mutations_switched_off := '[ "${' + mutation_checks_off + ':-}" = 1 ]'

# Like start_capture/end_capture, but for slow commands (e.g. tests): run them in the background and animate a spinner while they run. The spinner only shows on a terminal, and leaves the cursor at the start of its line, so a PASS line printed beside it overwrites it instead of being prefixed by it. `verify` prints such lines, running the tests and the checks at the same time.
start_progress() := f'if [ -t 2 ]; then spin=1; _green="{{ GREEN }}"; _red="{{ RED }}"; _normal="{{ NORMAL }}"; else spin=; _green=; _red=; _normal=; fi; {{ create_temporary_file("tmp") }} { '
end_progress(name) := f'; } > "$tmp" 2>&1 & pid=$!; sp="|/-\\"; while kill -0 "$pid" 2>/dev/null; do [ -n "$spin" ] && printf "%c\r" "$sp" >&2; sp="${sp#?}${sp%???}"; sleep 0.1; done; [ -n "$spin" ] && printf " \r" >&2; wait "$pid"; status=$?; if [ "$status" -eq 0 ]; then count=$(grep -m1 "^Ran " "$tmp" | cut -d" " -f2); printf "%s ${_green}PASS${_normal} (%s tests)\n" {{ name }} "${count:-?}" >&2; else printf "%s ${_red}FAIL${_normal}\n%s\n" {{ name }} "$(cat "$tmp")" >&2; exit "$status"; fi'

# Wrap a command in the spinner and the PASS or FAIL line. A recipe that chooses between commands cannot keep the pair in its body, so it builds the wrapped command instead.
progress(name, command) := start_progress() + " " + command + " " + end_progress(name)

# The registered mutations stand aside while coverage runs, so coverage is measured over the tests alone and a line that only a mutated re-run reaches shows up as a gap.
measured_run := switch_mutations_off + " " + coverage + " run -m shared.tools.run_tests"

# A measured run must reach 100%. Each test process writes a data file of its own, so the run starts by erasing the files a failed run left behind and ends by combining its own. The text report applies that gate and lists the lines no test reaches. A named subset is skipped rather than measured, since it reaches too little of the tree to meet the gate and its report names every file it never imports.
coverage_command(tests) := if tests == "" { progress(folder + "test-coverage", coverage + " erase && " + measured_run + " && " + coverage + " combine --quiet && " + coverage + " report --show-missing") } else { skipped(folder + "test-coverage", "a named subset is not measured") }

# The tests carrying a kills decorator run again, unmeasured, against the mutations they register. A caller that switched the registered mutations off already, as `just mutate` does, leaves this pass nothing to add to the coverage pass, so it says so rather than running those tests twice. A named subset, which the coverage pass skips, runs here whole either way, labelled a plain `test` run when the registered mutations are off.
mutations_command(tests) := if tests == "" { 'if ' + mutations_switched_off + '; then ' + skipped(folder + "test-mutations", "the registered mutations are switched off") + '; else ' + mutations_run(tests) + "; fi" } else { mutations_run(tests) }

# Run the mutations pass's tests, labelled a plain `test` run when a caller switched the registered mutations off.
mutations_run(tests) := 'label=test-mutations; if ' + mutations_switched_off + '; then label=test; fi; ' + progress(folder + '"$label"', mutations_tests(tests))

# The tests the mutations pass runs. A full run loads the tests carrying a kills decorator alone, since the coverage pass runs every other test already.
mutations_tests(tests) := python_m + " shared.tools.run_tests " + if tests == "" { "--kills" } else { tests }

# Run the unit tests under coverage, with the registered mutations standing aside, so coverage is measured over the tests alone. A named subset is skipped rather than measured.
test-coverage *tests: install-py-dependencies install-test-data (coverage-pass tests)

# Run the unit tests against the mutations they register: every test carrying a kills decorator, or every test named, e.g. `just test-mutations tests.pkg.test_module`. A test package named runs every test module under it.
test-mutations *tests: install-py-dependencies install-test-data (mutations-pass tests)

# Run the unit tests, all of them or only the ones named, e.g. `just test tests.pkg.test_module` or `just test tests.pkg`. The two passes run at the same time, neither reading what the other writes.
test *tests: install-py-dependencies install-test-data (test-passes tests)

# Install the data the tests read. A package whose tests read any replaces this recipe.
[private]
install-test-data:

# The pass of `test-coverage`, without the installs it needs, so a nested `just` can run it after the outer one installed.
[env("PYTHONDEVMODE", "1")]
[private]
coverage-pass *tests:
    {{ coverage_command(tests) }}

# The pass of `test-mutations`, without the installs it needs.
[env("PYTHONDEVMODE", "1")]
[private]
mutations-pass *tests:
    {{ mutations_command(tests) }}

# Both passes at the same time, without the installs they need.
[parallel]
[private]
test-passes *tests: (coverage-pass tests) (mutations-pass tests)

# How many tests a run of `just test` ran. A failing run replays unittest's `Ran N tests`, and a passing run ends with
# a line such as `test-coverage PASS (N tests)`.
mutate_tests_run := '(?:^Ran |PASS \()(?P<tests>\d+) tests?\b'

# Check that a test guards a behaviour: break the code it names, run the tests, and restore the file. See `just help mutate`.
mutate file *command: install-py-dependencies
    # FORCE_COLOR is unset rather than emptied: a tool reads it as set whatever its value, and the probe pipes
    # what the command writes, so color there would only stand between the words the probe reads back. Without a
    # command, the probe runs this project's tests.
    if [ $# -lt 2 ]; then set -- "$1" just test; fi; env -u FORCE_COLOR {{ python_m }} mutation_time.mutate --tests-run '{{ mutate_tests_run }}' "$@"

[private]
mutate-help:
    @echo "\nBreak FILE by replacing a snippet in it, run COMMAND (default: just test), and restore FILE whatever"
    @echo "happens. Reads the snippet to replace and its replacement from stdin, separated by a line holding only @@:"
    @echo "\n    just mutate src/pkg/module.py <<'EOF'"
    @echo "    the code the test names"
    @echo "    @@"
    @echo "    a broken version of it"
    @echo "    EOF"
    @echo "\nThe snippet's first line drops its leading indentation; later lines keep theirs as in the file."
    @echo "The probe leaves a docstring as it is, so a docstring may quote the snippet."
    @echo "\nName a definition after the file to look for the snippet inside that definition alone, so a snippet the"
    @echo "file repeats needs no padding to tell one occurrence from another:"
    @echo "\n    just mutate src/pkg/module.py:Class.method <<'EOF'"
    @echo "    ..."
    @echo "    EOF"
    @echo "\nExits 0 when the mutation was killed (a test failed, so it is guarded), 1 when it survived (nothing"
    @echo "guards it), 2 when the probe never ran (it says why, such as a snippet FILE does not hold exactly once),"
    @echo "3 when the run was killed but reported errors, which a stub that broke the file does as much as a guard"
    @echo "that raised, and 4 when COMMAND failed although every test passed. Exit 4 means no test killed the"
    @echo "mutation: another gate of COMMAND failed, such as the coverage gate of just test."
    @echo "\nTelling 3 from a kill needs the test count of a clean run, so reaching it runs COMMAND a second time"
    @echo "on the restored file. That costs as long again as the first run, and the probe says so before it starts."
    @echo "\nThe run has the registered mutations switched off, so a test whose own mutation names a line this"
    @echo "probe rewrote is not reported: the kill list holds the tests that failed on the mutation you gave it."
    @echo "\nThe report opens with the verdict and names each test that killed the mutation, a subTest case with its"
    @echo "parameters, before the output of the run. Read that"
    @echo "list rather than the outcome alone: a case of a table missing from it guards nothing its neighbours"
    @echo "don't, and two tests in it for a one-line change say one of them guards nothing the other doesn't."
    @echo "\nThat list judges the registration as much as the suite, so register a mutation with @kills only"
    @echo "where the tests it is registered on are the ones that kill it. One another test of the same module kills"
    @echo "as well guards nothing that test does not, so re-aim it at what the test's own name claims, or leave it"
    @echo "unregistered."
    @echo "\nOn a test with a table, a registration names the case that kills its mutation, as in case=\"five\", or"
    @echo "OUTSIDE for what the test checks outside its table. A registration that names neither fails the test, and"
    @echo "so does a case that no registration names."

# Run Python with the package importable, to probe how it behaves. See `just help py`.
[no-cd]
py *args: install-py-dependencies
    {{ uv_run }} --project {{ module_directory() }} python "$@"

[private]
py-help:
    @echo "\nRun Python in the project's environment, where uv installs the package in editable mode, so it imports"
    @echo "from src. Pass a snippet with -c, or a lone - to read a script from stdin:"
    @echo "\n    just py -c \"from pkg.module import function; print(function())\""
    @echo "\n    just py - <<'EOF'"
    @echo "    from pkg.module import function"
    @echo "    print(function())"
    @echo "    EOF"
    @echo "\nARGS goes to the interpreter untouched, so a script path and its arguments work too."
    @echo "\nPython runs in the directory just was called from. To run a probe in another directory, change to it"
    @echo "and name this justfile:"
    @echo "\n    cd \"\$TMPDIR/probe\" && just --justfile {{ module_file() }} py - <<'EOF'"

# The options that every audit of the package gets.
audit_options := ""

# Report the registered mutations that other tests of the registering test's module kill as well. See `just help audit-mutations`.
audit-mutations *args: install-py-dependencies install-test-data
    {{ python_m }} mutation_time.audit {{ audit_options }} "$@"

[private]
audit-mutations-help:
    @echo "\nRun the suite once under coverage, to learn which tests run each line. Then check every mutation a kills"
    @echo "decorator registers against the other tests of its module that run its lines, and report each mutation one"
    @echo "of them kills as well. Such a registration guards nothing its module does not, so it can go. A test of"
    @echo "another module may kill it too, as the test of a caller reaches the code a unit test registers a mutation of."
    @echo "The run fails when it reports one. It also fails, before it audits anything, when a test module does not"
    @echo "import, and prints the error. A test that fails without the mutation is not counted. Such a test can fail"
    @echo "on state the tests before it left behind. The checks run in UTC, so a test that reads the local time gives"
    @echo "the same verdict in every zone."
    @echo "\nTo audit the test modules of one file name, which is quicker, pass that name:"
    @echo "\n    just audit-mutations --pattern test_module.py"
    @if [ -n "{{ audit_options }}" ]; then echo "\nEvery audit of this package runs with {{ audit_options }}."; fi

# === Run checks ===

# Run ty to type check Python code.
[private]
ty: (py-check "ty" f"{{ ty }} {{ code }}")

# Run mypy to type check Python code.
[private]
mypy: (py-check "mypy" f"{{ mypy }} {{ code }}")

# The Python files under the code folders, as git pathspecs.
code_globs := replace_regex(code, '(\S+)', "'$1/*.py'")

# Run fixit to lint Python code.
[private]
fixit: (py-check "fixit" f"{{ fixit }} lint {{ code }}")

# Run fixit over the Python files that changed since it last passed.
[private]
fixit-if-changed: install-py-dependencies
    {{ lint_if_changed("fixit", fixit_rules + " " + settings_file + " " + justfiles + " " + lock_file, "fixit-files") }}

[private]
fixit-files *files:
    {{ start_capture() }} {{ fixit }} lint "$@" {{ end_capture(folder + "fixit") }}

# Run ruff to lint and check the formatting of Python code.
[private]
ruff: (py-check "ruff" f"{{ ruff }} format --check {{ code }} && {{ ruff }} check {{ code }}")

# Run simplint to lint the Python code.
[private]
simplint: (py-check "simplint" f"{{ simplint }} check {{ code }}")

# Run troml to check the classifiers in pyproject.toml files.
[private]
troml: (py-check "troml" f"{{ troml }} check")

# Run bandit to check Python code for security vulnerabilities.
[private]
bandit: (py-check "bandit" bandit_command(code))

# Run bandit over the Python files that changed since it last passed.
[private]
bandit-if-changed: install-py-dependencies
    {{ lint_if_changed("bandit", justfiles + " " + lock_file, "bandit-files") }}

[private]
bandit-files *files:
    {{ start_capture() }} {{ bandit_command('"$@"') }} {{ end_capture(folder + "bandit") }}

# Check the files with bandit for security issues.
bandit_command(files) := uv_run + " bandit --quiet --recursive --format " + when_color("screen", "txt") + " " + files

# Run vulture to check for dead Python code.
[private]
vulture: (py-check "vulture" f"{{ vulture }} {{ code }} {{ vulture_whitelist }}")

# Check that another module uses each public name, and not only a test, that no other module imports a private name, and
# that no private class has the name of a public one.
[private]
check-visibility: (py-check "check-visibility" f"{{ python_m }} shared.tools.visibility_check {{ code }}")

# Check the readability of the prose in the code and the Markdown files. An entry of the whitelist that the prose does not
# hold may belong to another folder, so the check of the whole repository reports those.
[private]
check-readability: install-nltk-data generate-prose (py-check "check-readability" f"{{ python_m }} shared.tools.readability_check --whitelist {{ prose_whitelist }} {{ prose }}")

# Run the quality checks. Run one by name for a quicker loop, e.g. `just ruff` or `just mypy`.
[parallel]
check: fixit bandit unconditional-checks

# The checks of the package that run whatever changed.
[parallel]
[private]
unconditional-checks: ty mypy ruff simplint troml vulture check-visibility check-readability vale extra-checks

# The checks that one package has on top of the common ones. A package that has any replaces this recipe.
[private]
extra-checks:

# Lint the Python files that changed since the linter last passed, reading them whole, as a linter reads its comments.
# A change to another input lints every Python file.
lint_if_changed(name, inputs, recipe) := if_changed(folder + name, inputs + " --pass-changed " + code_globs + " --whole-files", "just --no-deps " + recipe)

# The inputs of the tests of one package alone, as git pathspecs.
test_inputs := ""

# Run the tests where their inputs changed since they last passed. The tests use Mutation-time from the working tree, so
# its source is an input.
[private]
test-if-changed: install-py-dependencies install-test-data
    {{ if_changed(folder + "test", "'*.py' '" + repository + "/packages/mutation-time/src/*.py' '" + repository + "/shared/tools/*.py' '" + repository + "/shared/tests/*.py' " + justfiles + " pyproject.toml " + settings_file + " " + lock_file + " " + python_version_file + " " + test_inputs, "just test-passes") }}

# Run the checks, with fixit, bandit, and the tests where their inputs changed, at the same time; none reads what another
# writes.
[parallel]
[private]
test-and-check: test-if-changed fixit-if-changed bandit-if-changed unconditional-checks

# Format the code, then run the checks, with fixit, bandit, and the tests where their inputs changed: what a TDD step ends with.
verify: format test-and-check

# === Fix issues ===

# Format and lint-fix Python code, the part of `just fix` a quicker loop needs after an edit.
format: install-py-dependencies
    {{ ruff }} format {{ code }}
    {{ ruff }} check --fix {{ code }}

# Format Python code and report what the linter finds, fixing none of it: what to run after a single edit, since
# fixing deletes an import whose first use the next edit is about to add.
[private]
format-after-edit: install-py-dependencies
    {{ ruff }} format {{ code }}
    {{ ruff }} check {{ code }}

# Fix the quality issues that can be fixed automatically, in the Python files named or else everywhere, e.g. `just fix src/pkg/module.py`.
fix *files: install-py-dependencies
    {{ ty }} --fix {{ fix_targets(files) }}
    {{ ruff }} format {{ fix_targets(files) }}
    {{ ruff }} check --fix {{ fix_targets(files) }}
    # Simplint fixes all the code, also on files named: given those alone, it takes a name used elsewhere for unused.
    {{ simplint }} check --fix --unsafe-fixes {{ code }}
    {{ fixit }} fix {{ fix_targets(files) }}
    # Files named leave the pyproject.toml alone:
    if [ $# -eq 0 ]; then {{ troml }} suggest --fix; fi

# The files `just fix` fixes: the ones named, or else the code folders.
fix_targets(files) := if files == "" { code } else { files }

# === Whitelists ===

# Regenerate the whitelists the checks read.
update-whitelists: update-vulture-whitelist

# Regenerate the whitelist of the dead code vulture passes over.
[private]
update-vulture-whitelist: install-py-dependencies
    # Vulture writes out every finding, the ones this run introduced included, so read the diff.
    # Vulture returns exit code 3 when there is dead code, ignore it when writing the whitelist:
    {{ vulture }} --make-whitelist {{ code }} > {{ vulture_whitelist }} || true

# === CI ===

# Run everything in CI
_ci: test check

# === Files ===

# The local fixit rules.
fixit_rules := repository + "/shared/tools/fixit_rules.py"

# The settings of the tools.
settings_file := repository + "/pyproject.toml"

# The Python version of the uv workspace.
python_version_file := repository + "/.python-version"

# The justfiles that define the recipes. The shell expands the pattern.
justfiles := "justfile " + repository + "/shared/*.just"
