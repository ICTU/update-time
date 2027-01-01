# Refactor-time - it's time to refactor your code

Refactor-time renames the names in a Python repository, and reports where a name is used. It is a command line tool, so scripts and coding agents can use it as well as people.

A search for text cannot tell two methods called `close` apart. Refactor-time asks the language server of [ty](https://docs.astral.sh/ty/), which knows what each name means.

## What you need

- Python 3.15 or newer.
- `git` and `ty` on the path.

Run Refactor-time in the root of a git repository. It refuses to run in a subdirectory, where git would leave out the other files. It skips the files that git ignores, but includes the files that you did not add to git yet. Save your files first, because Refactor-time reads them from disk.

## Installation

Add Refactor-time to the development dependencies of your project, together with ty:

```console
uv add --dev refactor-time ty
```

Then run it with `uv run refactor-time`, which puts ty on the path. The examples below leave out `uv run`.

## Report the usages of a name

To see how large a change to a name is, ask for its usages:

```console
$ refactor-time usages ListingError
src/refactor_time/files.py:18: raise ListingError(complaint) from error
src/refactor_time/files.py:22: raise ListingError(complaint)
src/refactor_time/__main__.py:7: from .files import ListingError
src/refactor_time/__main__.py:18: except (ListingError, UnresolvedNameError, LanguageServerError, RefusedRenameError, OSError) as error:
usages: 4
```

Ty cannot tell every usage, such as a method called on a parameter without a type. So `usages: 0` does not prove that you can remove the name.

Give the name in full, such as `package.module.Class.method`, or only the end of it, such as `Class.method`. If several definitions share that end, Refactor-time lists them and stops.

The full name leaves out the folders up to and including the first `src`. So a function in `packages/tool/src/package/module.py` is `package.module.function`. If two modules would get the same name that way, Refactor-time names both by their whole paths, such as `packages.tool.src.package.module.function`. It does the same for a module in a `src` folder that is a package itself, since imports name that folder.

## Rename a name

```console
$ refactor-time rename Class.old_name new_name
```

Refactor-time renames the definition and every usage that ty finds. It renames the overrides of a method as well. It changes nothing if the new name is already defined in the same class, or in a module where the rename would edit a function, a class, or a constant.

Refactor-time then lists the lines that may still mean the old name, such as strings, comments, and documentation. Read them, and change them where needed. It also lists where the new name was in use already, for you to check that the names do not clash.

`refactor-time usages --help` and `refactor-time rename --help` explain the details.

## Point of contact

Point of contact for this repository is [Frank Niessink](https://github.com/fniessink).
