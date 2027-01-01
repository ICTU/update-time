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

Ty cannot tell every usage, such as a method called on a parameter without a type. It also leaves out the keyword in a call of an overloaded function, or of a function decorated with `@cache`. So `usages: 0` does not prove that you can remove the name.

Give the name in full, such as `package.module.Class.method`, or only the end of it, such as `Class.method`. If several definitions share that end, Refactor-time lists them and stops. Name a parameter after its function, such as `function.parameter` or `Class.method.parameter`.

The full name leaves out the folders up to and including the first `src`. So a function in `packages/tool/src/package/module.py` is `package.module.function`. If two modules would get the same name that way, Refactor-time names both by their whole paths, such as `packages.tool.src.package.module.function`. It does the same for a module in a `src` folder that is a package itself, since imports name that folder.

## Rename a name

```console
$ refactor-time rename Class.old_name new_name
```

Refactor-time renames the definition and every usage that ty finds. It renames the overrides of a method as well. It changes nothing if the new name is already defined in the same class, or in a module where the rename would edit a function, a class, or a constant.

Refactor-time then lists the lines that may still mean the old name, such as strings, comments, and documentation. Read them, and change them where needed. It also lists where the new name was in use already, for you to check that the names do not clash.

`refactor-time usages --help` and `refactor-time rename --help` explain the details.

### Rename a parameter

```console
$ refactor-time rename function.old_name new_name
```

Refactor-time renames the parameter in its function, and in the calls that pass it by keyword. It renames the parameter in the overrides of a method as well, so name the method of the base class. The parameter of a constructor is renamed in its own class alone, and a subclass keeps its own constructor as it is. Refactor-time changes nothing in these cases:

- The function or an override uses the new name already, for example as a local variable.
- A call passes the new name already, to a parameter such as `**options`.
- A call can reach another function as well, such as a call on an object that is of one class or another.

Ty does not rename the keyword in every call. It skips a call of an overloaded function, of a function decorated with `@cache`, and of `functools.partial`, for example. Refactor-time lists the calls that mention the function and still hold the old name. Change those yourself, or the code breaks. Refactor-time also lists where the docstring, the decorators, and the stub of the function hold the old name, and the other signatures of an overloaded function. It does not list comments, or calls that use another name for the function, such as an alias.

A renamed override can override a method of a second base class as well. That method keeps the old name, and is listed with the other lines that still hold it. If one of the classes is a protocol, so are the methods of the same name in other classes, because ty does not say which classes fit the protocol.

Some overrides keep the old name, and you have to check them:

- An override inside a function, an `if`, or a `try`.
- An override that takes the parameter with `**options`, and may read the old name from it.
- An assignment, such as `method = function`.

Refactor-time lists them like this:

```console
These overrides are not renamed, so check that they accept the new name:
src/package/module.py:24: def method(self, **options):
```

Refactor-time misses two cases, so check those yourself:

- An override in code that ty considers unreachable, such as one under `if sys.platform == "win32"` on another platform.
- A call that passes the new name already, if it uses an alias of a class, or calls what another call returns, as in `make()(1, new_name=2)`.

## Point of contact

Point of contact for this repository is [Frank Niessink](https://github.com/fniessink).
