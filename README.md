# Update-time - it's time to update your dependencies

[![PyPI](https://img.shields.io/pypi/v/update-time?logo=pypi&logoColor=white)](https://pypi.org/project/update-time/) [![Python versions](https://img.shields.io/pypi/pyversions/update-time?logo=python&logoColor=white)](https://pypi.org/project/update-time/) [![License](https://img.shields.io/pypi/l/update-time)](https://github.com/ICTU/update-time/blob/main/LICENSE)

Keeping dependencies up-to-date is an important aspect of software maintenance. Update-time is a command line tool that scans your repository for [dependencies](#-what-is-updated) and updates them to their latest versions. Where possible, it [pins](#-pinning) references — no more `latest` — and adds hashes. To protect against supply chain attacks, it applies a [cooldown](#-cooldown) period. And it warns you about [stale dependencies](#️-stale-dependencies), [yanked versions](#-yanked-dependencies), [vulnerable dependencies](#️-vulnerable-dependencies), and [archived dependencies](#️-archived-dependencies).

Update-time rewrites the files in place and logs what it did:

![Update-time's color-coded log output](https://raw.githubusercontent.com/ICTU/update-time/main/docs/log-output.svg)

<details>
<summary>The same output as text</summary>

```console
[09:14:03] INFO     New version available for humanize in docs/requirements.txt:12: 4.15.0
                    (new-version)
                    ╭──────────────────────────────────────────────────────────────────────────────╮
                    │ Changed in 4.15.0                                                            │
                    │                                                                              │
                    │  • ⚡ Fantastic new features                                                 │
                    │  • A few bugs squashed (#42)                                                 │
                    ╰──────────────────────────────────────────────────────────────────────────────╯
                    Changelog: https://github.com/python-humanize/humanize/releases/tag/4.15.0
           INFO     Pinned python in Dockerfile:1 to
                    3.14.6@sha256:9f2c1e7bd4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4
                    (pinned)
           INFO     New version available for actions/checkout in .github/workflows/ci.yml:17: 4.3.0
                    (new-version)
                    No changelog available!
           WARNING  Stale dependency left-pad in package.json:24: newest release 1.3.0 was published
                    512 days ago (> 365) (stale-dependency)
           WARNING  Vulnerable dependency django in docs/requirements.txt:12: version 3.2.0 has a
                    critical vulnerability, "SQL Injection in Django" (GHSA-2gwj-7jmv-h26r,
                    https://osv.dev/GHSA-2gwj-7jmv-h26r) (vulnerable-dependency)
```

</details>

## ☰ Table of contents

- [⚡ Usage](#-usage)
  - [Getting started](#getting-started)
  - [Log levels](#log-levels)
  - [Workflow](#workflow)
  - [Increasing rate limits](#increasing-rate-limits)
- [🔄 Updating](#-updating)
  - [📦 What is updated](#-what-is-updated)
  - [📌 Pinning](#-pinning)
  - [⏳ Cooldown](#-cooldown)
  - [📶 Update level](#-update-level)
- [⚠️ Warnings](#️-warnings)
  - [🕸️ Stale dependencies](#️-stale-dependencies)
  - [🚫 Yanked dependencies](#-yanked-dependencies)
  - [🛡️ Vulnerable dependencies](#️-vulnerable-dependencies)
  - [🗄️ Archived dependencies](#️-archived-dependencies)
- [🎛️ Controlling updates and warnings per reference](#️-controlling-updates-and-warnings-per-reference)
  - [The anatomy of a marker](#the-anatomy-of-a-marker)
  - [Holding a reference back](#holding-a-reference-back)
  - [Silencing a warning](#silencing-a-warning)
  - [Overriding a command-line option](#overriding-a-command-line-option)
  - [Adopting hash drift](#adopting-hash-drift)
  - [Keeping a pin floating](#keeping-a-pin-floating)
  - [Bounding an update](#bounding-an-update)
  - [Writing a marker](#writing-a-marker)
  - [Seeing what a marker did](#seeing-what-a-marker-did)
  - [Redundant markers](#redundant-markers)
  - [Invalid markers](#invalid-markers)
- [📖 Details per dependency type](#-details-per-dependency-type)
  - [Python dependencies](#python-dependencies)
  - [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies)
  - [Maven dependencies](#maven-dependencies)
  - [GitHub Actions and pre-commit hooks](#github-actions-and-pre-commit-hooks)
  - [Node engine version, Node version, and Python version](#node-engine-version-node-version-and-python-version)
  - [Docker images](#docker-images)
  - [jsDelivr npm URLs](#jsdelivr-npm-urls)
- [📮 Point of contact](#-point-of-contact)

## ⚡ Usage

### Getting started

Run Update-time without installing it using [uvx](https://docs.astral.sh/uv/):

```console
uvx update-time
```

Or install it as a [uv tool](https://docs.astral.sh/uv/concepts/tools/) so it's always available on your `PATH`:

```console
uv tool install update-time
update-time
```

<details>
<summary>Running <code>update-time -h</code> shows the full command-line interface</summary>

```console
$ update-time -h
usage: update-time [-h] [-V] [--cooldown DAYS]
                   [--max-update-level {major,minor,patch}]
                   [--stale-after DAYS]
                   [--vulnerability-level {low,moderate,high,critical}]
                   [--ignore-vulnerability IDS] [--exclude-path PATHS]
                   [--force] [--log-level {DEBUG,INFO,WARNING,ERROR}]
                   [PATH]

Scan the PATH for pinned dependencies and update them to their latest
versions, rewriting the pinned versions in place. Looks at pyproject.toml,
requirements.txt, PEP 723 inline script metadata, package.json, pnpm-
workspace.yaml, .yarnrc.yml, pom.xml, .nvmrc, .python-version, Dockerfiles,
CircleCI configs, .gitlab-ci.yml, Docker Compose files, Helm charts,
devcontainer configs, YAML files under .github/, .pre-commit-config.yaml, and
Sphinx config. A cooldown period holds back releases that are too fresh to
trust.

positional arguments:
  PATH                  the directory to scan recursively for dependencies to
                        update; paths in the log are reported relative to it
                        (default: the current directory)

options:
  -h, --help            show this help message and exit
  -V, --version         show program's version number and exit
  --cooldown DAYS       number of days to hold back a newly published version,
                        except for references that set a cooldown of their own
                        with an `# update-time: set[cooldown=DAYS]` marker
                        (default: 7)
  --max-update-level {major,minor,patch}
                        hold back the updates above this level of a
                        dependency's version: `minor` takes minor and patch
                        updates, and `patch` takes patch updates alone, except
                        for references that set a level of their own with an
                        `# update-time: set[max-update-level=LEVEL]` marker.
                        npm, pnpm, yarn, and bun keep a dependency within the
                        range its package.json or catalog declares instead
                        (default: major)
  --stale-after DAYS    warn when a dependency's newest release is older than
                        this many days; `0` disables the check, except for
                        references that set a threshold of their own with an
                        `# update-time: set[stale-after=DAYS]` marker
                        (default: 365)
  --vulnerability-level {low,moderate,high,critical}
                        warn about a known vulnerability in the version a
                        dependency resolves to when the advisory's risk level
                        is at least this severe, except for references that
                        set a level of their own with an `# update-time:
                        set[vulnerability-level=LEVEL]` marker. A
                        vulnerability whose risk level cannot be read is
                        warned about at every level (default: low)
  --ignore-vulnerability IDS
                        comma-separated list of advisories to never warn
                        about, wherever in the run they turn up, for example
                        `GHSA-2gwj-7jmv-h26r,CVE-2021-31542`. An advisory can
                        be named by any of the identifiers it is known by. To
                        silence one for a single reference instead, mark that
                        reference with an `# update-time:
                        ignore[vulnerable=ID]` marker
  --exclude-path PATHS  comma-separated list of directories, relative to the
                        scan root, to exclude from the scan, for example
                        `vendor,packages/legacy`. Every file under an excluded
                        directory is skipped, on top of the always-ignored
                        directories `build`, `target`, `node_modules`, and
                        `__pycache__`. Directories are matched by relative
                        path, not by name: `--exclude-path vendor` excludes
                        `vendor/` at the root but not `sub/vendor/`. Absolute
                        paths, or paths that escape the scan root (`../…`),
                        are rejected
  --force               run even when not inside a git repository (changes are
                        made in place and cannot be reverted)
  --log-level {DEBUG,INFO,WARNING,ERROR}
                        the minimum severity of messages to log; available new
                        versions are logged at `INFO` (default: INFO)

Update-time exits with status 0 when it ran successfully, 1 when an error
prevented it from finishing, and 2 when any command-line argument was invalid,
including a PATH that is not inside a git repository (unless `--force` is
passed). When a signal stops the run, Update-time exits with status 128 plus
the signal's number, such as 130 for Ctrl-C. Exit status does not indicate
whether anything was updated. Inspect the diff or the `INFO`-level log for
that.
```

</details>

> [!WARNING]
> As long as Update-time is alpha (version `0.0.X`), its command-line options, log messages, and [markers](#️-controlling-updates-and-warnings-per-reference) are subject to change without deprecation notice or migration support.

### Log levels

Update-time logs at four levels. `--log-level` sets the lowest one shown, which by default is `INFO`.

| | Level | What is logged |
| :-: | :---- | :------------- |
| 🔍 | `DEBUG` | what Update-time is doing: its version and command-line arguments, the environment it runs in, which [credentials](#increasing-rate-limits) are set, the files it checks, the commands it runs, the [markers](#️-controlling-updates-and-warnings-per-reference) it recognises, the updates it holds back, the warnings it silences, and more |
| ℹ️ | `INFO` | what Update-time changed, such as a version updated, a [hash pinned](#-pinning), or a version a package manager moved back to honour the [cooldown](#-cooldown), and what it leaves for you to change, such as a pin with an environment marker |
| ⚠️ | `WARNING` | what needs your attention: a [stale](#️-stale-dependencies), [yanked](#-yanked-dependencies), [vulnerable](#️-vulnerable-dependencies), or [archived](#️-archived-dependencies) dependency, [hash drift](#hash-drift), a [`.python-version` or `.nvmrc` naming a version the project does not support](#what-versions-are-updated-4), something Update-time cannot reach or read, and a marker that is [invalid](#invalid-markers) or [redundant](#redundant-markers) |
| ❌ | `ERROR` | failures that stop an update, such as a package manager that is not on the path or older than its [minimum version](#package-managers), or a [GitHub rate limit](#increasing-rate-limits) that is used up, and a signal such as Ctrl-C that stops the run |

Update-time ends each message it logs in the message's name, such as `(new-version)`. A message of several lines, such as a command's output, carries the name at the end of its first line. The [index of the log messages](https://github.com/ICTU/update-time/blob/main/docs/log-messages.md) explains each message under its name. In a terminal, the name links to the message's entry in the index.

### Workflow

The recommended workflow is to run Update-time on a dedicated branch, push it, and let CI do the verification:

1. Create a branch for the updates.
2. Run `update-time` in the root of your repository to update the dependencies in place.
3. Review the log and the changes.
4. Commit the changes and open a pull request.
5. Let your tests and checks run in CI to confirm nothing is broken before merging.

Update-time rewrites files in place, so it expects to run inside a git repository, where you can revert its changes. By default, Update-time refuses to run when the directory to scan sits outside a git repository. It then prints an error, exits with a non-zero status, and touches no files. Pass `--force` to override.

> [!NOTE]
> Being inside a repository only guarantees revertability relative to the last commit. Update-time does not check for uncommitted edits before running.

Stopping a run, for example with Ctrl-C, can leave some updates partly done. Revert the changes and run Update-time again.

### Increasing rate limits

To raise API rate limits, set the following environment variables before running Update-time:

- `GITHUB_TOKEN` — raises the rate limit of every request Update-time makes to the GitHub API. The token only needs to read public data about a repository, its releases, and its commits, so it does not need a specific scope. A classic token with no scopes selected works. So does a fine-grained token with default read-only access to public repositories.
- `DOCKER_HUB_USERNAME` and `DOCKER_HUB_TOKEN` — together raise the rate limit of every request Update-time makes to the Docker Hub API.

## 🔄 Updating

Update-time scans your repository for references. A *reference* is one occurrence of a dependency in a file, such as `FROM python:3.12` in a Dockerfile or `humanize==4.15.0` in a `requirements.txt`. Each reference has a *dependency type*, such as Docker images or Python dependencies. The file the reference sits in tells Update-time its dependency type. The dependency type decides the *source* that Update-time asks for versions, such as Docker Hub or PyPI.

Update-time updates each reference to the newest version that its source offers. It waits until that version is older than the cooldown, and can hold back the major or minor updates. It also adds a [hash pin](#-pinning) wherever the reference can hold one.

### 📦 What is updated

Update-time updates the following types of dependencies, found in the listed files, and using the listed sources. Where a package manager manages the dependencies, Update-time works through that package manager. Update-time updates the other dependency types itself:

| Dependency type | Files | Source | Updated by |
| :-------------- | :---- | :----- | :--------- |
| [Python dependencies](#python-dependencies) | `pyproject.toml`, `requirements.txt` and the sources of a compiled one, and PEP 723 inline script metadata (`# /// script` blocks in `*.py` files) | [PyPI](https://pypi.org) | Update-time, uv, Poetry, PDM, or pip-compile |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | `package.json`, `pnpm-workspace.yaml`, `.yarnrc.yml`, and the lock files | [npm registry](https://registry.npmjs.org) | npm, pnpm, yarn, or bun, whichever manages the `package.json` |
| [Maven dependencies](#maven-dependencies) | `pom.xml` | the repositories the project's Maven build resolves from | Maven's [versions plugin](https://www.mojohaus.org/versions/versions-maven-plugin/) |
| [Node engine version](#node-engine-version-node-version-and-python-version) | `package.json` | the latest [Node](https://hub.docker.com/_/node) release on Docker Hub | Update-time |
| [Node version](#node-engine-version-node-version-and-python-version) | `.nvmrc` | the latest [Node](https://hub.docker.com/_/node) release on Docker Hub | Update-time |
| [Python version](#node-engine-version-node-version-and-python-version) | `.python-version` | the latest [Python](https://hub.docker.com/_/python) release on Docker Hub | Update-time |
| [Docker images](#docker-images) | Dockerfiles, CircleCI configs, `.gitlab-ci.yml`, Docker Compose files, Helm charts, and devcontainer configs | OCI registries ([Docker Hub](https://hub.docker.com), `ghcr.io`, `mcr.microsoft.com`, …) | Update-time |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | YAML files under `.github/` | [GitHub API](https://api.github.com) | Update-time |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | `.pre-commit-config.yaml` | [GitHub API](https://api.github.com) | Update-time |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | Sphinx config | [npm registry](https://registry.npmjs.org) | Update-time |

Update-time skips hidden directories and files, such as `.git/` and `.venv/`, except the ones Update-time looks for, such as `.github/`, `.circleci/`, and `.nvmrc`. It also skips the directories `build`, `target`, `node_modules`, and `__pycache__`, and the directories `--exclude-path` names.

#### Package managers

Where Update-time would run a package manager, the package manager has to be on the path and reach its minimum version. Otherwise, Update-time neither runs the package manager nor checks the dependencies it manages, and reports why at `ERROR`. Maven also runs from the project's own `./mvnw`, without a `mvn` on the path.

The minimum version is the first version that has every feature Update-time uses, such as the option that takes the [cooldown](#-cooldown). Update-time asks the package manager for its version in the directory it runs the package manager in. Update-time reports a package manager below its minimum as:

```console
ERROR Not running yarn for web/package.json: the yarn that runs in web is version 1.22.22, and Update-time needs version 4.10 or later (manager-unavailable)
```

Where Update-time cannot read the version, it runs the package manager anyway, and warns, since a version it cannot read is more likely new than old. The minimum versions are:

| Package manager | Minimum version | The first version that |
| :--- | :--- | :--- |
| `bun` | 1.4 | updates the entries of a workspace's catalogs |
| `npm` | 11.10 | knows `min-release-age` |
| `pdm` | 2.29.1 | takes `--exclude-newer-override` |
| `pip-compile` | 7.6 | takes `--uploaded-prior-to` |
| `pnpm` | 10.23 | takes `--lockfile-only` for `pnpm list` |
| `poetry` | 2.4 | knows `solver.min-release-age` |
| `uv` | 0.9.17 | reads a relative `exclude-newer`, such as `7 days` |
| `yarn` | 4.10 | knows `npmMinimalAgeGate` |

pip-compile also needs pip 26.1 or later to apply the cooldown. Update-time does not check pip's version, so with an older pip the recompile fails. Update-time does not require a minimum version of Maven, since it applies the cooldown of a Maven dependency itself.

### 📌 Pinning

*Pinning* means specifying exactly what a reference should resolve to, rather than leaving that to whatever its source serves at the time. Two things can be pinned: the version a reference resolves to, and the artefact that the version resolves to.

A **version pin** names an exact version, such as `python:3.14` or `humanize==4.15.0`. Its opposite is a **floating pin**, which leaves the version to the source: a floating image tag such as `python:latest`, a range such as `humanize>=4` or npm's `^17.0.0`, a branch such as the `main` in `actions/checkout@main`, or a tag such as `stable-2024`. Update-time updates version pins. It pins a floating image tag to the version and digest the tag serves, and a branch or a tag such as `stable-2024` to the commit it points at (see [Floating image tags](#floating-image-tags) and [GitHub Actions and pre-commit hooks](#github-actions-and-pre-commit-hooks)). It does not pin a range, because the range states which versions the project accepts. Where the project has a lock file, the package manager records there which version the range resolves to.

A **hash pin** adds a cryptographic hash of the artefact the version resolves to — an image digest, a commit SHA, or an integrity hash. The difference with a version pin is immutability. A version pin can be re-pointed under you, because a tag can be moved or re-pushed. A hash pin can only match the one thing it was computed from. That is what protects against a supply chain attack, and Update-time adds a hash pin wherever it can.

#### Version precision

When Update-time updates a version, it picks the most precise spelling of the new version that the source offers. So `python:3.12` moves to `python:3.13.0` where both `3.13` and `3.13.0` exist, and a `.python-version` entry of `3.12` becomes `3.13.2`. Where the source offers only `python:3.13`, `python:3.12` moves to that.

A version that is not updated keeps its spelling, so `python:3.12` stays as it is when the newest matching tag is `3.12.0`.

#### Which dependencies get a hash pin

What Update-time adds depends on what the reference can hold:

| Dependency type | What Update-time adds |
| :-------------- | :-------------------- |
| [Python dependencies](#python-dependencies) | nothing: the hashes live in the package manager's lock file and in the `--hash=` lines of a compiled `requirements.txt` |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | nothing: the integrity hashes live in the package manager's lock file |
| [Maven dependencies](#maven-dependencies) | nothing: a pom names a version, and Maven records an artefact's checksum beside the artefact |
| [Node engine version](#node-engine-version-node-version-and-python-version) | nothing: it names a Node version, not an artefact that could be hashed |
| [Node version](#node-engine-version-node-version-and-python-version) | nothing: it names a Node version, not an artefact that could be hashed |
| [Python version](#node-engine-version-node-version-and-python-version) | nothing: it names a Python version, not an artefact that could be hashed |
| [Docker images](#docker-images) | the `@sha256:digest` of the tag, appended to the reference |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | the commit SHA the version, branch, or tag points at, with a trailing comment naming the version, branch, or tag. A short commit SHA is replaced by the full one |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | the commit SHA the version, branch, or tag points at, with a `# frozen:` comment naming the version, branch, or tag. A short commit SHA is replaced by the full one |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | the SRI `integrity` hash of the file the URL points at |

#### Hash drift

Sometimes a reference already carries a hash pin, and only what it points at changed. Update-time warns about that and leaves the pin unchanged. It never silently adopts a changed target, which would defeat the immutability a pin exists to provide. Hash drift takes five forms:

```console
WARNING Digest drift for python:3.14 in Dockerfile:1: pinned to sha256:… but the registry now serves sha256:…; the pin was left unchanged, verify the change is expected before updating the pin (hash-drift)
WARNING Tag drift for actions/checkout@4.1.1 in .github/workflows/ci.yml:17: pinned to commit … but the tag now points at …; the pin was left unchanged, verify the tag was moved deliberately before updating the pin (hash-drift)
WARNING Branch drift for actions/checkout@main in .github/workflows/ci.yml:17: pinned to commit … but the branch has moved on to …; the pin was left unchanged, verify the branch moved to a commit you trust before updating the pin (hash-drift)
WARNING Ref drift for actions/checkout@stable-2024 in .github/workflows/ci.yml:17: pinned to commit … but the ref now points at …; the pin was left unchanged, verify the ref moved to a commit you trust before updating the pin (hash-drift)
WARNING Integrity hash mismatch for clipboard@2.0.11 in docs/conf.py:4: declares sha256-… but jsDelivr serves sha256-…; the hash was left unchanged, and since npm does not republish a version it is probably the declared hash that is wrong (integrity-hash-mismatch)
```

- *Digest drift*: an image tag was re-pushed, so the registry serves another digest under the same tag.
- *Tag drift*: the tag of a GitHub Action or pre-commit hook now points at another commit than the one the reference pins.
- *Branch drift*: the branch has moved on from the commit the reference pins.
- *Ref drift*: tag drift where GitHub does not say whether the name is a tag or a branch. Update-time treats it as a tag.
- *Integrity hash mismatch*: jsDelivr serves another hash than the one the URL declares. The browser refuses to load the script until the hash matches. Update-time never adopts this form, and leaves correcting the hash to you.

Update-time warns about a moved tag or a re-pushed image right away, without waiting for the [cooldown](#-cooldown), since a pin exists to catch exactly that. A branch is meant to move, so Update-time warns about it only when a new commit on it is older than the cooldown. To have Update-time adopt drift instead of warning about it, mark the reference `allow[hash-drift]` (see [Adopting hash drift](#adopting-hash-drift)).

### ⏳ Cooldown

To avoid adopting releases that are too fresh to trust, Update-time honours a cooldown period. It holds back a version published inside that period. The cooldown defaults to **7 days**. Change it with the `--cooldown` option, for example `update-time --cooldown 14`. A marker can set the cooldown of a single reference (see [Setting a cooldown period](#setting-a-cooldown-period)). Who applies the cooldown depends on the dependency type:

| Dependency type | Applied by | Measured against |
| :-------------- | :--------- | :--------------- |
| [Python dependencies](#python-dependencies) | Update-time for `requirements.txt` and the sources of a compiled one that no package manager manages, pip-compile for a compiled file it recompiles, Poetry for a project Poetry manages, PDM for a project PDM manages, uv for the rest | the release's publication date on PyPI |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | npm, pnpm, yarn, and bun | the release's age on the npm registry |
| [Maven dependencies](#maven-dependencies) | Update-time, for an artefact Maven Central serves. An artefact from another repository gets no cooldown | the version's publication date on Maven Central |
| [Node engine version](#node-engine-version-node-version-and-python-version) | Update-time | the Node image tag's push date |
| [Node version](#node-engine-version-node-version-and-python-version) | Update-time | the Node image tag's push date |
| [Python version](#node-engine-version-node-version-and-python-version) | Update-time | the Python image tag's push date |
| [Docker images](#docker-images) | Update-time, for an image on Docker Hub. An image on another registry gets no cooldown | the image tag's push date |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | Update-time | the release's publication date, or the date of the commit a tag or branch points at |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | Update-time | the release's publication date, or the date of the commit a tag or branch points at |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | Update-time | the release's publication date on the npm registry |

Where a package manager applies the cooldown, Update-time hands it the value. Each package manager takes the value per run rather than per dependency, except uv when it recompiles a requirements file, and PDM. Update-time does not hand the value over where the package manager's own settings already hold a cooldown.

A lock file or a compiled requirements file can hold a version younger than the cooldown, for example on the first run that applies one. uv, pip-compile, Poetry, PDM, npm, and yarn then move that version back, and Update-time reports that at `INFO`. bun moves it back only where the declared range admits an older version. pnpm refuses to update, and names each version it rejects.

> [!NOTE]
> The cooldown holds back updates and the adoption of [hash drift](#hash-drift). Pinning does not change what the reference resolves to, so the cooldown does not hold back a [pin](#-pinning).

### 📶 Update level

By default, Update-time takes every update, whatever its level. Pass `--max-update-level` to hold back the larger ones. `--max-update-level minor` takes the minor and patch updates and holds back the major ones. `--max-update-level patch` takes the patch updates alone. A marker can set the level of a single reference (see [Setting an update level](#setting-an-update-level)).

So you can take updates in two rhythms without editing a file. Run `update-time --max-update-level minor` on a schedule for the routine updates. Run `update-time` without the option when you are ready for the major ones.

The levels are positional, not semantic: they refer to a component's position in the version, not to the project's compatibility promises. So “stay on Python 3.12” is `--max-update-level patch`, although Python 3.13 shipped breaking changes.

The level holds back what lies above the version the reference is on, so it moves along with the reference. Under `--max-update-level patch`, `python:3.12.1` moves to the newest `3.12` release, and from `3.13.0` on to the newest `3.13` release. A missing component counts as zero, so the level `patch` on `node:22` holds back `22.1`. A GitHub Action or pre-commit hook on a tag such as `v4` is on the release the tag points at, so the level `patch` moves `v4` on `4.3.1` to the newest `4.3` release. The level does not affect a version embedded in a suffix, such as the `3.23` in `alpine3.23`.

A [bound](#bounding-an-update) applies on top of the level, so under `--max-update-level minor`, `allow[update<3.5]` on `3.2` moves to the newest `3.4` release.

npm, pnpm, yarn, and bun keep a dependency within the range its `package.json` or catalog declares, so the level does not reach them. uv, Poetry, and PDM do not take the level for the dependencies of a dependency either, so a lock file can move one of them across a major version. To prevent that, give the dependency an upper bound, such as `urllib3<3` under `constraint-dependencies` in `[tool.uv]`.

## ⚠️ Warnings

Update-time reports what an update cannot fix: a stale, yanked, vulnerable, or archived dependency. These warnings are informational, so they change no file and do not affect the exit status.

### 🕸️ Stale dependencies

Update-time warns when a dependency's newest release is older than a threshold. That may mean the project was abandoned or superseded. The threshold defaults to **365 days**, and `--stale-after DAYS` sets it. Pass `--stale-after 0` to disable the check. A marker can set the threshold of a single reference, or leave the check out (see [Setting a staleness threshold](#setting-a-staleness-threshold)). For example, Update-time reports a pin whose newest release is well over a year old as:

```console
WARNING Stale dependency humanize in docs/requirements.txt:12: newest release 4.15.0 was published 512 days ago (> 365) (stale-dependency)
```

The date compared against the threshold is the publication date of the dependency's *newest* release. So Update-time never reports a project that just published a release as stale, not even when that release is still within the [cooldown](#-cooldown).

Update-time measures staleness against the date the dependency's source reports:

| Dependency type | Measured against |
| :-------------- | :--------------- |
| [Python dependencies](#python-dependencies) | the newest release of the package on PyPI |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | the newest release on the npm registry, for the dependencies that resolve to one |
| [Maven dependencies](#maven-dependencies) | the newest release on Maven Central, of each `pom.xml` dependency and plugin |
| [Node engine version](#node-engine-version-node-version-and-python-version) | the newest Node release on Docker Hub |
| [Node version](#node-engine-version-node-version-and-python-version) | the newest Node release on Docker Hub |
| [Python version](#node-engine-version-node-version-and-python-version) | the newest Python release on Docker Hub |
| [Docker images](#docker-images) | the image's newest release on Docker Hub. Other registries do not expose a publication date |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | the newest release of the action's repository |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | the newest release of the hook's repository |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | the newest release of the package on the npm registry |

### 🚫 Yanked dependencies

A yank means “stop using this”: a release the maintainer withdrew because it was broken, botched, or insecure. A pin or a lock keeps installing one anyway, so Update-time warns when the version a dependency resolves to was yanked. Update-time includes the maintainer's reason when they gave one:

```console
WARNING Yanked dependency humanize in docs/requirements.txt:12: version 4.15.0 was yanked ("accidentally broke Python 3.10 support") (yanked-dependency)
```

When no reason was given, the message reports `(reason not specified)` instead.

Where Update-time picks the new version itself, it skips a withdrawn one.

To silence the warning, mark the reference `# update-time: ignore[yanked]` (see [Controlling updates and warnings per reference](#️-controlling-updates-and-warnings-per-reference)).

Which dependencies are checked follows from where a yank can be observed. PyPI reports one as [PEP 592](https://peps.python.org/pep-0592/) yank metadata. On npm there is no yank, but a per-version *deprecation* is the same signal, and Update-time reports it in the same wording as a yank:

| Dependency type | Yank check |
| :-------------- | :--------- |
| [Python dependencies](#python-dependencies) | the exact pin of each dependency of `requirements.txt`, the sources of a compiled one, `pyproject.toml`, and inline script metadata, or else the version its lock or compiled file records, against PyPI's yank metadata |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | the exact pin of each dependency of a `package.json` and of each catalog entry, or else the version the lock file records, against the npm registry's deprecation of that version |
| [Maven dependencies](#maven-dependencies) | none: Maven Central does not report a withdrawal |
| [Node engine version](#node-engine-version-node-version-and-python-version) | none: its source does not record a yank |
| [Node version](#node-engine-version-node-version-and-python-version) | none: its source does not record a yank |
| [Python version](#node-engine-version-node-version-and-python-version) | none: its source does not record a yank |
| [Docker images](#docker-images) | none: its source does not record a yank |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | none: its source does not record a yank |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | none: its source does not record a yank |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | against the npm registry's deprecation of the pinned version |

### 🛡️ Vulnerable dependencies

Update-time queries the [OSV](https://osv.dev) database about the resolved version of each dependency. OSV aggregates GitHub's advisory database, PyPI's advisory database, and others. Update-time warns when an advisory names that version as affected. The warning names the risk level, what the advisory says, and where to read the advisory in full:

```console
WARNING Vulnerable dependency django in docs/requirements.txt:12: version 3.2.0 has a critical vulnerability, "SQL Injection in Django" (GHSA-2gwj-7jmv-h26r, https://osv.dev/GHSA-2gwj-7jmv-h26r) (vulnerable-dependency)
```

A vulnerability can have an advisory in several databases, each under an identifier of its own. Update-time warns about the vulnerability once, at the most severe risk level among those advisories, and names that advisory.

The risk level is the one the advisory's reviewers gave it: `low`, `moderate`, `high`, or `critical`. Where they gave none, Update-time derives the level from the advisory's CVSS score. It reports an advisory whose risk level it cannot read as `a vulnerability of unknown severity`, at every `--vulnerability-level`.

Update-time does not check transitive dependencies. Auditing the transitive dependencies in a lock file is what `uv audit`, `pip-audit`, `npm audit`, and `pnpm audit` are for.

A reference that takes a marker can set a risk level of its own, silence one advisory, or leave the check out altogether (see [Controlling updates and warnings per reference](#️-controlling-updates-and-warnings-per-reference)).

To silence an advisory across the whole run, pass it to `--ignore-vulnerability`. To hear only about the more severe vulnerabilities, raise the threshold with `--vulnerability-level`, for example `--vulnerability-level high`.

Which dependencies are checked follows from what OSV holds advisories for:

| Dependency type | Vulnerability check |
| :-------------- | :------------------ |
| [Python dependencies](#python-dependencies) | the exact pin of each dependency of `requirements.txt`, the sources of a compiled one, `pyproject.toml`, and inline script metadata, or else the version its lock or compiled file records, against OSV's PyPI advisories |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | the exact pin of each dependency of a `package.json` and of each catalog entry, or else the version the lock file records, against OSV's npm advisories |
| [Maven dependencies](#maven-dependencies) | the version each `pom.xml` dependency and plugin is left on, against OSV's Maven advisories |
| [Node engine version](#node-engine-version-node-version-and-python-version) | none: it names a runtime version rather than a package release |
| [Node version](#node-engine-version-node-version-and-python-version) | none: it names a runtime version rather than a package release |
| [Python version](#node-engine-version-node-version-and-python-version) | none: it names a runtime version rather than a package release |
| [Docker images](#docker-images) | none: OSV has no ecosystem for container images |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | the highest version tag at the commit each `uses:` is left on, or else the version its comment names, against OSV's GitHub Actions advisories |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | none: a hook repository is not an OSV package |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | the version in the URL, against OSV's npm advisories |

### 🗄️ Archived dependencies

An archived dependency is one its maintainer declared finished: expect no further release. Update-time warns when a dependency's source declares it archived. For example, Update-time reports an archived project and an archived repository as:

```console
WARNING Archived dependency aioredis in docs/requirements.txt:12: the project was archived (archived-dependency)
WARNING Archived dependency actions/setup-ruby in .github/workflows/ci.yml:17: the repository was archived (archived-dependency)
```

The warning quotes a reason if the source publishes one.

An archived dependency is still updated to its newest release, if one is available. To silence the warning for a dependency you decided to keep using, mark it `# update-time: ignore[archived]` (see [Silencing a warning](#silencing-a-warning)).

Which dependencies are checked follows from where an archival declaration can be read:

| Dependency type | Archival check |
| :-------------- | :------------- |
| [Python dependencies](#python-dependencies) | the project status PyPI publishes for the package a Python file declares |
| [npm, pnpm, yarn, and bun dependencies](#npm-pnpm-yarn-and-bun-dependencies) | none: the npm registry does not publish an archival signal |
| [Maven dependencies](#maven-dependencies) | whether GitHub reports the source repository of each `pom.xml` dependency and plugin as archived |
| [Node engine version](#node-engine-version-node-version-and-python-version) | whether Docker Hub reports the `library/node` repository as archived |
| [Node version](#node-engine-version-node-version-and-python-version) | whether Docker Hub reports the `library/node` repository as archived |
| [Python version](#node-engine-version-node-version-and-python-version) | whether Docker Hub reports the `library/python` repository as archived |
| [Docker images](#docker-images) | whether Docker Hub reports the image's repository as archived, for an image on Docker Hub |
| [GitHub Actions](#github-actions-and-pre-commit-hooks) | whether GitHub reports the action's repository as archived |
| [Pre-commit hooks](#github-actions-and-pre-commit-hooks) | whether GitHub reports the hook's repository as archived |
| [jsDelivr npm URLs](#jsdelivr-npm-urls) | none: the npm registry does not publish an archival signal |

## 🎛️ Controlling updates and warnings per reference

Markers of the form `# update-time: <directive>` let you steer what happens to an individual reference. You can hold a reference back with one, or set a value for it, such as its own cooldown. You can also bound how far it may move, or opt it into behaviour that is off by default. A marker is a comment wherever the file can hold one, and a field where it cannot (see [Where to put a marker](#where-to-put-a-marker)).

### The anatomy of a marker

The rest of this chapter names the parts of a marker, so here is one taken apart:

```text
humanize==4.15.0  # update-time: ignore[yanked, archived] set[stale-after=180] allow[update<5] (until 5.0)
                  └───────────────────────────────── marker ─────────────────────────────────┘ └ reason ─┘
                                 └───── directive ──────┘ └─── directive ────┘ └─ directive ─┘
                                 └verb┘└─── bracket ────┘ └─┘└─── bracket ───┘ └───┘└bracket─┘
```

Directives that use the same verb can be combined: `ignore[yanked, archived]` is equivalent to `ignore[yanked] ignore[archived]`.

Zooming in on brackets:

```text
ignore[yanked, archived]
       └─┬──┘  └──┬───┘
         └────────┴─ item: a scope named alone, here silencing the yank and the archival warning

set[stale-after=180]
    └────┬────┘ └┬┘
         │       └─ value: what the item sets for this reference, here 180 days
         └─ key: the command-line option the item overrides, here --stale-after
```

A `set` item steers a scope too: `stale-after=180` steers the `stale` scope.

| Term | What it is | Example |
| :--- | :--------- | :------ |
| Marker | the directives steering one reference: a `# update-time:` comment, up to its last directive, or a field's value | `# update-time: ignore[yanked] allow[update<3.13]` |
| Directive | a verb and the bracket it carries. A marker holds one or more directives | `set[stale-after=180]` |
| Verb | `ignore` drops what its items name, `allow` keeps it, and `set` sets a value | `ignore`, `allow`, `set` |
| Bracket | what a directive's `[…]` holds: its items, separated by commas | `[yanked, archived]` |
| Item | one entry in a bracket: a scope, a [bound](#bounding-an-update), an [advisory](#silencing-specific-vulnerabilities), or a [key with a value](#overriding-a-command-line-option) | `stale-after=180` |
| Key | in a `set` item, the command-line option the item overrides | `stale-after` |
| Value | in a `set` item, what follows the `=`: what the item sets for this reference | `180` |
| Scope | what an item steers: `update`, `cooldown`, `stale`, `yanked`, `vulnerable`, `archived`, `hash-drift`, or `floating-pin` | `ignore[yanked]` steers the yank warning |
| Reason | free text after the last directive, which Update-time ignores | `(pinned until the 3.13 migration)` |

Each scope takes the directives below. Update-time reports an item in any other directive as [invalid](#invalid-markers).

| Scope | Directives |
| :---- | :---- |
| `update` | `ignore[update]`, `allow[update]`, a [bound](#bounding-an-update) such as `allow[update<5]`, and `set[max-update-level=LEVEL]` |
| `cooldown` | `set[cooldown=DAYS]` |
| `stale` | `set[stale-after=DAYS]` |
| `yanked` | `ignore[yanked]` |
| `vulnerable` | `set[vulnerability-level=LEVEL]` and `ignore[vulnerable=ID]` |
| `archived` | `ignore[archived]` |
| `hash-drift` | `allow[hash-drift]` and `ignore[hash-drift]` |
| `floating-pin` | `allow[floating-pin]` and `ignore[floating-pin]` |

Set a value or a bound once per reference. Setting one twice has an undefined result.

### Holding a reference back

`# update-time: ignore[update]` keeps a deliberately pinned reference on its current version: Update-time does not update it. Use it for a known incompatibility or a deferred migration, or to keep something reproducible. The reference's warnings still apply.

An `ignore[update]` wins over any directive beside it that would change the reference: a [bound](#bounding-an-update), an [`allow[hash-drift]`](#adopting-hash-drift), or an [`allow[floating-pin]`](#keeping-a-pin-floating).

### Silencing a warning

Each warning has a directive that silences it for one reference. The reference keeps updating, and the other warnings stay:

| Marker | Silences the warning about |
| :----- | :------------------------- |
| `# update-time: set[stale-after=0]` | a 🕸️ stale dependency you acknowledged |
| `# update-time: ignore[yanked]` | a 🚫 yank you decided to live with |
| `# update-time: set[vulnerability-level=none]` | the 🛡️ vulnerabilities of a dependency you assessed |
| `# update-time: ignore[archived]` | an 🗄️ archived dependency you decided to keep using |

Combine directives to silence more, or to hold the update back as well, as in `# update-time: ignore[update, yanked] set[stale-after=0]`.

#### Silencing specific vulnerabilities

`set[vulnerability-level=none]` silences every [vulnerability](#️-vulnerable-dependencies) warning a reference gets. To silence just one of them — a vulnerability you assessed and decided to live with — name the advisory after the `vulnerable` scope:

```text
django==3.2.0  # update-time: ignore[vulnerable=GHSA-2gwj-7jmv-h26r] (assessed, we don't use the affected query API)
```

A marker can name the vulnerability by any of its identifiers (see [Vulnerable dependencies](#️-vulnerable-dependencies)). So a marker naming the `CVE-…` silences a warning reported under the `GHSA-…`.

To silence a second advisory, add a second item: `# update-time: ignore[vulnerable=GHSA-2gwj-7jmv-h26r, vulnerable=CVE-2021-31542]`. The comma separates the bracket's items, so each identifier needs a `vulnerable=` of its own.

The reference keeps updating, and Update-time still warns about every other advisory affecting the version it lands on. So a vulnerability found after you wrote the marker still reaches you. To silence an advisory wherever it appears, pass `--ignore-vulnerability` (see [Vulnerable dependencies](#️-vulnerable-dependencies)).

### Overriding a command-line option

A `set` directive overrides a command-line option for the reference carrying it, whatever the option is set to. Its key names the option, and its value replaces the option's value. Every other reference in the run keeps the run's value:

| Item | Sets | Overrides |
| :--- | :--- | :-------- |
| `stale-after=DAYS` | the [staleness threshold](#setting-a-staleness-threshold) | `--stale-after` |
| `cooldown=DAYS` | the [cooldown](#setting-a-cooldown-period) | `--cooldown` |
| `vulnerability-level=LEVEL` | the [risk level](#setting-a-risk-level) to warn from | `--vulnerability-level` |
| `max-update-level=LEVEL` | the [update level](#setting-an-update-level) to update up to | `--max-update-level` |

#### Setting a staleness threshold

`# update-time: set[stale-after=90]` warns as soon as the reference's newest release is more than 90 days old. Use it for a critical dependency you want to hear about early, or for a low-churn library that shouldn't be flagged for years:

```text
humanize==4.15.0  # update-time: set[stale-after=90] (critical, warn early)
```

`set[stale-after=0]` silences the staleness warning for one reference.

#### Setting a cooldown period

The [cooldown](#-cooldown) holds back releases that are too fresh to trust. `# update-time: set[cooldown=30]` drops update candidates published less than 30 days ago. Use it for a dependency that burned you before, or one you trust enough to adopt sooner than the rest:

```text
some-flaky-lib==2.1.0  # update-time: set[cooldown=30] (burned by 2.0.0)
```

To adopt new releases for one reference as soon as they ship, write `set[cooldown=0]`.

The override reaches the dependencies whose cooldown Update-time enforces itself, the packages of a requirements file uv recompiles, and the dependencies of a project PDM locks (see [Python dependencies](#cooldown)). It does nothing for the dependencies of a package manager that takes the cooldown per run rather than per dependency (see [Cooldown](#-cooldown)).

#### Setting a risk level

`# update-time: set[vulnerability-level=high]` warns about that reference's `high` and `critical` vulnerabilities, and stays quiet about its `low` and `moderate` ones. Use it for a dependency where you act on `high` and `critical` alone. The level keeps silencing mild advisories published later, so it states a policy rather than a judgement on the advisories the version has today:

```text
django==3.2.0  # update-time: set[vulnerability-level=high] (we act on high and worse for this dependency)
```

`set[vulnerability-level=none]` silences every vulnerability warning for one reference, a vulnerability of unknown severity included.

#### Setting an update level

`# update-time: set[max-update-level=patch]` keeps the reference to patch updates (see [Update level](#-update-level)). Use it for a dependency you keep on its line until you migrate:

```dockerfile
# update-time: set[max-update-level=patch]
FROM python:3.12.1-bookworm-slim
```

### Adopting hash drift

`# update-time: allow[hash-drift]` opts an already-pinned reference *into* adopting its drift, in this run and in every later one (see [Hash drift](#hash-drift)). Update-time then re-pins the reference to the new digest or commit, instead of only warning about the drift. As with an update, Update-time waits until the new digest or commit is older than the [cooldown](#-cooldown), and holds the drift back without a warning until then. For a branch, it takes the newest commit older than the cooldown. On a registry other than Docker Hub, it re-pins at once.

`ignore[hash-drift]` is the opposite and the default, so a reference carrying it keeps its pin.

### Keeping a pin floating

`# update-time: allow[floating-pin]` keeps a floating pin as it is: a [floating image tag](#floating-image-tags) such as `python:latest`, an image without a tag such as `python`, a branch such as `actions/checkout@main`, or a tag such as `stable-2024`. Update-time would otherwise pin the image tag to the version and digest it serves, and the branch or tag to the commit it points at (see [GitHub Actions and pre-commit hooks](#github-actions-and-pre-commit-hooks)). Use the marker for a reference you want to follow a channel or a branch, such as an image you rebuild from `latest` on purpose.

Update-time still checks a reference kept floating for [hash drift](#hash-drift). It warns about the drift when the image tag now serves another digest than the reference records, or when the branch moved on from the commit the reference records. A reference opted into drift adopts the new digest or commit, while its tag or branch stays as it is.

`ignore[floating-pin]` is the opposite and the default, so Update-time pins a reference carrying it.

### Bounding an update

A bound lets a reference keep updating, while it blocks the jump you are not ready for. It names the versions the reference may move to. For example, `allow[update<3.13]` keeps a `python` base image on its newest `3.12` release and never crosses into `3.13`:

```dockerfile
# update-time: allow[update<3.13]
FROM python:3.12.1-bookworm-slim
```

A bound is a [PEP 440](https://peps.python.org/pep-0440/) version specifier, written directly after `update` inside the brackets. `# update-time: allow[update<specifier>]` **keeps only** the updates whose version satisfies the specifier. `# update-time: ignore[update<specifier>]` **drops** the updates whose version satisfies it, and the plain `ignore[update]` is the drop-everything case.

The same works inline, for image and action references — here `allow[update==7.*]` keeps Redis on its `7.x` line and `ignore[update>=5]` keeps `checkout` below `v5`:

```yaml
image: redis:7.2  # update-time: allow[update==7.*]
uses: actions/checkout@v4  # update-time: ignore[update>=5]
```

A bound narrows the update alone. So a reference gets the hash pin of the version it lands on, even when the bound excludes the version the reference is on.

`allow` and `ignore` are complements, which matters for ranges. For a one-sided bound the two are interchangeable — `allow[update<3.13]` and `ignore[update>=3.13]` express the same ceiling. For a *range* they are opposites. With versions `3.13` through `3.16` available, `allow[update>=3.13,<3.15]` keeps the reference *within* `[3.13, 3.15)` and picks `3.14`. `ignore[update>=3.13,<3.15]` *excludes* that range and skips to `3.16`.

Choose the operator deliberately. To keep `3.12` together with its patch releases while blocking `3.13`, use `<3.13`, `==3.12.*`, or `~=3.12.0`. Don't use `<=3.12` if you want to stay on `3.12`. Since `3.12.1 > 3.12` in PEP 440, it also blocks `3.12.1`, which is rarely what “stay on 3.12” means.

A specifier bound names the version it must not reach, so it goes stale. After you migrate to `3.13`, an `allow[update<3.13]` blocks every update until you rewrite the comment. An [update level](#setting-an-update-level) moves along with the reference, so `set[max-update-level=patch]` keeps working after the migration.

### Writing a marker

#### Where to put a marker

A marker is a comment: a `//` comment in a `devcontainer.json`, a `<!-- … -->` comment in a `pom.xml`, and a `#` comment everywhere else. A `package.json` cannot hold a comment, so there a marker is a field.

A marker is written in one of three places, and the file's format decides which:

- **Inline**, on the reference's own line (in YAML files, `requirements.txt`, `pyproject.toml`, PEP 723 `# /// script` blocks, `devcontainer.json`, `.nvmrc`, `.python-version`, `pom.xml`, and Sphinx `conf.py` files):

  ```yaml
  image: python:3.12  # update-time: ignore[update]
  ```

  ```text
  humanize==4.15.0  # update-time: ignore[update]
  ```

  ```toml
  dependencies = ["humanize==4.15.0"]  # update-time: ignore[update]
  ```

  ```jsonc
  "ghcr.io/devcontainers/features/node:1": {}  // update-time: ignore[update]
  ```

  ```python
  "https://cdn.jsdelivr.net/npm/clipboard@2.0.11/dist/clipboard.min.js",  # update-time: ignore[update]
  ```

  ```xml
  <version>33.0.0-jre</version>  <!-- update-time: ignore[update] -->
  ```

- **On the line directly above** the reference, in every file that takes a comment except a `pom.xml`. Dockerfiles need this form, since they don't allow inline comments:

  ```dockerfile
  # update-time: ignore[update]
  FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
  ```

  ```toml
  dependencies = [
      # update-time: ignore[update]
      "humanize==4.15.0",
  ]
  ```

- **In an `update-time` field**, for a reference in a file that can hold no comment. A `package.json` is strict JSON. So the marker of its Node engine, of one of its dependencies, or of an entry of its catalogs names the reference it steers instead of sitting beside it, in a field mirroring the file's own structure:

  ```json
  "update-time": { "engines": { "node": "ignore[update]" }, "dependencies": { "left-pad": "set[stale-after=0]" } }
  ```

  npm, pnpm, yarn, and bun keep a field they do not know, so the marker survives an `npm update`, a `pnpm update`, a `yarn up`, and a `bun update`.

Inside a `# /// script` block, every line of the TOML is already commented out, so the marker needs a `#` of its own:

```python
# /// script
# dependencies = [
#     "humanize==4.15.0",  # update-time: ignore[update]
# ]
# ///
```

A dependency array can put several declarations on one line, or each on a line of its own, so two rules decide which declaration a marker steers. An inline marker steers every dependency its line declares. On the line `dependencies = ["a==1", "b==2"]`, it steers both. It never steers a dependency on the line below it. A marker on the line above steers whatever the line below it declares, wherever in the array that declaration sits. So a marker above the `dependencies = [` line steers nothing, since that line declares no dependency.

A `package.json` dependency takes its marker under the section that declares it, and a catalog entry takes its marker under the path of its catalog (see [npm, pnpm, yarn, and bun dependencies](#markers-1)).

#### Confirming a marker was understood

Run with `--log-level DEBUG` to confirm a marker is recognised. Update-time reports a marker it recognised as:

```console
DEBUG Recognised update-time marker ignore[yanked] for humanize in docs/requirements.txt:12 (marker-recognised)
```

That line says Update-time read the marker, and quotes the marker as the file writes it. Without an `invalid-marker-item` warning beside it, Update-time understood the marker as well.

A typo in the `update-time:` prefix, in a verb, or in the name of a field leaves the marker unread, so the log does not show a `Recognised` line. The prefix and the verbs are case-sensitive. A typo inside the brackets gets an [invalid](#invalid-markers) warning. Either way, the reference updates as usual.

### Seeing what a marker did

Run with `--log-level DEBUG` to see what a marker held back or silenced. Update-time logs a line for each pin kept floating, each warning silenced, each update an `ignore[update]` holds back, and each version a `set[cooldown=…]` holds back. Each line names the directive it obeyed. A bound or a level gets such a line only on a `pom.xml` dependency or plugin.

### Redundant markers

A directive is redundant when it decides nothing for the reference it sits on. Update-time reports each redundant directive at `WARNING`, and the warning says why.

#### The warning scopes

The `stale`, `yanked`, `vulnerable`, and `archived` scopes each silence a warning. Update-time reports such a scope as redundant on a reference it does not check for that warning. For example, Update-time never checks a Docker image for a yank, nor a `requirements.txt` requirement without an exact pin:

```console
WARNING Redundant update-time directive ignore[yanked] for python in Dockerfile:2: this dependency's source does not record a yank (redundant-directive)
WARNING Redundant update-time directive ignore[yanked] for humanize in docs/requirements.txt:12: this requirement does not pin a version to check for a yank (redundant-directive)
```

Update-time also reports an `ignore[yanked]` or an `ignore[archived]` as redundant where its check finds nothing to silence, since a suppression can outlive what it was written for:

```console
WARNING Redundant update-time directive ignore[yanked] for humanize in docs/requirements.txt:12: version 4.15.0 was not yanked (redundant-directive)
```

#### The `vulnerable` scope

An `ignore[vulnerable=…]` is redundant when none of the advisories it names matches a vulnerability of the version, or of any version the lock records for the dependency. An update fixed the vulnerability, or the identifier was mistyped:

```console
WARNING Redundant update-time directive ignore[vulnerable=CVE-2022-28346] for django in docs/requirements.txt:12: version 4.2.0 has no such vulnerability (redundant-directive)
```

#### Where a marker does not steer the update

An `ignore[update]`, a bound, a level, and a `set[cooldown=…]` each steer the update. Update-time reports each of them as redundant on a reference it does not update, such as an image the file builds, or a `requirements.txt` requirement without an exact pin outside the source of a compiled file. It also reports them where something else decides the update, such as the rules a pom's versions plugin configuration names:

```console
WARNING Redundant update-time directive allow[update<5] for humanize in docs/requirements.txt:12: this requirement does not pin a version to update, so a bound decides nothing (redundant-directive)
WARNING Redundant update-time directive ignore[update] for com.google.guava:guava in pom.xml:6: the versions plugin's configuration names rules of its own, which Maven follows instead of the marker (redundant-directive)
```

#### The `cooldown` scope

A `set[cooldown=…]` is redundant where the cooldown holds nothing back. That is the case where a package manager takes one cooldown per run, and where the source does not report a publication date:

```console
WARNING Redundant update-time directive set[cooldown=30] for humanize in pyproject.toml:12: the package manager applies the cooldown per run rather than per dependency (redundant-directive)
WARNING Redundant update-time directive set[cooldown=30] for ghcr.io/astral-sh/uv in Dockerfile:2: this dependency's source does not report a publication date to measure a cooldown against (redundant-directive)
```

#### The `floating-pin` scope

An `allow[floating-pin]` is redundant on a reference Update-time would not pin anyway. Those are a reference whose pin does not float, a range such as `humanize>=4`, a reference whose update an `ignore[update]` holds back, and a reference Update-time never updates, such as an image the file builds:

```console
WARNING Redundant update-time directive allow[floating-pin] for python in Dockerfile:2: this reference's pin does not float (redundant-directive)
WARNING Redundant update-time directive allow[floating-pin] for humanize in docs/requirements.txt:12: this reference names a range, which Update-time never pins (redundant-directive)
```

#### The `hash-drift` scope

An `allow[hash-drift]` is redundant on a reference without a hash pin that can drift, such as a Python dependency. It is also redundant where Update-time never adopts the drift: on a jsDelivr URL, and on a reference whose update an `ignore[update]` holds back:

```console
WARNING Redundant update-time directive allow[hash-drift] for humanize in docs/requirements.txt:12: this reference does not carry a hash pin that could drift (redundant-directive)
WARNING Redundant update-time directive allow[hash-drift] for clipboard in docs/conf.py:4: Update-time never adopts an integrity hash mismatch (redundant-directive)
```

#### A bound or a level

A [bound](#bounding-an-update) can be redundant in two ways:

- Either the bound **never has an effect**, so removing it would change nothing. An example is `allow[update>=3.12]` on a `3.12` pin.
- Or the bound **blocks every update**, so it is an `ignore[update]` in disguise. Use `ignore[update]` instead if you mean to hold every update back. An example is `ignore[update>=3.12]` on a `3.12` pin.

Update-time reports the two as:

```console
WARNING Redundant update-time directive allow[update>=3.12] for python in Dockerfile:2: this bound never has an effect at version 3.12 (redundant-directive)
WARNING Redundant update-time directive ignore[update>=3.12] for python in Dockerfile:2: this bound blocks every update at version 3.12 (redundant-directive)
```

A bound or a level is also redundant on a reference whose version Update-time cannot narrow. The package manager moves a `package.json` dependency within the range the file declares. A GitHub Action or pre-commit hook can pin a commit whose comment does not name a version, tag, or branch, or follow a branch or tag that `allow[floating-pin]` keeps floating:

```console
WARNING Redundant update-time directive allow[update<5] for actions/checkout in .github/workflows/ci.yml:17: this reference pins a commit rather than a version, so a bound decides nothing (redundant-directive)
WARNING Redundant update-time directive allow[update<6] for actions/setup-python in .github/workflows/ci.yml:18: this reference follows a branch or a floating tag rather than a version, so a bound decides nothing (redundant-directive)
```

#### A directive asking for the default

Three directives ask for what Update-time does by default: `ignore[hash-drift]`, `ignore[floating-pin]`, and a bare `allow[update]`. Update-time reports each of them as redundant on every reference, and updates the reference as usual:

```console
WARNING Redundant update-time directive ignore[hash-drift] for python in Dockerfile:2: Update-time does this by default (redundant-directive)
WARNING Redundant update-time directive allow[update] for humanize in docs/requirements.txt:12: Update-time does this by default (redundant-directive)
```

### Invalid markers

Update-time logs an item it cannot read at `WARNING` as an invalid item. Such an item can be a mistyped scope, as in `ignore[yankd]`, or a value an option does not take, as in `set[cooldown=1.5]`:

```console
WARNING Invalid 'yankd' in the update-time marker for python in Dockerfile:2 (invalid-marker-item)
```

Update-time drops an item it cannot read, rather than guess what the item means. So a reference marked `ignore[yankd]` still gets the yank warning. An item meant to hold the update back lets the update through when Update-time cannot read it, as an unclosed `ignore[update<4` and a malformed `allow[update<<3.13]` do. So review the diff and the log before you merge (see [Workflow](#workflow)).

Every item beside an unreadable one applies as written. So `ignore[archived, yankd]` still silences the archival warning, and `ignore[update, yankd]` still holds the update back. Each unreadable item gets a warning of its own, so `ignore[yankd, archvd]` gets two.

## 📖 Details per dependency type

For each dependency type, this chapter answers the same questions: what files, dependencies, and versions Update-time updates. It also says how pinning, the cooldown, staleness, yanks, vulnerabilities, and archival are handled, and where a marker can go. GitHub Actions and pre-commit hooks behave alike, so they share a section. So do the Node engine version, the Node version, and the Python version.

### Python dependencies

#### What files are updated?

Update-time looks for requirements in `pyproject.toml`, `requirements.txt`, a file that adds a purpose to that name such as `requirements-dev.txt` or `test_requirements.txt`, and any `.txt` file in a `requirements/` directory.

Update-time also updates any `*.py` file that carries a [PEP 723](https://peps.python.org/pep-0723/) inline script metadata block. That is a `# /// script … # ///` comment block declaring the standalone script's dependencies.

Update-time updates a compiled or hash-pinned requirements file, such as a `requirements.txt` that [pip-tools](https://github.com/jazzband/pip-tools) or `uv pip compile` generated, in two steps. First, it updates the exact pins in the file's sources, such as its `requirements.in`, as it updates those in a `requirements.txt`. A source can also be a `pyproject.toml`. Update-time updates the exact pins of a `pyproject.toml` source as well, except where the lock files or the tables of its project name a package manager.

Then, it has uv or pip-compile, whichever compiled the file, recompile it with the options the file's header records. The recompile updates the transitive dependencies as well.

Update-time runs uv for a `pyproject.toml` that uv manages and that declares dependencies. uv manages a project where the root of its workspace holds a `uv.lock` or a `[tool.uv]` table besides `[tool.uv.build-backend]`, unless that table sets `managed = false`. A project outside a workspace is its own root.

Update-time runs Poetry for a `pyproject.toml` that declares dependencies and has a `poetry.lock` beside it. Poetry runs in the project's own directory, for each project on its own.

Update-time runs PDM for a `pyproject.toml` that declares dependencies and has a `pdm.lock` beside the root of its PDM workspace. A project outside a workspace is its own root. PDM locks a workspace once, at its root.

A lock file decides over the table of another package manager, so a `pdm.lock` beside a `[tool.poetry]` table has PDM run.

A build backend reads its settings from the table of a package manager: uv_build from `[tool.uv.build-backend]`, and pdm-backend from `[tool.pdm.build]` and `[tool.pdm.version]`. Those tables do not name the package manager, so a Poetry project that builds with uv_build or pdm-backend can hold them.

Update-time does not run the package manager in the cases below. It still checks the dependencies, and says why it did not run the package manager. A dependency without an exact pin then gets the staleness and archival checks alone, since Update-time reads the versions the lock records only where the package manager runs:

- The `[tool.poetry]` table names Poetry, but the project does not have a `poetry.lock` beside it. Or a `[tool.pdm]` table besides `[tool.pdm.build]` and `[tool.pdm.version]` names PDM, but the root of its PDM workspace does not have a `pdm.lock`. The package manager would write one. Run `poetry lock` or `pdm lock` once to have Update-time update the project.
- The project uses uv but has neither a `uv.lock` nor a `[tool.uv]` table besides `[tool.uv.build-backend]`. Run `uv lock` once to have Update-time update the project.
- The root of the project's workspace lies outside the scan root.
- The lock files or the tables name more than one package manager. Update-time warns about that once per workspace.
- The `[tool.uv]` table sets `managed = false`.

Update-time leaves every other `pyproject.toml` as it is, such as one that only configures tools, unless it is the source of a compiled file.

Update-time keeps the lock of a script, of a uv or PDM workspace, or of a Poetry project up to date with the new pins.

#### What dependencies are updated?

Update-time reads the dependency arrays a `pyproject.toml` declares. Those are the `dependencies` array under `[project]`, one array per extra under `optional-dependencies`, and one per group under `dependency-groups`. It also reads uv's legacy `[tool.uv] dev-dependencies`, PDM's legacy `[tool.pdm.dev-dependencies]`, and the `requires` array under `[build-system]`. Update-time checks the build requirements under `[build-system]`, but leaves their pins as they are.

Update-time also reads the dependencies in Poetry's own tables: `[tool.poetry.dependencies]`, `[tool.poetry.group.<name>.dependencies]`, and the legacy `[tool.poetry.dev-dependencies]`. In a project that uv or PDM manages, Update-time checks these dependencies, but leaves their pins as they are.

Update-time leaves git, VCS, and URL dependencies, and editable installs, as they are.

Update-time updates a dependency like any other where a `[tool.uv] sources` entry points it at a path, a workspace member, or another index. PyPI does not serve a release for such a dependency, nor for a URL or git dependency, so none of the [warnings](#️-warnings) applies to them.

In inline script metadata, Update-time updates only the pins in the `dependencies` array.

#### What versions are updated?

Update-time rewrites a dependency's declaration when it pins one exact version with `==`, and keeps an extra as written, so it rewrites `django[argon2]==3.2.0` to the new version. In a `requirements.txt`, it keeps an environment marker as written too, so it rewrites `humanize==4.15.0; python_version < "3.13"` as well.

In Poetry's own tables, a version without an operator is an exact pin, as Poetry reads it. So Update-time rewrites `humanize = "4.15.0"` and `humanize = { version = "==4.15.0", optional = true }`, and keeps the rest of the entry as written. Update-time leaves an entry that lists several constraints as it is.

Update-time leaves every other specifier untouched, so you can pin a maximum version, such as `humanize<5`, to opt a dependency out of automatic updates. A `==` that names a range, such as `humanize==4.15.*`, does not pin an exact version either.

A pin can name a local version, such as `torch==2.1.0+cu118`. The label after the `+` names a build of the release, here the one for CUDA 11.8. Update-time moves such a pin only to a version with the same label, such as `2.7.1+cu118`. Where the package manager locks another build, the pin stays as it is. The pin also stays where Update-time itself takes the new version from PyPI, as in a `requirements.txt`, since PyPI does not serve local versions. A pin without a label, such as `torch==2.1.0`, can move to a version with one, and then keeps to that label.

In a `pyproject.toml` that uv, Poetry, or PDM manages, and in inline script metadata, the new version is the newest that installs together with the other dependencies the package manager locks with it, such as those of the project's workspace. There, Update-time leaves a pin with an environment marker as it is. In Poetry's own tables, that is a pin with a `python`, `markers`, or `platform` key. In any other `pyproject.toml` that is the source of a compiled file, the new version is the newest release, as in a `requirements.txt`, and a pin with an environment marker moves as well.

Where one project sources another by path, Update-time moves a pin they share to the same version in both.

Update-time also reports a new version for a dependency that does not pin an exact version, where its lock or compiled file moves it to a newer release. So Update-time can report a new version of `humanize>=4` while the file still declares `humanize>=4`.

#### Pinning

Update-time adds no hash pin to a Python dependency. The hashes live in the `uv.lock`, `poetry.lock`, or `pdm.lock` beside a `pyproject.toml`, and in the `--hash=` lines of a compiled `requirements.txt`.

#### Cooldown

For a `requirements.txt` pin, Update-time enforces the cooldown itself, against the release's publication date on PyPI.

For a compiled file Update-time recompiles, the tool that recompiles it applies the cooldown, and records it in the file's header: uv as an `exclude-newer`, pip-compile as an `uploaded-prior-to`. Update-time writes a line at the top of the first source the header names, saying that it manages that cooldown.

For uv, the line reads:

```text
# Update-time sets the exclude-newer in the compiled file's header; remove this line to set the exclude-newer yourself
```

For pip-compile, the line names the `uploaded-prior-to` instead. Where uv recompiles a file from a `pyproject.toml` that has a lock, Update-time does not write the line. uv reads the `exclude-newer` that Update-time writes under the `[tool.uv]` of the workspace root, so the recompile applies that cooldown.

While a source carries that line, Update-time keeps the header's cooldown in step with `--cooldown`. Where the sources lack the line, the header keeps the cooldown it records, since that cooldown is yours. Remove the line to take ownership of the cooldown.

A cooldown that uv's or pip's settings outside the project hold does not reach the compiled file's header. So a recompile on another machine, such as in CI, may give a different result.

Where uv recompiles the file, a marker in a source sets the cooldown of its package, such as `set[cooldown=30]`. Update-time drops each package cooldown the header records, so set one you want to keep with a marker. pip-compile takes one cooldown for the whole file. So in its sources, a marker's cooldown reaches only an exact pin, which Update-time updates itself.

For the dependencies of a `pyproject.toml` that uv locks, Update-time applies the cooldown through uv's `exclude-newer` setting. It writes the setting into the workspace root's `pyproject.toml` under `[tool.uv]`, since uv reads the cooldown of a workspace member from the root. The value is a relative one such as `exclude-newer = "7 days"`, tagged with a `managed by Update-time` comment. The setting then applies to every uv command in the project (`uv lock`, `uv add`, CI), not just to Update-time.

Update-time keeps its own tagged value in step with `--cooldown`. An `exclude-newer` without the `managed by Update-time` comment stays as it is. Remove the comment to take ownership of the line.

For inline script metadata, and for a `pyproject.toml` without a lock, Update-time also applies the cooldown through uv's `exclude-newer`. It passes the cutoff to uv on the command line, so the `# /// script` block, the `pyproject.toml`, and the lock do not record it.

For a `pyproject.toml` that Poetry manages, Update-time passes the cooldown to Poetry in the `POETRY_SOLVER_MIN_RELEASE_AGE` environment variable. The variable sets Poetry's `solver.min-release-age` for the run alone, so the project's files do not record it. A `solver.min-release-age` of 0 does not count as a cooldown of your own, so Update-time hands its cooldown over.

For a `pyproject.toml` that PDM manages, Update-time passes the cooldown to PDM as a cutoff on the command line, such as `--exclude-newer 7d`, so the project's files do not record it. A marker sets the cooldown of its package, such as `set[cooldown=30]`, except on a build requirement or a dependency in Poetry's own tables, which PDM does not lock. Where the workspace declares a package more than once, the longest cooldown among the declarations applies, and a declaration whose marker does not set one has the run's cooldown.

Update-time looks for a cooldown of your own in these settings (see [Cooldown](#-cooldown)):

| Package manager | Your setting |
| :-------------- | :----------- |
| uv | an `exclude-newer` in uv's settings, such as `UV_EXCLUDE_NEWER` or your own `uv.toml`, in a `# /// script` block, or in the workspace root's `pyproject.toml` without the `managed by Update-time` comment |
| pip-compile | an `uploaded-prior-to` in pip's settings |
| Poetry | a `solver.min-release-age` in the project's `poetry.toml`, in Poetry's own config, or in the environment |
| PDM | an `exclude-newer` in the `[tool.pdm.resolution]` table of the workspace root, or in PDM's config |

#### Stale dependencies

Update-time checks every dependency of a Python file against its newest release on PyPI.

#### Yanked dependencies

Update-time checks the resolved version of each dependency of a Python file against [PEP 592](https://peps.python.org/pep-0592/)'s yank metadata on PyPI. That is the version an exact pin names, or else each version the dependency's lock records. The lock is a `uv.lock`, a `poetry.lock`, a `pdm.lock`, or the compiled file of a source. Update-time skips a yanked release when picking a new version.

#### Vulnerable dependencies

Update-time checks the resolved version of each dependency of a Python file against OSV's PyPI advisories, as for a yank.

#### Archived dependencies

PyPI publishes a project status. Update-time reads it for each dependency a Python file declares, whether or not the dependency pins an exact version.

#### Markers

A Python dependency takes a marker on its own line or on the line above. An entry of Poetry's own tables that spans several lines takes its marker at its `version`. Where it lists several constraints or does not hold a `version`, it takes the marker at its first line. Write the marker of a compiled file's pin in its source, such as `requirements.in`, since recompiling drops every comment in the compiled file. See [Controlling updates and warnings per reference](#️-controlling-updates-and-warnings-per-reference) for the directives and where they go.

On a dependency without an exact pin, in a `pyproject.toml` that uv, Poetry, or PDM manages, and in inline script metadata, an `ignore[update]` keeps the version the package manager locks for the file as written. In a `pyproject.toml` that uv manages without a lock, and in a script without a lock, it keeps nothing, since uv resolves the dependency afresh on every run.

In a `pyproject.toml` that uv, Poetry, or PDM manages, and in inline script metadata, a bound or a level narrows the versions the package manager locks for a dependency, whether or not that dependency pins an exact version. So `humanize>=4  # update-time: allow[update<5]` keeps humanize below 5, and `humanize==4.10.0  # update-time: set[max-update-level=minor]` moves the pin to the newest 4.x. A bound that leaves out the version, such as `allow[update<4]` on `humanize==4.10.0`, keeps the dependency on that version. A level on a dependency without an exact pin holds back what lies above the version the package manager locks for the file as written. Where PDM's settings hold a cutoff, an `ignore[update]` and a level go by the version the lock held before the run instead. The file does not hold the bound, so a `uv lock --upgrade`, `poetry update`, or `pdm update` you run yourself moves a dependency without an exact pin past it.

An `ignore[update]`, a bound, and a level decide nothing on an entry of Poetry's own tables that lists several constraints or does not hold a `version`, since Update-time leaves its version to Poetry. The same goes for every dependency in those tables where uv or PDM manages the project. Update-time reports each of them as [redundant](#redundant-markers).

In a `pyproject.toml` that uv manages without a lock, and in a script without a lock, a bound on a dependency without an exact pin holds nothing back, since uv resolves the dependency afresh on every run. uv resolves a name together for the whole workspace or script, so a marker that holds one declaration of a name back holds every declaration of that name.

Update-time checks a requirement that does not pin an exact version for staleness and archival. Where a lock records its version, Update-time checks that version for a yank and a vulnerability as well. So such a requirement can carry a marker too: `humanize>=4  # update-time: set[stale-after=1095]` warns as soon as the package's newest release is more than three years old.

In the source of a file Update-time recompiles, a marker steers the recompile as well, whether or not its requirement pins an exact version. An `ignore[update]` keeps the tool from upgrading the package. A bound narrows the versions the tool may upgrade the package to, so `humanize>=4  # update-time: allow[update<5]` keeps it below 5. Where uv recompiles, a `set[cooldown=…]` sets the package's [cooldown](#cooldown). Where the sources declare a package more than once, the package moves only as far as each of their markers allows.

Update-time reports every warning scope as redundant on a dependency PyPI does not serve a release for: one pointing at a URL or a git repository, or one uv resolves through a `[tool.uv] sources` entry.

### npm, pnpm, yarn, and bun dependencies

#### What files are updated?

Update-time looks for `package.json`, `pnpm-workspace.yaml`, and `.yarnrc.yml` files recursively from the starting path. The accompanying lock file is updated as well: `package-lock.json` or `npm-shrinkwrap.json` for npm, `pnpm-lock.yaml` for pnpm, `yarn.lock` for yarn, and `bun.lock` for bun. Update-time finds the package manager in the nearest directory, from the `package.json`'s own upwards, whose `packageManager` field, lock files, or `pnpm-workspace.yaml` name one.

Update-time runs the package manager for the root of a workspace, and for a `package.json` outside a workspace that declares dependencies.

Update-time does not run the package manager in the cases below. It still checks the dependencies, and says why it did not run the package manager. A dependency without an exact pin then gets the staleness and archival checks alone, since Update-time reads the versions the lock records only where the package manager runs:

- No lock file sits beside the root of the project's workspace, or beside the `package.json` of a project outside a workspace. The package manager would write one. Run `npm install`, `pnpm install`, `yarn install`, or `bun install` once to have Update-time update the project.
- The project is locked in a binary `bun.lockb`, which bun wrote before version 1.2 and Update-time cannot read.
- The files of a directory name more than one package manager, as a `pnpm-lock.yaml` beside a `bun.lockb` does.
- The root of the project's workspace lies outside the scan root, as when the scan starts in a member of the workspace. The package manager would write the lock file outside the scan.

A workspace can name the versions of its dependencies once, in a catalog at its root. bun keeps its catalogs in the root's `package.json`: the unnamed catalog under `workspaces.catalog` and a named one under `workspaces.catalogs.<name>`, or else at the top level, as `catalog` and `catalogs`. pnpm keeps them in `pnpm-workspace.yaml`, under `catalog` and `catalogs.<name>`, and yarn keeps them in `.yarnrc.yml`, under the same keys.

#### What dependencies are updated?

Update-time has the package manager that manages the `package.json` update every dependency of the `package.json` and of the members of its workspace, dev dependencies included.

pnpm, yarn, and bun update the entries of a workspace's catalogs as well. A member of a workspace declares a dependency as `catalog:` to take its version from the unnamed catalog, and as `catalog:<name>` to take it from a named one. npm has no catalogs.

An alias, such as `"baz": "npm:react-is@^18.0.0"`, stands for the package it names. Update-time reports a new version of `react-is` at the line declaring `baz`, and checks the alias as `react-is`.

#### What versions are updated?

Because Update-time delegates updating Node dependencies to a package manager, that package manager also chooses the version. npm, pnpm, yarn, and bun update a dependency to the newest version that satisfies the range declared in the `package.json`, or in the catalog that a `catalog:` dependency takes its version from. So a dependency declared as `"react": "^17.0.0"` receives `17.x` updates, but never moves to `18`, and one pinned to an exact version stays where it is. Update-time reports a new version for each dependency whose version in the lock file moved up.

npm, pnpm, and bun also write the version they resolve into the declared range, whether or not the version in the lock file moved. yarn leaves the range as it is. bun rewrites a `^` or a `~` range alone, and leaves a range such as `>=1.0.0` or `1.x` as written.

pnpm and bun rewrite the range of a catalog entry as they rewrite the range of a `package.json`.

npm, pnpm, yarn, and bun move the dependencies of a workspace's members along with those of its root. So Update-time runs them for the root alone, and reports each member's new versions at the member's `package.json`.

See the documentation of [npm update](https://docs.npmjs.com/cli/v12/commands/npm-update), [pnpm update](https://pnpm.io/cli/update), [yarn up](https://yarnpkg.com/cli/up), and [bun update](https://bun.sh/docs/cli/update) for the finer points of how each manager resolves versions.

#### Pinning

Update-time does not add a hash pin to an npm, pnpm, yarn, or bun dependency. The integrity hash of each resolved package lives in the lock file, which the managers maintain themselves and Update-time updates by running them.

#### Cooldown

Update-time passes the cooldown to each package manager as the table says. The last column names the settings where Update-time looks for a cooldown of your own (see [Cooldown](#-cooldown)):

| Package manager | Passed as | Your setting |
| :-------------- | :-------- | :----------- |
| npm | the `min-release-age` option | `min-release-age` or `before` in npm's config, such as the project's `.npmrc` or the environment |
| pnpm | the `minimumReleaseAge` setting, as a `--config` option | `minimumReleaseAge` in `pnpm-workspace.yaml` |
| yarn | the `npmMinimalAgeGate` setting, in the `YARN_NPM_MINIMAL_AGE_GATE` environment variable | `npmMinimalAgeGate` in a `.yarnrc.yml` of the project or of your home directory, or in the environment |
| bun | the `--minimum-release-age` option | `minimumReleaseAge` under `[install]` in the `bunfig.toml` of the workspace root, or in your global `.bunfig.toml` |

#### Stale dependencies

Update-time checks each dependency and each entry of a catalog against its newest release on the npm registry, and reports the stale ones. It checks a `catalog:` dependency at the catalog's entry. It skips a dependency that doesn't resolve to a registry release: one given as a git, file, link, workspace, or GitHub-shorthand reference, and one the lock file links to a member of the workspace.

#### Yanked dependencies

Update-time checks each dependency and each catalog entry at the version it resolves to, against the npm registry's deprecation of that version. That is the version an exact pin names, such as `"left-pad": "1.3.0"` or `"left-pad": "=1.3.0"`, or else the version the lock file records. A catalog entry resolves to the versions that the projects taking their version from it lock. Update-time skips a dependency the lock file links to a member of the workspace.

#### Vulnerable dependencies

Update-time checks each dependency and each catalog entry at the version it resolves to, as for a yank, against OSV's npm advisories.

#### Archived dependencies

The npm registry does not publish an archival signal, so Update-time checks neither a `package.json` dependency nor a catalog entry.

#### Markers

A dependency's marker goes in the `package.json`'s `update-time` field (see [Where to put a marker](#where-to-put-a-marker)). The marker sits under the section that declares the dependency, so it steers that one entry. A name that `dependencies` and `devDependencies` both declare takes a marker per section:

```json
{
  "dependencies": { "left-pad": "^1.3.0" },
  "devDependencies": { "is-number": "^7.0.0" },
  "update-time": {
    "dependencies": { "left-pad": "set[stale-after=0]" },
    "devDependencies": { "is-number": "set[stale-after=90]" }
  }
}
```

An entry of a catalog takes a marker as well. In a `package.json`, the marker sits in the `update-time` field under the catalog's path, as in `"update-time": { "workspaces": { "catalog": { "semver": "set[stale-after=0]" } } }`. In a `pnpm-workspace.yaml` or a `.yarnrc.yml`, the marker is a comment on the entry's line or on the line above:

```yaml
catalog:
  semver: ^7.0.0  # update-time: set[stale-after=0]
```

A marker steers the checks rather than the update, since npm, pnpm, yarn, and bun move a dependency within the range its `package.json` or its catalog declares. Declare an upper bound or an exact version to opt a dependency out of updates. The `stale` scope applies to every dependency that resolves to a registry release, and the `yanked` and `vulnerable` scopes apply to a dependency pinned to an exact version or recorded in the lock file. Update-time reports every other scope as [redundant](#redundant-markers).

Update-time reports every scope as redundant on a dependency that does not resolve to a registry release, such as a git URL or a dependency the lock file links to a member of the workspace:

```console
WARNING Redundant update-time directive set[stale-after=0] for bats in package.json:4: the npm registry does not serve a release for this dependency (redundant-directive)
WARNING Redundant update-time directive set[stale-after=0] for a in packages/b/package.json:3: the package manager links this dependency to a member of its workspace (redundant-directive)
```

A marker naming a dependency that its section does not declare decides nothing, and Update-time reports it as redundant:

```console
WARNING Redundant update-time directive set[stale-after=0] for lodash in package.json:9: this dependency is not declared in the section the update-time field names it under (redundant-directive)
```

A `catalog:` dependency takes its version from the catalog, and Update-time checks that version at the catalog's entry. So it reports every warning scope as redundant on the dependency itself. Where Update-time does not find the entry, it does not check the version, and the warning says so:

```console
WARNING Redundant update-time directive set[stale-after=0] for semver in packages/a/package.json:4: Update-time checks this dependency at the catalog that names its version (redundant-directive)
WARNING Redundant update-time directive set[stale-after=0] for semver in packages/a/package.json:4: Update-time does not find a catalog entry that names this dependency's version (redundant-directive)
```

### Maven dependencies

#### What files are updated?

Update-time looks for `pom.xml` files recursively from the starting path.

Update-time delegates updating Maven dependencies to Maven. Maven runs over each pom in turn, as a module of its reactor: the poms that the topmost pom's `<modules>` reach. The Maven it runs is the project's own `./mvnw` wrapper when one sits beside the topmost pom, and the `mvn` on your path where the project ships none.

Once Maven cannot read a pom of the reactor, Update-time runs Maven over none of the reactor's poms, but still checks them. An earlier update can leave a pom that Maven cannot read. For example, a new version of a BOM can drop a dependency that a module declares without a version.

To keep the update, declare that version in the module. Otherwise, revert the pom and hold the update back with a [marker](#markers-2).

#### What dependencies are updated?

Update-time reads every `<dependency>` element the pom declares, wherever it sits: under `<dependencies>`, under `<dependencyManagement>`, in a `<profile>`, and in a plugin's own `<dependencies>`. A pom can leave a dependency's `<version>` out, when a parent pom, an imported BOM, or its own `<dependencyManagement>` manages that version. Update-time does not update such a dependency.

Update-time also reads every `<plugin>` element the pom declares: under `<plugins>`, under `<pluginManagement>`, and in a `<profile>`. It checks each plugin as it checks a dependency.

Maven advances a dependency or plugin whose `<version>` element holds a version. A pom keeps Maven from advancing such a plugin by setting `processPlugins` to `false` in the versions plugin's configuration. Where the `<version>` element names one of the pom's properties, Maven advances that property. Maven advances such a property only in a pom that both declares and names it, so a property that a parent pom declares for its modules alone stays where it is.

Where a scanned pom manages a version, Update-time checks that version once, at the managing declaration. Where a pom outside the scan manages the version, such as a released parent pom or an imported BOM, Update-time checks each declaration that leaves its `<version>` out.

#### What versions are updated?

Maven moves each dependency and plugin it advances to the newest release. It does not adopt a snapshot, and Update-time keeps it from adopting a pre-release, such as a release candidate. Where a plugin's `<version>` element holds a version, Maven skips the releases that need a newer Maven than the project's minimum. A pom names that minimum in its `<prerequisites>` or in the Enforcer plugin's `requireMavenVersion` rule. Without either, the minimum is 3.9.0.

Some projects publish a release in several variants, which a suffix after the version tells apart. Byte Buddy publishes `1.18.14-jdk5` beside `1.18.14`, and Spock publishes `2.5-groovy-4.0` beside `2.5-groovy-5.0`. Update-time keeps each dependency and plugin on its variant: `1.18.10` moves to `1.18.14`, and `2.4-groovy-4.0` to `2.5-groovy-4.0`.

Maven moves all declarations of an artefact in a pom to the same version: the newest on any of their variants. So where those declarations are on different variants, all but one of them leave their variant. A pom declaring guava on both `33.0.0-jre` and `33.0.0-android` moves both declarations to a version such as `33.7.2-jre`.

A pom can configure the versions plugin itself, and so can its parent. A setting such as a `rulesUri` or an `ignoredVersions` then decides which versions Maven adopts, so Update-time leaves that decision to the pom.

#### Pinning

Update-time adds no hash pin to a Maven dependency, since a pom has nowhere to hold one: a `<version>` element names a version. The checksum of an artefact lives beside that artefact, in the repository Maven downloads it from.

#### Cooldown

Update-time reads each artefact's publication dates from [Maven Central](https://repo1.maven.org/maven2/). It holds back every version published inside the cooldown, for each dependency and plugin whose version Maven updates.

#### Stale dependencies

Update-time checks each dependency and plugin against the newest release Maven Central lists for it. Maven Central does not list an artefact that a project resolves from a mirror or a private repository, so Update-time does not check such an artefact.

#### Yanked dependencies

Maven Central does not report a withdrawal, so Update-time never warns that a Maven dependency is yanked.

#### Vulnerable dependencies

Update-time checks the pom's dependencies and plugins against OSV's Maven advisories.

For a version the pom leaves to a parent pom, an imported BOM, or Maven, Update-time checks the version the dependency or plugin had before the run.

#### Archived dependencies

Maven Central does not publish an archival signal of its own. So Update-time looks up the repository of each dependency and plugin on GitHub, and warns when GitHub reports that repository as archived.

Update-time finds the repository in the pom of the newest release on Maven Central, or else in its parent pom. Where those poms name a host other than GitHub, Update-time does not check archival.

#### Markers

A Maven dependency or plugin takes a marker in an XML comment at the end of its own line. Update-time does not read a marker on the line above. A dependency's or plugin's own line is:

- The `<version>` line, for a declaration whose `<version>` holds a version:

  ```xml
  <version>33.0.0-jre</version>  <!-- update-time: ignore[update] -->
  ```

- The property's line, for a declaration whose `<version>` names one of the pom's own properties. Every dependency and plugin naming that property follows the marker:

  ```xml
  <guava.version>33.0.0-jre</guava.version>  <!-- update-time: set[stale-after=0] -->
  ```

- The line of the `<dependency>` or `<plugin>` element, for a declaration without a `<version>`:

  ```xml
  <dependency>  <!-- update-time: ignore[archived] -->
  ```

Where a scanned pom manages a declaration's version, Update-time checks that version at the managing declaration. So the `stale`, `archived`, and `vulnerable` scopes go on the managing declaration's line. Update-time reports them as redundant on a declaration that leaves its version to the managing declaration:

```console
WARNING Redundant update-time directive set[stale-after=0] for commons-io:commons-io in child/pom.xml:5: Update-time checks this dependency at the declaration that manages its version (redundant-directive)
```

Update-time reports the `cooldown`, `stale`, and `archived` scopes as redundant for a dependency or plugin that Maven Central does not serve. The `vulnerable` scope still applies, since OSV holds the advisories:

```console
WARNING Redundant update-time directive set[cooldown=30] for nl.example:internal-lib in pom.xml:12: Maven Central does not serve this dependency (redundant-directive)
```

Update-time reports the `cooldown`, `stale`, `archived`, and `vulnerable` scopes as redundant for a dependency or plugin whose coordinates name a property it cannot resolve, as where it cannot read the effective pom:

```console
WARNING Redundant update-time directive set[stale-after=0] for ${spring.group}:spring-core in pom.xml:18: this dependency's coordinates name a property Update-time cannot resolve (redundant-directive)
```

A bound compares the number of a version alone, so `allow[update<=32.1.3]` keeps guava's `32.1.3-jre`. A bound that names a version other than a release, such as `34.1rc1`, holds back every version. So does a level on a version that does not hold a number, such as `RELEASE`.

A pom can declare an artefact more than once, and Maven moves all those declarations to the same version (see [What versions are updated?](#what-versions-are-updated-2)). So a marker on one of those declarations steers all of them. Update-time holds back the versions each declaration's bound drops, and the versions published inside the longest cooldown among the declarations. A declaration whose marker does not set a cooldown has the run's cooldown.

### GitHub Actions and pre-commit hooks

Both resolve their versions from the same source: a GitHub repository's releases and tags. So they behave the same way, except where the file format differs and in the vulnerability check.

#### What files are updated?

For GitHub Actions, Update-time looks for `*.yml` and `*.yaml` files under the `.github/` folder, recursively. That covers both workflow files (`.github/workflows/*.yml`) and composite action definitions.

For pre-commit hooks, it looks for `.pre-commit-config.yaml` files, recursively from the starting path.

#### What dependencies are updated?

In a workflow or action definition, the actions in the `uses:` references.

In a `.pre-commit-config.yaml`, the `rev:` of each hook repository hosted on GitHub.

A `uses:` or a `rev:` can also name a branch, such as `@main` or `rev: main`, a tag such as `stable-2024`, or a short commit SHA. Update-time pins such a reference rather than updating it.

Update-time leaves a `uses:` that names a workflow or action of the scanned repository as it is. In the repository `react/react`, that is a reference such as `uses: react/react/.github/workflows/shared.yml@main`. A workflow or action of the repository itself changes along with the workflows that call it, so Update-time does not pin it. Update-time does not ask GitHub or OSV about such a reference, so it gets none of the [warnings](#️-warnings), and Update-time reports each directive of its marker as [redundant](#redundant-markers).

#### What versions are updated?

Update-time moves a reference given as a version tag to the latest version. Such a tag is `@v4` or `@v4.1.1` for an action, and `v4.5.0` for a `rev:`. It also moves a reference already pinned to a commit SHA with a version comment, such as `@<sha> # v4.1.1` or `rev: <sha>  # frozen: v4.5.0`.

The latest version is the newest version that is neither a draft nor a pre-release, whether the repository published it as a GitHub release or only tagged it.

A repository may also tag only drafts and pre-releases, or not tag a release at all. Update-time then leaves the reference as it is.

#### Pinning

Update-time pins an action that names a version tag to the commit SHA of the latest version, and adds that version's tag as a trailing comment. So `uses: actions/checkout@v4` becomes `uses: actions/checkout@<sha> # v4.1.1`. When the run keeps the reference on `v4`, and other version tags do not point at its commit, the comment names `v4` itself.

Update-time pins a `rev:` that names a version tag the same way, writing the version's tag in pre-commit's own `# frozen:` comment, so `rev: v4.5.0` becomes `rev: <sha>  # frozen: v4.5.0`.

Update-time pins an action referenced by a branch to the commit the branch points at. When a version tag points at that commit, the comment names it, so `uses: actions/checkout@main` becomes `uses: actions/checkout@<sha> # v4.3.0`. When several do, the comment names the most precise: `v4.3.0` rather than `v4.3` or `v4`. When no version tag points at the commit, the comment names the branch, so `@main` becomes `@<sha> # main`. Update-time pins a `rev:` that names a branch the same way, in a `# frozen:` comment. It pins a tag such as `stable-2024` the way it pins a branch.

Update-time pins a short commit SHA to the full SHA, so `rev: 3e8a870` becomes `rev: 3e8a8703264a2f4a69428a0aa4dcb512790b2c8c`. When a version tag points at the commit, the comment names that tag, as for a branch: `rev: 3e8a8703264a2f4a69428a0aa4dcb512790b2c8c  # frozen: v6.0.0`.

Update-time reads a full commit SHA without a comment as the version whose tag points at its commit, and names that tag in a comment, so `uses: tsickert/discord-webhook@86dc739f3f165f16dadc5666051c367efa1692f4` becomes `uses: tsickert/discord-webhook@86dc739f3f165f16dadc5666051c367efa1692f4 # v6.0.0`. When several version tags point at the commit, the comment names the most precise, as for a branch. A `rev:` gets a `# frozen:` comment the same way. The reference is then a version pin like any other, so in the same run it moves to the latest version. Where no version tag points at the commit, Update-time leaves the reference as it is. To keep a commit you pinned by hand, mark the reference `# update-time: ignore[update]`.

Update-time leaves a full commit SHA whose comment does not name a version, tag, or branch alone, such as `# pinned by hand` or `# ratchet:actions/checkout@v4`.

While the comment names the branch, later runs check the branch for [drift](#hash-drift). `@<sha> # main` becomes `@<sha> # v4.3.1` as soon as a version tag points at the pinned commit, provided the branch has not moved on from that commit.

> [!IMPORTANT]
> Once the comment names a version tag, the reference is a version pin like any other. Later runs move it to newer versions, and no longer follow the branch. To keep following the branch, mark the reference `# update-time: allow[floating-pin]`. Its comment then keeps naming the branch, also when a version tag points at its commit (see [Keeping a pin floating](#keeping-a-pin-floating)).

#### Cooldown

The cooldown is measured against the release's publication date. A release whose tag was moved onto a commit made after its publication, as a `v2` tag moves to each `v2.x.y`, takes the commit's date. A version that was only tagged takes the date of the first release of its commit, or else the date of the commit.

GitHub does not report when a tag or branch was moved. So Update-time measures the cooldown of a moved tag's or branch's new commit against the commit's committer date. Whoever makes a commit sets that date, so a tag moved onto an old commit passes the cooldown at once, and so does an old commit pushed onto a branch.

#### Stale dependencies

Staleness is measured against the repository's newest release, whatever the reference names: a version, a branch, or a commit. A release whose tag was moved onto a commit made after its publication takes the commit's date, as it does for the cooldown.

#### Yanked dependencies

GitHub does not record a yank, so Update-time checks neither an action nor a hook `rev:` for one.

#### Vulnerable dependencies

Update-time checks an action against OSV's GitHub Actions advisories, at the highest version tag that points at the commit the action uses. So Update-time checks an action left on `v4` at the release `v4` points at, such as `4.3.1`. It checks a branch, a tag such as `stable-2024`, and a commit SHA the same way. It looks an action up under its repository, so `github/codeql-action/init` counts as `github/codeql-action`, and a reusable workflow as the repository holding it.

Where no version tag points at the commit, Update-time checks a commit SHA at the version its comment names. It leaves every other reference unchecked, such as a branch, a tag such as `stable-2024`, or a commit SHA commented by hand.

The check matches the version alone. Take GHSA-mrrh-fwg8-r2c3: an attacker moved the tags of `tj-actions/changed-files`, and the advisory names the versions behind those tags. So a reference pinned to a commit from before the attack gets the warning too. Once you have verified the commit, silence the warning with an `ignore[vulnerable=…]` marker.

A hook repository is not an OSV package, so Update-time does not check a pre-commit hook.

#### Archived dependencies

Update-time checks both against the `archived` flag GitHub publishes for a repository. Archival is a fact about the repository rather than about one of its versions. So Update-time reads the flag whatever the reference names: a version, a branch, or a commit. GitHub publishes no reason beside the flag, so the warning gives none.

#### Markers

Both take a marker on the reference's own line or on the line above. In a `.pre-commit-config.yaml`, the marker follows the `# frozen:` comment on the `rev:` line when both are present:

```yaml
rev: <sha>  # frozen: v4.5.0  # update-time: ignore[update]
```

### Node engine version, Node version, and Python version

They name the runtime a project runs on, rather than a package it depends on. They take their version from Docker Hub.

#### What files are updated?

For the Node engine version, Update-time looks for `package.json` files that specify a [Node engine](https://docs.npmjs.com/cli/v12/configuring-npm/package-json#engines).

For the Node version and the Python version, it looks for `.nvmrc` and `.python-version` files, recursively from the starting path.

#### What dependencies are updated?

The Node engine version in the `package.json`: the `node` entry its `engines` section declares.

In an `.nvmrc` file, the Node version on a line of its own, such as `24`, `24.22`, or `v24.22.1`. Update-time keeps the `v` where the file writes one. It leaves an alias untouched, such as `lts/*`, `lts/iron`, `node`, or `system`.

In a `.python-version` file, each plain CPython version on a line of its own, such as `3.12` or `3.12.6`. Update-time leaves other entries untouched, such as `pypy3.10-7.3.12`, `3.13t`, or `system`.

Update-time leaves the `requires-python` of a `pyproject.toml` and of inline script metadata as it is.

#### What versions are updated?

Update-time takes the new version from the latest [Node](https://hub.docker.com/_/node) or [Python](https://hub.docker.com/_/python) release on Docker Hub. An engine, an `.nvmrc` version, or a `.python-version` entry gains precision as it updates, like any other version pin (see [Version precision](#version-precision)).

Update-time updates the Node engine version only when it contains a specific version, for example `26.4`. It leaves a range or other non-numeric value untouched.

Update-time keeps an `.nvmrc` within the Node engine range of the nearest `package.json` at or above it. npm warns about a Node version outside that range, and refuses to install under `engine-strict`. So under `"engines": {"node": ">=20 <25"}`, the `.nvmrc` `24.22.1` moves to the newest 24 release at most. A [bound](#bounding-an-update) in the `.nvmrc`'s marker applies as well.

Update-time keeps a `.python-version` entry within the `requires-python` of its project, since uv refuses to run for a project whose entry falls outside it. So under `requires-python = ">=3.10,<3.12"`, the entry `3.10` moves to the newest `3.11` release at most. Where that project belongs to a uv workspace, uv checks the entry against the `requires-python` of every member the workspace includes, so Update-time keeps the entry within each of them. A [bound](#bounding-an-update) in the entry's marker applies as well.

Update-time never moves an `.nvmrc` or a `.python-version` entry to a lower version. So it warns about one that the run leaves outside the Node engine range or the `requires-python`.

#### Pinning

Update-time adds a hash pin to none of them. Each names a version that covers every build published for it, rather than one artefact that could be hashed.

#### Cooldown

Update-time honours the cooldown through the push date of the Node or Python image tag on Docker Hub.

#### Stale dependencies

Update-time checks all three against the newest Node or Python release on Docker Hub.

#### Yanked dependencies

Docker Hub does not record a yank, so Update-time checks none of them for one.

#### Vulnerable dependencies

Update-time checks none of them. Each names a version of a runtime rather than a release of a package, which is not something OSV matches an advisory against.

#### Archived dependencies

Update-time checks all three against the status Docker Hub publishes for the `library/node` and `library/python` repositories. Docker Hub does not publish a reason beside the status, so the warning does not give one.

#### Markers

A `.python-version` entry and an `.nvmrc` version take a marker in either placement. But uv rejects an inline comment on a `.python-version` line: it ignores the entry and silently resolves a different Python. So the line-above form is the safer placement for a uv project:

```text
# update-time: ignore[update]
3.12
```

nvm ignores a comment in an `.nvmrc` from version 0.40.0 on. An older nvm reads the first line of the `.nvmrc` as the version, so a marker breaks it in either placement. `actions/setup-node` reads a line with an inline comment as a version, comment and all. So the line-above form is the safer placement for an `.nvmrc` that a workflow passes as `node-version-file`:

```text
# update-time: set[max-update-level=minor]
v24.22.1
```

The Node engine version takes its marker in the `package.json`'s `update-time` field, under `engines` and `node`, like the engine itself (see [Where to put a marker](#where-to-put-a-marker)):

```json
{
  "engines": { "node": "22" },
  "update-time": { "engines": { "node": "allow[update<23]" } }
}
```

A marker on a base image steers that image alone. To keep the Node engine version, the Node version, or the Python version in step with a base image you hold back, give that version the same marker. Say a Dockerfile's `FROM node:24-alpine` carries `set[max-update-level=minor]`. The engine then stays on 24 only when its `update-time` field holds `set[max-update-level=minor]` as well.

### Docker images

#### What files are updated?

Update-time looks for these files, each with its own globs and in its own folder, searching recursively where the table says so:

| Files | Globs | Folder | Recursive |
| :---- | :---- | :----- | :-------: |
| Dockerfiles | `Dockerfile`, `*.Dockerfile`, `Dockerfile.*`, `.*.Dockerfile`, `Containerfile`, `*.Containerfile`, `Containerfile.*`, `.*.Containerfile`, `.devcontainer/Dockerfile`, `.devcontainer/*/Dockerfile` | the scan root | ✅ |
| CircleCI configs | `*.yml`, `*.yaml` | `.circleci/` | ✅ |
| .gitlab-ci.yml | `.gitlab-ci.yml` | the scan root |  |
| Docker Compose files | `docker-compose*.yml` | the scan root | ✅ |
| Helm charts | `*.yml`, `*.yaml` | `helm/` | ✅ |
| devcontainer configs | `.devcontainer.json`, `.devcontainer/devcontainer.json`, `.devcontainer/*/devcontainer.json` | the scan root | ✅ |

#### What dependencies are updated?

| Files | Dependencies |
| :---- | :-----------  |
| Dockerfiles | Base images (`FROM` references) |
| CircleCI configs | Docker images (machine-executor images are left unchanged) |
| .gitlab-ci.yml | Docker images (`image:` references) |
| Docker Compose files | Service images (`image:` references; an image the file builds is left unchanged) |
| Helm charts | Container images (`image:` references) |
| devcontainer configs | The base image and each feature |

A Dockerfile's `FROM` can name its image or its tag through build arguments, as `FROM $IMAGE_NAME:$IMAGE_VERSION-$IMAGE_EDITION` does. Update-time substitutes the defaults that the `ARG` lines above the first `FROM` declare, as Docker does, and updates the reference that gives.

Update-time leaves a `FROM` alone where it cannot tell which line the new version goes on, such as where a build argument does not have a default. It leaves every other reference through a variable or a template alone as well, such as `redis:7.2-${VARIANT}` or `{{ .Values.tag }}`.

Update-time leaves a reference alone as well where the registry does not serve the image's repository. That happens for an image the project builds itself, a mistyped image name, and a private image Update-time cannot authenticate to.

#### What versions are updated?

When updating an image tag, Update-time keeps the non-numeric parts of the tag and only advances its version numbers. A tag such as `python:3.14.6-alpine3.23` has three parts: the label prefix `python`, the main version `3.14.6`, and the suffix `alpine3.23`. Update-time preserves the label prefix and the suffix's label, so it never replaces a variant: `python` never becomes `pypy`, and `alpine` never becomes `debian`. It upgrades both the main version and a version embedded in the suffix, independently or together, for example `3.14.6-alpine3.23` → `3.15.0-alpine3.24`. A suffix without an embedded version (`bookworm-slim`, `windows`) is never updated, since it carries no version to advance. Update-time never downgrades one axis to adopt a newer value on the other.

A main version can end in a build number after an underscore, as Eclipse Temurin's `26.0.2_10-jre` does. Update-time reads that tag as version 26.0.2 with build 10, so it moves both `26.0.2_9-jre` and `25-jre` to `26.0.2_10-jre`.

A floating tag such as `latest` or `trixie`, or a reference without a tag, is pinned rather than updated (see [Floating image tags](#floating-image-tags)).

Update-time writes a new version where the Dockerfile writes the old one. That is the `ARG` line whose default holds it, quotes kept, or the `FROM` line itself. So `ARG IMAGE_VERSION=2026.3.1` becomes `ARG IMAGE_VERSION=2026.4.1`, and `FROM $IMAGE_NAME:$IMAGE_VERSION-$IMAGE_EDITION` stays as it is.

A dated snapshot, such as `debian:bookworm-20260803` or Alpine's `20260805`, names the day its image was built. Update-time updates a snapshot to the newest snapshot under its labels. So `trixie-20260803-slim` moves to `trixie-20261005-slim` rather than to a snapshot without the `slim` label. A reference on a release keeps following releases, and a reference on a snapshot keeps following snapshots.

#### Pinning

Update-time appends the `@sha256:digest` of the tag the reference lands on to an image referenced by tag only, so the image is reproducible. Update-time takes the image's registry from the reference, so it resolves images on Docker Hub and on other OCI registries (`ghcr.io`, `mcr.microsoft.com`, …) alike.

Update-time does not add a digest to a `FROM` that names build arguments. A build can override such a reference with `--build-arg`. Docker pulls a reference that carries a digest by that digest and ignores its tag, so a digest would overrule the override. A floating default, such as `ARG VERSION=latest`, is pinned to the version it serves alone.

##### Floating image tags

A floating image tag does not pin a version: what the project pulls is whatever the registry serves under that tag at that moment. Update-time replaces the tag with the version and digest the tag serves at the time of the run.

A reference without a tag floats the same way: `FROM python` and `image: redis` ask for whatever their registry serves under `latest`. Update-time pins such a reference to the version and digest that `latest` resolves to, writing the tag after the image's name, so `FROM python` becomes `FROM python:3.14.7@sha256:4fad23465a06cc5149a541fbec6f87e234a64dc0550f6bfdd2d290d8f03240df`.

Registries may name one image under several tags, so a floating tag shares its digest with the version tags naming the same image. For example, `python:latest` names the same image as `python:3.14.7`, `python:3.14`, and `python:3`. Update-time picks the most precise version tag that keeps the floating tag's own labels, and drops a label naming a channel, such as `latest` or `lts`. So `node:trixie` lands on `26.7.0-trixie`, `node:lts-alpine` on `24.19.0-alpine3.24`, and `node:latest` on `26.7.0`.

A [bound](#bounding-an-update) does not prevent pinning, so `allow[update<3.13]` on `python:latest` still pins to `3.14.7`, the version that tag serves. From the next run on, the reference is a version pin like any other, and Update-time updates, bounds, and checks it as one.

> [!IMPORTANT]
> Once pinned, a reference no longer follows a channel. Later runs move `node:lts` pinned to `24.19.0` to whatever version is newest, LTS or not. To keep the channel, mark the reference `# update-time: allow[floating-pin]` (see [Keeping a pin floating](#keeping-a-pin-floating)). To keep the pin under 25, set a level or add a bound: `set[max-update-level=minor]` or `allow[update<25]` holds it there (see [Setting an update level](#setting-an-update-level) and [Bounding an update](#bounding-an-update)).

Update-time leaves a floating tag as it is where it does not find a version tag serving the same image, or cannot read the digest the tag serves.

#### Cooldown

Update-time adopts a newer tag, or a re-pushed digest, only when it is older than the cooldown, provided Docker Hub hosts the image. Other registries (`ghcr.io`, `mcr.microsoft.com`, …) do not expose a publication date, so Update-time updates images there, and adopts a re-pushed digest, without a cooldown.

#### Stale dependencies

Staleness is measured against the image's newest release, on Docker Hub only.

Update-time does not check a reference for staleness where the registry does not serve its repository.

#### Yanked dependencies

An OCI registry does not record a yank, so Update-time does not check an image for one.

#### Vulnerable dependencies

Update-time does not check an image, because OSV has no ecosystem for container images. Reporting the vulnerabilities of the packages inside an image is what an image scanner is for.

#### Archived dependencies

Update-time checks an image on Docker Hub against the status Docker Hub publishes for the image's repository. Archival is a fact about the repository rather than about one of its tags, so Update-time reads the status whatever tag the reference names. Docker Hub does not publish a reason beside the status, so the warning does not give one. Update-time does not check an image on another registry.

#### Markers

In a Dockerfile the marker goes on the line above the `FROM`. In the YAML formats — CircleCI, GitLab CI, Docker Compose, and Helm — it can go inline on the image's own line. In a `devcontainer.json` it goes in a `//` comment.

### jsDelivr npm URLs

#### What files are updated?

Update-time looks for Sphinx configuration files (`conf.py`) under the `docs/` folder, recursively.

#### What dependencies are updated?

The jsDelivr npm URLs and their accompanying Subresource Integrity (`integrity`) hash. For example: `https://cdn.jsdelivr.net/npm/clipboard@2.0.11/dist/clipboard.min.js`.

#### What versions are updated?

Update-time updates the npm package version embedded in the URL to the latest version on the npm registry. It updates the SRI hash in step, so the two stay consistent.

#### Pinning

A URL whose attribute dictionary declares no `integrity` entry gains one, so the browser verifies the script the CDN serves before running it.

A URL declared as a bare string, without an attribute dictionary, has nowhere to hold an integrity hash, so it stays without one. Declare the URL as a `(url, {"integrity": …})` tuple to have it pinned.

#### Cooldown

Update-time adopts a newer version only when it is older than the cooldown, measured against its publication date on the npm registry.

#### Stale dependencies

Update-time checks the URL's package against its newest release on the npm registry.

#### Yanked dependencies

Update-time checks the version in the URL against the npm registry's deprecations.

#### Vulnerable dependencies

Update-time checks the version in the URL against OSV's npm advisories.

#### Archived dependencies

Update-time does not check a jsDelivr URL, since the npm registry does not publish an archival signal.

#### Markers

A jsDelivr URL takes a marker in a `#` comment, on its own line or on the line above, in `conf.py`.

## 📮 Point of contact

Point of contact for this repository is [Frank Niessink](https://github.com/fniessink).
