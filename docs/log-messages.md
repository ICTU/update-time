# Log messages

Update-time ends each message it logs in the message's name, such as `(new-version)`. Where the message runs over several lines, the name ends its first line. In a terminal, the name links to the message's entry below. Each entry shows a sample of the message and says what it means.

## DEBUG

### build-arguments-substituted

```console
DEBUG Reference python:$PY in Dockerfile:2 is python:3.14 with its build arguments substituted; it does not get a digest, since a digest would overrule a --build-arg (build-arguments-substituted)
```

A Dockerfile `FROM` names build arguments, so Update-time substituted the defaults the `ARG` lines declare. It does not add a digest, since a digest would overrule a `--build-arg`. See [Docker images › What dependencies are updated?](../README.md#what-dependencies-are-updated-5) and [Docker images › Pinning](../README.md#pinning-5).

### command-line-arguments

```console
DEBUG Command-line arguments: --cooldown 14 --log-level DEBUG (command-line-arguments)
```

The arguments Update-time was started with, quoted as a shell reads them.

### command-run

```console
DEBUG Running YARN_NPM_MINIMAL_AGE_GATE=10080 yarn up -R --mode=update-lockfile left-pad in . (command-run)
```

Update-time runs a command, such as a package manager's update, in the directory the line names. The line names the variables Update-time adds to the command's environment.

### compiled-file-skipped

```console
DEBUG Leaving docs/requirements.txt as it is: the scan leaves out its source vendor/requirements.in (compiled-file-skipped)
```

Update-time leaves a compiled or hash-pinned requirements file as it is, and the line says why:

- The file does not name a source, so Update-time does not have a source to update.
- The scan leaves out a source of the file, so Update-time leaves that source as it is too.
- The source is a `pyproject.toml` that uv manages, and the scan leaves out the root of its uv workspace. uv locks a workspace as a whole.

### cooldown-already-set

```console
DEBUG Not applying the cooldown of 7 days to package.json: bun minimumReleaseAge sets one (cooldown-already-set)
```

A package manager's own settings already set a cooldown for a file, or the header of a compiled requirements file records a cooldown that Update-time does not manage. So Update-time does not hand the package manager its `--cooldown`. The line names the setting. See [Cooldown](../README.md#-cooldown) and [Python dependencies › Cooldown](../README.md#cooldown).

### credentials

```console
DEBUG Credentials: GITHUB_TOKEN set, DOCKER_HUB_USERNAME set, DOCKER_HUB_TOKEN not set (credentials)
```

Which of the environment variables that raise rate limits are set. The line does not show their values. See [Increasing rate limits](../README.md#increasing-rate-limits).

### file-checked

```console
DEBUG Checking if there are updates for docs/requirements.txt (file-checked)
```

Update-time checks a file it found for dependencies to update.

### floating-pin-kept

```console
DEBUG Keeping the floating tag python:latest in Dockerfile:2: it resolves to 3.14.7@sha256:… (update-time: allow[floating-pin]) (floating-pin-kept)
```

A reference's `allow[floating-pin]` keeps a floating pin as it is: a floating image tag, a branch, or a tag such as `stable-2024`. The line names what Update-time would pin the reference to without the marker. See [Keeping a pin floating](../README.md#keeping-a-pin-floating).

### github-rate-limit-headers-unreadable

```console
DEBUG Could not read GitHub's rate-limit headers: 'X-RateLimit-Reset' (github-rate-limit-headers-unreadable)
```

GitHub says its rate limit is used up, but its headers do not say what the limit is or when it resets, so Update-time cannot report the used-up limit.

### manager-not-run

```console
DEBUG Not running uv for pyproject.toml: it does not declare dependencies for uv to resolve (manager-not-run)
```

Update-time does not run a package manager for a file, and the line says why. It still checks the file's dependencies. The causes:

- The file does not declare dependencies for the package manager to install or resolve.
- The project does not have a lock file, and the package manager would write one. Run the package manager's install once, or `poetry lock` or `pdm lock` for a project Poetry or PDM manages, to have Update-time update the project.
- A `pyproject.toml` has neither a `[tool.uv]` table besides `[tool.uv.build-backend]` nor a `uv.lock` beside its workspace root. Run `uv lock` once to have Update-time update the project.
- The `[tool.uv]` table of the workspace root sets `managed = false`.
- The workspace root of the project lies outside the scan root, and the package manager would write its lock there.
- The file is a member of a workspace, and the warning about the workspace root says why.
- The file is a member of a workspace, and the package manager's run for the workspace root updates it. See [npm, pnpm, yarn, and bun dependencies › What versions are updated?](../README.md#what-versions-are-updated-1).
- Maven cannot read the reactor the pom is part of. The error about the reactor says why.

See [Python dependencies › What files are updated?](../README.md#what-files-are-updated), [npm, pnpm, yarn, and bun dependencies › What files are updated?](../README.md#what-files-are-updated-1), and [Maven dependencies › What files are updated?](../README.md#what-files-are-updated-2).

### marker-recognised

```console
DEBUG Recognised update-time marker ignore[yanked] for humanize in docs/requirements.txt:12 (marker-recognised)
```

Update-time read a reference's marker. Where no `invalid-marker-item` warning sits beside it, it also understood the marker. See [Confirming a marker was understood](../README.md#confirming-a-marker-was-understood).

### network-settings

```console
DEBUG Network settings: proxies https=http://proxy.example.com:3128, except for localhost; the default CA bundle (network-settings)
```

The proxies, the hosts they skip, and the CA bundle that Update-time connects with.

### new-version-not-reported

```console
DEBUG Not reporting a new version for com.google.guava:guava in pom.xml:12: Maven moved the property guava.version to 33.5.0-jre for the other artefacts naming it, and Maven Central does not serve this artefact (new-version-not-reported)
```

Maven moved a property that several artefacts name. Maven Central does not serve this artefact, so Update-time reports the new version for the other artefacts alone.

### path-excluded

```console
DEBUG Excluding vendor from the scan (--exclude-path) (path-excluded)
```

`--exclude-path` excludes a directory from the scan. See [What is updated](../README.md#-what-is-updated).

### plugin-release-skipped

```console
DEBUG Maven did not update org.apache.maven.plugins:maven-compiler-plugin in pom.xml to 3.16.0: it requires Maven 3.6.3, but the project requires Maven 3.2.5 (plugin-release-skipped)
```

Maven skipped a release of a plugin, and the line quotes Maven's reason. Either the release needs a newer Maven than the project's minimum, or Maven could not read the release's pom to check that. See [Maven dependencies › What versions are updated?](../README.md#what-versions-are-updated-2).

### reference-left-as-is

```console
DEBUG Reference acme/api:dev in docker-compose.yml:7 was left as it is: no tag naming a version serves the same image (reference-left-as-is)
```

Update-time leaves a reference as it is, and the line says why. The reasons:

- Update-time does not ask a registry about the reference's image, for example because the Compose file builds the image. See [Docker images › What dependencies are updated?](../README.md#what-dependencies-are-updated-5).
- The registry does not serve the repository of the reference's image. That happens for an image the project builds itself, a mistyped image name, and a private image. See [Docker images › What dependencies are updated?](../README.md#what-dependencies-are-updated-5).
- The repository of a GitHub Action or pre-commit hook does not tag a release to update to. See [GitHub Actions and pre-commit hooks › What versions are updated?](../README.md#what-versions-are-updated-3).
- A GitHub Action or pre-commit hook names a full commit SHA without a comment, and that commit does not carry a version tag. Update-time reads only the first page of the repository's tags. Where that page is full, the line says that no version tag on that page points at the commit, since one may lie on a later page. See [GitHub Actions and pre-commit hooks › Pinning](../README.md#pinning-3).
- A GitHub Action names a workflow or action of the scanned repository. See [GitHub Actions and pre-commit hooks › What dependencies are updated?](../README.md#what-dependencies-are-updated-3).
- Update-time cannot pin a floating image tag, for example where it does not find a tag naming a version that serves the same image. See [Floating image tags](../README.md#floating-image-tags).
- A GitHub Action or pre-commit hook pins a full commit SHA with a one-word comment, and the repository has no branch or tag of that name. See [GitHub Actions and pre-commit hooks › Pinning](../README.md#pinning-3).

### run-started

```console
DEBUG Running Update-time v0.0.61 on macOS-26.1-arm64 with Python 3.14.2 (run-started)
```

The version of Update-time, and the operating system and Python version it runs on.

### tool-version

```console
DEBUG Version of yarn in .: 4.18.1 (tool-version)
```

The version that an executable, such as yarn, reports in a directory.

### url-not-served

```console
DEBUG Could not fetch the changelog at https://example.com/CHANGELOG.md: HTTP 404 Not Found (url-not-served)
```

A source answers a URL with an HTTP error that is not yours to fix, so Update-time logs the error at `DEBUG` rather than warn about it. The line names what Update-time looked for at the URL:

- A changelog that a project publishes the URL of. Update-time looks for the changes elsewhere, such as in the project's GitHub releases.
- The version listing of an artefact. Maven Central does not serve one for an artefact a project resolves from a mirror or a private repository. So the cooldown holds nothing back for the artefact, and Update-time does not check it for staleness. See [Maven dependencies › Cooldown](../README.md#cooldown-2).
- The GitHub repository of a dependency. GitHub does not serve one that is private or was deleted, so Update-time does not check the dependency for archival. See [Archived dependencies](../README.md#️-archived-dependencies).

### versions-held-back

```console
DEBUG Holding back version 4.38.3 of github/codeql-action/init in .github/workflows/ci.yml:5: published 2026-10-08 13:01 UTC, within the cooldown of 7 days until 2026-10-15 13:01 UTC (versions-held-back)
```

Update-time holds back versions of a reference, and the line says what holds them back:

- The cooldown holds back a newer version that was published too recently. Update-time logs this where it applies the cooldown itself, except for Maven dependencies. The line names the date the cooldown ends for it. Where a reference's `set[cooldown=…]` set the cooldown, the line names that directive. See [Cooldown](../README.md#-cooldown) and [Setting a cooldown period](../README.md#setting-a-cooldown-period).
- An `ignore[update]` holds back every version of a reference. On a pom, a bound, a level, or `--max-update-level` holds back versions as well, and the line writes them as a Maven range. A bound naming a version other than a release, such as `34.1rc1`, holds back every version there. The line names the directives, the option, or both. See [Holding a reference back](../README.md#holding-a-reference-back), [Seeing what a marker did](../README.md#seeing-what-a-marker-did), and [Maven dependencies › Markers](../README.md#markers-2).
- The project's `requires-python` holds a `.python-version` entry back from the Python versions it excludes, and its Node engine range holds an `.nvmrc` back from the Node versions it excludes. See [Node engine version, Node version, and Python version › What versions are updated?](../README.md#what-versions-are-updated-4).

### versions-plugin-setting-wins

```console
DEBUG The versions plugin's rulesUri, set on line 12 of org.example:parent:1.0, wins over Update-time for pom.xml, so Maven may adopt versions of another variant, versions inside the cooldown, and versions a marker holds back (versions-plugin-setting-wins)
```

A setting of the versions plugin's configuration, such as a `rulesUri`, wins over what Update-time tells the plugin. The line says what Maven does or may do as a result. Where Update-time can tell which pom sets the setting, the line names that pom and the line. See [Maven dependencies › What dependencies are updated?](../README.md#what-dependencies-are-updated-2) and [What versions are updated?](../README.md#what-versions-are-updated-2).

### warning-ignored

```console
DEBUG Ignoring the yank warning for humanize in docs/requirements.txt:12 (update-time: ignore[yanked]) (warning-ignored)
```

A marker or an option silenced a warning, and the line names the warning and what silenced it:

- An `ignore[yanked]` silences the warning that the version was yanked, and an `ignore[archived]` the warning that the dependency is archived.
- A `set[stale-after=…]` silences the staleness warning that the run's threshold gives.
- An `ignore[vulnerable=…]` or a `set[vulnerability-level=…]` silences the warning about an advisory, and so does `--ignore-vulnerability`. The line names the advisory.

See [Silencing a warning](../README.md#silencing-a-warning), [Setting a staleness threshold](../README.md#setting-a-staleness-threshold), [Silencing specific vulnerabilities](../README.md#silencing-specific-vulnerabilities), [Setting a risk level](../README.md#setting-a-risk-level), and [Vulnerable dependencies](../README.md#️-vulnerable-dependencies).

### workspaces-updated-together

```console
DEBUG Updating the uv workspaces of lib/pyproject.toml and app/pyproject.toml together: their projects source each other by path (workspaces-updated-together)
```

Projects source each other by path, so Update-time updates their uv workspaces together, and a pin they share moves to the same version. See [Python dependencies › What versions are updated?](../README.md#what-versions-are-updated).

## INFO

### bare-url-not-pinned

```console
INFO Cannot pin clipboard in docs/conf.py:4: the URL is declared as a bare string, so it has no attribute dictionary to hold an integrity hash (bare-url-not-pinned)
```

A Sphinx `conf.py` declares a jsDelivr URL as a bare string, which has nowhere to hold an integrity hash, so Update-time leaves the URL as it is. Declare the URL as a `(url, {"integrity": …})` tuple to have it pinned. See [jsDelivr npm URLs › Pinning](../README.md#pinning-6).

### compiled-file-left-as-is

```console
INFO Leaving docs/requirements.txt as it is: Update-time updates the pins in docs/requirements.in, but does not recompile it, as its header records another file as its output (compiled-file-left-as-is)
```

Update-time updated the pins in the sources of a compiled requirements file, but did not recompile the file itself. The line says why. Recompile the file yourself to bring its pins in line with its sources.

### cooldown-set

```console
INFO Set uv exclude-newer to '7 days' for docs/requirements.txt, and recorded in docs/requirements.in that Update-time manages it (cooldown-set)
```

Update-time set its cooldown for a file, and recorded that it manages that cooldown. The line names the file the cooldown applies to, and the file that records that Update-time manages it:

- For a `pyproject.toml`, Update-time wrote the cooldown into the `[tool.uv]` table of the workspace root, as an `exclude-newer` with a `managed by Update-time` comment. Remove the comment to take ownership of the setting.
- For an exact pin younger than the cooldown, Update-time wrote the date its version was published into the `[tool.uv.exclude-newer-package]` table of the workspace root, with the same comment. uv then finds that version, but nothing newer.
- For a compiled requirements file, Update-time passed the cooldown to the tool that recompiles the file. It also wrote a line at the top of the file's first source, saying that Update-time manages that cooldown. Remove that line to set the cooldown yourself.

See [Python dependencies › Cooldown](../README.md#cooldown).

### drift-adopted

```console
INFO Adopted tag drift for actions/checkout@4.1.1 in .github/workflows/ci.yml:17: re-pinned from … to … (update-time: allow[hash-drift]) (drift-adopted)
```

A reference's hash pin drifted. Either the image was re-pushed under its tag, so the tag now serves another digest. Or the tag, branch, or ref of a GitHub Action or pre-commit hook now points at another commit. The reference's `allow[hash-drift]` marker adopts the drift, so Update-time re-pinned the reference to the new digest or commit. The line names the kind of drift. See [Adopting hash drift](../README.md#adopting-hash-drift).

### new-version

```console
INFO New version available for internal-lib in pyproject.toml:2: 1.3.0 (new-version)
```

Update-time updated the reference to a newer version. Below the line, it shows what the dependency's changelog says changed in that version. Where it does not find a changelog, or showed the same changes earlier in the run, a note says so instead.

### package-cutoff-removed

```console
INFO Removed the uv exclude-newer-package for humanize from pyproject.toml (package-cutoff-removed)
```

Update-time removed a package's `exclude-newer-package` entry from the `pyproject.toml` of the workspace root. Update-time had written the entry because an exact pin was younger than the cooldown. That pin is older than the cooldown now, you removed the pin, or you set the cooldown yourself. See [Python dependencies › Cooldown](../README.md#cooldown).

### pin-with-environment-marker-left-as-is

```console
INFO Leaving humanize in pyproject.toml:3 as it is: Update-time does not update a pin with an environment marker (pin-with-environment-marker-left-as-is)
```

A `pyproject.toml` that uv, Poetry, or PDM manages, or a script's inline metadata, pins a dependency with an environment marker, such as `; python_version < "3.13"`. In Poetry's own tables, that is a pin with a `python`, `markers`, or `platform` key. Update-time does not update such a pin, so update it yourself. See [Python dependencies › What versions are updated?](../README.md#what-versions-are-updated).

### pinned

```console
INFO Pinned python in Dockerfile:1 to 3.14.7@sha256:… (pinned)
```

Update-time pinned the reference to the version it resolves to, and to its hash: an image digest, a commit SHA, or an integrity hash. Update-time pins a Dockerfile `FROM` that names build arguments to the version alone, since a digest would overrule a `--build-arg`. See [Pinning](../README.md#-pinning) and [Docker images › Pinning](../README.md#pinning-5).

### range-rewritten

```console
INFO npm rewrote the range of minimatch in dev/package.json:5 from ^3.1.2 to ^3.1.5; the version in the lock file is unchanged at 3.1.5 (range-rewritten)
```

The package manager wrote the version it resolves into the range the `package.json` or the catalog declares. The version in the lock file stayed the same, and the line names it. Where the lock file did not record a version of the dependency before the run, the line says so. See [npm, pnpm, yarn, and bun dependencies › What versions are updated?](../README.md#what-versions-are-updated-1).

### version-moved-back

```console
INFO uv moved humanize in docs/requirements.in:2 back from 4.16.0 to 4.11.0 (version-moved-back)
```

A lock file or a compiled requirements file held a version younger than the cooldown, and the package manager moved it back to an older version that the cooldown and the declared range admit. See [Cooldown](../README.md#-cooldown).

## WARNING

### advisory-unreadable

```console
WARNING Could not read the CVSS vector of advisory GHSA-1111-2222-3333 (unknown metric 'XX'), so its risk level is unknown (advisory-unreadable)
```

Update-time could not read a part of an advisory, and the line names the part and what follows:

- Update-time could not read the advisory's CVSS vector, so it reports the vulnerability at unknown severity, unless another advisory of the same vulnerability gives it a risk level. It warns about such a vulnerability at every `--vulnerability-level`. See [Vulnerable dependencies](../README.md#️-vulnerable-dependencies).
- A GitHub Actions advisory states affected versions Update-time cannot read, such as `unknown`. The vulnerability check passes over that part of the advisory, so it may miss a version the advisory names. See [GitHub Actions and pre-commit hooks › Vulnerable dependencies](../README.md#vulnerable-dependencies-3).

### archived-dependency

```console
WARNING Archived dependency aioredis in docs/requirements.txt:12: the project was archived (archived-dependency)
```

The dependency's source, or GitHub for the dependency's repository, declares it archived: its maintainer does not expect to publish another release. Update-time still updates it to its newest release. To keep using it without the warning, mark it `ignore[archived]`. See [Archived dependencies](../README.md#️-archived-dependencies).

### command-output-unreadable

```console
WARNING Could not read the output of npm list --json --depth=0 --include=dev --silent --package-lock-only (Expecting value: line 1 column 1 (char 0)) (command-output-unreadable)
```

Update-time could not read what a command printed, such as output that is not JSON. The line names the command and the error. Update-time goes on without the information it wanted from the output. For `npm list`, `pnpm list`, and `yarn info`, it does not report the versions the package manager moved. Where Update-time cannot read `yarn info` before an update, it does not run yarn's update. See [npm, pnpm, yarn, and bun dependencies › What versions are updated?](../README.md#what-versions-are-updated-1).

### command-stderr

```console
WARNING pnpm update -r wrote to stderr: (command-stderr)
 WARN  deprecated inflight@1.0.6
```

A command Update-time ran wrote to stderr. The lines below the message hold what it wrote. The command decides whether that is an error, a warning, or a notice.

### compiled-source-unusable

```console
WARNING Leaving docs/requirements.txt as it is: its source docs/dev.in does not exist (compiled-source-unusable)
```

A compiled requirements file names a source Update-time cannot use, so Update-time leaves the compiled file as it is. The line says why:

- The source does not exist.
- The source is itself compiled, which Update-time does not support. Update-time skips the compiled file and its other sources, and updates the compiled source as a compiled file of its own.

### declaration-not-found

```console
WARNING Could not find where package.json declares node, leaving it unchanged (declaration-not-found)
```

A `package.json` declares a Node engine, but Update-time does not find the line declaring it, so it leaves the engine as it is. A file declaring its `engines` section twice causes this. See [Node engine version, Node version, and Python version › What dependencies are updated?](../README.md#what-dependencies-are-updated-4).

### effective-pom-unreadable

```console
WARNING Could not read the effective pom of pom.xml, so the cooldown and the checks passed over any group or artifact the pom leaves to its parent, and the vulnerability check passed over any version the pom leaves to another pom or to Maven; perhaps a --quiet in the project's Maven config hid where Maven wrote it (effective-pom-unreadable)
```

Update-time could not read the effective pom Maven wrote for a pom, or the effective pom lacks the input locations Update-time reads. So the cooldown and the checks pass over a group or artefact the pom leaves to its parent. The vulnerability check also passes over a version the pom leaves to another pom or to Maven. The line names the likely cause.

### excluded-path-not-found

```console
WARNING Path vendor passed to --exclude-path does not exist (excluded-path-not-found)
```

A directory passed to `--exclude-path` does not exist, so it excludes nothing. The option matches a directory by its path relative to the scan root, so check that path. See [What is updated](../README.md#-what-is-updated).

### file-unreadable

```console
WARNING Could not read tool.py to find the inline script metadata it carries ('utf-8' codec can't decode byte 0xff in position 0: invalid start byte) (file-unreadable)
```

Update-time could not read a file, or the file does not parse as its format, such as YAML or TOML. Update-time goes on without what it looked for in the file. The line names the file, what Update-time looked for, and the error. What Update-time goes without depends on the file:

- For a `pyproject.toml` read for the dependencies it declares, Update-time skips the file.
- For a `pyproject.toml` read for its `requires-python`, Update-time updates the `.python-version` entry as if the project did not declare a `requires-python`.
- For a source of a compiled requirements file, Update-time leaves the compiled file as it is, and updates the other sources.
- For a compiled requirements file read back after its recompile, Update-time does not report the versions the recompile moved in it.
- For a `*.py` file, Update-time does not find the inline script metadata it may carry, and goes on with the other files.
- For a `package.json` with dependencies to update, Update-time skips the file.
- For a `package.json` whose `packageManager` field may name a package manager, Update-time does not know which one the field names. See [npm, pnpm, yarn, and bun dependencies › What files are updated?](../README.md#what-files-are-updated-1).
- For a `package.json` that may declare a Node engine, Update-time does not find the engine. It updates an `.nvmrc` below the `package.json` as if the project did not declare a Node engine.
- For a lock file read for the dependencies it links to members of the workspace, Update-time checks each dependency against the npm registry. See [npm, pnpm, yarn, and bun dependencies › Stale dependencies](../README.md#stale-dependencies-1).
- For a `bun.lock`, Update-time does not report the versions bun moved in it. See [npm, pnpm, yarn, and bun dependencies › What versions are updated?](../README.md#what-versions-are-updated-1).
- For a `bunfig.toml`, Update-time does not take the file to set a cooldown, and passes bun its own. See [npm, pnpm, yarn, and bun dependencies › Cooldown](../README.md#cooldown-1).
- For a `pnpm-workspace.yaml` or a `.yarnrc.yml`, Update-time does not check the entries of the catalogs in it. See [npm, pnpm, yarn, and bun dependencies › What files are updated?](../README.md#what-files-are-updated-1).
- For a `pom.xml`, Update-time skips the file, and does not run Maven over any pom of its reactor.
- For a file whose references Update-time updates itself, such as a Dockerfile, a workflow, or a `requirements.txt`, Update-time leaves the file as it is, and goes on with the other files.

### forced-outside-git-repository

```console
WARNING Running outside a git repository (/home/user/project) because --force was given; changes are made in place and cannot be reverted (forced-outside-git-repository)
```

`--force` made Update-time run outside a git repository, so there is no commit to revert its changes to. See [Workflow](../README.md#workflow).

### hash-drift

```console
WARNING Digest drift for python:3.14 in Dockerfile:1: pinned to sha256:… but the registry now serves sha256:…; the pin was left unchanged, verify the change is expected before updating the pin (hash-drift)
```

A reference's hash pin drifted. Either the image was re-pushed under its tag, so the tag now serves another digest. Or the tag, branch, or ref of a GitHub Action or pre-commit hook now points at another commit. The line opens with the kind of drift. Update-time leaves the pin as it is. Verify the change before you update the pin, or mark the reference `allow[hash-drift]` to adopt drift. See [Hash drift](../README.md#hash-drift).

### incompatible-runtime-version

```console
WARNING Incompatible Python version python in .python-version:1: version 3.13.2 falls outside the requires-python >=3.10,<3.12 of pyproject.toml:2, so uv refuses to run for the project (incompatible-runtime-version)
```

A `.python-version` entry names a version outside the project's `requires-python`, so uv refuses to run for the project. Or an `.nvmrc` names a version outside the project's Node engine range, so npm warns about the engine, and refuses to install under `engine-strict`. Update-time never moves an entry or an `.nvmrc` to a lower version, so correct the version or the range yourself. See [Node engine version, Node version, and Python version › What versions are updated?](../README.md#what-versions-are-updated-4).

### integrity-hash-mismatch

```console
WARNING Integrity hash mismatch for clipboard@2.0.11 in docs/conf.py:4: declares sha256-… but jsDelivr serves sha256-…; the hash was left unchanged, and since npm does not republish a version it is probably the declared hash that is wrong (integrity-hash-mismatch)
```

A jsDelivr URL declares another integrity hash than jsDelivr serves for its version. npm does not republish a version, so the declared hash is probably wrong. The browser refuses to load the file until the hash matches, so correct the declared hash yourself. See [Hash drift](../README.md#hash-drift).

### integrity-hash-not-resolved

```console
WARNING Could not resolve the integrity hash for clipboard 2.0.12 (dist/clipboard.min.js), leaving it unchanged (integrity-hash-not-resolved)
```

Update-time could not get the integrity hash of a newer version of the file a jsDelivr URL points at. A new version without its hash would fail the browser's check, so the URL stays on its version. See [jsDelivr npm URLs › What versions are updated?](../README.md#what-versions-are-updated-6).

### invalid-marker-item

```console
WARNING Invalid 'yankd' in the update-time marker for python in Dockerfile:2 (invalid-marker-item)
```

Update-time cannot read an item of a reference's marker, such as a mistyped scope. It drops that item and applies the others, so an item meant to hold the update back lets the update through. A `package.json`'s `update-time` field that it cannot read drops every directive the field carries. See [Invalid markers](../README.md#invalid-markers).

### invalid-response

```console
WARNING Could not read https://pypi.org/pypi/humanize/json: the response is not valid JSON (invalid-response)
```

A source answered a request with a body that Update-time cannot read, so Update-time goes on without the answer. The line names the reason:

- The body is not valid JSON, lacks a value, or holds a value of the wrong type.
- A container registry's tag listing links back to a page it already served. Update-time stops reading the listing, and goes on with the tags it read.
- Maven Central served a pom that is not valid XML. Update-time cannot read from it the GitHub repository of the dependency, so it does not check the dependency for archival. See [Maven dependencies › Archived dependencies](../README.md#archived-dependencies-2).

### manager-cannot-run

```console
WARNING Not running bun for package.json: it locks its dependencies in the binary bun.lockb, which Update-time cannot read; run bun install --save-text-lockfile to convert it to bun.lock (manager-cannot-run)
```

Update-time cannot run a package manager for a file until you fix what the line names. It still checks the file's dependencies, except in a `package.json` that a package manager Update-time does not support manages. The reasons:

- The project locks its dependencies in the binary `bun.lockb` bun wrote before version 1.2, which Update-time cannot read. Convert the lock with the command the line names.
- The files of a directory name more than one package manager, as a `pnpm-lock.yaml` beside a `bun.lockb` does. Set the `packageManager` field to the one to run.
- A `pyproject.toml`'s workspace names more than one package manager in the lock files beside its root, or else in the root's `[tool.*]` tables. A `uv.lock` beside a `poetry.lock` is an example. Remove the lock file or the table of the package manager the project no longer uses. See [Python dependencies › What files are updated?](../README.md#what-files-are-updated).
- The `packageManager` field of a `package.json` names a package manager Update-time does not support. Update-time skips such a `package.json`. The line names the ones Update-time supports.

### pinned-version-unreadable

```console
WARNING Could not read '4.15.0-final', the version docs/requirements.txt pins humanize to; not upgrading it (pinned-version-unreadable)
```

A compiled requirements file pins a package to a version that is not PEP 440. Update-time cannot judge a bound against it, so it does not upgrade the package when it recompiles the file.

### publication-date-unreadable

```console
WARNING Could not read the publication date 'yesterday' that Maven Central lists for com.google.guava:guava 33.5.0-jre, so the cooldown holds this version back (publication-date-unreadable)
```

Maven Central lists a publication date for a version that Update-time cannot read. Update-time cannot tell whether the version is older than the cooldown, so the cooldown holds it back. See [Maven dependencies › Cooldown](../README.md#cooldown-2).

### redundant-directive

```console
WARNING Redundant update-time directive ignore[yanked] for python in Dockerfile:2: this dependency's source does not record a yank (redundant-directive)
```

A directive in a reference's marker decides nothing for that reference, and the line says why. Remove the directive to silence this warning. The reasons include:

- Update-time does not check the reference for what the directive silences, such as an `ignore[yanked]` on a source that does not record a yank, or an `ignore[archived]` on a dependency whose repository on GitHub Update-time does not find.
- The version was not yanked, or the dependency is not archived, so an `ignore[yanked]` or an `ignore[archived]` finds nothing to silence. The directive may have outlived what it was written for.
- The version does not have a vulnerability that answers to the advisory an `ignore[vulnerable=…]` names. An update fixed the vulnerability, or the identifier is mistyped.
- Update-time does not update the reference, such as an image the file builds, or something else decides the update, such as the rules a pom's versions plugin configuration names. An `ignore[update]`, a bound, a level, and a `set[cooldown=…]` then decide nothing.
- A bound never has an effect at the reference's version, or blocks every update. Write `ignore[update]` where you mean to hold every update back. See [A bound or a level](../README.md#a-bound-or-a-level).
- The reference names a commit, a branch, or a floating tag rather than a version, so a bound or a level has nothing to narrow.
- The cooldown holds nothing back, since the package manager takes one cooldown per run, or the source does not report a publication date. uv takes the cooldown of a package it locks from its `exclude-newer-package` setting. See [Cooldown](../README.md#cooldown).
- An `allow[floating-pin]` sits on a reference that Update-time would not pin anyway, such as a range or a reference whose pin does not float.
- An `allow[hash-drift]` sits on a reference without a hash pin that can drift, or on a jsDelivr URL, whose drift Update-time never adopts.
- An `allow[floating-pin]` or an `allow[hash-drift]` sits beside an `ignore[update]`, which holds the update back.
- The directive asks for what Update-time does by default, as `ignore[hash-drift]`, `ignore[floating-pin]`, and a bare `allow[update]` do.

See [Redundant markers](../README.md#redundant-markers).

### request-failed

```console
WARNING Could not fetch https://pypi.org/pypi/humanize/json: HTTP 503 Service Unavailable (request-failed)
```

A request failed, so Update-time goes on without the answer. The line names the URL and why the request failed: the HTTP error the source answered with, a request that timed out, or an error that came before any answer, such as a failed connection.

### stale-dependency

```console
WARNING Stale dependency humanize in docs/requirements.txt:12: newest release 4.15.0 was published 512 days ago (> 365) (stale-dependency)
```

The dependency's newest release is older than the staleness threshold, which may mean the project was abandoned or superseded. Give the reference a threshold of its own with `set[stale-after=DAYS]`, or silence the warning with `set[stale-after=0]`. See [Stale dependencies](../README.md#️-stale-dependencies).

### tool-settings-unreadable

```console
WARNING Could not read from pip's settings whether they set uploaded-prior-to for docs/requirements.txt ([Errno 2] No such file or directory: 'pip'); applying the cooldown (tool-settings-unreadable)
```

A tool did not report its settings, so Update-time cannot tell whether they set a cooldown, and applies its own. For Poetry, the setting can also be the packages that Poetry exempts from the cooldown. The tool is npm, PDM, pip, pnpm, Poetry, uv, or yarn. The line gives the error the tool printed. For uv and yarn, the line can also say that the tool lists its settings in a form Update-time does not read. The tool on the path is then a version Update-time does not support.

### tool-version-unknown

```console
WARNING Could not determine the version of yarn in .: Usage Error: Parse error when loading .yarnrc.yml; please check it's proper Yaml (tool-version-unknown)
```

A tool did not report a version Update-time can read in a directory, such as a yarn whose `.yarnrc.yml` does not parse. The line gives the reason. Update-time still runs the tool. For a package manager, Update-time then runs it without checking that it reaches the version Update-time needs.

### uv-cooldown-not-set

```console
WARNING Could not set uv exclude-newer in pyproject.toml to apply the cooldown: its tool, or the uv in it, is not a table (uv-cooldown-not-set)
```

In a `pyproject.toml`, `tool` or `tool.uv` holds a value other than a table, so Update-time cannot write uv's `exclude-newer` there to apply the cooldown.

### version-range-ignored

```console
WARNING Ignoring the requires-python of pyproject.toml:2: it is not a version specifier (version-range-ignored)
```

A project's `requires-python` is not a version specifier, or its Node engine is not a range npm can read. So Update-time updates the `.python-version` entry or the `.nvmrc` as if the project did not declare that range.

### vulnerable-dependency

```console
WARNING Vulnerable dependency django in docs/requirements.txt:12: version 3.2.0 has a critical vulnerability, "SQL Injection in Django" (GHSA-2gwj-7jmv-h26r, https://osv.dev/GHSA-2gwj-7jmv-h26r) (vulnerable-dependency)
```

The run leaves the reference on a version that an advisory names as affected. The line names the risk level, what the advisory says, and where to read it. Update the dependency, or silence the advisory with `ignore[vulnerable=ID]` once you have assessed it. See [Vulnerable dependencies](../README.md#️-vulnerable-dependencies).

### yanked-dependency

```console
WARNING Yanked dependency humanize in docs/requirements.txt:12: version 4.15.0 was yanked ("accidentally broke Python 3.10 support") (yanked-dependency)
```

The maintainer withdrew the version the reference resolves to, or deprecated it on npm, and the run leaves the reference on it. The line quotes the maintainer's reason where they gave one. To live with the yank, mark the reference `ignore[yanked]`. See [Yanked dependencies](../README.md#-yanked-dependencies).

## ERROR

### command-failed

```console
ERROR yarn up -R --mode=update-lockfile left-pad failed: (command-failed)
➤ YN0000: · Yarn 4.18.1
➤ YN0000: ┌ Resolution step
➤ YN0001: │ RequestError: getaddrinfo ENOTFOUND registry.yarnpkg.com
➤ YN0000: └ Completed
➤ YN0000: · Failed with errors in 0s 75ms
```

A command Update-time ran exited with an error. The lines below the message hold what the command wrote, which says what went wrong.

### command-not-run

```console
ERROR Could not run pnpm update -r: is pnpm installed? (command-not-run)
```

The operating system could not run a command. Where the command's executable is not on the path, the line asks whether the tool is installed: install it, or put it on the path, and run Update-time again. Otherwise the line names the error the system reported, such as a missing permission or a missing directory.

### commit-not-fetched

```console
ERROR Could not fetch the commit of the release actions/checkout@v4.3.0 (HTTP 403 Forbidden, API rate limit exceeded), so a reference cannot be pinned to it: https://github.com/actions/checkout/releases/tag/v4.3.0 (commit-not-fetched)
```

Update-time could not learn from GitHub a commit it needs. The line names what Update-time tried, gives the reason, such as a used-up rate limit, and says what Update-time leaves undone:

- Update-time could not fetch the commit a release's tag points at, so it cannot pin the reference to that release. The line links the release.
- Update-time could not fetch the commit a branch, a tag such as `stable-2024`, or a short commit SHA points at, so it left the reference as it is. For a pinned branch, the reason can also be that the branch's newest commit older than the cooldown lies beyond the commits Update-time examines.
- Update-time could not ask GitHub whether a branch moved on from the commit the reference pins, so it left the pin as it is.

See [GitHub Actions and pre-commit hooks › Pinning](../README.md#pinning-3).

### cooldown-not-verified

```console
ERROR Could not determine from GitHub when actions/checkout v4.4.0 was committed (HTTP 403 Forbidden, API rate limit exceeded), so the cooldown can't be verified; actions/checkout stays on 4.3.0 rather than trying the versions in between (cooldown-not-verified)
```

A source did not say when something was published, so Update-time cannot check the cooldown. The line names the source and what it did not date:

- Docker Hub did not say when a newer image tag was pushed, or GitHub did not say when the commit of a newer version was made. The reference stays on its version rather than moving to a version in between.
- A reference's hash pin drifted. GitHub did not say when the commit was made that the tag or branch of a GitHub Action or pre-commit hook now points at, or Docker Hub did not say when the digest the image tag now serves was pushed. Update-time does not adopt the drift.

### dependencies-not-updated-together

```console
ERROR Could not update the dependencies in lib/pyproject.toml: they move together with app/pyproject.toml, which uv could not lock (dependencies-not-updated-together)
```

The project sources another project by path, or that project sources it, so uv locks them together. uv could not lock another of those projects, so Update-time left this project's pins and lock as they were. The error about that project says why uv could not lock it.

### file-not-removed

```console
ERROR Could not remove tool.py.lock, which the run created ([Errno 13] Permission denied: 'tool.py.lock') (file-not-removed)
```

Update-time could not remove a file the run created: a lock for a script or for a `pyproject.toml` without a `uv.lock`, or a `.pdm-python` that PDM wrote. The line names the error. Remove the file yourself.

### file-not-restored

```console
ERROR Could not give uv.lock back the text it held before the run ([Errno 13] Permission denied: 'uv.lock') (file-not-restored)
```

A write or an update failed, and Update-time could not give a file it wrote back the text the file held before the run. The line names the error. Revert the file yourself.

### file-not-written

```console
ERROR Could not write docs/requirements.txt ([Errno 28] No space left on device), so it keeps the pins it held before the recompile (file-not-written)
```

Update-time could not write a file, so the file keeps the text it held. The line names the error, such as a missing permission or a full disk. What else that means depends on the file:

- For a file whose references Update-time updates itself, such as a Dockerfile or a workflow, the new versions and pins logged for the file before this line did not land in it.
- For a `pyproject.toml` or a script, Update-time leaves the dependencies its package manager locks together with it as they were.
- For the source of a compiled requirements file, the source lacks the line saying that Update-time manages the cooldown. Later runs then leave the cooldown in the compiled file's header as it is, as they do for a cooldown you set. Add the line yourself to have Update-time manage the cooldown again. See [Python dependencies › Cooldown](../README.md#cooldown).

### github-rate-limit-used-up

```console
ERROR GitHub's API rate limit of 60 requests is used up until 2026-10-17 15:42 UTC; set GITHUB_TOKEN to raise it (github-rate-limit-used-up)
```

The run used up the rate limit GitHub gives a client, so Update-time does not ask GitHub anything until the time the line names. Where `GITHUB_TOKEN` is not set, the line advises setting it to raise the limit. See [Increasing rate limits](../README.md#increasing-rate-limits).

### lock-not-read

```console
ERROR Could not read uv.lock ([Errno 13] Permission denied: 'uv.lock'), so the dependencies it locks are not updated (lock-not-read)
```

Update-time could not read the lock of a workspace or a project, such as a `uv.lock`, a `poetry.lock`, or a `pdm.lock`, or the lock of a script, so it left the workspace, the project, or the script as it was. The line names the error. Update-time still checks the dependencies and reports the markers of the files the lock locks.

### manager-unavailable

```console
ERROR Not running yarn for web/package.json: the yarn that runs in web is version 1.22.22, and Update-time needs version 4.10 or later (manager-unavailable)
```

Update-time cannot use the package manager, so it does not run it for the file, and does not check the file's dependencies either. Where the package manager would recompile a requirements file, Update-time does not check the file's sources, except a source that is a requirements file of its own, such as `requirements/base.txt`. The line says why:

- The package manager is not on the path. Install it, and run Update-time again.
- The package manager that runs in the directory the line names is older than the version Update-time needs. Switch to the version the line names, or a later one, and run Update-time again.

See [Package managers](../README.md#package-managers).

### pom-changes-unknown

```console
ERROR Could not tell what changed in pom.xml: Update-time cannot read it after the update (it is not valid XML) (pom-changes-unknown)
```

Update-time cannot tell what Maven changed in a pom, so it reports nothing for the pom. Review the pom's diff. The line says why:

- Update-time could not read the pom after Maven updated it, and the line names the error. Where the pom is not valid XML, Maven rewrote it into XML that does not parse: revert the pom where Maven broke it.
- Maven rewrote the pom so that it declares more or fewer dependencies and plugins than before, so Update-time cannot pair the declarations up.

See [Maven dependencies › What files are updated?](../README.md#what-files-are-updated-2).

### reactor-unreadable

```console
ERROR Maven cannot read the reactor in . since Update-time updated dubbo-dependencies-bom/pom.xml, so Update-time does not run Maven over the 50 poms left in it; revert that pom and hold the update that broke the reactor back with a marker, or fix what Maven reports (reactor-unreadable)
```

Maven cannot read a reactor, so Update-time does not run Maven over the poms the line counts, but still checks them. The causes:

- Update-time's update of a pom broke the reactor. The line names that pom. Revert the pom and hold the update back with a marker, or fix what Maven reports. Where Maven found this in its run over the reactor's last pom, the line does not count the poms left.
- A pom does not parse. Fix the pom the line names.
- A pom cannot be read. The warning about that pom names the error.
- The project's poms break the reactor as the scan found them. Maven's own error says why.
- Maven read the reactor earlier in the run, and the latest run that read it changed none of its poms. The line does not name a cause then. Maven's own error says why it can no longer read the reactor.

See [Maven dependencies › What files are updated?](../README.md#what-files-are-updated-2).

### run-stopped

```console
ERROR SIGINT (Ctrl-C) stopped Update-time before it finished, so an update may be partly done; revert the changes and run Update-time again (run-stopped)
```

A signal, such as Ctrl-C, stopped the run, or the update of one dependency type, so an update may be partly done. Revert the changes and run Update-time again. See [Workflow](../README.md#workflow).

### tool-failed

```console
ERROR Could not recompile docs/requirements.txt: uv pip compile failed (tool-failed)
```

A tool ran for a file and failed. Where the tool printed an error, Update-time logs it above this line. npm can fail without printing anything. What Update-time leaves depends on the tool:

- Where npm, pnpm, yarn, or bun could not update a `package.json`, Update-time does not report a new version for it.
- Where uv, Poetry, or PDM could not lock a `pyproject.toml` or a script, Update-time left its pins and its lock as they were. This happens where a pinned version needs a version of another package that is younger than the cooldown, or where the package manager cannot reach a registry. See [Cooldown](../README.md#cooldown).
- Where uv or pip-compile could not recompile a requirements file, Update-time left the file as it was. A pin on a version younger than the cooldown makes pip-compile fail, and so does a pip before 26.1.

See [Package managers](../README.md#package-managers).
