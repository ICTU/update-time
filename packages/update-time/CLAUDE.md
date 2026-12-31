# Update-time

These guidelines are for Update-time alone. They add to the ones in `.claude/CLAUDE.md` in the root of the repository.

Consult the README to understand the project:

@README.md

Before you change a behaviour, or judge one, read the pages in `docs` that describe it:

- `usage.md.in`: the command-line options, the log levels, the workflow, and the rate limits
- `updating.md.in`: what is updated, the package managers, pinning, the cooldown, and the update level
- `warnings.md.in`: stale, yanked, vulnerable, and archived dependencies
- `markers.md.in`: the `# update-time:` markers, and the terms for their parts
- `log-messages.md.in`: what each log message means
- a page per dependency type, such as `python-dependencies.md` and `docker-images.md.in`

Consult the justfile to learn how to run tests and checks:

@justfile

## Code review

- **Failure paths**: The calls that can fail are a request, a parse, a subprocess, and a lookup of a key in data a remote service sends. Log every exception you catch, or the failure is invisible. An exception that escapes aborts the whole run over one bad reference.
- **Cost**: The work here is network requests, so count them. Watch for a request added inside a per-reference loop.

## TDD

- Coverage omits the fixit rules in `tools/fixit_rules.py`. Pin each of their branches with the VALID and INVALID cases that `just fixit` runs.
- `tests/update_time/test_architecture.py` ranks what a layer may import, while `docs/architecture.md`, which `just docs` generates, only draws what each layer imports today.
- Update-time drives Maven, uv, npm, and pnpm. Run them before the documentation says what they do.

## Documentation

- The documentation is the pages in `docs`, and the README is a short introduction that links to them. Where a page has a template, such as `docs/usage.md.in`, edit the template. An edit to the generated page is lost on the next `just docs`, without a word.
- The headings on the page of a dependency type are questions, so keep each section's sentences answering its own question. After a cycle adds to a section, reread the section as someone asking its question.
- The index of the log messages, `docs/log-messages.md`, shows all messages. The other pages leave out a worked example of what a message already shows.
