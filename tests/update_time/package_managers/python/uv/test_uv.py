"""Unit tests for the cooldown uv applies through its exclude-newer setting."""

from typing import Final
from unittest.mock import ANY, Mock

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.formats.toml import without_nested_value
from update_time.io.log import Logger
from update_time.package_managers.python.uv import uv
from update_time.package_managers.python.uv.uv import (
    _is_managed,
    _user_sets_exclude_newer,
    configure_cooldown,
    configure_package_cutoffs,
    settings_hold_exclude_newer,
)
from update_time.primitives.command import Command

from tests.environment import patch_environ
from tests.file_mocks import mock_path
from tests.process_mocks import SUBPROCESS_RUN_OPTIONS
from tests.update_time.manifests.manifest_contents import pyproject

from .uv_settings import (
    CONFIGURED_EXCLUDE_NEWER,
    MANAGED_BY_COMMENT,
    UNREADABLE_SETTINGS,
    UvSettingsTestCase,
    unreadable_settings_fields,
)

# A cutoff for humanize, as the caller gives it and as Update-time writes it.
_CUTOFF: Final[str] = "2026-11-12T12:33:34Z"
_CUTOFFS: Final[dict[DependencyName, str]] = {normalized_python_name("humanize"): _CUTOFF}
_MANAGED_CUTOFF: Final[str] = f'humanize = "{_CUTOFF}" # managed by Update-time'
# The `[tool.uv]` table with the cooldown that Update-time manages.
_MANAGED_COOLDOWN: Final[str] = f'[tool.uv]\nexclude-newer = "7 days" # {MANAGED_BY_COMMENT}\n'


