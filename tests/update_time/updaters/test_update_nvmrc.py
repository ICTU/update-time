"""Unit tests for the `.nvmrc` update script."""

from typing import TYPE_CHECKING, Final, override

from mutation_time.mutation import kills
from update_time.domain.reference import Reference
from update_time.domain.staleness import _is_stale
from update_time.io.log import FileContent, Logger
from update_time.manifests import nvmrc
from update_time.manifests.package_json import PackageJson
from update_time.markers.parser import parse_marker
from update_time.primitives.location import Location
from update_time.sources.oci import _latest_tag, bounded_tag_getter
from update_time.updaters.update_nvmrc import _package_json_node_engine, _report_node_engine, _update_nvmrcs

from tests.file_mocks import FakeFiles, mock_path, patch_pathlib_path
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import DIGEST, FRESH_DATE, PAST_COOLDOWN_DATE, SCAN_ROOT, STALE_DATE
from tests.update_time.io.log_messages import message_of
from tests.update_time.registry import RegistryRequestsMixin, mock_docker_registry
from tests.update_time.sources.docker_hub_answers import docker_hub_version, docker_tag

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path
    from unittest.mock import Mock

# What Python's JSON parser says about a `package.json` that holds `{` alone.
_UNPARSABLE: Final[str] = "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"


