# Changelog

All notable changes to *Refactor-time* will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/) and this project will adhere to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) soon.

## [Unreleased]

No changes yet.

## 0.0.3 - 2027-01-01

### Added

- Report the usages of a parameter, and rename a parameter together with the keyword arguments that name it. The parameter is renamed in the overrides of a method as well. Fixes [#710](https://github.com/ICTU/tool-time/issues/710).

### Changed

- Leave out the folders up to and including `src` from a module's name also where `src` is not in the root of the repository, as in a workspace. Name modules that would share a name that way by their whole paths, so `mod.py` next to `src/mod.py` no longer stops the run. Part of [#686](https://github.com/ICTU/tool-time/issues/686).

## 0.0.2 - 2026-12-31

### Changed

- Move Refactor-time to the [Tool-time](https://github.com/ICTU/tool-time) repository. Part of [#686](https://github.com/ICTU/tool-time/issues/686).

## 0.0.1 - 2026-12-30

### Added

- Report the usages of a name in a Python repository, and rename a name everywhere the repository uses it. Refactor-time started in the development tools of [Update-time](https://github.com/ICTU/update-time).
