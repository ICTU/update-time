# Node engine version, Node version, and Python version

This page covers the versions of the runtime a project runs on, rather than of a package it depends on. Update-time takes the new versions from Docker Hub.

## What files are updated?

For the Node engine version, Update-time looks for `package.json` files that specify a [Node engine](https://docs.npmjs.com/cli/v12/configuring-npm/package-json#engines).

For the Node version and the Python version, it looks for `.nvmrc` and `.python-version` files, recursively from the starting path.

## What dependencies are updated?

The Node engine version in the `package.json`: the `node` entry its `engines` section declares.

In an `.nvmrc` file, the Node version on a line of its own, such as `24`, `24.22`, or `v24.22.1`. Update-time keeps the `v` where the file writes one. It leaves an alias untouched, such as `lts/*`, `lts/iron`, `node`, or `system`.

In a `.python-version` file, each plain CPython version on a line of its own, such as `3.12` or `3.12.6`. Update-time leaves other entries untouched, such as `pypy3.10-7.3.12`, `3.13t`, or `system`.

Update-time leaves the `requires-python` of a `pyproject.toml` and of inline script metadata as it is.

## What versions are updated?

Update-time takes the new version from the latest [Node](https://hub.docker.com/_/node) or [Python](https://hub.docker.com/_/python) release on Docker Hub. An engine, an `.nvmrc` version, or a `.python-version` entry gains precision as it updates, like any other version pin (see [Version precision](updating.md#version-precision)).

Update-time updates the Node engine version only when it contains a specific version, for example `26.4`. It leaves a range or other non-numeric value untouched.

Update-time keeps an `.nvmrc` within the Node engine range of the nearest `package.json` at or above it. npm warns about a Node version outside that range, and refuses to install under `engine-strict`. So under `"engines": {"node": ">=20 <25"}`, the `.nvmrc` `24.22.1` moves to the newest 24 release at most. A [bound](markers.md#bounding-an-update) in the `.nvmrc`'s marker applies as well.

Update-time keeps a `.python-version` entry within the `requires-python` of its project, since uv refuses to run for a project whose entry falls outside it. So under `requires-python = ">=3.10,<3.12"`, the entry `3.10` moves to the newest `3.11` release at most. Where that project belongs to a uv workspace, uv checks the entry against the `requires-python` of every member the workspace includes, so Update-time keeps the entry within each of them. A [bound](markers.md#bounding-an-update) in the entry's marker applies as well.

Update-time never moves an `.nvmrc` or a `.python-version` entry to a lower version. So it warns about one that the run leaves outside the Node engine range or the `requires-python`.

## Pinning

Update-time adds a hash pin to none of them. Each names a version that covers every build published for it, rather than one artefact that could be hashed.

## Cooldown

Update-time honours the cooldown through the push date of the Node or Python image tag on Docker Hub.

## Stale dependencies

Update-time checks all three against the newest Node or Python release on Docker Hub.

## Yanked dependencies

Docker Hub does not record a yank, so Update-time checks none of them for one.

## Vulnerable dependencies

Update-time checks none of them. Each names a version of a runtime rather than a release of a package, which is not something OSV matches an advisory against.

## Archived dependencies

Update-time checks all three against the status Docker Hub publishes for the `library/node` and `library/python` repositories. Docker Hub does not publish a reason beside the status, so the warning does not give one.

## Markers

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

The Node engine version takes its marker in the `package.json`'s `update-time` field, under `engines` and `node`, like the engine itself (see [Where to put a marker](markers.md#where-to-put-a-marker)):

```json
{
  "engines": { "node": "22" },
  "update-time": { "engines": { "node": "allow[update<23]" } }
}
```

A marker on a base image steers that image alone. To keep the Node engine version, the Node version, or the Python version in step with a base image you hold back, give that version the same marker. Say a Dockerfile's `FROM node:24-alpine` carries `set[max-update-level=minor]`. The engine then stays on 24 only when its `update-time` field holds `set[max-update-level=minor]` as well.
