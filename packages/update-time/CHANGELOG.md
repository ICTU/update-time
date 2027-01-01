# Changelog

All notable changes to *Update-time* will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/) and this project will adhere to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) soon.

## [Unreleased]

No changes yet.

## 0.0.79 - 2027-01-01

### Added

- Warn about a Python dependency whose project PyPI quarantined. Closes [#707](https://github.com/ICTU/tool-time/issues/707).
- Warn about an npm dependency or a jsDelivr URL whose package npm replaced with a placeholder because it contained malicious code, and leave such a URL on its version. Closes [#708](https://github.com/ICTU/tool-time/issues/708).

### Fixed

- Stop failing to update a project that pnpm manages, where the lock file holds a version younger than the cooldown and the declared range admits an older one. Fixes [#682](https://github.com/ICTU/tool-time/issues/682).
- Stop crashing on a workspace pattern that names the root of the workspace, such as `.`, or that is absolute, such as `/packages/*`. The pattern can be in a `package.json`, a `pnpm-workspace.yaml`, or the `[tool.uv.workspace]` table of a `pyproject.toml`. Fixes [#681](https://github.com/ICTU/tool-time/issues/681).

## 0.0.78 - 2026-12-31

### Changed

- Move Update-time to the [Tool-time](https://github.com/ICTU/tool-time) repository. Part of [#686](https://github.com/ICTU/tool-time/issues/686).

## 0.0.77 - 2026-12-30

### Changed

- Require npm 11.17 or later, the first npm that can exempt a package from the cooldown, and pnpm 11.23 or later, the first pnpm that takes a single exemption as an option. Part of [#679](https://github.com/ICTU/tool-time/issues/679).

### Fixed

- Stop failing to update a project that npm or pnpm manages, where an exact pin in a `package.json` or a catalog names a version younger than the cooldown. Fixes [#679](https://github.com/ICTU/tool-time/issues/679).

## 0.0.76 - 2026-12-29

### Changed

- Log at `DEBUG` what a bound, a level, or `--max-update-level` holds back wherever Update-time picks the version itself, and not only for Maven dependencies and plugins. Closes [#653](https://github.com/ICTU/tool-time/issues/653).

### Fixed

- Pin a Docker image to its digest, and warn when that digest drifts, where the bound of its marker excludes the tag the image is on. Part of [#653](https://github.com/ICTU/tool-time/issues/653).

## 0.0.75 - 2026-12-28

### Fixed

- Update the Node version in `.nvmrc` files and the Python version in `.python-version` files again, instead of failing with an `ImportError`. Fixes [#675](https://github.com/ICTU/tool-time/issues/675).

## 0.0.74 - 2026-12-28

### Changed

- Link the name of each log message to its entry in the [documentation](https://update-time.readthedocs.io/en/latest/) of the running version, instead of to `docs/log-messages.md` on GitHub. Closes [#658](https://github.com/ICTU/tool-time/issues/658).

## 0.0.73 - 2026-12-28

### Changed

- Check an npm, pnpm, yarn, or bun dependency, a jsDelivr URL, and an image outside Docker Hub for archival, by looking up its repository on GitHub. Closes [#651](https://github.com/ICTU/tool-time/issues/651).
- Stop sending requests to GitHub once the rate limit is used up, until it resets.
- Log at `DEBUG` instead of `WARNING` that GitHub does not serve the repository Update-time checks for archival, such as a private one.
- Point at uv's `exclude-newer-package` setting in the warning about a redundant `set[cooldown=…]` on a dependency that uv locks. Closes [#650](https://github.com/ICTU/tool-time/issues/650).
- Rename the log message `cooldown-set-by-project` to `cooldown-already-set`, since the cooldown can also be set outside the project, such as in `UV_EXCLUDE_NEWER`.

### Fixed

- Stop checking and updating a dependency in the `pyproject.toml` source of a compiled requirements file as a PyPI package, where only the root of its uv workspace points it at another index, a path, or a workspace member under `[tool.uv.sources]`.
- Stop failing to update a project or a script that uv, Poetry, or PDM locks, or a requirements file that uv compiled, where an exact pin names a version younger than the cooldown. Fixes [#670](https://github.com/ICTU/tool-time/issues/670).
- Stop crashing on a Python dependency that pins a local version, such as `torch==2.1.0+cu118`, and move such a pin only to a version with the same label. Fixes [#662](https://github.com/ICTU/tool-time/issues/662).
- Stop reporting a `set[cooldown=…]` as redundant in a project that PDM locks, or may lock in a later run, such as where Update-time cannot read the `pdm.lock`. Fixes [#660](https://github.com/ICTU/tool-time/issues/660).
- Stop reporting an `ignore[update]` as redundant in a project with both a `poetry.lock` and a `pdm.lock`, since a later run may obey it.
- Check an npm package for staleness, a yank, and archival where its document on the npm registry gives its repository as `null`.
- Log the error of a command that fails after it printed something else, such as a `pdm lock` that cannot resolve a dependency.
- Log why Poetry could not lock a project.
- Stop naming uv in the message that no package manager runs for a `pyproject.toml` whose project names several, such as Poetry and PDM.

## 0.0.72 - 2026-12-24

### Added

- Update an exact pin in Poetry's own tables, such as `humanize = "4.15.0"`, to the version Poetry locks. Let an `ignore[update]`, a bound, or a level steer the dependencies in those tables, and read the legacy `[tool.poetry.dev-dependencies]` as well. Closes [#648](https://github.com/ICTU/tool-time/issues/648).

### Changed

- Update a Maven plugin whose `<version>` element holds a version, and log each release of it that Maven skips at `DEBUG`. Closes [#649](https://github.com/ICTU/tool-time/issues/649).
- Check a Python, npm, pnpm, yarn, or bun dependency declared with a range for a yank and a vulnerability. Update-time checks it at the version its lock records. Closes [#647](https://github.com/ICTU/tool-time/issues/647).
- Check a GitHub Action for vulnerabilities at the highest version tag that points at the commit it uses, also where the action names a branch or a commit SHA. Closes [#646](https://github.com/ICTU/tool-time/issues/646).
- Require bun 1.4 or later, the first bun that updates the entries of a workspace's catalogs. Closes [#634](https://github.com/ICTU/tool-time/issues/634).
- Log more of the messages that say the same thing for different causes under one name each, so the index of the log messages lists 75 messages instead of 81. For example, `manager-too-old` is now `manager-unavailable`.

### Fixed

- Leave the dependencies in Poetry's own tables out of the cooldown Update-time passes to PDM, which does not lock them, and report a `set[cooldown=DAYS]` on one as redundant. Fixes [#648](https://github.com/ICTU/tool-time/issues/648).
- Report a marker that steers the update as redundant on a Maven dependency whose version holds a property in part, such as `33.${minor}.0-jre`, since Maven does not update that version. Fixes [#649](https://github.com/ICTU/tool-time/issues/649).
- Stop running uv for a project whose `[tool.uv]` table holds `[tool.uv.build-backend]` alone, such as a project that Poetry or PDM manages and that builds with uv_build. Fixes [#636](https://github.com/ICTU/tool-time/issues/636).
- Stop warning that a project names more than one package manager where its `[tool.pdm]` table holds pdm-backend's `[tool.pdm.build]` or `[tool.pdm.version]` alone, such as a project that Poetry manages and that builds with pdm-backend. Fixes [#636](https://github.com/ICTU/tool-time/issues/636).
- Report the markers of a script or a `pyproject.toml` whose lock Update-time cannot read, as it reports those of any other file it leaves as it is. Fixes [#635](https://github.com/ICTU/tool-time/issues/635).
- Stop crashing on a dependency that Poetry's own table declares with several dotted keys, such as `humanize.version` and `humanize.optional`. Fixes [#648](https://github.com/ICTU/tool-time/issues/648).
- Stop reporting the version uv or PDM locks for a dependency at the entry of that dependency in Poetry's own tables, which uv and PDM do not read. Fixes [#648](https://github.com/ICTU/tool-time/issues/648).

## 0.0.71 - 2026-12-20

### Added

- Have PDM update the lock of a `pyproject.toml` that PDM manages, under the cooldown, and report the versions the lock moves. Closes [#608](https://github.com/ICTU/tool-time/issues/608).

### Changed

- Log a file the run created and cannot remove as `file-not-removed`, which was `lock-not-removed`.
- Require a minimum version of each package manager: report an older one at `ERROR` as `manager-too-old`, and check none of the dependencies that an older or missing package manager manages. Closes [#632](https://github.com/ICTU/tool-time/issues/632).

## 0.0.70 - 2026-12-18

### Added

- Have Poetry 2.4.0 or later update the lock of a `pyproject.toml` beside a `poetry.lock`, under the cooldown unless Poetry's own settings hold one, and report the versions the lock moves. Read the dependencies in Poetry's own tables too, to report the versions Poetry moves them to and to check them for staleness and archival. Closes [#607](https://github.com/ICTU/tool-time/issues/607).

## 0.0.69 - 2026-12-17

### Changed

- Log the messages that say the same thing for different causes under one name each, so the index of the log messages lists 80 messages instead of 91.

## 0.0.68 - 2026-12-15

### Removed

- Stop reporting a `set[stale-after=DAYS]`, `set[vulnerability-level=LEVEL]`, or `set[max-update-level=LEVEL]` as redundant where it agrees with the run's command-line option. Closes [#617](https://github.com/ICTU/tool-time/issues/617).
- Stop reporting an `ignore[update]`, a bound, or a `set[cooldown=…]` as redundant because the run leaves the file as it is, as where the scan starts in a member of a workspace or a Node project has no lock file. Closes [#619](https://github.com/ICTU/tool-time/issues/619).
- Stop reporting a bound, a level, a `set[cooldown=…]`, an `allow[hash-drift]`, or a `vulnerable` scope as redundant on a GitHub Action or pre-commit hook that a later run may pin to a version, such as one pinned to a branch. Closes [#618](https://github.com/ICTU/tool-time/issues/618).

## 0.0.67 - 2026-12-14

### Added

- Hold back the updates above a level for every reference in the run with `--max-update-level {major,minor,patch}`, and for one reference with an `# update-time: set[max-update-level=LEVEL]` marker. Closes [#146](https://github.com/ICTU/tool-time/issues/146).

### Changed

- Require Python 3.15 or later. Closes [#610](https://github.com/ICTU/tool-time/issues/610).

### Removed

- Remove the level-based directives `ignore[major-update]`, `ignore[minor-update]`, `allow[major-update]`, `allow[minor-update]`, `allow[patch-update]`, and `ignore[patch-update]`. Update-time reports them as invalid items; use `set[max-update-level=LEVEL]` instead. See [#146](https://github.com/ICTU/tool-time/issues/146).

### Fixed

- Warn where npm or pnpm cannot report whether its settings hold a cooldown, as Update-time does for uv, pip, and yarn, rather than applying the cooldown without a word. See [#546](https://github.com/ICTU/tool-time/issues/546).
- Give the first line a tool printed as the reason its settings cannot be read, rather than everything it printed, and log the commands that read a tool's settings at `DEBUG`, as other commands are. See [#546](https://github.com/ICTU/tool-time/issues/546).
- Warn about every item of a marker that Update-time cannot read, rather than about the first alone. See [#546](https://github.com/ICTU/tool-time/issues/546).
- Leave a Python package that the lock or the compiled file did not record before the run unreported, as for npm, pnpm, yarn, and bun, rather than reporting it as a new version. See [#546](https://github.com/ICTU/tool-time/issues/546).
- Ask a source once for an answer the run already has, rather than once per repository, URL, or candidate, as for a container registry's probe and jsDelivr's listings. See [#550](https://github.com/ICTU/tool-time/issues/550).
- Stop reading a container registry's tag listing that links back to a page it already served, and warn about it, rather than requesting that page without end. See [#550](https://github.com/ICTU/tool-time/issues/550).
- Adopt a PyPI release whose metadata PyPI does not serve, without a changelog, rather than keeping the reference on its version and logging an error. See [#550](https://github.com/ICTU/tool-time/issues/550).
- Read an npm package document that marks a version `"deprecated": false`, as `react`'s does, rather than warning that it holds a value of the wrong type and checking none of the package's versions. See [#550](https://github.com/ICTU/tool-time/issues/550).
- Show the changelog of a GitHub Action or pre-commit hook version that is tagged but not released once, rather than again for each reference that moves to it from another version. See [#550](https://github.com/ICTU/tool-time/issues/550).

## 0.0.66 - 2026-12-10

### Added

- Recompile a requirements file whose source is a `pyproject.toml`, update the exact pins the `pyproject.toml` declares, and check its other requirements at the versions the file pins. Closes [#568](https://github.com/ICTU/tool-time/issues/568).

### Changed

- Name a GitHub Action's or pre-commit hook's full commit SHA without a comment by the version tag that points at its commit, and update it from there, rather than leave it alone. Closes [#595](https://github.com/ICTU/tool-time/issues/595).

## 0.0.65 - 2026-12-06

### Added

- Update the Node version in an `.nvmrc`, within the Node engine range of the project's `package.json`. Closes [#594](https://github.com/ICTU/tool-time/issues/594).

## 0.0.64 - 2026-12-04

### Fixed

- Leave a GitHub Action that names a workflow or action of the scanned repository as it is, such as `uses: react/react/.github/workflows/shared.yml@main` in the repository `react/react`, rather than pinning it to a commit. Closes [#593](https://github.com/ICTU/tool-time/issues/593).
- Warn about a Docker Compose file or CircleCI config that cannot be read, and go on with the other files, rather than stopping the update of the container images. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Warn about a `yarn.lock` that is not UTF-8, rather than stopping the update of the `package.json` files. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Report a `pyproject.toml` or a `pom.xml` that cannot be read as unreadable, rather than as not valid TOML or XML. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Keep the CRLF line endings of a file Update-time writes, such as a Dockerfile, a `pyproject.toml`, or the source of a compiled requirements file, rather than turning them into line feeds. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Give a file Update-time fails to write, as on a full disk, back the text it held, and report it at `ERROR`, rather than leaving it partly written and stopping the updater. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Warn about a compiled requirements file that cannot be read back after its recompile, rather than stopping the updater. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Report at `ERROR` a `package.json` whose npm, pnpm, yarn, or bun update fails, as a failed `uv lock` is reported, rather than logging nothing where npm fails silently. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Warn about an answer from a source that lacks a value or holds a value of the wrong type, and go on without it, rather than stopping the updater for every reference of that dependency type. See [#551](https://github.com/ICTU/tool-time/issues/551).
- Leave a `package.json` dependency that the lock file links to a member of the workspace, such as `"react-server": "*"`, out of the npm registry checks, rather than warning about a package of the same name on the registry. Closes [#592](https://github.com/ICTU/tool-time/issues/592).

## 0.0.63 - 2026-11-20

### Added

- Warn about a Docker image, a Node engine version, or a Python version whose repository Docker Hub reports as archived. Closes [#577](https://github.com/ICTU/tool-time/issues/577).

## 0.0.62 - 2026-11-18

### Fixed

- Show a new version's changes without markup the reader cannot use: HTML tags, the blank lines of HTML anchors and comments, reStructuredText underlines and double backticks, and the anchor of the next version's section. Look for the changes elsewhere when the changelog lists none under the version's heading. Closes [#567](https://github.com/ICTU/tool-time/issues/567).
- Find a requirements file that adds its purpose with an underscore or a dot, such as `requirements_test.txt` or `requirements.prod.txt`, as well as with a hyphen. Closes [#571](https://github.com/ICTU/tool-time/issues/571).
- Tell the package manager of a `pyproject.toml` by its lock file before its tables, so a project that builds with pdm-backend or poetry-core and locks with uv is updated, and check rather than skip the dependencies of a project that pdm or Poetry manages. Closes [#569](https://github.com/ICTU/tool-time/issues/569).

## 0.0.61 - 2026-11-17

### Added

- End each log message in its name, such as `(new-version)`, which in a terminal links to the message's entry in `docs/log-messages.md`. The index shows a sample of each message and explains it. Closes [#543](https://github.com/ICTU/tool-time/issues/543).

### Fixed

- Say that Maven cannot read the reactor when Update-time passes over a pom, rather than that an earlier Maven run could not read it, since a pom of the reactor that does not parse stops Maven as well. Part of [#543](https://github.com/ICTU/tool-time/issues/543).
- Say that the risk level of an advisory whose CVSS vector does not score is unknown, rather than that its vulnerability is reported at unknown severity, since another advisory of the same vulnerability can give it a risk level. Part of [#543](https://github.com/ICTU/tool-time/issues/543).

## 0.0.60 - 2026-11-16

### Added

- Update the dependencies of a `package.json` that yarn 4.10 or later manages, check them and the catalogs of a `.yarnrc.yml`, and check rather than skip a project of an older yarn, which cannot apply a cooldown. Closes [#520](https://github.com/ICTU/tool-time/issues/520).

### Changed

- Warn about a workspace locked in a binary `bun.lockb` once, at its root, rather than once for each `package.json` it holds, and point each member at that warning at `DEBUG`. Part of [#520](https://github.com/ICTU/tool-time/issues/520).

### Fixed

- Report and check an aliased dependency, such as `"baz": "npm:react-is@^18.0.0"`, as the package it aliases, at the line declaring it, rather than looking the alias up on the npm registry. Part of [#520](https://github.com/ICTU/tool-time/issues/520).

## 0.0.59 - 2026-11-15

### Added

- Update and check the dependencies of a `package.json` that bun manages, rather than skipping it or running npm for it. Closes [#519](https://github.com/ICTU/tool-time/issues/519).
- Check the versions a bun or pnpm catalog names, and report a range that bun or pnpm rewrites in a catalog. Closes [#557](https://github.com/ICTU/tool-time/issues/557).

### Changed

- Run npm once for a workspace, at its root, rather than again for each member the root's run updated already. Part of [#519](https://github.com/ICTU/tool-time/issues/519).
- Run pnpm once for a workspace, at its root, rather than for each member, also where the root holds a `pnpm-workspace.yaml` without a `package.json`. Part of [#557](https://github.com/ICTU/tool-time/issues/557).

### Fixed

- Check the other sections of a `package.json` whose dependency section is not an object, rather than stopping the run. Part of [#557](https://github.com/ICTU/tool-time/issues/557).
- Warn about and skip a YAML file holding a value that reads as a date that does not exist, such as `2023-13-45`, rather than stopping the run. Part of [#557](https://github.com/ICTU/tool-time/issues/557).

## 0.0.58 - 2026-11-13

### Changed

- Drop a marker item Update-time cannot read and update the reference as usual, rather than leaving the reference unchanged, so the warning about such an item takes one form. Report a marker holding such an item as recognised, and quote a `package.json`'s whole `update-time` field in the `Recognised` line. Closes [#539](https://github.com/ICTU/tool-time/issues/539).

### Fixed

- Warn about and skip a `pyproject.toml` or inline script metadata that Update-time cannot parse. Closes [#511](https://github.com/ICTU/tool-time/issues/511).
- Move an exact pin that a `pyproject.toml` shares with a project it sources by path to the version that project moves to, also where the projects source each other, rather than leaving the pin behind where uv cannot lock it. Closes [#554](https://github.com/ICTU/tool-time/issues/554).

## 0.0.57 - 2026-11-11

### Fixed

- Leave a `pyproject.toml` that uv does not manage as it is, rather than writing a `uv.lock` beside it and an `exclude-newer` into it, and still check its dependencies. Closes [#507](https://github.com/ICTU/tool-time/issues/507).
- Log at `DEBUG` that each `pyproject.toml` and `package.json` the scan finds, and each script with inline script metadata, is checked before any other line about it. Closes [#521](https://github.com/ICTU/tool-time/issues/521).
- Report an npm, pnpm, or Maven that is not on the path once per file, as for uv, rather than once per command. Closes [#523](https://github.com/ICTU/tool-time/issues/523).
- Report a pom whose versions plugin configuration overrides an option that Update-time sets or relies on, and report the markers in a pom that names rules of its own as redundant, rather than claiming to hold versions back that Maven then adopts. Closes [#492](https://github.com/ICTU/tool-time/issues/492).
- Report a GitHub Action or pre-commit hook referenced by a version tag alone, which Update-time pins to a newer version, as a new version with its changelog rather than as a pin. Closes [#516](https://github.com/ICTU/tool-time/issues/516).
- Run npm for the root of an npm workspace that does not declare dependencies of its own, so Update-time reports the new versions and rewritten ranges of every member. Closes [#517](https://github.com/ICTU/tool-time/issues/517).
- Treat a `pyproject.toml` whose uv workspace does not have a `uv.lock` as a script without a lock: remove the lock the run creates, and pass the cooldown to uv on the command line rather than writing an `exclude-newer` into the file. Write no `exclude-newer` into a workspace whose `uv.lock` cannot be read either. Leave an `exclude-newer` that uv's settings hold in force for a script too, rather than passing a cutoff that overrides it. Closes [#518](https://github.com/ICTU/tool-time/issues/518).
- Leave a `package.json` whose project does not have a lock file as it is, rather than letting npm or pnpm write one, and still check its dependencies. Report the markers that steer its update as redundant because Update-time leaves it as it is, rather than because npm or pnpm resolves the version. Closes [#524](https://github.com/ICTU/tool-time/issues/524).
- Leave a `pyproject.toml` or `package.json` whose workspace root lies outside the scan root as it is, rather than writing files outside the scan, and still check its dependencies. Report the markers that steer its update as redundant because Update-time leaves it as it is. Log a path above the scan root relative to it, such as `../pyproject.toml`. Closes [#527](https://github.com/ICTU/tool-time/issues/527).
- Warn about an item Update-time cannot read without saying that it leaves the reference unchanged where an `ignore[update]` holds nothing back, such as on a `package.json` dependency. Closes [#530](https://github.com/ICTU/tool-time/issues/530).
- Report an `ignore[update]` and a bound on an image Update-time does not look up, such as one a Compose file builds, and an `ignore[update]` on a GitHub Action or pre-commit hook pinned to a bare commit SHA, as redundant, rather than logging that the marker holds the update back. Warn about an item Update-time cannot read on such a reference without saying that it leaves the reference unchanged.

## 0.0.56 - 2026-11-07

### Added

- Narrow the versions uv locks for a `pyproject.toml` or inline script metadata dependency by the bound of its marker, and keep a dependency without an exact pin on its locked version where its marker says `ignore[update]`, in a `pyproject.toml` and in a script that has a lock. See [#508](https://github.com/ICTU/tool-time/issues/508).

### Fixed

- Report a version that npm, or uv or pip-compile recompiling a requirements file, moves back to honour the cooldown as moved back, rather than as a new version with the older version's changelog. Closes [#505](https://github.com/ICTU/tool-time/issues/505).
- Keep a `.python-version` entry within the `requires-python` of the project's `pyproject.toml`, so uv still runs for the project, and warn about an entry outside it. Closes [#509](https://github.com/ICTU/tool-time/issues/509).
- Match each directory `--exclude-path` names relative to the scan root, also for the YAML files under `.github/`, CircleCI configs, Helm charts, and the Sphinx config. Closes [#504](https://github.com/ICTU/tool-time/issues/504).
- Move each exact pin of a `pyproject.toml` or of inline script metadata to the newest version that installs together with the other dependencies, rather than to the newest release of its package, and leave a pin with an environment marker as it is. See [#508](https://github.com/ICTU/tool-time/issues/508).
- Report a version that the `uv.lock` of a `pyproject.toml`, or the lock of a script, moves back to honour the cooldown as moved back. See [#508](https://github.com/ICTU/tool-time/issues/508).

## 0.0.55 - 2026-11-01

### Added

- Update the sources of a compiled requirements file, such as its `requirements.in`, and have uv or pip-compile recompile the file, whichever compiled it. Closes [#491](https://github.com/ICTU/tool-time/issues/491).

### Changed

- Set a value for a reference with a `set` marker, such as `set[cooldown=30]`, `set[stale-after=0]`, or `set[vulnerability-level=high]`. It replaces the comparison items, such as `ignore[stale<90]`, and the items `ignore[stale]` and `ignore[vulnerable]`. Hold a reference back with `ignore[update]` instead of a bare `ignore`. Closes [#496](https://github.com/ICTU/tool-time/issues/496).
- Report a marker's risk level as redundant where it and `--vulnerability-level` report the same vulnerabilities, and log each vulnerability it silences at `DEBUG`. See [#496](https://github.com/ICTU/tool-time/issues/496).
- Report `ignore[hash-drift]`, `ignore[floating-pin]`, and a bare `allow[update]` as redundant, since each asks for what Update-time does by default. See [#502](https://github.com/ICTU/tool-time/issues/502).

### Removed

- Remove the command-line options `--ignore-archived`, `--allow-hash-drift`, and `--allow-floating-pin`, and the level `none` of `--vulnerability-level`. Closes [#502](https://github.com/ICTU/tool-time/issues/502).

## 0.0.54 - 2026-10-27

### Added

- Report an `ignore[stale]`, `ignore[yanked]`, or `ignore[archived]` marker as redundant where its check finds nothing to silence, and a staleness threshold where it judges the newest release as `--stale-after` does. Closes [#343](https://github.com/ICTU/tool-time/issues/343).

## 0.0.53 - 2026-10-25

### Fixed

- Run pnpm rather than npm for a member of a pnpm workspace, so npm no longer writes a stray lock file into the member. Closes [#473](https://github.com/ICTU/tool-time/issues/473).
- Read the version in an image tag with a build number, such as `26.0.2_10-jre`, so a reference updates to such a tag and from it. Closes [#477](https://github.com/ICTU/tool-time/issues/477).
- Stop reporting a new version for a Maven artefact Maven Central does not serve, where Maven moved its property for an artefact Maven Central does serve. Closes [#478](https://github.com/ICTU/tool-time/issues/478).
- Report the publication date of a new Maven dependency or plugin version, as for the other dependency types. Closes [#479](https://github.com/ICTU/tool-time/issues/479).
- Warn once about a Maven dependency or plugin that a profile declares without a version, at the declaration managing its version, where Maven does not activate that profile. Closes [#480](https://github.com/ICTU/tool-time/issues/480).
- Report a range that npm or pnpm rewrites in a `package.json` while the version in the lock file stays where it was. Closes [#481](https://github.com/ICTU/tool-time/issues/481).

## 0.0.52 - 2026-10-23

### Fixed

- Apply the cooldown to the dependencies of an npm workspace member, and report the new versions npm moves for a member. Closes [#468](https://github.com/ICTU/tool-time/issues/468).
- Report at `ERROR` which `pyproject.toml` or inline script's dependencies Update-time did not update because uv failed to resolve them. Closes [#459](https://github.com/ICTU/tool-time/issues/459).
- Separate the `[tool.uv]` table that Update-time adds to a `pyproject.toml` from the table after it with a blank line, and keep a comment above that table where it was. Closes [#458](https://github.com/ICTU/tool-time/issues/458).
- Rewrite an inline `[tool]` or `[tool.uv]` table in a `pyproject.toml` as a normal table, so it can hold the cooldown Update-time writes there, and warn rather than stop where `tool` or `tool.uv` is not a table. Fixed as part of [#458](https://github.com/ICTU/tool-time/issues/458).
- Report the new version of an npm dependency where `node_modules` is missing, and keep `package.json` as npm or pnpm saves it, in step with the lock file. Closes [#457](https://github.com/ICTU/tool-time/issues/457).
- Stop npm, pnpm, and uv from writing a lock file beside a `package.json` or `pyproject.toml` that does not declare dependencies. Closes [#456](https://github.com/ICTU/tool-time/issues/456).
- Stop a Maven run over a pom from advancing a property that another pom of the reactor declares or names. Such an update skipped the cooldown and the variant check, and went unlogged. Closes [#453](https://github.com/ICTU/tool-time/issues/453).
- Fill in the properties through which a Maven pom names its GitHub repository, such as `${project.artifactId}`. Closes [#455](https://github.com/ICTU/tool-time/issues/455).
- Keep Maven from adopting a pre-release whose number has dots in it, such as `2.4.0-b180830.0359`. Closes [#454](https://github.com/ICTU/tool-time/issues/454).
- Log at `DEBUG` rather than warn when the registry does not serve an image's repository, as for an image the project builds itself. Closes [#451](https://github.com/ICTU/tool-time/issues/451).
- Date a GitHub release whose tag was moved onto a later commit by that commit, rather than by its publication date. Closes [#452](https://github.com/ICTU/tool-time/issues/452).

## 0.0.51 - 2026-10-21

### Added

- Update a Dockerfile's base image that names its image or tag through build arguments, writing the new version onto the line that holds it. Closes [#357](https://github.com/ICTU/tool-time/issues/357).
- Update a `Containerfile` as Update-time updates a Dockerfile. Added as part of [#448](https://github.com/ICTU/tool-time/issues/448).

## 0.0.50 - 2026-10-20

### Added

- Link a new version's changes to the page they come from. Closes [#399](https://github.com/ICTU/tool-time/issues/399).
- Warn about a `package.json` dependency pinned to an exact version that npm deprecated or a security advisory names. Closes [#252](https://github.com/ICTU/tool-time/issues/252).
- Let a `package.json` dependency take a marker in the file's `update-time` field, so it can silence or set a threshold for its warnings. Closes [#255](https://github.com/ICTU/tool-time/issues/255).

## 0.0.49 - 2026-10-18

### Added

- Log at `DEBUG` the version of Update-time, its command-line arguments, which credentials are set, the proxies and CA bundle it uses, the OS, and the versions of Python and of each tool it runs. Log at `ERROR` when GitHub's rate limit is used up. Stop a run on Ctrl-C, Ctrl-\, SIGTERM, or SIGHUP, logging which signal stopped it. Closes [#437](https://github.com/ICTU/tool-time/issues/437).

### Fixed

- Run Maven over none of the poms left in a reactor that Maven cannot read, and name the pom whose update broke the reactor. Closes [#438](https://github.com/ICTU/tool-time/issues/438).

## 0.0.48 - 2026-10-17

### Fixed

- Keep a Maven dependency or plugin on the variant its version names. Closes [#433](https://github.com/ICTU/tool-time/issues/433).
- Check a Maven module against the BOM of its own project in the working tree, not against a published copy. Closes [#432](https://github.com/ICTU/tool-time/issues/432).

## 0.0.47 - 2026-10-16

### Added

- Warn about a GitHub Action left on a version an OSV advisory names. Closes [#411](https://github.com/ICTU/tool-time/issues/411).

## 0.0.46 - 2026-10-15

### Fixed

- Log at `DEBUG` the newest version held back by the cooldown, and the date its cooldown ends. Closes [#414](https://github.com/ICTU/tool-time/issues/414).
- Update a Docker image to the tag as the registry spells it, such as `cimg/base:2024.01`, instead of to a tag the registry does not serve, such as `cimg/base:2024.1`. Found while working on [#415](https://github.com/ICTU/tool-time/issues/415).
- Update a Docker image whose tag spells a date with dashes, such as `2023-10-20`, or a date and a time, such as `2026-02-12-23-06-03`, to the newest such tag. Closes [#415](https://github.com/ICTU/tool-time/issues/415).
- Update a Docker image whose tag names a label after a date, such as `trixie-20260803-slim`, to the newest such tag. Closes [#426](https://github.com/ICTU/tool-time/issues/426).

## 0.0.45 - 2026-10-13

### Changed

- Update the Node engine version and the Python version from the latest release on Docker Hub, instead of following the base image in the project's Dockerfile. A project that holds its base image back with a marker needs the same marker on the Node engine version or the Python version. Closes [#419](https://github.com/ICTU/tool-time/issues/419).

### Fixed

- Update the base image of a `Dockerfile` in a `.devcontainer` folder, and of a hidden Dockerfile such as `.gitpod.Dockerfile`, instead of skipping that Dockerfile as hidden. Closes [#413](https://github.com/ICTU/tool-time/issues/413).
- Leave a Docker image reference whose image name or tag holds a variable or a template, such as `redis:7.2-${VARIANT}`, as it is and report it at `DEBUG`, instead of updating and pinning the part before the variable. Closes [#412](https://github.com/ICTU/tool-time/issues/412).

## 0.0.44 - 2026-10-12

### Fixed

- Report an `allow[hash-drift]` as redundant wherever it adopts nothing, not only beside a commit SHA. Closes [#408](https://github.com/ICTU/tool-time/issues/408).
- Show the full release notes of a version `X.Y.0` from a changelog that heads the release `X.Y` and names `X.Y.0` in its prose, instead of only its introduction. Closes [#407](https://github.com/ICTU/tool-time/issues/407).

## 0.0.43 - 2026-10-11

### Added

- Read and apply markers in a `pom.xml`, in an XML comment at the end of a Maven dependency's or plugin's line. Part of [#382](https://github.com/ICTU/tool-time/issues/382).
- Report a directive in a `pom.xml` marker that decides nothing for its dependency or plugin as redundant. Part of [#382](https://github.com/ICTU/tool-time/issues/382).

### Fixed

- Report the new version of an artefact that two declarations in a `pom.xml` version through one property, and warn about that artefact, once rather than once per declaration. Part of [#382](https://github.com/ICTU/tool-time/issues/382).
- Measure the cooldown of a GitHub version tag without a release against the publication date of a release of the same commit, instead of against the commit's date. Closes [#400](https://github.com/ICTU/tool-time/issues/400).
- Show the release notes of the new version alone, also from a changelog that links each release heading to a comparison with the release before it. Closes [#403](https://github.com/ICTU/tool-time/issues/403).

## 0.0.42 - 2026-10-07

### Added

- Report the new version of a Maven plugin that a property versions. Closes [#388](https://github.com/ICTU/tool-time/issues/388).
- Pin a GitHub Action or pre-commit hook that references a branch, a tag such as `stable-2024`, or a short commit SHA to the commit it points at, and warn when a branch moves on. Closes [#322](https://github.com/ICTU/tool-time/issues/322).

### Changed

- Adopt hash drift only once a moved version tag's new commit or a re-pushed image's new digest is older than the cooldown, and move a branch to its newest commit older than the cooldown, never back. Part of [#322](https://github.com/ICTU/tool-time/issues/322).

### Fixed

- Warn about hash drift on a version tag or image tag that was moved or re-pushed inside the cooldown, instead of leaving it unreported, unless the reference opts into adopting drift. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Pin an image tag or a GitHub version tag that was pushed or tagged inside the cooldown, or whose commit cannot be dated, instead of leaving it unpinned. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Report an `allow[floating-pin]`, an `allow[hash-drift]`, a bound, or a cooldown on a GitHub Action or pre-commit hook that names a commit SHA as redundant. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Keep a `requirements.txt` pin on its version when PyPI does not serve the metadata of a newer release, instead of trying the older releases. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Hold back a newer Docker Hub tag whose push date Docker Hub fails to report, instead of adopting it without a cooldown. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Pin and check a GitHub Action or pre-commit hook that references a moving version tag such as `v4` by the commit that tag points at, not by the commit of `v4.0.0`, which spells the same version. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Pin and check an image tag such as `python:3.12` by the digest that tag serves, not by the digest of `3.12.0`, which spells the same version. Part of [#322](https://github.com/ICTU/tool-time/issues/322).
- Warn about hash drift on a floating image tag whose new digest only floating tags serve. Closes [#396](https://github.com/ICTU/tool-time/issues/396).
- Warn once about a Maven dependency or plugin whose version a scanned pom manages, rather than once per declaration. Closes [#386](https://github.com/ICTU/tool-time/issues/386).

## 0.0.41 - 2026-09-30

### Changed

- Check and hold back a Maven dependency or plugin whose group, artifact, or version another pom decides, and report its new version under the coordinates Maven resolves. Closes [#379](https://github.com/ICTU/tool-time/issues/379).

### Fixed

- Warn about a Maven plugin the run leaves on a vulnerable version. Closes [#389](https://github.com/ICTU/tool-time/issues/389).
- Keep a Maven dependency off a pre-release such as `2.0-a1`, `2.0-b1`, or `2.0-milestone-1`. Closes [#383](https://github.com/ICTU/tool-time/issues/383).
- Check and hold back a Maven dependency or plugin whose group, artifact, or version names a property of its own pom in part, such as `akka-actor_${scala.binary}`. Part of [#379](https://github.com/ICTU/tool-time/issues/379).

## 0.0.40 - 2026-09-26

### Added

- Show what changed in the new version of each Maven dependency that Maven updated. Closes [#374](https://github.com/ICTU/tool-time/issues/374).

### Changed

- Check a Maven dependency for archival when its pom names its GitHub repository in the project's own `<url>` rather than in `<scm>`, or leaves it to the parent pom. Closes [#374](https://github.com/ICTU/tool-time/issues/374).

## 0.0.39 - 2026-09-23

### Added

- Apply the cooldown to the Maven dependencies a `pom.xml` declares. Closes [#361](https://github.com/ICTU/tool-time/issues/361).
- Warn about the vulnerable, stale, and archived Maven dependencies and plugins a `pom.xml` declares. Closes [#363](https://github.com/ICTU/tool-time/issues/363).

### Fixed

- Show a changelog that opens with a list, a quote, or a table without a blank line above it. Closes [#368](https://github.com/ICTU/tool-time/issues/368).
- Show a changelog heading that opens with non-breaking spaces without indenting it. Closes [#369](https://github.com/ICTU/tool-time/issues/369).

## 0.0.38 - 2026-09-18

### Added

- Update the Maven dependencies a `pom.xml` declares. Closes [#354](https://github.com/ICTU/tool-time/issues/354).

## 0.0.37 - 2026-09-16

### Changed

- Leave the images a Docker Compose file builds alone, instead of asking a registry about them. Closes [#356](https://github.com/ICTU/tool-time/issues/356).
- Report each reference a file accounts for itself at log level DEBUG, naming why. Part of [#356](https://github.com/ICTU/tool-time/issues/356).
- Warn about a Docker Compose file or CircleCI config whose YAML does not parse, and skip it. Part of [#356](https://github.com/ICTU/tool-time/issues/356).
- Name the advisory in the log line reporting a vulnerability warning silenced by a marker. Closes [#350](https://github.com/ICTU/tool-time/issues/350).
- Name the advisory in the log line reporting a vulnerability warning silenced by `--ignore-vulnerability`, and quote the identifier you passed rather than the one the advisory database answered under. Part of [#350](https://github.com/ICTU/tool-time/issues/350).

## 0.0.36 - 2026-09-14

### Changed

- Render a new version's changes as Markdown when their changelog is written in Markdown, and as the project wrote them when it is not. Closes [#340](https://github.com/ICTU/tool-time/issues/340).
- Render a shortcode such as `:zap:` in a new version's changes as the emoji it names, when the changelog is written in Markdown. Closes [#339](https://github.com/ICTU/tool-time/issues/339).

## 0.0.35 - 2026-09-12

### Added

- Switch the archival check off for the whole run with `--ignore-archived`. Closes [#323](https://github.com/ICTU/tool-time/issues/323).
- Steer a `pyproject.toml` or inline script metadata dependency with an `# update-time:` marker, and warn about a marker item that cannot be read, whose comparison runs the wrong way, or that is redundant. Closes [#256](https://github.com/ICTU/tool-time/issues/256).

### Fixed

- Report an npm package's changes from a changelog file in its repository when no release matches its version, instead of reporting that no changelog is available. Closes [#327](https://github.com/ICTU/tool-time/issues/327).
- Look for that changelog file in the directory a monorepo builds the package from, and not only in the repository's root. Part of [#327](https://github.com/ICTU/tool-time/issues/327).
- Report the changes of a package whose monorepo tag joins its name and the version with a slash, such as `pyproject-fmt`, instead of the release notes of another repository that carries its name. Closes [#335](https://github.com/ICTU/tool-time/issues/335).
- Log a changelog URL at `DEBUG` when the project's own source answers it with an error, instead of warning about a fetch the reader cannot fix. Part of [#335](https://github.com/ICTU/tool-time/issues/335).
- Report no staleness for an image tag the registry does not serve, instead of dating it by the repository's newest release. Closes [#341](https://github.com/ICTU/tool-time/issues/341).

## 0.0.34 - 2026-09-04

### Fixed

- Read a Python dependency however PEP 508 spells it, instead of skipping or misreading one that carries an extra, an environment marker, or spaces around its operator. Closes [#315](https://github.com/ICTU/tool-time/issues/315).
- Leave a `requirements.txt` requirement combining `==` with another specifier unchanged, instead of rewriting it into one no version satisfies. Part of [#315](https://github.com/ICTU/tool-time/issues/315).
- Leave a string outside a `pyproject.toml`'s dependency arrays alone, and report every declaration at its own line. Part of [#315](https://github.com/ICTU/tool-time/issues/315).
- Leave a dependency uv resolves through a `[tool.uv] sources` entry out of the PyPI checks, instead of asking PyPI for a release it does not serve. Part of [#315](https://github.com/ICTU/tool-time/issues/315).
- Report the changes of a scoped npm package whose repository tags its releases without the scope, such as `@vitejs/plugin-react`. Closes [#326](https://github.com/ICTU/tool-time/issues/326).

## 0.0.33 - 2026-09-01

### Added

- Warn when a dependency's source declares it archived. Closes [#226](https://github.com/ICTU/tool-time/issues/226).

### Fixed

- Report a directive its source cannot apply as redundant for a GitHub Action or a pre-commit hook that names a branch rather than a version, instead of passing the marker over.
- Find a lowercase `dockerfile` when deriving the Node engine version and the `.python-version` entry from a base image, as the Docker image updater already does.
- Name the directive that opted a reference in when reporting an adopted hash drift or a kept floating tag, instead of every `allow` directive its marker carries.
- Name the `ignore` directive that held a reference's update or warning back, instead of every `ignore` directive its marker carries.
- Read an `# update-time: ignore[hash-drift]` marker, which keeps a reference's hash pin in a run passing `--allow-hash-drift`, instead of reporting it as an invalid item and freezing the reference.

## 0.0.32 - 2026-08-28

### Added

- Support a marker on the Node engine version in a `package.json`. Closes [#257](https://github.com/ICTU/tool-time/issues/257).

### Fixed

- Update the `node` version a `package.json` declares under `engines` alone, instead of every `node` version the file declares, such as a Volta pin or a dependency of that name. Closes [#304](https://github.com/ICTU/tool-time/issues/304).
- Leave the Node engine version alone when the Node base image's tag carries no version to sync it to, such as `node:22.x`, instead of writing the tag's digits into the `package.json`.

## 0.0.31 - 2026-08-26

### Fixed

- Find a changelog anywhere below a repository's `doc` or `docs` directory, such as GitPython's `doc/source/changes.rst`, instead of reading its root only. Closes [#301](https://github.com/ICTU/tool-time/issues/301).

## 0.0.30 - 2026-08-25

### Added

- Warn about a stale dated snapshot tag, such as `debian:bookworm-20260803`, instead of never checking such a tag for staleness. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Pin a floating image tag on a registry other than Docker Hub, such as `ghcr.io/owner/app:latest`, to the version tag and digest it serves, instead of leaving it as it is. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Warn about an `allow[floating-pin]` marker that keeps nothing floating, because the reference's pin names a version or a marker holds its update back, instead of accepting it in silence. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Pin an image reference that names no tag, such as a Dockerfile's `FROM python` or a Docker Compose `image: redis`, to the version and digest its `latest` tag serves, instead of passing it over in silence. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Pin an image tag that names neither a version nor a channel, such as `debian:dev-2024`, to the digest it serves, instead of leaving it unpinned. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Update a base image whose `FROM` is written in lower case, and leave alone a `FROM` that does not open its line, such as one mentioned in a comment. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Pin a floating image tag, such as `python:latest`, to the version tag and digest it currently serves, instead of passing it over in silence. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Keep a reference's floating image tag as it is when the reference is marked `# update-time: allow[floating-pin]`. Part of [#245](https://github.com/ICTU/tool-time/issues/245).
- Keep every floating image tag in the scan as it is with the new `--allow-floating-pin` option. Part of [#245](https://github.com/ICTU/tool-time/issues/245).

### Fixed

- Update a dated snapshot tag that carries a label, such as `debian:bookworm-20240110`, to the newest snapshot under that label, instead of leaving the tag as it is. Part of [#296](https://github.com/ICTU/tool-time/issues/296).
- Measure an image reference against the image's newest release, whatever tag the reference names, instead of against the tag it is pinned to. Part of [#296](https://github.com/ICTU/tool-time/issues/296).
- Check a reference on a floating image tag, such as `python:latest`, for staleness, instead of leaving it unchecked. Part of [#296](https://github.com/ICTU/tool-time/issues/296).
- Name the dependency's newest release in the staleness warning, instead of the version the run leaves the reference on. Part of [#296](https://github.com/ICTU/tool-time/issues/296).
- Keep a reference on its release line where a repository publishes dated snapshot tags beside its releases, such as Alpine's `20260805` beside `3.24.1`, instead of moving the reference onto the snapshot. Closes [#293](https://github.com/ICTU/tool-time/issues/293).
- Report the changes from the repository named after the package, instead of those from the first GitHub repository its description links, such as the `aws/aws-cli` in botocore's description. Closes [#280](https://github.com/ICTU/tool-time/issues/280).
- Report the changes for a release its changelog heads one component shorter, such as mypy heading version `1.11.0` as `Mypy 1.11`, instead of reporting no changelog available. Closes [#278](https://github.com/ICTU/tool-time/issues/278).
- Report the changes for a dependency whose repository tags a release `<package>-<version>` or `<package>@<version>`, such as selenium and astro, instead of reporting no changelog available. Closes [#273](https://github.com/ICTU/tool-time/issues/273).
- Report one version's changes for more changelog shapes: versions headed without markup, a version's name spelled inside a longer version, an entry closed by a shallower heading, and a heading inside a fenced code block. Closes [#281](https://github.com/ICTU/tool-time/issues/281).
- Report the changes for a Python dependency whose changelog lives in a file in its repository, such as gevent's `CHANGES.rst`, instead of reporting no changelog available. Closes [#272](https://github.com/ICTU/tool-time/issues/272).
- Report one version's changes for a changelog whose versions are headed the reStructuredText way, or at another Markdown level than two, instead of running on into the previous version. Part of [#272](https://github.com/ICTU/tool-time/issues/272).
- Report no changes for a version the changelog does not name, instead of the changelog's opening lines. Closes [#270](https://github.com/ICTU/tool-time/issues/270).
- Update a Python dependency whose PyPI metadata reports no project URLs, instead of ending the run with a traceback and leaving every pin in the file it was rewriting unchanged. Closes [#271](https://github.com/ICTU/tool-time/issues/271).
- Keep updating the references in a file when a source answers in a shape it permits and Update-time did not accept, such as a null where a list was expected, instead of ending the run with a traceback and leaving the file unchanged. Closes [#274](https://github.com/ICTU/tool-time/issues/274).

## 0.0.29 - 2026-08-17

### Added

- Check a dependency declared in a `pyproject.toml` or in PEP 723 inline script metadata without an exact pin for staleness. Closes [#239](https://github.com/ICTU/tool-time/issues/239).

## 0.0.28 - 2026-08-15

### Added

- Warn about a `stale` marker on a reference whose source reports no publication date to measure staleness against, instead of accepting it in silence. Closes [#221](https://github.com/ICTU/tool-time/issues/221).
- Warn about a stale dependency declared in a `requirements.txt` without an exact pin, and report the marker directives that decide nothing for such a requirement. Closes [#240](https://github.com/ICTU/tool-time/issues/240).

### Changed

- Rename `--warn-vulnerability-level` to `--vulnerability-level`, and enumerate the levels it accepts in the help, as `--log-level` does. Closes [#244](https://github.com/ICTU/tool-time/issues/244).

### Fixed

- Update and check an indented requirement in a `requirements.txt`, which pip reads as a requirement like any other but Update-time passed over. Part of [#240](https://github.com/ICTU/tool-time/issues/240).
- Keep checking a reference whose `# update-time:` marker holds an item Update-time cannot read: the marker now holds back the update rather than every check, so a stale, yanked, or vulnerable version is still reported, and the items beside the unreadable one still apply. Part of [#240](https://github.com/ICTU/tool-time/issues/240).
- Name the directive a redundant-marker warning is about, instead of every `ignore` directive on the reference's line, so a directive beside it that holds plenty back is no longer reported as holding nothing back. Part of [#221](https://github.com/ICTU/tool-time/issues/221).
- Name a `vulnerable` scope set with `allow`, such as `allow[vulnerable>=high]`, in the warning reporting it as redundant. Such a warning previously named no directive at all. Part of [#221](https://github.com/ICTU/tool-time/issues/221).

## 0.0.27 - 2026-08-13

### Added

- Warn about a pin left on a yanked release in a `pyproject.toml` or a PEP 723 inline script metadata block, as Update-time already does for a `requirements.txt` pin. Closes [#234](https://github.com/ICTU/tool-time/issues/234).
- Warn about a `cooldown` marker on a reference whose source reports no publication date to measure a cooldown against, instead of accepting it in silence. Closes [#205](https://github.com/ICTU/tool-time/issues/205).

## 0.0.26 - 2026-08-12

### Changed

- Remove the column that named the Update-time module each log line came from. Closes [#230](https://github.com/ICTU/tool-time/issues/230).
- Report a dependency that uv, npm, or pnpm updates at the line declaring it, instead of at the file: the new version available for it, and the staleness and vulnerability warnings it gets. Closes [#218](https://github.com/ICTU/tool-time/issues/218).

### Fixed

- Report every pin of a dependency that a `pyproject.toml` or PEP 723 inline script metadata file pins more than once, instead of only the last one, so no pin's available new version, staleness, or vulnerability goes unreported. Part of [#218](https://github.com/ICTU/tool-time/issues/218).
- Update a `pyproject.toml` or PEP 723 inline script metadata dependency whose name is spelled with a `_` or a `.`, such as `typing_extensions`, instead of reporting a new version for it and then leaving its pin unchanged. Part of [#218](https://github.com/ICTU/tool-time/issues/218).
- Read a GitHub repository URL in three more spellings: git's scp-like `git@github.com:owner/repo` form, npm's `github:owner/repo` host shorthand, and npm's bare `owner/repo` shorthand. A pre-commit hook whose repository uses the scp-like form is updated instead of being silently left alone. The changelog of a package whose npm `repository` uses any of the three is found instead of being reported missing. Closes [#224](https://github.com/ICTU/tool-time/issues/224).
- Look for the changelog of a Python dependency under every project URL PyPI publishes, matching their labels as [PEP 753](https://peps.python.org/pep-0753/) prescribes, and never read a GitHub sponsors URL as a repository. Closes [#225](https://github.com/ICTU/tool-time/issues/225).

## 0.0.25 - 2026-08-10

### Added

- Warn when the version a Python dependency or a jsDelivr URL is left on has a known vulnerability, according to the [OSV](https://osv.dev) database. Closes [#210](https://github.com/ICTU/tool-time/issues/210).

## 0.0.24 - 2026-08-07

### Fixed

- Report the changelog of a dependency whose repository URL is an ssh URL, instead of reporting that no changelog is available. Closes [#206](https://github.com/ICTU/tool-time/issues/206).

## 0.0.23 - 2026-08-05

### Added

- Warn when the version tag a GitHub Action or pre-commit hook is pinned to points at another commit than the pinned one. Part of [#179](https://github.com/ICTU/tool-time/issues/179).
- Warn when the Subresource Integrity hash a jsDelivr URL declares is not the one jsDelivr serves for that version. Part of [#179](https://github.com/ICTU/tool-time/issues/179).
- Adopt the commit a moved tag points at, instead of only warning about it, when a GitHub Action or pre-commit hook is marked `# update-time: allow[hash-drift]` or `--allow-hash-drift` is passed. Part of [#179](https://github.com/ICTU/tool-time/issues/179).
- Override the stale-after period for a single reference with `# update-time: ignore[stale<90]`. Closes [#192](https://github.com/ICTU/tool-time/issues/192).
- Override the cooldown period for a single reference with `# update-time: ignore[cooldown<30]`. Closes [#193](https://github.com/ICTU/tool-time/issues/193).

### Changed

- Rename the digest-drift opt-in to `# update-time: allow[hash-drift]` and `--allow-hash-drift`, so it names what an image digest, a commit SHA, and an integrity hash have in common. Part of [#179](https://github.com/ICTU/tool-time/issues/179).
- Warn about an `# update-time:` marker Update-time cannot read, such as a mistyped `ignore[stlae]` or a bracket that is never closed, instead of silently freezing the reference or dropping the bound it holds. Closes [#195](https://github.com/ICTU/tool-time/issues/195).

### Fixed

- Leave a file's line endings alone when updating a reference in it: CRLF endings are no longer rewritten to LF, and a file without a final newline no longer gains one. Part of [#181](https://github.com/ICTU/tool-time/issues/181).
- Apply a cooldown of more days than a date can express, from `--cooldown` or an `# update-time: ignore[cooldown<DAYS]` marker, instead of aborting the run with an error. Part of [#193](https://github.com/ICTU/tool-time/issues/193).

## 0.0.22 - 2026-07-28

### Added

- Warn when the version a dependency is pinned to has been yanked from PyPI, or deprecated on npm, and hold the warning back with an `# update-time: ignore[yanked]` marker. Closes [#147](https://github.com/ICTU/tool-time/issues/147).
- Honour `# update-time:` markers on the jsDelivr URLs in a Sphinx config, both inline and on the line above. Part of [#177](https://github.com/ICTU/tool-time/issues/177).
- Pin a jsDelivr URL that declares no Subresource Integrity hash, by inserting one into the attribute dictionary that accompanies it. Closes [#177](https://github.com/ICTU/tool-time/issues/177).

### Changed

- Report a recognised `# update-time:` marker as `Recognised update-time marker ...` instead of `Applying update-time marker ...`, so the message says the marker was understood rather than implying it had an effect.

### Fixed

- Log at log-level DEBUG when an `# update-time: ignore[stale]` or `# update-time: ignore[yanked]` marker holds a warning back. Closes [#169](https://github.com/ICTU/tool-time/issues/169).
- Attribute the staleness, yank, redundant-bound, and GitHub pin log records to the updater that triggered them, so the source position in the log names the updater like every other record. Closes [#171](https://github.com/ICTU/tool-time/issues/171).
- Warn when an `# update-time: ignore[yanked]` marker is on a reference whose source has no yank concept, so it can never hold anything back. Closes [#172](https://github.com/ICTU/tool-time/issues/172).
- Report the log messages about a jsDelivr URL at the URL's line (`docs/conf.py:3`) instead of at the file only. Part of [#177](https://github.com/ICTU/tool-time/issues/177).

## 0.0.21 - 2026-07-22

### Added

- Append the line number of a reference to the file location in the log (`docs/requirements.txt:42`), styled as one unit, so clicking it in a supporting terminal jumps to the line. Closes [#164](https://github.com/ICTU/tool-time/issues/164).
- Update the CPython version pinned in `.python-version` files, following the Python base image in the project's Dockerfile or the latest [Python](https://hub.docker.com/_/python) release on Docker Hub. Closes [#142](https://github.com/ICTU/tool-time/issues/142).
- Update the hook versions pinned in `.pre-commit-config.yaml` files: bump each GitHub-hosted hook's `rev:` to its latest version, pin an unpinned tag to a commit SHA using pre-commit's own `# frozen:` comment convention, and apply the cooldown and staleness check like any other dependency. Closes [#144](https://github.com/ICTU/tool-time/issues/144).

### Changed

- Update the Node engine to the latest [Node](https://hub.docker.com/_/node) release on Docker Hub when no Dockerfile declares a numeric Node base image to derive it from, instead of logging an error. Part of [#156](https://github.com/ICTU/tool-time/issues/156).

### Fixed

- Echo `# update-time:` markers back to the user exactly as written in the file — the whole marker, its `ignore` directive when an update is held back, and its `allow` directives when digest drift is adopted — so the log lines match what the user typed. Closes [#153](https://github.com/ICTU/tool-time/issues/153).

## 0.0.20 - 2026-07-20

### Added

- Hold back major or minor updates with level-based bounds: `# update-time: ignore[minor-update]` on a `python:3.12` pin keeps `3.12` patch updates coming while blocking `3.13`. Unlike `ignore[update>=3.13]` it re-anchors to the pinned version on every run, so the comment survives migrations unedited. The `allow` complements (`allow[minor-update]`, `allow[patch-update]`) work too. Closes [#145](https://github.com/ICTU/tool-time/issues/145).
- Support GitHub versions that are tagged but not released: a version that was tagged without being published as a GitHub release is now an update candidate too, with the publication date for the cooldown taken from the tagged commit. Closes [#143](https://github.com/ICTU/tool-time/issues/143).

### Fixed

- Keep an image tag's spelling when the registry lists the same version under another name: a reference pinned to, for example, `node:22.15.0` was sometimes rewritten to the alias tag `node:22.15` — the same version, spelled shorter — when no newer version was eligible.

## 0.0.19 - 2026-07-16

### Added

- Bound how far a line-based reference may update by adding a version specifier to the `update` scope. For example, `# update-time: allow[update<3.13]` limits updates to those smaller than 3.13, so a `python:3.12.x` pin keeps getting `3.12` patches without jumping to `3.13`. Closes [#58](https://github.com/ICTU/tool-time/issues/58).
- Update exact `==` pins in the [PEP 723](https://peps.python.org/pep-0723/) inline script metadata (`# /// script` blocks) of standalone `*.py` files, using uv, the same way `pyproject.toml` dependencies are updated. Closes [#29](https://github.com/ICTU/tool-time/issues/29).
- Refuse to run when the scanned directory is not inside a git repository, so Update-time's in-place rewrites always have a `git restore` safety net. Pass `--force` to run anyway. Closes [#81](https://github.com/ICTU/tool-time/issues/81).
- Color the dependency name in bold white in the log output, so it stands out from the surrounding message when skimming a run. Closes [#128](https://github.com/ICTU/tool-time/issues/128).

### Fixed

- Keep pnpm-managed `package.json` dependencies within their declared version ranges, as npm-managed dependencies already were, instead of bumping every dependency to the newest release regardless of the declared range. Closes [#135](https://github.com/ICTU/tool-time/issues/135).
- Color a `sha256:` digest as a single token in the log output. Rich's automatic highlighting previously matched only a fragment of a digest — reading for example `a256:a4fd` as an IPv6 address — so the digest came out partly colored and partly plain.

## 0.0.18 - 2026-07-10

### Added

- Opt in to adopting image digest drift. When an already-pinned image tag has been re-pushed under the same version, Update-time still warns by default, but a new `# update-time: allow[digest-drift]` marker (or the global `--allow-image-digest-drift` flag) now makes it adopt the new digest instead. Closes [#120](https://github.com/ICTU/tool-time/issues/120).

### Fixed

- Update and pin base images in Dockerfile `FROM` lines that carry a `--platform=…` flag (for example `FROM --platform=$BUILDPLATFORM python:3.14`), common in multi-arch builds. Previously such lines didn't match and were silently left un-updated and un-pinned. The `--platform=…` flag is left untouched. Closes [#90](https://github.com/ICTU/tool-time/issues/90).

## 0.0.17 - 2026-07-09

### Added

- Warn when a dependency's newest release is older than a threshold, surfacing pins on abandoned or long-unmaintained projects. The threshold defaults to 365 days and is set with the new `--stale-after DAYS` option. Closes [#116](https://github.com/ICTU/tool-time/issues/116).
- Scope the `# update-time: ignore` marker with an optional `[update]` or `[stale]` suffix: `ignore[update]` holds back the version update but still warns when the dependency is stale, and `ignore[stale]` silences the staleness warning while still updating. A bare `ignore` holds back both.
- Discover and update requirements files named `<purpose>-requirements.txt` (for example `dev-requirements.txt`), in addition to the already recognised `requirements.txt`, `requirements-<purpose>.txt` (for example `requirements-dev.txt`), and `requirements/*.txt`. Closes [#114](https://github.com/ICTU/tool-time/issues/114).

## 0.0.16 - 2026-07-07

### Added

- Upgrade a version number embedded in an image tag's suffix. A pin such as `python:3.14.6-alpine3.23` now advances its `alpine3.23` to a newer `alpine3.24` (on its own or together with a bump of the main version, for example to `3.15.0-alpine3.24`) instead of keeping the suffix version forever. Closes [#107](https://github.com/ICTU/tool-time/issues/107).
- Warn when an already-pinned image tag has been re-pushed with a different digest. If a reference such as `python:3.14.6@sha256:…` is already at the latest version but the registry now serves a different digest for that tag, Update-time logs a warning and leaves the pin unchanged, rather than silently adopting the new digest. Closes [#110](https://github.com/ICTU/tool-time/issues/110).

### Fixed

- In the pathological case where an unpinned `uses:` reference in a GitHub Actions workflow was newer than the repo's latest eligible release, the reference would get pinned to the newer version with the older release's commit SHA. Closes [#104](https://github.com/ICTU/tool-time/issues/104).

## 0.0.15 - 2026-07-05

### Added

- Accept an optional positional `PATH` argument to scan a directory other than the current one (`update-time ../other-project`), instead of having to `cd` there first. Closes [#86](https://github.com/ICTU/tool-time/issues/86).
- Add a `--exclude-path` option to exclude a comma-separated list of directories, relative to the scan root, from the walk (`update-time --exclude-path vendor,packages/legacy`). Closes [#84](https://github.com/ICTU/tool-time/issues/84).

### Fixed

- Keep uv-managed projects reproducible after an update: `uv sync --locked` no longer fails with “Resolving despite existing lockfile due to removal of global exclude newer.” Update-time now writes its cooldown into `[tool.uv] exclude-newer` in `pyproject.toml` instead of passing it to uv only on the command line, so uv applies the same cooldown on every command. Closes [#94](https://github.com/ICTU/tool-time/issues/94).

## 0.0.14 - 2026-07-03

### Added

- Recognise the `update-time: ignore` marker in `.devcontainer/devcontainer.json` and `.devcontainer.json`, written as a `//` comment since these files are JSONC.

### Changed

- Send all diagnostics — the new-version report as well as warnings and errors — to standard error instead of standard output, so stdout stays clean for the `--version`/`--help` output and the whole run is redirectable in one stream (`update-time 2> run.log`).

### Fixed

- Report a user-facing error for a non-integer `--cooldown` value; the message now reads `invalid days value: 'abc'` instead of leaking an internal identifier.
- Stop logging routine `npm`/`pnpm outdated` (and `list`) output as a failure. These commands exit non-zero as a normal “there are updates” signal, and pnpm additionally prints deprecation warnings to stderr, which Update-time surfaced as a misleading `WARNING Error running ...` on every run. Their stderr is now logged only on a genuine failure (when the command produced no usable output); action commands (`npm`/`pnpm update`, `uv lock`) still warn when they actually fail.

## 0.0.13 - 2026-07-02

### Added

- Update `package.json` files managed by [pnpm](https://pnpm.io) using pnpm, instead of skipping them, keeping both `package.json` and `pnpm-lock.yaml` in sync. The cooldown is applied via pnpm's `minimumReleaseAge`; yarn and bun are still skipped with a warning. Closes [#47](https://github.com/ICTU/tool-time/issues/47).
- Update the base `image` and each `features` entry in `.devcontainer/devcontainer.json` and `.devcontainer.json`, bumping each OCI reference to its latest tag and pinning it with the digest. Devcontainers that build from a `dockerfile` or `dockerComposeFile` are updated as part of that Dockerfile or Compose file. Closes [#49](https://github.com/ICTU/tool-time/issues/49).
- Update Dockerfiles named `*.Dockerfile` or `Dockerfile.*` (for example `python.Dockerfile`, `Dockerfile.dev`), not only files named exactly `Dockerfile`.

### Fixed

- Resolve images on registries that reject a host-prefixed repository path, such as `mcr.microsoft.com`, which previously returned a 404. The registry host is now dropped from the repository path for every registry.
- Apply the cooldown to jsDelivr npm URLs, which previously adopted a freshly published version immediately; Update-time now picks the latest version published outside the cooldown window. Closes [#68](https://github.com/ICTU/tool-time/issues/68).
- Compute the jsDelivr Subresource Integrity hash for the file referenced in the URL rather than the package's default entry point, which previously crashed on packages whose default file jsDelivr doesn't list (for example `mathjax`). When the referenced file's hash can't be resolved, the reference is left unchanged and a warning is logged instead of crashing. Closes [#69](https://github.com/ICTU/tool-time/issues/69).

## 0.0.12 - 2026-06-30

### Changed

- Log an unsupported package manager (pnpm/yarn/bun for `package.json`, Poetry/PDM for `pyproject.toml`) at the `WARNING` level instead of `INFO`, so the skipped dependency set stands out.

### Added

- Resolve image versions on registries other than Docker Hub (for example `ghcr.io`, `mcr.microsoft.com`, `gcr.io`, `quay.io`), wherever Update-time finds image references (Dockerfiles, Docker Compose / Helm manifests, CircleCI, GitLab CI). This reverses the earlier “skip non-Docker Hub images” behavior. The cooldown still only applies to Docker Hub, because the OCI protocol exposes no publication date. Closes [#48](https://github.com/ICTU/tool-time/issues/48).
- Update image tags whose version carries a non-numeric label prefix, such as `ghcr.io/astral-sh/uv:python3.12-bookworm-slim` (bumped to `python3.13-bookworm-slim` and digest-pinned), preserving the prefix and suffix. Previously these tags were left unchanged. Closes [#55](https://github.com/ICTU/tool-time/issues/55).
- Leave a reference unchanged when its line carries an `# update-time: ignore` comment, so an update can be pinned deliberately. It works for Dockerfiles, Docker Compose / Helm manifests, CircleCI, GitLab CI, GitHub Actions, and `requirements.txt`, inline or as a comment on the line directly above, and each ignored reference is logged at `DEBUG`. Closes [#56](https://github.com/ICTU/tool-time/issues/56).

## 0.0.11 - 2026-06-29

### Fixed

- Don't warn about CircleCI machine-executor images (the `image:` under a `machine:` key, such as `ubuntu-2204:2024.01.1`). These have no registry to query and are now recognised and left unchanged, instead of being looked up on Docker Hub and logged as unfetchable on every run.
- Skip `package.json` files managed by a package manager other than npm (pnpm, yarn, bun) instead of running npm against them, which would write a stray `package-lock.json` and leave the real lockfile out of sync.
- Skip `pyproject.toml` files managed by a Python dependency manager other than uv (Poetry, PDM) instead of running uv against them, which would write a stray `uv.lock` alongside the real lockfile.

## 0.0.10 - 2026-06-29

### Added

- Apply Update-time's cooldown to `pyproject.toml` dependency updates via uv's `exclude-newer`, so freshly published releases are held back for both the pins and the `uv.lock`. If the project already sets `exclude-newer` (or the `UV_EXCLUDE_NEWER` environment variable), Update-time leaves it untouched. Closes [#36](https://github.com/ICTU/tool-time/issues/36).
- Apply Update-time's cooldown to npm dependency updates via npm's `min-release-age`. If the project already configures a cooldown in its `.npmrc`, Update-time leaves it untouched. npm applies the option from version 11.10.0 onwards; older versions update without a cooldown. Closes [#37](https://github.com/ICTU/tool-time/issues/37).

### Fixed

- Include the file being updated in the “New version available” and “Pinned” messages, so it is clear which file each change applies to.

## 0.0.9 - 2026-06-29

### Changed

- Resolve the latest Docker Hub tag by listing tag names once and fetching metadata only for the chosen tag, instead of paginating through every tag's metadata. For images with many tags such as `node` (~9,000 tags) this cuts the requests per image from ~90 to a handful. Closes [#34](https://github.com/ICTU/tool-time/issues/34).

## 0.0.8 - 2026-06-28

### Added

- Add a `--log-level` option (`DEBUG`, `INFO`, `WARNING`, or `ERROR`) to control how much is logged. Default log level is `INFO`.

### Changed

- Log available new versions at the `INFO` level instead of `WARNING`, so the `WARNING` level is reserved for genuinely unexpected situations. The per-file “Checking …” progress now logs at `DEBUG`.

## 0.0.7 - 2026-06-28

### Added

- Add support for updating exact pins (`package==version`) in hand-written `requirements.txt` files (also `requirements*.txt` and `requirements/*.txt`) against PyPI. Compiled or hash-pinned files (generated by pip-compile or `uv pip compile`) are left untouched. Closes [#21](https://github.com/ICTU/tool-time/issues/21).

### Changed

- Skip image references hosted on registries other than Docker Hub up front instead of querying Docker Hub and logging a 404 for each on every run. Images referenced with an explicit Docker Hub host (`docker.io/...`, `index.docker.io/...`) are updated. Closes [#24](https://github.com/ICTU/tool-time/issues/24).

### Fixed

- Don't rewrite `package.json` when there are no dependency updates. npm normalizes specs such as `git+https://...` URLs to the `github:` shorthand whenever it saves the manifest, which previously produced a spurious diff even when no version changed; the original file is now restored unless a registry version was actually updated. Closes [#27](https://github.com/ICTU/tool-time/issues/27).

## 0.0.6 - 2026-06-27

### Fixed

- Don't crash when an `image:` reference is not on Docker Hub (for example a CircleCI machine image such as `ubuntu-2204`, or an image hosted on another registry); log it and leave the reference unchanged instead.
- Don't report an error when a Dockerfile's Node base image uses a non-numeric tag such as `node:lts`; warn that the Node engine version can't be derived and leave the engine in the `package.json` unchanged instead of failing.

## 0.0.5 - 2026-06-27

### Added

- Add support for updating Docker images (tag + digest) in GitLab CI (`.gitlab-ci.yml`) files. Closes [#20](https://github.com/ICTU/tool-time/issues/20).

## 0.0.4 - 2026-06-24

### Added

- Add a command-line interface with `-h`/`--help` and `-V`/`--version` options.
- Add a `--cooldown` option to configure the cooldown period (in days) for Docker images and GitHub Actions, overriding the default of 7 days.

### Fixed

- Detect the Node base image when the `FROM node:...` line is not the first line of the Dockerfile, for example when it is preceded by comments or `ARG` directives.
- Log the npm version that was actually installed instead of the latest available version. These can differ when `npm update` holds back a release, for example because `min-release-age` is configured in the `.npmrc`.

## 0.0.3 - 2026-06-23

### Added

- Automatically pin Docker images that are referenced by tag only — Dockerfile base images, CircleCI images, and Docker Compose / Helm manifest images — by appending the `@sha256:digest` of the (latest) tag, instead of leaving them untouched.
- Automatically pin GitHub Actions that are referenced by version tag only (for example `@v4`) to the commit SHA of the latest version, adding the version as a trailing comment, instead of leaving them untouched.

### Fixed

- Don't say “Updating …” when checking whether there are any updates because there may well be none.

## 0.0.2 - 2026-06-22

### Fixed

- Fix import error.

## 0.0.1 - 2026-06-22

### Added

- Copied the update scripts from [Quality-time](https://github.com/ICTU/quality-time).
