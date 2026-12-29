"""Unit tests for the helpers that filter and group the values an iterable yields."""

import unittest

from mutation_time.mutation import kills

from update_time.primitives.iterables import by_key


class ByKeyTest(unittest.TestCase):
    """Unit tests for grouping items by a key."""

    @kills.replace(by_key, "groups.setdefault(key(item), []).append(item)", "groups[key(item)] = [item]")
    def test_items_apart_from_each_other_share_a_group(self):
        """Test that items with the same key share a group, with the groups and their items in the order given."""
        groups = by_key(["web 1", "api 2", "web 3"], lambda item: item.split()[0])
        self.assertEqual(list(groups.items()), [("web", ["web 1", "web 3"]), ("api", ["api 2"])])
