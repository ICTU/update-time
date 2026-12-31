# Refactor-time

These guidelines are for Refactor-time alone. They add to the ones in `.claude/CLAUDE.md` in the root of the repository.

Consult the README to understand the project:

@README.md

Consult the justfile to learn how to run tests and checks:

@justfile

## Code review

- **Failure paths**: The calls that can fail are a parse, a subprocess, a file read, and an answer of the language server. Tell the user why a run failed: turn each exception into an error message, rather than letting a traceback escape.
- **Cost**: The work here is parsing every file and asking the language server, so count both. Watch for a request added inside a loop over the definitions, and for a second pass over the files.

## TDD

- `tests/test_architecture.py` ranks the modules of the package.
- Refactor-time drives ty and git. Run them before the README says what they do.
