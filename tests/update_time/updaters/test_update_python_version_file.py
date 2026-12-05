"""Unit tests for the Python version file update script."""

from typing import override

from mutation_time.mutation import kills
from update_time.domain.redundancy import Cause
from update_time.domain.reference import Reference
from update_time.io.log import FileContent, Logger
from update_time.package_managers.uv.workspace import workspace_pyproject_tomls
from update_time.primitives.location import Location
from update_time.updaters.update_python_version_file import (
    _report_requires_python,
    _requires_python,
    _update_python_version_files,
)

from tests.file_mocks import mock_path
from tests.update_time.fixtures import SCAN_ROOT, STALE_DATE
from tests.update_time.sources.docker_hub_answers import docker_hub_version

from .runtime_version_files import RuntimeVersionFileTestCase
from .scanning import PYPROJECT_TOML


class UpdatePythonVersionFilesTest(RuntimeVersionFileTestCase):
    """Unit tests for the update Python version files function."""

    latest = ("3.13.2",)

    @override
    def run_updater(self) -> None:
        """Update the Python version of the version files."""
        _update_python_version_files()

    def test_unchanged(self):
        """Test that the version file is not written when it already pins the latest `python` release."""
        self.assert_file_left_as_it_is(self.update_file("3.13.2\n"))

    def test_update(self):
        """Test that the entry is updated to the full latest `python` release on Docker Hub, however precise it is."""
        for case, contents in (("a full version", "3.12.6\n"), ("a less precise entry", "3.12\n")):
            with self.subTest(case=case):
                version_file = self.update_file(contents)
                version_file.write_text.assert_called_once_with("3.13.2\n")
                self.assert_new_version_logged("python", docker_hub_version("3.13.2"), Location(version_file, 1))
                self.assert_no_warnings_logged()

    def test_requires_python_bounds_the_update(self):
        """Test that the `requires-python` of the `pyproject.toml` beside the file bounds the entry's update."""
        self.write_pyproject_toml(">=3.10,<3.12")
        version_file = self.update_file("3.10\n", latest=("3.11.9", "3.15.1"))
        version_file.write_text.assert_called_once_with("3.11.9\n")
        self.assert_new_version_logged("python", docker_hub_version("3.11.9"), Location(version_file, 1))
        self.assert_logged_among_others(
            Logger.held_back_by_requires_python,
            dependency="python",
            location=Location(version_file, 1),
            requires_python=">=3.10,<3.12",
            pyproject_toml=Location(PYPROJECT_TOML, 2),
        )
        self.assert_no_warnings_logged()

    def write_pyproject_toml(self, requires_python: str) -> None:
        """Write a pyproject.toml with this `requires-python` into the root directory."""
        self.files[PYPROJECT_TOML] = f'[project]\nrequires-python = "{requires_python}"\n'

    @kills.delete(
        Reference.is_held_back_by,
        " and not self.marker.ignores(Scope.UPDATE)",
        "an entry its marker holds back is logged as held back by the `requires-python` as well",
    )
    def test_a_requires_python_that_holds_nothing_back_is_not_logged(self):
        """Test that a `requires-python` is not logged as holding back an entry whose marker holds the update back."""
        self.write_pyproject_toml(">=3.10,<3.12")
        contents = "3.10  # update-time: ignore[update]\n"
        self.update_file(contents, latest=("3.11.9", "3.15.1")).write_text.assert_not_called()
        self.assert_none_logged(Logger.held_back_by_requires_python, "hold-back by the requires-python")

    def test_requires_python_above_the_file_bounds_the_update(self):
        """Test that the `requires-python` of the nearest `pyproject.toml` above the file bounds the entry's update."""
        self.write_pyproject_toml(">=3.10,<3.12")
        version_file = self.update_file("3.10\n", latest=("3.11.9", "3.15.1"), directory=SCAN_ROOT / "src/lib")
        version_file.write_text.assert_called_once_with("3.11.9\n")

    def test_a_workspace_member_bounds_the_entry_at_the_root(self):
        """Test that the `requires-python` of a uv workspace member bounds a `.python-version` at the root."""
        self.write_workspace({"b": ">=3.10,<3.12"})
        self.update_file("3.10\n", latest=("3.11.9", "3.15.1")).write_text.assert_called_once_with("3.11.9\n")

    def write_workspace(self, members: dict[str, str], *, exclude: str = "") -> None:
        """Write a uv workspace whose root allows `>=3.10`, with a member under `packages/` per `requires-python`."""
        excluded = f'exclude = ["packages/{exclude}"]\n' if exclude else ""
        self.files[PYPROJECT_TOML] = (
            f'[project]\nrequires-python = ">=3.10"\n\n[tool.uv.workspace]\nmembers = ["packages/*"]\n{excluded}'
        )
        for member, requires_python in members.items():
            self.files[SCAN_ROOT / f"packages/{member}/pyproject.toml"] = (
                f'[project]\nrequires-python = "{requires_python}"\n'
            )

    @kills.replace(
        workspace_pyproject_tomls,
        "root = workspace_root(pyproject_toml)",
        "root = pyproject_toml",
        "a member's own `.python-version` is bounded by that member alone, though uv checks the whole workspace",
    )
    def test_a_workspace_member_bounds_the_entry_of_another_member(self):
        """Test that the `requires-python` of one workspace member bounds the `.python-version` of another."""
        self.write_workspace({"a": ">=3.10,<3.13", "b": ">=3.10,<3.12"})
        version_file = self.update_file(
            "3.10\n", latest=("3.11.9", "3.12.5", "3.15.1"), directory=SCAN_ROOT / "packages/a"
        )
        version_file.write_text.assert_called_once_with("3.11.9\n")

    @kills.delete(
        workspace_pyproject_tomls,
        " and _workspace_includes(root_dir, workspace, member)",
        "the excluded members of a workspace bound the entry, though uv leaves them out",
    )
    def test_an_excluded_workspace_member_does_not_bound_the_entry(self):
        """Test that the `requires-python` of a member the workspace excludes does not bound the entry."""
        self.write_workspace({"old": "<3.11"}, exclude="old")
        self.update_file("3.10\n", latest=("3.10.14", "3.15.1")).write_text.assert_called_once_with("3.15.1\n")

    @kills.delete(
        workspace_pyproject_tomls,
        '(member / "pyproject.toml").exists() and ',
        "a directory without a pyproject.toml counts as a member, so a warning names a file that is not there",
    )
    def test_a_member_glob_matching_a_directory_without_a_pyproject_toml_passes_it_over(self):
        """Test that a member glob passes over a directory that does not hold a `pyproject.toml`."""
        self.write_workspace({"b": ">=3.10,<3.12"})
        self.files[SCAN_ROOT / "packages/docs/README.md"] = "notes\n"
        self.update_file("3.10\n", latest=("3.11.9", "3.15.1")).write_text.assert_called_once_with("3.11.9\n")
        self.assert_no_warnings_logged()

    def test_each_member_that_holds_the_entry_back_is_logged(self):
        """Test that each workspace member whose `requires-python` holds the entry back gets a line of its own."""
        self.write_workspace({"a": ">=3.10,<3.13", "b": ">=3.10,<3.12"})
        self.update_file("3.10\n", latest=("3.11.9", "3.12.5", "3.15.1")).write_text.assert_called_once_with("3.11.9\n")
        held_back = Logger.held_back_by_requires_python
        self.assertEqual(len(self.records_of(held_back)), 2)
        member_files = {member: Location(SCAN_ROOT / f"packages/{member}/pyproject.toml", 2) for member in ("a", "b")}
        lines = {member: len(self.records_of(held_back, pyproject_toml=file)) for member, file in member_files.items()}
        self.assertEqual(lines, {"a": 1, "b": 1})

    def test_the_nearest_pyproject_toml_decides_even_without_requires_python(self):
        """Test that a `requires-python` above the nearest `pyproject.toml` does not bound the entry's update."""
        self.write_pyproject_toml(">=3.10,<3.12")
        self.files[SCAN_ROOT / "src/lib/pyproject.toml"] = "[project]\n"
        version_file = self.update_file("3.10\n", latest=("3.11.9", "3.15.1"), directory=SCAN_ROOT / "src/lib")
        version_file.write_text.assert_called_once_with("3.15.1\n")

    @kills.force_false(
        _report_requires_python,
        "not bound.keeps(Version(version), version)",
        "the run does not warn about an entry outside the `requires-python`, though uv refuses to run with it",
    )
    def test_an_entry_outside_the_requires_python_is_warned_about(self):
        """Test that an entry the `requires-python` excludes, and the run leaves there, is warned about."""
        self.write_pyproject_toml(">=3.10,<3.12")
        version_file = self.update_file("3.13.2\n", latest=("3.11.9", "3.13.2", "3.15.1"))
        version_file.write_text.assert_not_called()
        self.assert_logged(
            Logger.python_version_outside_requires_python,
            dependency="python",
            location=Location(version_file, 1),
            version="3.13.2",
            requires_python=">=3.10,<3.12",
            pyproject_toml=Location(PYPROJECT_TOML, 2),
        )

    def test_a_requires_python_that_is_not_a_version_specifier_is_warned_about(self):
        """Test that a `requires-python` that is not a version specifier is warned about and ignored."""
        self.files[PYPROJECT_TOML] = "[project]\nrequires-python = 3.10\n"
        self.update_file("3.10\n", latest=("3.11.9", "3.15.1")).write_text.assert_called_once_with("3.15.1\n")
        self.assert_logged(Logger.invalid_requires_python, location=Location(PYPROJECT_TOML, 2))

    @kills.replace(
        _requires_python,
        "except (OSError, UnicodeDecodeError) as error:",
        "except UnicodeDecodeError as error:",
        "a `pyproject.toml` that cannot be read stops the run for every `.python-version` file",
        raises="PermissionError: [Errno 13] Permission denied: '/pyproject.toml'",
        case="a file it may not read",
    )
    @kills.replace(
        _requires_python,
        "except (OSError, UnicodeDecodeError) as error:",
        "except OSError as error:",
        "a `pyproject.toml` that is not UTF-8 stops the run for every `.python-version` file",
        raises="UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
        case="a file that is not UTF-8",
    )
    @kills.delete(
        _requires_python,
        "_LOG.unreadable_file(pyproject_toml, error, FileContent.REQUIRES_PYTHON)",
        "a `pyproject.toml` that cannot be read goes unreported, so its `requires-python` drops out silently",
        case="a file it may not read",
    )
    def test_a_pyproject_toml_that_cannot_be_read_is_warned_about_and_bounds_nothing(self):
        """Test that a `pyproject.toml` that cannot be read is warned about, and the entry updates as without it."""
        self.write_pyproject_toml(">=3.10,<3.12")
        for case, error in (
            ("a file it may not read", PermissionError(13, "Permission denied", str(PYPROJECT_TOML))),
            ("a file that is not UTF-8", UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")),
        ):
            with self.subTest(case):
                self.files.read_errors[PYPROJECT_TOML] = error
                self.update_file("3.10\n", latest=("3.11.9", "3.15.1")).write_text.assert_called_once_with("3.15.1\n")
                self.assert_unreadable_file_logged(PYPROJECT_TOML, FileContent.REQUIRES_PYTHON, error)

    def test_a_pyproject_toml_whose_project_is_not_a_table_bounds_nothing(self):
        """Test that a `pyproject.toml` whose `project` is not a table leaves the entry to update as without it."""
        self.files[PYPROJECT_TOML] = 'project = "x"\n'
        self.update_file("3.10\n", latest=("3.11.9", "3.15.1")).write_text.assert_called_once_with("3.15.1\n")
        self.assert_no_warnings_logged()

    @kills.uncache(
        _requires_python,
        "every `.python-version` file under a `pyproject.toml` reads it again, and repeats its warning",
    )
    def test_a_pyproject_toml_several_version_files_share_is_warned_about_once(self):
        """Test that a `requires-python` two `.python-version` files share is warned about once, not once per file."""
        self.files[PYPROJECT_TOML] = "[project]\nrequires-python = 3.10\n"
        self.update_files(*(mock_path("3.10\n", parent=SCAN_ROOT / name) for name in ("a", "b")), latest=("3.15.1",))
        self.assert_logged(Logger.invalid_requires_python, location=Location(PYPROJECT_TOML, 2))

    def test_requires_python_and_the_marker_bound_both_bound_the_update(self):
        """Test that a marker bound tighter than the `requires-python` holds the entry below the marker's bound."""
        self.write_pyproject_toml(">=3.10,<3.12")
        version_file = self.update_file(
            "3.10.1  # update-time: allow[update<3.11]\n", latest=("3.10.14", "3.11.9", "3.15.1")
        )
        version_file.write_text.assert_called_once_with("3.10.14  # update-time: allow[update<3.11]\n")

    def test_multiple_entries(self):
        """Test that a version file pinning several versions (as pyenv allows) updates each entry independently."""
        self.update_file("3.11.9\n3.12.6\n").write_text.assert_called_once_with("3.13.2\n3.13.2\n")
        self.assertEqual(
            len(self.new_version_records()), 2
        )  # Both entries were reported (the second's changelog suppressed).
        self.assert_no_warnings_logged()

    def test_non_cpython_entries_left_untouched(self):
        """Test that entries that are not a plain CPython version are left untouched, even with a newer release."""
        self.assert_file_left_as_it_is(self.update_file("pypy3.10-7.3.12\nsystem\n3.13t\ncpython@3.12\n>=3.10\n"))

    def test_marker_ignore_holds_the_entry_back(self):
        """Test that an `# update-time: ignore[update]` marker holds the entry back, above it or on its own line."""
        for case, (contents, line) in {
            "above the entry": ("# update-time: ignore[update]\n3.12.6\n", 2),
            "on the entry's own line": ("3.12.6  # update-time: ignore[update]\n", 1),
        }.items():
            with self.subTest(case=case):
                version_file = self.update_file(contents)
                version_file.write_text.assert_not_called()
                self.assert_ignored_logged("python", Location(version_file, line))
                self.assert_no_new_version_logged()
                self.assert_no_warnings_logged()

    def test_inline_marker_bound_preserves_comment(self):
        """Test that an inline bound is honoured and its comment is preserved when the version is rewritten."""
        latest = ("3.12.9", "3.13.2", "3.14.1", "3.16.0")
        for case, bound, updated in (
            ("a ceiling", "allow[update<3.13]", "3.12.9"),
            ("a range to skip", "ignore[update>=3.13,<3.15]", "3.16.0"),
        ):
            with self.subTest(case):
                version_file = self.update_file(f"3.12.6  # update-time: {bound}\n", latest=latest)
                version_file.write_text.assert_called_once_with(f"{updated}  # update-time: {bound}\n")
                self.assert_new_version_logged("python", docker_hub_version(updated), Location(version_file, 1))
                self.assert_no_warnings_logged()

    def test_an_invalid_specifier_is_warned_about_and_the_entry_updates(self):
        """Test that an unparsable marker specifier is warned about, and the entry updates as usual."""
        version_file = self.update_file("# update-time: allow[update<<3.13]\n3.12.6\n")
        version_file.write_text.assert_called_once_with("# update-time: allow[update<<3.13]\n3.13.2\n")
        # The marker sits on line 1 and the entry it governs on line 2; the warning points at the entry's line.
        self.assert_invalid_bracket_item_logged("python", Location(version_file, 2), "<<3.13")

    def test_the_cooldown_scope_is_not_reported_as_redundant(self):
        """Test that a `cooldown` marker on an entry is not reported as redundant."""
        version_file = self.update_file("# update-time: set[cooldown=30]\n3.12.6\n")
        version_file.write_text.assert_called_once_with("# update-time: set[cooldown=30]\n3.13.2\n")
        self.assert_no_warnings_logged()

    def test_the_stale_scope_warns_at_its_own_threshold(self):
        """Test that a `stale` threshold on an entry warns at that threshold, rather than being redundant."""
        version_file = self.update_file("# update-time: set[stale-after=90]\n3.12.6\n")
        version_file.write_text.assert_called_once_with("# update-time: set[stale-after=90]\n3.13.2\n")
        self.assert_stale_dependency_logged("python", "3.13.2", Location(version_file, 2))

    def test_the_yanked_and_vulnerable_scopes_are_reported_as_redundant(self):
        """Test that a `yanked` or `vulnerable` marker on an entry is reported as redundant."""
        for directive, reason in (
            ("ignore[yanked]", Cause.NO_YANK_CONCEPT),
            ("set[vulnerability-level=none]", Cause.NO_VULNERABILITY_REPORTS),
        ):
            with self.subTest(directive=directive):
                version_file = self.update_file(f"# update-time: {directive}\n3.12.6\n")
                version_file.write_text.assert_called_once_with(f"# update-time: {directive}\n3.13.2\n")
                self.assert_redundant_directive_logged(reason, "python", Location(version_file, 2), directive)

    def test_stale_warned(self):
        """Test that a stale `python` release (newest tag pushed long ago) is warned about."""
        version_file = self.update_file("3.13.2\n", pushed=STALE_DATE)
        version_file.write_text.assert_not_called()
        self.assert_stale_dependency_logged("python", "3.13.2", Location(version_file, 1))
