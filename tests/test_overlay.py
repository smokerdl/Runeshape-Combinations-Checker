from __future__ import annotations

import unittest

from overlay import _is_die_game_reward


class DieGameRewardTests(unittest.TestCase):
    def test_unique_marker_is_case_insensitive(self):
        for name in (
            "Unique Amulet",
            "Unique Quarterstaff",
            "UNIQUE SHIELD",
            "Very Rare Unique item",
            "Rare Unique Item",
        ):
            with self.subTest(name=name):
                self.assertTrue(_is_die_game_reward(name))

    def test_random_currency_marker_is_case_insensitive(self):
        self.assertTrue(_is_die_game_reward("5x Random Currency"))
        self.assertTrue(_is_die_game_reward("RANDOM CURRENCY"))

    def test_unrelated_rewards_do_not_get_die_marker(self):
        self.assertFalse(_is_die_game_reward("Fist of Kalguur"))
        self.assertFalse(_is_die_game_reward("Random Item"))


if __name__ == "__main__":
    unittest.main()
