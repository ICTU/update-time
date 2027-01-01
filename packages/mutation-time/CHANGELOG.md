# Changelog

All notable changes to *Mutation-time* will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/) and this project will adhere to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) soon.

## [Unreleased]

No changes yet.

## 0.0.7 - 2027-01-01

### Fixed

- The audit checks a mutation of a function that its decorator replaced with another object, such as a `functools.partial`. It also checks a mutation that declares an error type defined inside a function. The audit crashed on such a mutation, or left it out of the report. Fixes [#711](https://github.com/ICTU/tool-time/issues/711).

## 0.0.6 - 2026-12-31

### Changed

- Move Mutation-time to the [Tool-time](https://github.com/ICTU/tool-time) repository. Part of [#686](https://github.com/ICTU/tool-time/issues/686).

## 0.0.5 - 2026-12-27

### Added

- `raises` takes an exception type as well as a string. A type matches an error of exactly that type, whatever its message. Closes [#10](https://github.com/ICTU/mutation-time/issues/10).

### Fixed

- `raises` matches the type and the whole message of an error, instead of the last line of its traceback, so it can name an error whose message spans several lines. A registration that names only the last line of such a message, or a note of the error, is now broken and has to name the type and the whole message, or pass the type alone. Fixes [#11](https://github.com/ICTU/mutation-time/issues/11).

## 0.0.4 - 2026-12-19

### Changed

- The audit spreads the test modules over several processes, so it checks the registrations of several modules at a time and finishes sooner on a suite with many test modules.

## 0.0.3 - 2026-12-18

### Changed

- A `kills.replace` fails the test when another `kills` helper makes the same mutation with the same snippet. The message names that helper. The fixit rule `KillsReplaceInsteadOfHelper` reported this before. The rule and the `lint` extra are gone. Closes [#4](https://github.com/ICTU/mutation-time/issues/4).

## 0.0.2 - 2026-12-16

### Fixed

- Ship the `py.typed` marker, so mypy reads the types of the package instead of refusing to analyse it.

## 0.0.1 - 2026-12-16

### Added

- Register mutations on unittest tests, probe a mutation by hand, audit the registrations, and lint them. Mutation-time started in the test suite of [Update-time](https://github.com/ICTU/update-time).
