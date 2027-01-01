# npm, pnpm, yarn, and bun dependencies

## What files are updated?

Update-time looks for `package.json`, `pnpm-workspace.yaml`, and `.yarnrc.yml` files recursively from the starting path. The accompanying lock file is updated as well: `package-lock.json` or `npm-shrinkwrap.json` for npm, `pnpm-lock.yaml` for pnpm, `yarn.lock` for yarn, and `bun.lock` for bun. Update-time finds the package manager in the nearest directory, from the `package.json`'s own upwards, whose `packageManager` field, lock files, or `pnpm-workspace.yaml` name one.

Update-time runs the package manager for the root of a workspace, and for a `package.json` outside a workspace that declares dependencies.

The package manager would write a lock file where the project does not have one, so Update-time does not run it there. Run `npm install`, `pnpm install`, `yarn install`, or `bun install` once to have Update-time update the project (see [Package managers](updating.md#package-managers)).

A workspace can name the versions of its dependencies once, in a catalog at its root. bun keeps its catalogs in the root's `package.json`: the unnamed catalog under `workspaces.catalog` and a named one under `workspaces.catalogs.<name>`, or else at the top level, as `catalog` and `catalogs`. pnpm keeps them in `pnpm-workspace.yaml`, under `catalog` and `catalogs.<name>`, and yarn keeps them in `.yarnrc.yml`, under the same keys.

## What dependencies are updated?

Update-time has the package manager that manages the `package.json` update every dependency of the `package.json` and of the members of its workspace, dev dependencies included.

pnpm, yarn, and bun update the entries of a workspace's catalogs as well. A member of a workspace declares a dependency as `catalog:` to take its version from the unnamed catalog, and as `catalog:<name>` to take it from a named one. npm has no catalogs.

An alias, such as `"baz": "npm:react-is@^18.0.0"`, stands for the package it names. Update-time reports a new version of `react-is` at the line declaring `baz`, and checks the alias as `react-is`.

## What versions are updated?

Because Update-time delegates updating Node dependencies to a package manager, that package manager also chooses the version. npm, pnpm, yarn, and bun update a dependency to the newest version that satisfies the range declared in the `package.json`, or in the catalog that a `catalog:` dependency takes its version from. So a dependency declared as `"react": "^17.0.0"` receives `17.x` updates, but never moves to `18`, and one pinned to an exact version stays where it is. Update-time reports a new version for each dependency whose version in the lock file moved up.

npm, pnpm, and bun also write the version they resolve into the declared range, whether or not the version in the lock file moved. yarn leaves the range as it is. bun rewrites a `^` or a `~` range alone, and leaves a range such as `>=1.0.0` or `1.x` as written.

pnpm and bun rewrite the range of a catalog entry as they rewrite the range of a `package.json`.

npm, pnpm, yarn, and bun move the dependencies of a workspace's members along with those of its root. So Update-time runs them for the root alone, and reports each member's new versions at the member's `package.json`.

See the documentation of [npm update](https://docs.npmjs.com/cli/v12/commands/npm-update), [pnpm update](https://pnpm.io/cli/update), [yarn up](https://yarnpkg.com/cli/up), and [bun update](https://bun.sh/docs/cli/update) for the finer points of how each manager resolves versions.

## Pinning

Update-time does not add a hash pin to an npm, pnpm, yarn, or bun dependency. The integrity hash of each resolved package lives in the lock file, which the managers maintain themselves and Update-time updates by running them.

## Cooldown

Update-time passes the cooldown to each package manager as the table says. The package manager measures it against the release's age on the npm registry. The last column names the settings where Update-time looks for a cooldown of your own (see [Cooldown](updating.md#cooldown)):

| Package manager | Passed as | Your setting |
| :-------------- | :-------- | :----------- |
| npm | the `min-release-age` option | `min-release-age` or `before` in npm's config, such as the project's `.npmrc` or the environment |
| pnpm | the `minimumReleaseAge` and `trustLockfile` settings, as `--config` options | `minimumReleaseAge` in `pnpm-workspace.yaml` |
| yarn | the `npmMinimalAgeGate` setting, in the `YARN_NPM_MINIMAL_AGE_GATE` environment variable | `npmMinimalAgeGate` in a `.yarnrc.yml` of the project or of your home directory, or in the environment |
| bun | the `--minimum-release-age` option | `minimumReleaseAge` under `[install]` in the `bunfig.toml` of the workspace root, or in your global `.bunfig.toml` |

### A lock file with a version younger than the cooldown

npm and pnpm move a version in the lock file that is younger than the cooldown back to an older one. The update fails where a range admits only young versions. An example is the `^1.13.9` that `pnpm add` writes when 1.13.9 is a day old. Lower the `--cooldown` to have the update succeed, or wait until the version is old enough.

By default, pnpm refuses to update a lock file that holds a young version. So Update-time passes pnpm the [`trustLockfile`](https://pnpm.io/settings/dependency-resolution#trustlockfile) setting along with the cooldown. pnpm then does not check the existing lock file against `trustPolicy` and `blockExoticSubdeps` either.

Where your own settings hold the cooldown, Update-time does not pass `trustLockfile`, so pnpm still refuses. Set `trustLockfile: true` in `pnpm-workspace.yaml` to have pnpm move the version back.

### Pinning a version younger than the cooldown

An exact pin can name a version younger than the cooldown, such as one you just added. The package manager then keeps the pin on its version, and updates the other dependencies. npm may also pick a young version of the pinned package where another dependency needs a range of it.

The update fails in these cases:

- With npm and pnpm, where the pinned version needs a version of another package that is also younger than the cooldown.
- With npm and pnpm, where `overrides` names a version younger than the cooldown.
- With npm, where the workspace declares the pinned package with a range as well, other than in `peerDependencies`.
- With yarn and bun, where the lock file does not hold the pin yet. Run `yarn install` or `bun install` first.

Lower the `--cooldown` to have the update succeed. Where your own settings hold the cooldown, exempt the package there.

## Stale dependencies

Update-time checks each dependency and each entry of a catalog against its newest release on the npm registry, and reports the stale ones. It checks a `catalog:` dependency at the catalog's entry. It skips a dependency that doesn't resolve to a registry release: one given as a git, file, link, workspace, or GitHub-shorthand reference, and one the lock file links to a member of the workspace.

## Yanked dependencies

Update-time checks each dependency and each catalog entry at the version it resolves to, against the npm registry's deprecation of that version. That is the version an exact pin names, such as `"left-pad": "1.3.0"` or `"left-pad": "=1.3.0"`, or else the version the lock file records. A catalog entry resolves to the versions that the projects taking their version from it lock. Update-time skips a dependency the lock file links to a member of the workspace.

## Vulnerable dependencies

Update-time checks each dependency and each catalog entry at the version it resolves to, as for a yank, against OSV's npm advisories.

## Archived dependencies

The npm registry does not publish an archival signal of its own. So Update-time looks up the repository of each dependency and each catalog entry on GitHub, and warns when GitHub reports that repository as archived.

Update-time finds the repository in the package's metadata on the npm registry. Where the metadata does not name a repository on GitHub, Update-time does not check archival. Where it names the repository of npm's placeholder for malicious packages, Update-time warns about a [quarantined](warnings.md#quarantined-dependencies) dependency.

## Markers

A dependency's marker goes in the `package.json`'s `update-time` field (see [Where to put a marker](markers.md#where-to-put-a-marker)). The marker sits under the section that declares the dependency, so it steers that one entry. A name that `dependencies` and `devDependencies` both declare takes a marker per section:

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

A marker steers the checks rather than the update, since npm, pnpm, yarn, and bun move a dependency within the range its `package.json` or its catalog declares. Declare an upper bound or an exact version to opt a dependency out of updates. The `stale` scope applies to every dependency that resolves to a registry release. The `archived` scope applies to such a dependency where the npm registry names its repository on GitHub. The `yanked` and `vulnerable` scopes apply to a dependency pinned to an exact version or recorded in the lock file. Update-time reports every other scope as [redundant](markers.md#redundant-markers).

Update-time reports every scope as redundant on a dependency that does not resolve to a registry release, such as a git URL or a dependency the lock file links to a member of the workspace.

A marker naming a dependency that its section does not declare decides nothing, and Update-time reports it as redundant.

A `catalog:` dependency takes its version from the catalog, and Update-time checks that version at the catalog's entry. So it reports every warning scope as redundant on the dependency itself. Where Update-time does not find the entry, it does not check the version.
