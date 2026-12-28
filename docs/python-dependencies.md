# Python dependencies

## What files are updated?

Update-time looks for requirements in `pyproject.toml`, `requirements.txt`, a file that adds a purpose to that name such as `requirements-dev.txt` or `test_requirements.txt`, and any `.txt` file in a `requirements/` directory.

Update-time also updates any `*.py` file that carries a [PEP 723](https://peps.python.org/pep-0723/) inline script metadata block. That is a `# /// script … # ///` comment block declaring the standalone script's dependencies.

Update-time updates a compiled or hash-pinned requirements file, such as a `requirements.txt` that [pip-tools](https://github.com/jazzband/pip-tools) or `uv pip compile` generated, in two steps. First, it updates the exact pins in the file's sources, such as its `requirements.in`, as it updates those in a `requirements.txt`. A source can also be a `pyproject.toml`. Update-time updates the exact pins of a `pyproject.toml` source as well, except where the lock files or the tables of its project name a package manager.

Then, it has uv or pip-compile, whichever compiled the file, recompile it with the options the file's header records. The recompile updates the transitive dependencies as well.

Update-time runs uv for a `pyproject.toml` that uv manages and that declares dependencies. uv manages a project where the root of its workspace holds a `uv.lock` or a `[tool.uv]` table besides `[tool.uv.build-backend]`, unless that table sets `managed = false`. A project outside a workspace is its own root.

Update-time runs Poetry for a `pyproject.toml` that declares dependencies and has a `poetry.lock` beside it. Poetry runs in the project's own directory, for each project on its own.

Update-time runs PDM for a `pyproject.toml` that declares dependencies and has a `pdm.lock` beside the root of its PDM workspace. A project outside a workspace is its own root. PDM locks a workspace once, at its root.

A lock file decides over the table of another package manager, so a `pdm.lock` beside a `[tool.poetry]` table has PDM run.

A build backend reads its settings from the table of a package manager: uv_build from `[tool.uv.build-backend]`, and pdm-backend from `[tool.pdm.build]` and `[tool.pdm.version]`. Those tables do not name the package manager, so a Poetry project that builds with uv_build or pdm-backend can hold them.

Poetry and PDM would write a lock file where the project does not have one, so Update-time does not run them there. It does not run uv for a project that has neither a `uv.lock` nor a `[tool.uv]` table that names uv. Run `poetry lock`, `pdm lock`, or `uv lock` once to have Update-time update the project (see [Package managers](updating.md#package-managers)).

Update-time leaves every other `pyproject.toml` as it is, such as one that only configures tools, unless it is the source of a compiled file.

Update-time keeps the lock of a script, of a uv or PDM workspace, or of a Poetry project up to date with the new pins.

## What dependencies are updated?

Update-time reads the dependency arrays a `pyproject.toml` declares. Those are the `dependencies` array under `[project]`, one array per extra under `optional-dependencies`, and one per group under `dependency-groups`. It also reads uv's legacy `[tool.uv] dev-dependencies`, PDM's legacy `[tool.pdm.dev-dependencies]`, and the `requires` array under `[build-system]`. Update-time checks the build requirements under `[build-system]`, but leaves their pins as they are.

Update-time also reads the dependencies in Poetry's own tables: `[tool.poetry.dependencies]`, `[tool.poetry.group.<name>.dependencies]`, and the legacy `[tool.poetry.dev-dependencies]`. In a project that uv or PDM manages, Update-time checks these dependencies, but leaves their pins as they are.

Update-time leaves git, VCS, and URL dependencies, and editable installs, as they are.

Update-time updates a dependency like any other where a `[tool.uv] sources` entry points it at a path, a workspace member, or another index. PyPI does not serve a release for such a dependency, nor for a URL or git dependency, so none of the [warnings](warnings.md) applies to them.

In inline script metadata, Update-time updates only the pins in the `dependencies` array.

## What versions are updated?

Update-time rewrites a dependency's declaration when it pins one exact version with `==`, and keeps an extra as written, so it rewrites `django[argon2]==3.2.0` to the new version. In a `requirements.txt`, it keeps an environment marker as written too, so it rewrites `humanize==4.15.0; python_version < "3.13"` as well.

In Poetry's own tables, a version without an operator is an exact pin, as Poetry reads it. So Update-time rewrites `humanize = "4.15.0"` and `humanize = { version = "==4.15.0", optional = true }`, and keeps the rest of the entry as written. Update-time leaves an entry that lists several constraints as it is.

Update-time leaves every other specifier untouched, so you can pin a maximum version, such as `humanize<5`, to opt a dependency out of automatic updates. A `==` that names a range, such as `humanize==4.15.*`, does not pin an exact version either.

A pin can name a local version, such as `torch==2.1.0+cu118`. The label after the `+` names a build of the release, here the one for CUDA 11.8. Update-time moves such a pin only to a version with the same label, such as `2.7.1+cu118`. Where the package manager locks another build, the pin stays as it is. The pin also stays where Update-time itself takes the new version from PyPI, as in a `requirements.txt`, since PyPI does not serve local versions. A pin without a label, such as `torch==2.1.0`, can move to a version with one, and then keeps to that label.

In a `pyproject.toml` that uv, Poetry, or PDM manages, and in inline script metadata, the new version is the newest that installs together with the other dependencies the package manager locks with it, such as those of the project's workspace. There, Update-time leaves a pin with an environment marker as it is. In Poetry's own tables, that is a pin with a `python`, `markers`, or `platform` key. In any other `pyproject.toml` that is the source of a compiled file, the new version is the newest release, as in a `requirements.txt`, and a pin with an environment marker moves as well.

Where one project sources another by path, Update-time moves a pin they share to the same version in both.

Update-time also reports a new version for a dependency that does not pin an exact version, where its lock or compiled file moves it to a newer release. So Update-time can report a new version of `humanize>=4` while the file still declares `humanize>=4`.

## Pinning

Update-time adds no hash pin to a Python dependency. The hashes live in the `uv.lock`, `poetry.lock`, or `pdm.lock` beside a `pyproject.toml`, and in the `--hash=` lines of a compiled `requirements.txt`.

## Cooldown

For an exact pin in a `requirements.txt`, or in a source of a compiled file that no package manager manages, Update-time enforces the cooldown itself, against the release's publication date on PyPI.

For every other dependency, Update-time passes the cooldown to the package manager as the table says. The third column names the settings where Update-time looks for a cooldown of your own (see [Cooldown](updating.md#cooldown)). The last column says what sets the cooldown of one package:

| Package manager | Passed as | Your setting | Cooldown per package |
| :-------------- | :-------- | :----------- | :------------------- |
| uv, for a project with a `uv.lock` | an `exclude-newer` under `[tool.uv]` in the `pyproject.toml` of the workspace root | an `exclude-newer` in uv's settings, such as `UV_EXCLUDE_NEWER` or your own `uv.toml`, or in that `pyproject.toml` without the `managed by Update-time` comment | uv's `exclude-newer-package` setting |
| uv, for a script or a project without a lock | the `--exclude-newer` option | an `exclude-newer` in uv's settings, or in the `# /// script` block | uv's `exclude-newer-package` setting |
| uv, for a compiled file | the `--exclude-newer` option, which uv records in the file's header | an `exclude-newer` in uv's settings, or in the header | a marker |
| pip-compile | the `--uploaded-prior-to` option, which pip-compile records in the file's header | an `uploaded-prior-to` in pip's settings, or in the header | — |
| Poetry | the `POETRY_SOLVER_MIN_RELEASE_AGE` environment variable | a `solver.min-release-age` above 0 in the project's `poetry.toml`, in Poetry's own config, or in the environment | — |
| PDM | the `--exclude-newer` option | an `exclude-newer` in the `[tool.pdm.resolution]` table of the workspace root, or in PDM's config | a marker |

### Taking ownership of the cooldown

Where Update-time writes the cooldown into a file, it says so in a comment. It then keeps that cooldown in step with `--cooldown`. Remove the comment to set the cooldown yourself.

In a `pyproject.toml`, the `managed by Update-time` comment follows the `exclude-newer`. That setting applies to every uv command in the project, such as your own `uv add` and a `uv lock` in CI.

For a compiled file, the comment is a line at the top of the first source the header names. For pip-compile, it names the `uploaded-prior-to` instead:

```text
# Update-time sets the exclude-newer in the compiled file's header; remove this line to set the exclude-newer yourself
```

Where uv compiles the file from a `pyproject.toml` that has a lock, the cooldown in the `pyproject.toml` applies, so Update-time does not write that line.

A cooldown in uv's or pip's settings outside the project does not reach the header. So a recompile on another machine, such as in CI, may give a different result.

### Setting the cooldown of one package

Where the table names a marker, a `set[cooldown=30]` sets the cooldown of its package. Where a project or the sources of a compiled file declare the package more than once, the longest cooldown applies, and a declaration whose marker does not set one has the run's cooldown. Update-time drops each package cooldown that the header of a compiled file records, so set one you want to keep with a marker.

For a package that uv locks, set uv's `exclude-newer-package`, in the `pyproject.toml` of the workspace root or in the `# /// script` block of a script:

```toml
[tool.uv]
exclude-newer-package = { humanize = "30 days" }
```

Update-time reports a marker's cooldown that holds nothing back as [redundant](markers.md#redundant-markers).

### Pinning a version younger than the cooldown

An exact pin can name a version younger than the cooldown, such as one you just added. uv, Poetry, and PDM then keep the pin on its version until that version is older than the cooldown. Where uv locks a project that has a `uv.lock`, Update-time writes the moment the version was published into the `pyproject.toml` of the workspace root, so your own uv commands find the version too:

```toml
[tool.uv.exclude-newer-package]
humanize = "2026-11-12T12:33:35Z" # managed by Update-time
```

Update-time removes that entry once the version is older than the cooldown. An entry without the `managed by Update-time` comment stays as it is.

The update fails where the pinned version needs a version of another package that is also younger than the cooldown, as `boto3==1.45.8` needs the `botocore` published the same day. pip-compile fails on every pin younger than the cooldown, since it takes one cooldown for the whole file. Lower the `--cooldown` to have the update succeed. Where your own settings hold the cooldown, exempt the package there.

## Stale dependencies

Update-time checks every dependency of a Python file against its newest release on PyPI.

## Yanked dependencies

Update-time checks the resolved version of each dependency of a Python file against [PEP 592](https://peps.python.org/pep-0592/)'s yank metadata on PyPI. That is the version an exact pin names, or else each version the dependency's lock records. The lock is a `uv.lock`, a `poetry.lock`, a `pdm.lock`, or the compiled file of a source. Update-time skips a yanked release when picking a new version.

## Vulnerable dependencies

Update-time checks the resolved version of each dependency of a Python file against OSV's PyPI advisories, as for a yank.

## Archived dependencies

PyPI publishes a project status. Update-time reads it for each dependency a Python file declares, whether or not the dependency pins an exact version.

## Markers

A Python dependency takes a marker on its own line or on the line above. An entry of Poetry's own tables that spans several lines takes its marker at its `version`. Where it lists several constraints or does not hold a `version`, it takes the marker at its first line. Write the marker of a compiled file's pin in its source, such as `requirements.in`, since recompiling drops every comment in the compiled file. See [Controlling updates and warnings per reference](markers.md) for the directives and where they go.

On a dependency without an exact pin, in a `pyproject.toml` that uv, Poetry, or PDM manages, and in inline script metadata, an `ignore[update]` keeps the version the package manager locks for the file as written. In a `pyproject.toml` that uv manages without a lock, and in a script without a lock, it keeps nothing, since uv resolves the dependency afresh on every run.

In a `pyproject.toml` that uv, Poetry, or PDM manages, and in inline script metadata, a bound or a level narrows the versions the package manager locks for a dependency, whether or not that dependency pins an exact version. So `humanize>=4  # update-time: allow[update<5]` keeps humanize below 5, and `humanize==4.10.0  # update-time: set[max-update-level=minor]` moves the pin to the newest 4.x. A bound that leaves out the version, such as `allow[update<4]` on `humanize==4.10.0`, keeps the dependency on that version. A level on a dependency without an exact pin holds back what lies above the version the package manager locks for the file as written. Where PDM's settings hold a cutoff, an `ignore[update]` and a level go by the version the lock held before the run instead. The file does not hold the bound, so a `uv lock --upgrade`, `poetry update`, or `pdm update` you run yourself moves a dependency without an exact pin past it.

An `ignore[update]`, a bound, and a level decide nothing on an entry of Poetry's own tables that lists several constraints or does not hold a `version`, since Update-time leaves its version to Poetry. The same goes for every dependency in those tables where uv or PDM manages the project. Update-time reports each of them as [redundant](markers.md#redundant-markers).

In a `pyproject.toml` that uv manages without a lock, and in a script without a lock, a bound on a dependency without an exact pin holds nothing back, since uv resolves the dependency afresh on every run. uv resolves a name together for the whole workspace or script, so a marker that holds one declaration of a name back holds every declaration of that name.

Update-time checks a requirement that does not pin an exact version for staleness and archival. Where a lock records its version, Update-time checks that version for a yank and a vulnerability as well. So such a requirement can carry a marker too: `humanize>=4  # update-time: set[stale-after=1095]` warns as soon as the package's newest release is more than three years old.

In the source of a file Update-time recompiles, a marker steers the recompile as well, whether or not its requirement pins an exact version. An `ignore[update]` keeps the tool from upgrading the package. A bound narrows the versions the tool may upgrade the package to, so `humanize>=4  # update-time: allow[update<5]` keeps it below 5. Where uv recompiles, a `set[cooldown=…]` sets the package's [cooldown](#cooldown). Where the sources declare a package more than once, the package moves only as far as each of their markers allows.

Update-time reports every warning scope as redundant on a dependency PyPI does not serve a release for: one pointing at a URL or a git repository, or one uv resolves through a `[tool.uv] sources` entry.
