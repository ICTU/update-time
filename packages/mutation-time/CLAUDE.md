# Mutation-time

These guidelines are for Mutation-time alone. They add to the ones in `.claude/CLAUDE.md` in the root of the repository.

Consult the README to understand the project:

@README.md

Consult the justfile to learn how to run tests and checks:

@justfile

## Code review

- **Failure paths**: The calls that can fail are an import, a parse, a subprocess, and a file read. The mutated code can raise an error. Turn that error into an outcome, such as stale or broken, rather than letting it escape.
- **Cost**: The work here is running tests again and executing modules afresh, so count them. Watch for a run added inside a per-mutation loop.

## TDD

- `tests/test_architecture.py` ranks the modules of the package.
- Mutation-time works with unittest, pytest, coverage, and fixit. Run them before the README says what they do.
