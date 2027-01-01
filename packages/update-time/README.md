# Update-time - it's time to update your dependencies

[![PyPI](https://img.shields.io/pypi/v/update-time?logo=pypi&logoColor=white)](https://pypi.org/project/update-time/) [![Python versions](https://img.shields.io/pypi/pyversions/update-time?logo=python&logoColor=white)](https://pypi.org/project/update-time/) [![License](https://img.shields.io/pypi/l/update-time)](https://github.com/ICTU/tool-time/blob/main/LICENSE)

Keeping dependencies up-to-date is an important aspect of software maintenance. Update-time is a command line tool that scans your repository for [dependencies](https://update-time.readthedocs.io/en/latest/updating.html#what-is-updated) and updates them to their latest versions. Where possible, it [pins](https://update-time.readthedocs.io/en/latest/updating.html#pinning) references — no more `latest` — and adds hashes. To protect against supply chain attacks, it applies a [cooldown](https://update-time.readthedocs.io/en/latest/updating.html#cooldown) period. And it warns you about [stale dependencies](https://update-time.readthedocs.io/en/latest/warnings.html#stale-dependencies), [yanked versions](https://update-time.readthedocs.io/en/latest/warnings.html#yanked-dependencies), [vulnerable dependencies](https://update-time.readthedocs.io/en/latest/warnings.html#vulnerable-dependencies), [archived dependencies](https://update-time.readthedocs.io/en/latest/warnings.html#archived-dependencies), and [quarantined dependencies](https://update-time.readthedocs.io/en/latest/warnings.html#quarantined-dependencies).

Update-time rewrites the files in place and logs what it did:

![Update-time's color-coded log output](https://update-time.readthedocs.io/en/latest/_static/log-output.svg)

The [documentation](https://update-time.readthedocs.io/en/latest/) explains how to use Update-time, and what it does for each type of dependency.

## Getting started

Run Update-time without installing it using [uvx](https://docs.astral.sh/uv/):

```console
uvx update-time
```

Or install it as a [uv tool](https://docs.astral.sh/uv/concepts/tools/) so it's always available on your `PATH`:

```console
uv tool install update-time
update-time
```

The page on [getting started](https://update-time.readthedocs.io/en/latest/usage.html) lists the command-line options.

> [!WARNING]
> As long as Update-time is alpha (version `0.0.X`), its command-line options, log messages, and [markers](https://update-time.readthedocs.io/en/latest/markers.html) are subject to change without deprecation notice or migration support.

## Workflow

Create a branch, run `update-time` in the root of your repository, and review the log and the changes. Then open a pull request, and let CI confirm that nothing broke before you merge. See [Workflow](https://update-time.readthedocs.io/en/latest/usage.html#workflow) for the details.

## What is updated

Update-time updates these types of dependencies. The page of each type explains what Update-time does for it:

| Dependency type | Files | Source | Updated by |
| :-------------- | :---- | :----- | :--------- |
| [Python dependencies](https://update-time.readthedocs.io/en/latest/python-dependencies.html) | `pyproject.toml`, `requirements.txt` and the sources of a compiled one, and PEP 723 inline script metadata (`# /// script` blocks in `*.py` files) | [PyPI](https://pypi.org) | Update-time, uv, Poetry, PDM, or pip-compile |
| [npm, pnpm, yarn, and bun dependencies](https://update-time.readthedocs.io/en/latest/node-dependencies.html) | `package.json`, `pnpm-workspace.yaml`, `.yarnrc.yml`, and the lock files | [npm registry](https://registry.npmjs.org) | npm, pnpm, yarn, or bun, whichever manages the `package.json` |
| [Maven dependencies](https://update-time.readthedocs.io/en/latest/maven-dependencies.html) | `pom.xml` | the repositories the project's Maven build resolves from | Maven's [versions plugin](https://www.mojohaus.org/versions/versions-maven-plugin/) |
| [Node engine version](https://update-time.readthedocs.io/en/latest/node-and-python-versions.html) | `package.json` | the latest [Node](https://hub.docker.com/_/node) release on Docker Hub | Update-time |
| [Node version](https://update-time.readthedocs.io/en/latest/node-and-python-versions.html) | `.nvmrc` | the latest [Node](https://hub.docker.com/_/node) release on Docker Hub | Update-time |
| [Python version](https://update-time.readthedocs.io/en/latest/node-and-python-versions.html) | `.python-version` | the latest [Python](https://hub.docker.com/_/python) release on Docker Hub | Update-time |
| [Docker images](https://update-time.readthedocs.io/en/latest/docker-images.html) | Dockerfiles, CircleCI configs, `.gitlab-ci.yml`, Docker Compose files, Helm charts, and devcontainer configs | OCI registries ([Docker Hub](https://hub.docker.com), `ghcr.io`, `mcr.microsoft.com`, …) | Update-time |
| [GitHub Actions](https://update-time.readthedocs.io/en/latest/github-actions-and-pre-commit-hooks.html) | YAML files under `.github/` | [GitHub API](https://api.github.com) | Update-time |
| [Pre-commit hooks](https://update-time.readthedocs.io/en/latest/github-actions-and-pre-commit-hooks.html) | `.pre-commit-config.yaml` | [GitHub API](https://api.github.com) | Update-time |
| [jsDelivr npm URLs](https://update-time.readthedocs.io/en/latest/jsdelivr-npm-urls.html) | Sphinx config | [npm registry](https://registry.npmjs.org) | Update-time |

## Point of contact

Point of contact for this repository is [Frank Niessink](https://github.com/fniessink).
