# jsDelivr npm URLs

## What files are updated?

Update-time looks for Sphinx configuration files (`conf.py`) under the `docs/` folder, recursively.

## What dependencies are updated?

The jsDelivr npm URLs and their accompanying Subresource Integrity (`integrity`) hash. For example: `https://cdn.jsdelivr.net/npm/clipboard@2.0.11/dist/clipboard.min.js`.

## What versions are updated?

Update-time updates the npm package version embedded in the URL to the latest version on the npm registry. It updates the SRI hash in step, so the two stay consistent. It leaves the URL on its version where npm [replaced the package](warnings.md#quarantined-dependencies) because it contained malicious code.

## Pinning

A URL whose attribute dictionary declares no `integrity` entry gains one, so the browser verifies the script the CDN serves before running it.

A URL declared as a bare string, without an attribute dictionary, has nowhere to hold an integrity hash, so it stays without one. Declare the URL as a `(url, {"integrity": …})` tuple to have it pinned.

## Cooldown

Update-time adopts a newer version only when it is older than the cooldown, measured against its publication date on the npm registry.

## Stale dependencies

Update-time checks the URL's package against its newest release on the npm registry.

## Yanked dependencies

Update-time checks the version in the URL against the npm registry's deprecations.

## Vulnerable dependencies

Update-time checks the version in the URL against OSV's npm advisories.

## Archived dependencies

Update-time checks the repository of the URL's package on GitHub, as it does for an [npm dependency](node-dependencies.md#archived-dependencies). It warns about a [quarantined](warnings.md#quarantined-dependencies) package in the same way.

## Markers

A jsDelivr URL takes a marker in a `#` comment, on its own line or on the line above, in `conf.py`.
