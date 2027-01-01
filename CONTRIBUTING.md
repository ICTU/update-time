# Contributing guidelines

## How do I make a contribution?

1. Find an [issue](https://github.com/ICTU/tool-time/issues) you want to address, or open one for the feature you want to add. Tell the maintainers of your interest in a comment on the issue.
2. Fork the repository, clone your fork, and create a branch.
3. Make your changes, as described below.
4. Open a pull request. Explain what you changed, link the issue, and ask any question you have. A pull request does not have to be perfect: the reviewer helps you improve it.

## How do I set up the project?

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [just](https://just.systems/man/en/packages.html). You can install just with `uv tool install rust-just`. The recipes in the `justfile` of each package install the Python version and the dependencies the first time you run one.

Each tool is a package with a folder in `packages`. Put the name of the package in front of a recipe, such as `just update-time test`. Run `just` to list the packages and the recipes for the whole repository, `just --list update-time` to list the recipes of one package, and `just update-time help RECIPE` to read about a recipe. The development tools and the test helpers that the packages share are in `shared`, which has the same recipes, except `publish`. Run them as in `just shared test`.

## How do I make a change?

- Write a test for each change in behaviour. The tests have to cover all code.
- Run `just PACKAGE verify` before you commit, for each package you changed. It formats the code, and runs the tests and the checks. Run `just update-time verify` as well when you changed a Markdown file outside `packages/update-time`, since it checks the prose of those files. Verify all packages and `shared` when you changed Mutation-time, `shared`, the `pyproject.toml` in the root, or `uv.lock`, since every package uses those.
- Run `just check` when you only changed another file, such as a GitHub Actions workflow or the `justfile` in the root. It audits the dependencies and the workflows. It also checks the spelling, and the formatting of the justfiles, the `pyproject.toml` files, and the YAML files. `just PACKAGE verify` runs these checks as well.
- Run `just check-wheels` when you change the dependencies or the imports of a package. It installs each package on its own, and finds an import that fails there.
- Add a line to the `CHANGELOG.md` of the package under `[Unreleased]` when the tool behaves differently for its users. Link the issue in that line.
- Update the `README.md` of the package when it describes the behaviour you change.

Update-time also has documentation in `packages/update-time/docs`:

- Run `just update-time docs` to build the documentation, and open `packages/update-time/build/docs/index.html` to read it.
- Leave the generated pages alone. Edit the template of a page, such as `packages/update-time/docs/usage.md.in`, instead of the page that `just update-time docs` generates from it.

The [architecture](https://update-time.readthedocs.io/en/latest/architecture.html) shows the layers of Update-time's code.

The [code review criteria](https://github.com/ICTU/tool-time/blob/main/.claude/CLAUDE.md#code-review) apply to every change, also when you don't use an AI agent.

## Where can I go for help?

The tools are maintained by the Quality-time team at ICTU. If you need help, please contact the team at quality-time@ictu.nl.
