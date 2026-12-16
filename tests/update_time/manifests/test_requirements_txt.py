"""Unit tests for the requirements.txt file format."""

import re
import unittest

from mutation_time.mutation import kills

from update_time.manifests import requirements_txt


class RequirementPatternTest(unittest.TestCase):
    """Unit tests for the patterns that tell an exact pin from a requirement pinning no version."""

    @kills.replace(
        requirements_txt,
        r'_EXACT_PIN: Final[str] = rf"^\s*{_NAME}{_EXTRAS}\s*==\s*{_VERSION}{_VERSION_ENDS}"',
        r'_EXACT_PIN: Final[str] = rf"^\s*{_NAME}{_EXTRAS}\s*==\s*[A-Za-z0-9][A-Za-z0-9._+-]*{_VERSION_ENDS}"',
        case="humanize==1!2.0",
    )
    @kills.replace(
        requirements_txt,
        r'_EXACT_PIN: Final[str] = rf"^\s*{_NAME}{_EXTRAS}',
        r'_EXACT_PIN: Final[str] = rf"^\s*{_NAME}',
        case="humanize[fast] == 4.15.0",
    )
    @kills.replace(
        requirements_txt,
        r'{_VERSION}{_VERSION_ENDS}"',
        r'[A-Za-z0-9][A-Za-z0-9._!-]*{_VERSION_ENDS}"',
        case="humanize==1.0+local",
    )
    @kills.append(
        requirements_txt, r'_EXACT_PIN: Final[str] = rf"^\s*{_NAME}{_EXTRAS}\s*==', "=?", case="humanize===nightly"
    )
    @kills.replace(
        requirements_txt,
        r'{_VERSION}{_VERSION_ENDS}"',
        r'{_VERSION}(?![A-Za-z0-9._!+,-])(?!\s*,)"',
        case="humanize==4.15.*",
    )
    @kills.replace(
        requirements_txt,
        r'{_VERSION}{_VERSION_ENDS}"',
        r'{_VERSION}(?![A-Za-z0-9._!+*-])"',
        case="humanize==4.15.0,!=4.15.1",
    )
    @kills.replace(
        requirements_txt,
        r'\s*==\s*{_VERSION}{_VERSION_ENDS}"',
        r'\s*==\s*{_VERSION}$"',
        case="humanize==4.15.0; python_version<'3.13'",
    )
    @kills.replace(requirements_txt, "[<>!~]=|[<>]", "[<!~]=|<", case="humanize>=4")
    @kills.delete(requirements_txt, "|$", case="humanize")
    def test_a_requirement_matches_one_pattern(self):
        """Test that a requirement is read as an exact pin or as pinning none, and never as both or as neither."""
        for line in (
            "humanize[fast] == 4.15.0",
            "humanize==4.15.0; python_version<'3.13'",
            "humanize==1.0+local",
            "humanize==1!2.0",
            "humanize==4.15.*",
            "humanize==4.15.0,!=4.15.1",
            "humanize===nightly",
            "humanize>=4",
            "humanize",
        ):
            with self.subTest(line=line):
                pinned = re.search(requirements_txt.EXACT_PIN_REFERENCE, line) is not None
                self.assertNotEqual(pinned, (re.search(requirements_txt.LOOSE_REQUIREMENT_REFERENCE, line) is not None))