class ConfigureCooldownTest(UvSettingsTestCase):
    """Unit tests for writing the cooldown into a single pyproject.toml, with the file I/O mocked."""

    @kills.replace(
        uv.configure_cooldown,
        'remove this comment to set exclude-newer yourself"',
        'remove this comment to prevent Update-time from changing it"',
    )
    def test_writes_when_absent(self):
        """Test that the cooldown is written, with the managed-by comment, when the project configures none."""
        written = self.configure(pyproject("a==1.0")).write_text.call_args.args[0]
        cooldown_days = f"{COOLDOWN.default} days"
        self.assertIn(f'exclude-newer = "{cooldown_days}"', written)
        self.assertIn(MANAGED_BY_COMMENT, written)
        self.assert_logged(
            Logger.configured_cooldown, cooldown=cooldown_days, location=ANY, configured=ANY, setting="uv exclude-newer"
        )

    def configure(self, contents: str) -> Mock:
        """Run `configure_cooldown` on a mock pyproject.toml with the contents and return the mock."""
        pyproject_toml = mock_path(contents)
        configure_cooldown(pyproject_toml)
        return pyproject_toml

    def test_creates_tool_uv_section_when_absent(self):
        """Test that a `[tool.uv]` section is created when the pyproject.toml has none at all."""
        self.assertIn("[tool.uv]", self.configure(pyproject("a==1.0")).write_text.call_args.args[0])

    def test_preserves_other_tool_uv_keys(self):
        """Test that writing exclude-newer preserves an existing exclude-newer-package table."""
        exclude_newer = "exclude-newer-package = { msgpack = false }"
        written = self.configure(f"{pyproject('a==1.0')}\n[tool.uv]\n{exclude_newer}\n").write_text.call_args.args[0]
        self.assertIn(exclude_newer, written)
        self.assertIn(f'exclude-newer = "{COOLDOWN.default} days"', written)

    @kills.delete_statement(uv.configure_cooldown, "_LOG.uv_cooldown_not_set(pyproject_toml)")
    def test_warns_about_a_file_whose_tool_tables_cannot_hold_the_cooldown(self):
        """Test that a pyproject.toml whose `tool` is not a table is warned about, and neither written nor logged."""
        self.configure(f'tool = "x"\n{pyproject("a==1.0")}').write_text.assert_not_called()
        self.assert_logged(Logger.uv_cooldown_not_set, location=ANY)

    @kills.force_false(_user_sets_exclude_newer, "not _is_managed(existing)")
    def test_leaves_a_user_value_untouched(self):
        """Test that an exclude-newer without the managed-by comment is left alone, and logged as the cooldown."""
        pyproject_toml = self.configure(f'{pyproject("a==1.0")}\n[tool.uv]\nexclude-newer = "2024-01-01"\n')
        pyproject_toml.write_text.assert_not_called()
        self.assert_no_info_logged()
        self.assert_cooldown_already_set_logged(pyproject_toml, "uv exclude-newer")

    @kills.delete(settings_hold_exclude_newer, " or file.parent")
    def test_leaves_an_exclude_newer_that_uvs_settings_hold_elsewhere(self):
        """Test that nothing is written where uv's settings, in the file's directory, hold an `exclude-newer`."""
        self.configured_exclude_newer = CONFIGURED_EXCLUDE_NEWER
        pyproject_toml = self.configure(pyproject("a==1.0"))
        pyproject_toml.write_text.assert_not_called()
        self.assert_no_info_logged()
        self.assert_cooldown_already_set_logged(pyproject_toml, "uv exclude-newer")
        settings = Command("uv", "lock", "--show-settings")
        self.mock_run.assert_called_once_with(settings, **SUBPROCESS_RUN_OPTIONS, cwd=pyproject_toml.parent)

    def test_writes_the_cooldown_where_uvs_settings_cannot_be_read(self):
        """Test that Update-time warns once, saying why, and writes the cooldown, where uv's settings cannot be read."""
        for case, (answer, reason) in UNREADABLE_SETTINGS.items():
            with self.subTest(case):
                self.settings_answer = answer
                pyproject_toml = self.configure(pyproject("a==1.0"))
                self.assertIn(f'exclude-newer = "{COOLDOWN.default} days"', pyproject_toml.write_text.call_args.args[0])
                self.assert_warnings_logged(
                    (Logger.settings_unreadable, {"location": ANY, **unreadable_settings_fields(reason)})
                )

    def test_does_not_rewrite_when_already_current(self):
        """Test that Update-time's own value is not rewritten where it already matches the cooldown."""
        self.configure(pyproject("a==1.0") + _managed(f"{COOLDOWN.default} days")).write_text.assert_not_called()

    @patch_environ({COOLDOWN.name: "14"})
    def test_syncs_own_value_to_the_cooldown(self):
        """Test that Update-time writes its `--cooldown` value over its own, whatever uv's settings say."""
        self.configured_exclude_newer = CONFIGURED_EXCLUDE_NEWER
        pyproject_toml = self.configure(pyproject("a==1.0") + _managed("7 days"))
        self.assertIn('exclude-newer = "14 days"', pyproject_toml.write_text.call_args.args[0])

    @kills.delete(uv.configure_cooldown, '_LOG.cooldown_already_set(pyproject_toml, "UV_EXCLUDE_NEWER")')
    @patch_environ({"UV_EXCLUDE_NEWER": "2024-01-01"})
    def test_environment_override_writes_nothing(self):
        """Test that nothing is written, nor uv asked for its settings, when UV_EXCLUDE_NEWER is set."""
        pyproject_toml = self.configure(pyproject("a==1.0"))
        pyproject_toml.write_text.assert_not_called()
        self.mock_run.assert_not_called()
        self.assert_cooldown_already_set_logged(pyproject_toml, "UV_EXCLUDE_NEWER")


def _managed(cooldown: str) -> str:
    """Return a `[tool.uv] exclude-newer` block with the given cooldown, carrying the managed-by comment."""
    return f'\n[tool.uv]\nexclude-newer = "{cooldown}" # {MANAGED_BY_COMMENT}\n'


