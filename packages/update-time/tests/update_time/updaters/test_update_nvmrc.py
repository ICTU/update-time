"""Unit tests for the `.nvmrc` update script."""

from typing import override

from mutation_time.mutation import kills

from update_time.domain.marker_parser import parse_marker
from update_time.domain.reference import Reference
from update_time.domain.staleness import is_stale
from update_time.io.log import NODE_ENGINE, FileContent, Logger
from update_time.manifests import nvmrc
from update_time.manifests.package_json import PackageJson
from update_time.primitives.location import Location
from update_time.sources.oci import _latest_tag
from update_time.updaters.runtime_version_files import RuntimeVersionFiles
from update_time.updaters.update_nvmrc import _package_json_node_engine, _update_nvmrcs

from tests.file_mocks import mock_path
from tests.update_time.domain_objects import reference
from tests.update_time.fixtures import FRESH_DATE, SCAN_ROOT, STALE_DATE
from tests.update_time.io.log_messages import held_back_by_range, incompatible_runtime_version, version_range_ignored
from tests.update_time.sources.docker_hub_answers import docker_hub_version

from .runtime_version_files import UNPARSABLE_JSON, RuntimeVersionFileTestCase
from .scanning import PACKAGE_JSON


class UpdateNvmrcsTest(RuntimeVersionFileTestCase):
    """Unit tests for the update `.nvmrc` files function."""

    latest = ("26.7.0",)

    @override
    def run_updater(self) -> None:
        """Update the Node version of the `.nvmrc` files."""
        _update_nvmrcs()

    @kills.delete(nvmrc, "v?", case="a version prefixed with v")
    @kills.replace(nvmrc, "{0,2}", "{1,2}", case="a major version")
    @kills.replace(nvmrc, r"(?:\.\d+){0,2}", r"(?:\.\d+\.\d+)?", case="a minor version")
    @kills.replace(nvmrc, r"^\s*", "^", case="an indented version")
    @kills.replace(nvmrc, r"\s*(?:\#.*)?$", r"(?:\s+\#.*)?$", case="a version followed by whitespace")
    def test_update(self):
        """Test that the version is updated to the full latest `node` release on Docker Hub, keeping a `v` before it."""
        for case, contents, expected in (
            ("a version prefixed with v", "v24.22.1\n", "v26.7.0\n"),
            ("a major version", "24\n", "26.7.0\n"),
            ("a minor version", "24.22\n", "26.7.0\n"),
            ("an indented version", "  v24.22.1\n", "  v26.7.0\n"),
            ("a version followed by whitespace", "24.22.1 \r\n", "26.7.0 \r\n"),
        ):
            with self.subTest(case=case):
                version_file = self.update_file(contents)
                version_file.write_text.assert_called_once_with(expected)
                self.assert_new_version_logged("node", docker_hub_version("26.7.0"), Location(version_file, 1))
                self.assert_no_warnings_logged()

    @kills.replace(_latest_tag, "cooldown_days, project", "0, project")
    def test_a_release_inside_the_cooldown_is_held_back(self):
        """Test that the version stays where it is while the newer `node` release is younger than the cooldown."""
        version_file = self.update_file("24.22.1\n", pushed=FRESH_DATE)
        version_file.write_text.assert_not_called()
        self.assert_held_back_by_cooldown_logged("node", "26.7.0", Location(version_file, 1))
        self.assert_no_new_version_logged()

    @kills.delete(nvmrc, r"^\s*")
    def test_a_comment_ending_in_a_number_is_left_untouched(self):
        """Test that a comment line ending in a number is left untouched, and the version below it is updated."""
        version_file = self.update_file("# CI runs Node 24\n24.22.1\n")
        version_file.write_text.assert_called_once_with("# CI runs Node 24\n26.7.0\n")
        self.assert_new_version_logged("node", docker_hub_version("26.7.0"), Location(version_file, 2))
        self.assert_no_warnings_logged()

    @kills.replace(nvmrc, r"\d+(?:\.\d+){0,2})", r"\S+)")
    def test_an_alias_is_left_untouched(self):
        """Test that an `.nvmrc` naming an alias rather than a version is left untouched, without asking a registry."""
        version_file = self.update_file("lts/*\n")
        self.requests.assert_not_called()
        self.assert_file_left_as_it_is(version_file)

    @kills.delete_statement(
        parse_marker, "marker = marker.merge(_parse_marker_contents(line.previous_text))", case="above the version"
    )
    @kills.delete(nvmrc, r"\s*(?:\#.*)?", case="on the version's own line")
    def test_marker_ignore_holds_the_version_back(self):
        """Test that an `# update-time: ignore[update]` marker holds the version back, above it or on its own line."""
        for case, (contents, line) in {
            "above the version": ("# update-time: ignore[update]\n24.22.1\n", 2),
            "on the version's own line": ("24.22.1  # update-time: ignore[update]\n", 1),
        }.items():
            with self.subTest(case=case):
                version_file = self.update_file(contents)
                version_file.write_text.assert_not_called()
                self.assert_ignored_logged("node", Location(version_file, line))
                self.assert_no_new_version_logged()
                self.assert_no_warnings_logged()

    @kills.force_false(is_stale, "days_since(published) > threshold")
    def test_stale_warned(self):
        """Test that a stale `node` release (newest tag pushed long ago) is warned about."""
        version_file = self.update_file("26.7.0\n", pushed=STALE_DATE)
        version_file.write_text.assert_not_called()
        self.assert_stale_dependency_logged("node", "26.7.0", Location(version_file, 1))

    @kills.delete_statement(
        RuntimeVersionFiles.update, "self.log.held_back_by_range(reference, declaration, self.version_range)"
    )
    def test_the_node_engine_range_bounds_the_update(self):
        """Test that the Node engine range of the `package.json` beside the `.nvmrc` bounds its update, and says so."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": ">=20 <25"}}'
        version_file = self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0"))
        version_file.write_text.assert_called_once_with("24.22.3\n")
        self.assert_new_version_logged("node", docker_hub_version("24.22.3"), Location(version_file, 1))
        log_method, fields = held_back_by_range(
            NODE_ENGINE, ">=20 <25", Location(PACKAGE_JSON, 1), dependency="node", location=Location(version_file, 1)
        )
        self.assert_logged_among_others(log_method, **fields)

    @kills.prepend(PackageJson.node_engine_range, "if not isinstance(engine, str)", "engine = str(engine)\n        ")
    def test_a_package_json_without_a_node_engine_does_not_bound_the_update(self):
        """Test that a `package.json` that does not declare a Node engine leaves the `.nvmrc` update unbounded."""
        self.files[PACKAGE_JSON] = '{"engines": {"npm": ">=10 <11"}}'
        self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0")).write_text.assert_called_once_with("26.7.0\n")
        self.assert_no_warnings_logged()

    @kills.delete(_package_json_node_engine, ", partial(_LOG.unreadable_file, content=FileContent.NODE_ENGINE)")
    @kills.replace(
        _package_json_node_engine,
        "PackageJson.readable(path, partial(_LOG.unreadable_file, content=FileContent.NODE_ENGINE))",
        "PackageJson.read(path)",
        raises=f"json.decoder.JSONDecodeError: {UNPARSABLE_JSON}",
    )
    def test_a_package_json_that_does_not_parse_is_warned_about_and_bounds_nothing(self):
        """Test that a `package.json` that does not parse is warned about, and the `.nvmrc` updates without a bound."""
        self.files[PACKAGE_JSON] = "{"
        self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0")).write_text.assert_called_once_with("26.7.0\n")
        self.assert_unreadable_file_logged(PACKAGE_JSON, FileContent.NODE_ENGINE, UNPARSABLE_JSON)

    @kills.force_false(PackageJson.node_engine_range, "re.fullmatch(_ENGINE_VERSION, engine)")
    def test_a_node_engine_naming_a_version_does_not_bound_the_update(self):
        """Test that a Node engine naming a version rather than a range leaves the `.nvmrc` update unbounded."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": "24.22.1"}}'
        self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0")).write_text.assert_called_once_with("26.7.0\n")
        self.assert_no_warnings_logged()

    def test_the_node_engine_range_above_the_nvmrc_bounds_the_update(self):
        """Test that the Node engine range of the nearest `package.json` above the `.nvmrc` bounds its update."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": ">=20 <25"}}'
        version_file = self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0"), directory=SCAN_ROOT / "src/app")
        version_file.write_text.assert_called_once_with("24.22.3\n")

    @kills.force_true(Reference.is_held_back_by, "bound.redundancy(self.current_version) is None")
    def test_a_node_engine_range_that_holds_nothing_back_is_not_logged(self):
        """Test that a Node engine range admitting every newer version is not logged as holding the `.nvmrc` back."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": ">=18"}}'
        self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0")).write_text.assert_called_once_with("26.7.0\n")
        self.assert_none_logged(Logger._held_back, "hold-back by the Node engine range", versions="the versions")

    @kills.delete(Reference.is_held_back_by, " and not self.marker.ignores(Scope.UPDATE)")
    def test_a_node_engine_range_is_not_logged_where_the_marker_holds_the_update_back(self):
        """Test that a Node engine range is not logged as holding back an `.nvmrc` whose marker holds it back."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": ">=20 <25"}}'
        contents = "24.22.1  # update-time: ignore[update]\n"
        self.update_file(contents, latest=("24.22.3", "26.7.0")).write_text.assert_not_called()
        self.assert_none_logged(Logger._held_back, "hold-back by the Node engine range", versions="the versions")

    @kills.delete_statement(
        RuntimeVersionFiles.update, "self.log.incompatible_runtime_version(reference, declaration, self.version_range)"
    )
    def test_an_nvmrc_left_outside_the_node_engine_range_is_warned_about(self):
        """Test that an `.nvmrc` naming a version the Node engine range excludes is warned about, and left as it is."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": ">=20 <25"}}'
        version_file = self.update_file("26.7.0\n")
        version_file.write_text.assert_not_called()
        nvmrc_version = reference("node", Location(version_file, 1), "26.7.0")
        node_engine = reference("node", Location(PACKAGE_JSON, 1), ">=20 <25")
        log_method, fields = incompatible_runtime_version(nvmrc_version, node_engine, NODE_ENGINE)
        self.assert_logged(log_method, **fields)

    @kills.replace(_latest_tag, "version_bound, cooldown_days", "NO_BOUND, cooldown_days")
    def test_the_node_engine_range_and_the_marker_bound_both_bound_the_update(self):
        """Test that a marker bound tighter than the Node engine range holds the `.nvmrc` below the marker's bound.

        The marker is logged as holding back the newest version inside the range, not the newer one outside it.
        """
        self.files[PACKAGE_JSON] = '{"engines": {"node": ">=20 <26"}}'
        contents = "24.22.1  # update-time: allow[update<25]\n"
        version_file = self.update_file(contents, latest=("24.22.3", "25.1.0", "26.7.0"))
        version_file.write_text.assert_called_once_with("24.22.3  # update-time: allow[update<25]\n")
        self.assert_held_back_by_bound_logged("node", "25.1.0", Location(version_file, 1), "allow[update<25]")

    @kills.uncache(_package_json_node_engine)
    def test_a_node_engine_npm_cannot_read_is_ignored_and_warned_about_once(self):
        """Test that an unreadable Node engine two `.nvmrc` files share is ignored, and warned about once."""
        self.files[PACKAGE_JSON] = '{"engines": {"node": "lts"}}'
        nvmrc_files = [mock_path("24.22.1\n", parent=SCAN_ROOT / name) for name in ("a", "b")]
        self.update_files(*nvmrc_files, latest=("24.22.3", "26.7.0"))
        for nvmrc_file in nvmrc_files:
            nvmrc_file.write_text.assert_called_once_with("26.7.0\n")
        log_method, fields = version_range_ignored(NODE_ENGINE, Location(PACKAGE_JSON, 1))
        self.assert_logged(log_method, **fields)

    @kills.delete(PackageJson.node_engine_range, " and not self.node_engine().marker.ignores(Scope.UPDATE)")
    def test_a_node_engine_naming_a_version_its_marker_holds_back_bounds_the_update(self):
        """Test that a Node engine naming a version its marker holds back bounds the `.nvmrc` to that version."""
        self.files[PACKAGE_JSON] = (
            '{"engines": {"node": "24.22.1"}, "update-time": {"engines": {"node": "ignore[update]"}}}'
        )
        self.update_file("24.22.1\n", latest=("24.22.3", "26.7.0")).write_text.assert_not_called()
        self.assert_no_warnings_logged()
