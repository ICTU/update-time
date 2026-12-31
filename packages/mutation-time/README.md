# Mutation-time

Mutation-time makes a unittest test prove that it guards the code it claims to guard. A test registers a mutation: a small change to the code under test, standing in for a regression. An ordinary test run then runs the test against that mutation as well, and fails the test unless the mutation breaks it. The evidence lives next to the test, and every run checks it again.

## Requirements

- Python 3.15 or later.
- Tests written as `unittest.TestCase` methods. Mutation-time reads the state unittest keeps on a running test case, which unittest does not document. unittest and pytest can both run those tests (see [Running the tests with pytest](#running-the-tests-with-pytest)).
- [coverage](https://coverage.readthedocs.io) for [the audit](#auditing-the-registrations). The `audit` extra installs it. Registering and checking mutations does not need it.

## Installation

Add Mutation-time to the development dependencies of your project, with the extras you need:

```console
uv add --dev "mutation-time[audit]"
```

## Registering a mutation

Decorate a test with one of the `kills` helpers. Each helper names the code to change, the snippet to change in it, and the change:

```python
import unittest

from mutation_time.mutation import kills

from mypackage.parity import is_even


class IsEvenTest(unittest.TestCase):
    @kills.replace(is_even, "number % 2 == 0", "number % 2 != 0")
    def test_an_odd_number(self):
        self.assertFalse(is_even(3))
```

The test runs its own body first. When the body passes, the test runs again against each mutation it registers, after its cleanups have run. A mutation that the test survives fails the test, with a message that names the change, the code it changed, and the file and line:

```text
replaces `number % 2 == 0` with `number % 2 != 0` — the test did not kill this mutation of mypackage.parity.is_even (src/mypackage/parity.py:3)
```

Mutation-time applies a mutation in memory, so a run that stops halfway does not leave a source file changed.

### The helpers

| Helper | Change |
| :----- | :----- |
| `kills.replace(anchor, old, new)` | replaces `old` with `new` |
| `kills.delete(anchor, old)` | deletes `old` |
| `kills.prepend(anchor, old, new)` | inserts `new` before `old` |
| `kills.append(anchor, old, new)` | inserts `new` after `old` |
| `kills.swap(anchor, first, between, second)` | swaps `first` and `second` around `between` |
| `kills.force_true(anchor, condition)` | replaces the condition with `True` |
| `kills.force_false(anchor, condition)` | replaces the condition with `False` |
| `kills.force_none(anchor, expression)` | replaces the expression with `None` |
| `kills.force_empty_string(anchor, expression)` | replaces the expression with `""` |
| `kills.delete_statement(anchor, statement)` | replaces the statement with `pass` |
| `kills.uncache(function)` | removes the function's `@cache` decorator |
| `kills.each(values, registration)` | registers the mutation `registration` makes for each value |

Each helper returns a `Registration`, the decorator that registers the mutation. Stack several helpers on one test to register several mutations. The test checks them from top to bottom.

A `kills.replace` fails the test when another helper makes the same mutation with the same snippet. The test then does not run against that mutation. The message names the helper to use instead:

```text
replaces `number % 2 == 0` with `False` — register this mutation with `kills.force_false` instead
```

### The anchor

The anchor is the code the snippet sits in: a module, or a class, function, method, classmethod, property, or cached property the module defines. The snippet must occur exactly once in the anchor, outside its docstrings, so a mutation never changes a line it was not aimed at. Anchor a mutation on the smallest definition that holds the snippet. A module anchor is for a snippet that spans several definitions or lies outside them, and Mutation-time refuses a module anchor where one function holds the snippet.

### A mutation that makes the test raise

A regression can crash the code instead of changing its result. The test then raises rather than fails. To count such a crash as a kill, pass the type of the error the mutation causes as `raises`:

```python
@kills.delete(parse, " or ()", raises=TypeError)
```

A type matches an error of exactly that type, whatever its message. So it still matches when a new Python release rewords the message. An error of a subclass does not match.

A broken test setup can raise an error of the same type. For example, the mutation below looks up a missing package, and a fixture that lacks another key causes a `KeyError` as well. With the type alone, both crashes count as a kill. Pass a string where the message tells the two apart:

```python
@kills.force_true(version, "package in versions", raises="KeyError: 'flask'")
```

A string names the type of the error and its whole message, as Python prints them in a traceback, however many lines the message has:

```python
@kills.force_true(check, "not flag", raises="ValueError: first line\nsecond line")
```

Leave out the notes that `add_note` adds to an error.

Any other error marks the mutation as broken rather than killed. The test's failure message then gives the type and the whole message of that error.

### Tests with a table

A test that loops over a table of cases with `subTest` names the case that kills each mutation, with `case`. The case is the `subTest`'s message, its description, or the value of its only parameter:

```python
@kills.force_true(is_even, "number % 2 == 0", case="odd")
@kills.force_false(is_even, "number % 2 == 0", case="even")
def test_parity(self):
    for case, number, even in (("odd", 3, False), ("even", 4, True)):
        with self.subTest(case=case):
            self.assertEqual(is_even(number), even)
```

`OUTSIDE`, which `mutation_time.mutation` exports, names what the test checks outside its table. Mutation-time judges such a mutation on its case alone. On a test with a table, each registration names a case or `OUTSIDE`, and a registration that names neither fails the test. Once every mutation is killed, the test also fails for each case of its table that no registration names. So each case has to guard something of its own.

### Outcomes

Checking a mutation has one of four outcomes:

- **Killed**: the test failed against the mutation, or raised an error that `raises` matches.
- **Survived**: the test passed against the mutation, so it does not guard the change.
- **Stale**: the mutation could not be applied. The anchor holds the snippet other than once, for example, or the test has no case of the name.
- **Broken**: the mutated code does not import, or the test raised an error that `raises` does not match.

Any outcome other than killed fails the test.

## Switching the checks off

Set the environment variable `_MUTATION_TIME_CHECKS_OFF` to `1` to run the tests without checking their mutations. `mutation_time.mutation.CHECKS_OFF` holds the variable's name.

Mutation-time keeps its state in environment variables. A test helper that clears the environment, such as `patch.dict(os.environ, clear=True)`, has to carry them through, or a decorated test re-runs its checks without end. `sentinels()` returns the variables Mutation-time has set, with their values:

```python
from mutation_time.mutation import sentinels

patch.dict(os.environ, {**sentinels(), **environment_variables}, clear=True)
```

## Running only the decorated tests

`KillsTestLoader` is a unittest test loader that loads only the tests that register a mutation. A test runner can use it to check the mutations in a run of their own.

## Probing a mutation by hand

The probe checks whether any test guards a change, before you decide to register it. Run it as `python -m mutation_time.mutate`. It replaces a snippet in a file, runs a command, and restores the file whatever happens. It reads the snippet and its replacement from standard input, separated by a line holding only `@@`:

```console
python -m mutation_time.mutate src/mypackage/parity.py:is_even python -m unittest <<'EOF'
number % 2 == 0
@@
number % 2 != 0
EOF
```

Name a definition after the file, as in `parity.py:is_even`, to look for the snippet inside that definition alone. Everything after the file is the command, so the probe's own options go before the file. The command defaults to `python -m unittest`, run with the probe's own interpreter. The probe runs the command with the registered mutations switched off, so the tests it reports failed on the given mutation alone.

The report opens with the verdict and names each test that killed the mutation. The exit status says what the probe found:

| Status | Meaning |
| :----: | :------ |
| 0 | a test killed the mutation |
| 1 | the mutation survived: no test guards the change |
| 2 | the probe did not run, for example because the file does not hold the snippet exactly once |
| 3 | the run was killed but reported errors, so the replacement may have broken the file rather than the behaviour |
| 4 | the command failed while every test passed, so another gate failed, such as a coverage threshold |

To tell status 3 from a kill, the probe runs the command a second time on the restored file and compares the test counts. By default, it reads a count from unittest's `Ran N tests` line. A command that reports its count another way needs `--tests-run PATTERN`: a regular expression with a group named `tests` that captures the count. Where a run reports several counts, such as one per test module, the probe takes the last one.

## Auditing the registrations

`python -m mutation_time.audit` reports each registered mutation that another test of the registering test's module kills as well. Such a registration guards nothing that its module does not guard already, so it can go. The audit runs the suite once under coverage to learn which tests run each line. It then checks every registered mutation against the other tests of its module that run the mutated lines. It spreads the test modules over several processes, so it checks the registrations of several modules at a time. It lists the findings by registering test.

| Option | Meaning |
| :----- | :------ |
| `-s`, `--start-directory DIR` | the directory to discover the tests under (default: `tests`) |
| `-p`, `--pattern PATTERN` | the file names of the test modules to discover (default: `test_*.py`) |
| `-t`, `--top-level-directory DIR` | the directory to name the test modules from (default: `.`) |
| `--exclude PACKAGE` | the package whose tests' registrations to leave out |

The audit runs in UTC, so a test that reads the local time gives the same result in every time zone. It exits with status 1 when it reports a registration. It also exits with status 1 before it audits anything, when the start directory or a test module does not import. Leave out the tests of a suite that kill each other's mutations by design, such as Mutation-time's own tests, with `--exclude`.

## Running the tests with pytest

pytest runs a `unittest.TestCase` through unittest's own machinery, so the `kills` helpers work on its methods. pytest 9.2 fails a test whose mutation survives, with Mutation-time's message, and runs a `subTest` table case by case.

The `kills` helpers do not work on a plain pytest test function. The decorator they return expects a test case as the first argument, which pytest does not pass to a plain function, so the test fails with a `TypeError`.

The probe reads unittest's report, so with a pytest command it tells you less:

- It does not name the tests that killed the mutation.
- It does not tell a replacement that broke the file from a kill, so it does not exit with status 3.
- It reports a test module that pytest cannot collect as a failing gate, with status 4.

## Point of contact

Point of contact for this repository is [Frank Niessink](https://github.com/fniessink).
