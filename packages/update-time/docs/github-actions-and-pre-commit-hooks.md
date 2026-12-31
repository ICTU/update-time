# GitHub Actions and pre-commit hooks

GitHub Actions and pre-commit hooks resolve their versions from the same source: a GitHub repository's releases and tags. So they behave the same way, except where the file format differs and in the vulnerability check.

## What files are updated?

For GitHub Actions, Update-time looks for `*.yml` and `*.yaml` files under the `.github/` folder, recursively. That covers both workflow files (`.github/workflows/*.yml`) and composite action definitions.

For pre-commit hooks, it looks for `.pre-commit-config.yaml` files, recursively from the starting path.

## What dependencies are updated?

In a workflow or action definition, the actions in the `uses:` references.

In a `.pre-commit-config.yaml`, the `rev:` of each hook repository hosted on GitHub.

A `uses:` or a `rev:` can also name a branch, such as `@main` or `rev: main`, a tag such as `stable-2024`, or a short commit SHA. Update-time pins such a reference rather than updating it.

Update-time leaves a `uses:` that names a workflow or action of the scanned repository as it is. In the repository `react/react`, that is a reference such as `uses: react/react/.github/workflows/shared.yml@main`. A workflow or action of the repository itself changes along with the workflows that call it, so Update-time does not pin it. Update-time does not ask GitHub or OSV about such a reference, so it gets none of the [warnings](warnings.md), and Update-time reports each directive of its marker as [redundant](markers.md#redundant-markers).

## What versions are updated?

Update-time moves a reference given as a version tag to the latest version. Such a tag is `@v4` or `@v4.1.1` for an action, and `v4.5.0` for a `rev:`. It also moves a reference already pinned to a commit SHA with a version comment, such as `@<sha> # v4.1.1` or `rev: <sha>  # frozen: v4.5.0`.

The latest version is the newest version that is neither a draft nor a pre-release, whether the repository published it as a GitHub release or only tagged it.

A repository may also tag only drafts and pre-releases, or not tag a release at all. Update-time then leaves the reference as it is.

## Pinning

Update-time pins an action that names a version tag to the commit SHA of the latest version, and adds that version's tag as a trailing comment. So `uses: actions/checkout@v4` becomes `uses: actions/checkout@<sha> # v4.1.1`. When the run keeps the reference on `v4`, and other version tags do not point at its commit, the comment names `v4` itself.

Update-time pins a `rev:` that names a version tag the same way, writing the version's tag in pre-commit's own `# frozen:` comment, so `rev: v4.5.0` becomes `rev: <sha>  # frozen: v4.5.0`.

Update-time pins an action referenced by a branch to the commit the branch points at. When a version tag points at that commit, the comment names it, so `uses: actions/checkout@main` becomes `uses: actions/checkout@<sha> # v4.3.0`. When several do, the comment names the most precise: `v4.3.0` rather than `v4.3` or `v4`. When no version tag points at the commit, the comment names the branch, so `@main` becomes `@<sha> # main`. Update-time pins a `rev:` that names a branch the same way, in a `# frozen:` comment. It pins a tag such as `stable-2024` the way it pins a branch.

Update-time pins a short commit SHA to the full SHA, so `rev: 3e8a870` becomes `rev: 3e8a8703264a2f4a69428a0aa4dcb512790b2c8c`. When a version tag points at the commit, the comment names that tag, as for a branch: `rev: 3e8a8703264a2f4a69428a0aa4dcb512790b2c8c  # frozen: v6.0.0`.

Update-time reads a full commit SHA without a comment as the version whose tag points at its commit, and names that tag in a comment, so `uses: tsickert/discord-webhook@86dc739f3f165f16dadc5666051c367efa1692f4` becomes `uses: tsickert/discord-webhook@86dc739f3f165f16dadc5666051c367efa1692f4 # v6.0.0`. When several version tags point at the commit, the comment names the most precise, as for a branch. A `rev:` gets a `# frozen:` comment the same way. The reference is then a version pin like any other, so in the same run it moves to the latest version. Where no version tag points at the commit, Update-time leaves the reference as it is. To keep a commit you pinned by hand, mark the reference `# update-time: ignore[update]`.

Update-time leaves a full commit SHA whose comment does not name a version, tag, or branch alone, such as `# pinned by hand` or `# ratchet:actions/checkout@v4`.

While the comment names the branch, later runs check the branch for [drift](updating.md#hash-drift). `@<sha> # main` becomes `@<sha> # v4.3.1` as soon as a version tag points at the pinned commit, provided the branch has not moved on from that commit.

> [!IMPORTANT]
> Once the comment names a version tag, the reference is a version pin like any other. Later runs move it to newer versions, and no longer follow the branch. To keep following the branch, mark the reference `# update-time: allow[floating-pin]`. Its comment then keeps naming the branch, also when a version tag points at its commit (see [Keeping a pin floating](markers.md#keeping-a-pin-floating)).

## Cooldown

The cooldown is measured against the release's publication date. A release whose tag was moved onto a commit made after its publication, as a `v2` tag moves to each `v2.x.y`, takes the commit's date. A version that was only tagged takes the date of the first release of its commit, or else the date of the commit.

GitHub does not report when a tag or branch was moved. So Update-time measures the cooldown of a moved tag's or branch's new commit against the commit's committer date. Whoever makes a commit sets that date, so a tag moved onto an old commit passes the cooldown at once, and so does an old commit pushed onto a branch.

## Stale dependencies

Staleness is measured against the repository's newest release, whatever the reference names: a version, a branch, or a commit. A release whose tag was moved onto a commit made after its publication takes the commit's date, as it does for the cooldown.

## Yanked dependencies

GitHub does not record a yank, so Update-time checks neither an action nor a hook `rev:` for one.

## Vulnerable dependencies

Update-time checks an action against OSV's GitHub Actions advisories, at the highest version tag that points at the commit the action uses. So Update-time checks an action left on `v4` at the release `v4` points at, such as `4.3.1`. It checks a branch, a tag such as `stable-2024`, and a commit SHA the same way. It looks an action up under its repository, so `github/codeql-action/init` counts as `github/codeql-action`, and a reusable workflow as the repository holding it.

Where no version tag points at the commit, Update-time checks a commit SHA at the version its comment names. It leaves every other reference unchecked, such as a branch, a tag such as `stable-2024`, or a commit SHA commented by hand.

The check matches the version alone. Take GHSA-mrrh-fwg8-r2c3: an attacker moved the tags of `tj-actions/changed-files`, and the advisory names the versions behind those tags. So a reference pinned to a commit from before the attack gets the warning too. Once you have verified the commit, silence the warning with an `ignore[vulnerable=…]` marker.

A hook repository is not an OSV package, so Update-time does not check a pre-commit hook.

## Archived dependencies

Update-time checks both against the `archived` flag GitHub publishes for a repository. Archival is a fact about the repository rather than about one of its versions. So Update-time reads the flag whatever the reference names: a version, a branch, or a commit. GitHub publishes no reason beside the flag, so the warning gives none.

## Markers

Both take a marker on the reference's own line or on the line above. In a `.pre-commit-config.yaml`, the marker follows the `# frozen:` comment on the `rev:` line when both are present:

```yaml
rev: <sha>  # frozen: v4.5.0  # update-time: ignore[update]
```