@patch_pathlib_path("rglob", cwd=SCAN_ROOT)
class UpdateNvmrcsTest(RegistryRequestsMixin, LoggingTestCase):
    """Unit tests for the update `.nvmrc` files function."""

    @override
    def setUp(self) -> None:
        """Start each test with an empty file system in memory."""
        super().setUp()
        self.files = FakeFiles()
        self.enterContext(self.files.patched())

    @kills.delete(
        nvmrc, "v?", "an `.nvmrc` naming a version prefixed with v is left as it is", case="a version prefixed with v"
    )
    @kills.replace(
        nvmrc, "{0,2}", "{1,2}", "an `.nvmrc` naming a major version is left as it is", case="a major version"
    )
    @kills.replace(
        nvmrc,
        r"(?:\.\d+){0,2}",
        r"(?:\.\d+\.\d+)?",
        "an `.nvmrc` naming a major and a minor version is left as it is",
        case="a minor version",
    )
    @kills.replace(
        nvmrc, r"^\s*", "^", "an `.nvmrc` indenting its version is left as it is", case="an indented version"
    )
    @kills.replace(
        nvmrc,
        r"\s*(?:\#.*)?$",
        r"(?:\s+\#.*)?$",
        "an `.nvmrc` with whitespace or a carriage return after its version is left as it is",
        case="a version followed by whitespace",
    )
    def test_update(self, mock_glob: Mock):
        """Test that the version is updated to the full latest `node` release on Docker Hub, keeping a `v` before it."""
        for case, contents, expected in (
            ("a version prefixed with v", "v24.22.1\n", "v26.7.0\n"),
            ("a major version", "24\n", "26.7.0\n"),
            ("a minor version", "24.22\n", "26.7.0\n"),
            ("an indented version", "  v24.22.1\n", "  v26.7.0\n"),
            ("a version followed by whitespace", "24.22.1 \r\n", "26.7.0 \r\n"),
        ):
            with self.subTest(case=case):
                version_file = self.update_nvmrc(mock_glob, contents)
                version_file.write_text.assert_called_once_with(expected)
                self.assert_new_version_logged("node", docker_hub_version("26.7.0"), Location(version_file, 1))
                self.assert_no_warnings_logged()

    def update_nvmrc(
        self,
        mock_glob: Mock,
        contents: str,
        *,
        latest: tuple[str, ...] = ("26.7.0",),
        pushed: datetime = PAST_COOLDOWN_DATE,
        directory: Path = SCAN_ROOT,
    ) -> Mock:
        """Update the Node version in an `.nvmrc` holding these contents in the directory, and return the file."""
        self.requests.side_effect = mock_docker_registry(
            *(docker_tag(tag, DIGEST, tag_last_pushed=pushed) for tag in latest)
        )
        version_file = mock_path(contents, parent=directory)
        mock_glob.return_value = [version_file]
        _update_nvmrcs()
        return version_file

    @kills.replace(_latest_tag, "cooldown_days)", "0)", "an `.nvmrc` is updated to a release younger than the cooldown")
    def test_a_release_inside_the_cooldown_is_held_back(self, mock_glob: Mock):
        """Test that the version stays where it is while the newer `node` release is younger than the cooldown."""
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", pushed=FRESH_DATE)
        version_file.write_text.assert_not_called()
        self.assert_held_back_by_cooldown_logged("node", "26.7.0", Location(version_file, 1))
        self.assert_no_new_version_logged()

    @kills.delete(nvmrc, r"^\s*", "a number ending a comment line is updated as if it were the version")
    def test_a_comment_ending_in_a_number_is_left_untouched(self, mock_glob: Mock):
        """Test that a comment line ending in a number is left untouched, and the version below it is updated."""
        version_file = self.update_nvmrc(mock_glob, "# CI runs Node 24\n24.22.1\n")
        version_file.write_text.assert_called_once_with("# CI runs Node 24\n26.7.0\n")
        self.assert_new_version_logged("node", docker_hub_version("26.7.0"), Location(version_file, 2))
        self.assert_no_warnings_logged()

    @kills.replace(nvmrc, r"\d+(?:\.\d+){0,2})", r"\S+)", "an `.nvmrc` naming an alias asks the registry for it")
    def test_an_alias_is_left_untouched(self, mock_glob: Mock):
        """Test that an `.nvmrc` naming an alias rather than a version is left untouched, without asking a registry."""
        version_file = self.update_nvmrc(mock_glob, "lts/*\n")
        version_file.write_text.assert_not_called()
        self.requests.assert_not_called()
        self.assert_path_logged(version_file)
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    @kills.delete_statement(
        parse_marker,
        "marker = marker.merge(_parse_marker_contents(line.previous_text))",
        "a marker on the line above the version is not read",
        case="above the version",
    )
    @kills.delete(
        nvmrc, r"\s*(?:\#.*)?", "a version followed by an inline marker is not read", case="on the version's own line"
    )
    def test_marker_ignore_holds_the_version_back(self, mock_glob: Mock):
        """Test that an `# update-time: ignore[update]` marker holds the version back, above it or on its own line."""
        for case, (contents, line) in {
            "above the version": ("# update-time: ignore[update]\n24.22.1\n", 2),
            "on the version's own line": ("24.22.1  # update-time: ignore[update]\n", 1),
        }.items():
            with self.subTest(case=case):
                version_file = self.update_nvmrc(mock_glob, contents)
                version_file.write_text.assert_not_called()
                self.assert_ignored_logged("node", Location(version_file, line))
                self.assert_no_new_version_logged()
                self.assert_no_warnings_logged()

    @kills.force_false(_is_stale, "days_since(published) > threshold", "a stale `node` release is not warned about")
    def test_stale_warned(self, mock_glob: Mock):
        """Test that a stale `node` release (newest tag pushed long ago) is warned about."""
        version_file = self.update_nvmrc(mock_glob, "26.7.0\n", pushed=STALE_DATE)
        version_file.write_text.assert_not_called()
        self.assert_stale_dependency_logged("node", "26.7.0", Location(version_file, 1))

    @kills.delete_statement(
        _report_node_engine,
        "_LOG.held_back_by_node_engine(reference, node_engine)",
        "what the Node engine range holds back goes unlogged",
    )
    def test_the_node_engine_range_bounds_the_update(self, mock_glob: Mock):
        """Test that the Node engine range of the `package.json` beside the `.nvmrc` bounds its update, and says so."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": ">=20 <25"}}'
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("24.22.3\n")
        self.assert_new_version_logged("node", docker_hub_version("24.22.3"), Location(version_file, 1))
        self.assert_logged_among_others(
            message_of(Logger.held_back_by_node_engine),
            dependency="node",
            location=Location(version_file, 1),
            node_engine=">=20 <25",
            package_json=Location(SCAN_ROOT / "package.json", 1),
        )

    def test_a_node_engine_npm_cannot_read_is_warned_about(self, mock_glob: Mock):
        """Test that a Node engine range npm cannot read is warned about, and the `.nvmrc` updates without its bound."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": "lts"}}'
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("26.7.0\n")
        self.assert_logged(message_of(Logger.invalid_node_engine), location=Location(SCAN_ROOT / "package.json", 1))

    @kills.prepend(
        PackageJson.node_engine_range,
        "if not isinstance(engine, str)",
        "engine = str(engine)\n        ",
        "a `package.json` that does not declare a Node engine is warned about as one npm cannot read",
    )
    def test_a_package_json_without_a_node_engine_does_not_bound_the_update(self, mock_glob: Mock):
        """Test that a `package.json` that does not declare a Node engine leaves the `.nvmrc` update unbounded."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"npm": ">=10 <11"}}'
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("26.7.0\n")
        self.assert_no_warnings_logged()

    @kills.delete(
        _package_json_node_engine,
        ", partial(_LOG.unreadable_file, content=FileContent.NODE_ENGINE)",
        "a `package.json` that cannot be read goes unreported, so its Node engine drops out silently",
    )
    @kills.replace(
        _package_json_node_engine,
        "PackageJson.readable(path, partial(_LOG.unreadable_file, content=FileContent.NODE_ENGINE))",
        "PackageJson.read(path)",
        "a `package.json` that cannot be read stops the update of every `.nvmrc`",
        raises=f"json.decoder.JSONDecodeError: {_UNPARSABLE}",
    )
    def test_a_package_json_that_does_not_parse_is_warned_about_and_bounds_nothing(self, mock_glob: Mock):
        """Test that a `package.json` that does not parse is warned about, and the `.nvmrc` updates without a bound."""
        package_json = SCAN_ROOT / "package.json"
        self.files[package_json] = "{"
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("26.7.0\n")
        self.assert_unreadable_file_logged(package_json, FileContent.NODE_ENGINE, _UNPARSABLE)

    @kills.force_false(
        PackageJson.node_engine_range,
        "re.fullmatch(_ENGINE_VERSION, engine)",
        "a Node engine naming a version holds the `.nvmrc` on it while the Node engine updater moves the engine",
    )
    def test_a_node_engine_naming_a_version_does_not_bound_the_update(self, mock_glob: Mock):
        """Test that a Node engine naming a version rather than a range leaves the `.nvmrc` update unbounded."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": "24.22.1"}}'
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("26.7.0\n")
        self.assert_no_warnings_logged()

    def test_the_node_engine_range_above_the_nvmrc_bounds_the_update(self, mock_glob: Mock):
        """Test that the Node engine range of the nearest `package.json` above the `.nvmrc` bounds its update."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": ">=20 <25"}}'
        version_file = self.update_nvmrc(
            mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"), directory=SCAN_ROOT / "src/app"
        )
        version_file.write_text.assert_called_once_with("24.22.3\n")

    @kills.force_true(
        Reference.is_held_back_by,
        "bound.redundancy(self.current_version) is None",
        "a Node engine range that holds nothing back is logged as holding the `.nvmrc` back",
    )
    def test_a_node_engine_range_that_holds_nothing_back_is_not_logged(self, mock_glob: Mock):
        """Test that a Node engine range admitting every newer version is not logged as holding the `.nvmrc` back."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": ">=18"}}'
        version_file = self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("26.7.0\n")
        self.assertEqual(self.records_of(message_of(Logger.held_back_by_node_engine)), [])

    @kills.delete(
        Reference.is_held_back_by,
        " and not self.marker.ignores(Scope.UPDATE)",
        "an `.nvmrc` its marker holds back is logged as held back by the Node engine range as well",
    )
    def test_a_node_engine_range_is_not_logged_where_the_marker_holds_the_update_back(self, mock_glob: Mock):
        """Test that a Node engine range is not logged as holding back an `.nvmrc` whose marker holds it back."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": ">=20 <25"}}'
        contents = "24.22.1  # update-time: ignore[update]\n"
        self.update_nvmrc(mock_glob, contents, latest=("24.22.3", "26.7.0")).write_text.assert_not_called()
        self.assertEqual(self.records_of(message_of(Logger.held_back_by_node_engine)), [])

    @kills.delete_statement(
        _report_node_engine,
        "_LOG.node_version_outside_node_engine(reference, node_engine)",
        "an `.nvmrc` left outside the Node engine range goes unwarned",
    )
    def test_an_nvmrc_left_outside_the_node_engine_range_is_warned_about(self, mock_glob: Mock):
        """Test that an `.nvmrc` naming a version the Node engine range excludes is warned about, and left as it is."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": ">=20 <25"}}'
        version_file = self.update_nvmrc(mock_glob, "26.7.0\n")
        version_file.write_text.assert_not_called()
        self.assert_logged(
            message_of(Logger.node_version_outside_node_engine),
            dependency="node",
            location=Location(version_file, 1),
            version="26.7.0",
            node_engine=">=20 <25",
            package_json=Location(SCAN_ROOT / "package.json", 1),
        )

    @kills.replace(
        bounded_tag_getter,
        "joint_bound(version_bound, bound)",
        "bound",
        "an `.nvmrc` under a Node engine range updates past its marker's bound",
    )
    def test_the_node_engine_range_and_the_marker_bound_both_bound_the_update(self, mock_glob: Mock):
        """Test that a marker bound tighter than the Node engine range holds the `.nvmrc` below the marker's bound."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": ">=20 <26"}}'
        contents = "24.22.1  # update-time: allow[update<25]\n"
        version_file = self.update_nvmrc(mock_glob, contents, latest=("24.22.3", "25.1.0", "26.7.0"))
        version_file.write_text.assert_called_once_with("24.22.3  # update-time: allow[update<25]\n")

    @kills.uncache(
        _package_json_node_engine,
        "every `.nvmrc` under a `package.json` reads it again, and repeats its warning",
    )
    def test_a_package_json_several_nvmrc_files_share_is_warned_about_once(self, mock_glob: Mock):
        """Test that a Node engine two `.nvmrc` files share is warned about once, not once per file."""
        self.files[SCAN_ROOT / "package.json"] = '{"engines": {"node": "lts"}}'
        self.requests.side_effect = mock_docker_registry(
            docker_tag("26.7.0", DIGEST, tag_last_pushed=PAST_COOLDOWN_DATE)
        )
        mock_glob.return_value = [mock_path("24.22.1\n", parent=SCAN_ROOT / name) for name in ("a", "b")]
        _update_nvmrcs()
        self.assert_logged(message_of(Logger.invalid_node_engine), location=Location(SCAN_ROOT / "package.json", 1))

    @kills.delete(
        PackageJson.node_engine_range,
        " and not self.node_engine().marker.ignores(Scope.UPDATE)",
        "an `.nvmrc` updates past a Node engine whose marker holds it on a version",
    )
    def test_a_node_engine_naming_a_version_its_marker_holds_back_bounds_the_update(self, mock_glob: Mock):
        """Test that a Node engine naming a version its marker holds back bounds the `.nvmrc` to that version."""
        self.files[SCAN_ROOT / "package.json"] = (
            '{"engines": {"node": "24.22.1"}, "update-time": {"engines": {"node": "ignore[update]"}}}'
        )
        self.update_nvmrc(mock_glob, "24.22.1\n", latest=("24.22.3", "26.7.0")).write_text.assert_not_called()
        self.assert_no_warnings_logged()