class ConfigurePackageCutoffsTest(UvSettingsTestCase):
    """Unit tests for writing the cutoffs of packages into a single pyproject.toml, with the file I/O mocked."""

    def test_writes_each_cutoff_that_the_table_does_not_hold(self):
        """Test that a cutoff is added, or replaces the one Update-time manages, and that each write is logged."""
        for case, (before, after) in {
            "no table": ("", _package_table(_MANAGED_CUTOFF)),
            "an earlier cutoff": (
                _package_table(_MANAGED_CUTOFF.replace("2026", "2025")),
                _package_table(_MANAGED_CUTOFF),
            ),
            "a cutoff of the user for another package": (
                _package_table('six = "3 days"  # slow'),
                _package_table('six = "3 days"  # slow', _MANAGED_CUTOFF),
            ),
            "an inline table of the user": (
                "exclude-newer-package = { six = false }\n",
                _package_table("six = false", _MANAGED_CUTOFF),
            ),
        }.items():
            with self.subTest(case):
                pyproject_toml = self.configure(_MANAGED_COOLDOWN + before, _CUTOFFS)
                self.assertEqual(pyproject_toml.write_text.call_args.args[0], _MANAGED_COOLDOWN + after)
                self.assert_logged(
                    Logger.configured_cooldown,
                    cooldown=_CUTOFF,
                    location=ANY,
                    configured=ANY,
                    setting="uv exclude-newer-package.humanize",
                )

    def configure(self, contents: str, cutoffs: dict[DependencyName, str]) -> Mock:
        """Run `configure_package_cutoffs` on a mock pyproject.toml with the contents and return the mock."""
        pyproject_toml = mock_path(contents)
        pyproject_toml.write_text.side_effect = lambda text, **_options: pyproject_toml.read_text.configure_mock(
            return_value=text
        )
        configure_package_cutoffs(pyproject_toml, cutoffs)
        return pyproject_toml

    @kills.force_false(configure_package_cutoffs, "managed.get(name) == cutoff")
    def test_leaves_a_current_cutoff_as_it_is(self):
        """Test that nothing is written for a package whose managed cutoff is current."""
        self.configure(_MANAGED_COOLDOWN + _package_table(_MANAGED_CUTOFF), _CUTOFFS).write_text.assert_not_called()
        self.assert_no_info_logged()

    @kills.replace(_is_managed, '"managed by update-time"', '"update-time"')
    def test_leaves_a_cutoff_of_the_user_as_it_is(self):
        """Test that a cutoff whose comment names Update-time stays without the managed-by comment."""
        users = _package_table('humanize = "3 days" # not for Update-time')
        self.configure(_MANAGED_COOLDOWN + users, {}).write_text.assert_not_called()
        self.assert_no_info_logged()

    @kills.replace(
        without_nested_value,
        "header - 1 if header and not lines[header - 1].strip() else header",
        "header",
        case="the last of the table",
    )
    @kills.delete_statement(
        configure_package_cutoffs,
        "_LOG.removed_package_cutoff(pyproject_toml, name)",
        case="beside a cutoff of the user",
    )
    def test_removes_the_managed_cutoff_of_a_package_that_does_not_need_one(self):
        """Test that a managed cutoff without a young pin goes and is logged, and that a cutoff of the user stays."""
        user_entry = 'six = "3 days"'
        for case, (before, after) in {
            "the last of the table": (_package_table(_MANAGED_CUTOFF), ""),
            "beside a cutoff of the user": (_package_table(user_entry, _MANAGED_CUTOFF), _package_table(user_entry)),
        }.items():
            with self.subTest(case):
                pyproject_toml = self.configure(_MANAGED_COOLDOWN + before, {})
                self.assertEqual(pyproject_toml.write_text.call_args.args[0], _MANAGED_COOLDOWN + after)
                self.assert_logged(Logger.removed_package_cutoff, dependency="humanize", location=ANY)


def _package_table(*entries: str) -> str:
    """Return the `[tool.uv.exclude-newer-package]` table with the entries, after a blank line."""
    return "\n".join(["", "[tool.uv.exclude-newer-package]", *entries, ""])
