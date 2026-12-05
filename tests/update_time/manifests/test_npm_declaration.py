"""Unit tests for the bound an npm range puts on a version."""

import unittest

from packaging.version import Version

from mutation_time.mutation import kills
from update_time.manifests.npm_declaration import _comparators_bound, range_bound


class RangeBoundTest(unittest.TestCase):
    """Unit tests for the bound an npm range puts on a version."""

    @kills.append(
        _comparators_bound,
        "in comparators",
        "[:1]",
        "a range of several comparators keeps what its first comparator admits",
        case=">=20 <25",
    )
    @kills.append(
        range_bound, ".set", "[:1]", "a range keeps only the versions its first alternative admits", case="<21 || >=22"
    )
    @kills.replace(
        _comparators_bound,
        '("", "=")',
        '("=",)',
        "an exact version stops the update",
        raises="packaging.specifiers.InvalidSpecifier: Invalid specifier: '24.22.1'",
        case="24.22.1",
    )
    @kills.delete(
        _comparators_bound,
        ', "="',
        "an exact version written with `=` stops the update",
        raises="packaging.specifiers.InvalidSpecifier: Invalid specifier: '=24.22.1'",
        case="=24.22.1",
    )
    def test_the_bound_keeps_the_versions_the_range_admits(self):
        """Test that the bound keeps the versions the npm range admits, and drops the others."""
        for spec, kept, dropped in (
            (">=20 <25", ("20.0.0", "24.22.3"), ("19.9.0", "25.0.0")),
            ("<21 || >=22", ("20.1.0", "22.1.0"), ("21.0.0",)),
            ("24.22.1", ("24.22.1",), ("24.22.2",)),
            ("=24.22.1", ("24.22.1",), ("24.22.2",)),
        ):
            with self.subTest(spec=spec):
                bound = range_bound(spec)
                verdicts = {version: bound.keeps(Version(version), "20.0.0") for version in kept + dropped}
                self.assertEqual(verdicts, dict.fromkeys(kept, True) | dict.fromkeys(dropped, False))
