from __future__ import annotations

import base64
import gzip
import json
import urllib.parse
import unittest
from types import SimpleNamespace

from settings_window import (
    GEMS,
    SUPPORT_GEMS,
    ALL_KALGUURAN_GEMS,
    build_catalog_urls,
    build_support_catalog_urls,
    build_trade_url,
    is_kalguuran_gem,
    kalguuran_gem_details,
    select_kalguuran_rows,
)


class KalguuranTradeTests(unittest.TestCase):
    @staticmethod
    def decode(url: str) -> dict:
        token = urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]
        token += "=" * (-len(token) % 4)
        return json.loads(gzip.decompress(base64.urlsafe_b64decode(token)).decode("utf-8"))

    def test_support_catalog_contains_seven_unique_canonical_names(self):
        expected = {
            "Concussive Runes",
            "Fist Of Kalguur",
            "Healing Runes",
            "Runeforged Blades",
            "Runic Extraction",
            "Runic Infusion",
            "Scouring Flame",
        }
        self.assertEqual(len(SUPPORT_GEMS), 7)
        self.assertEqual({english for english, _ in SUPPORT_GEMS}, expected)
        self.assertEqual(len({russian for _, russian in SUPPORT_GEMS}), 7)
        self.assertEqual(len(ALL_KALGUURAN_GEMS), 30)

    def test_support_gems_are_detected_and_selected_with_skill_gems(self):
        support = SimpleNamespace(name="concussive runes")
        skill = SimpleNamespace(name="rain of blades")
        ordinary = SimpleNamespace(name="orb of alchemy")
        self.assertTrue(is_kalguuran_gem("Concussive Runes"))
        self.assertTrue(is_kalguuran_gem("fist of kalguur"))
        self.assertTrue(is_kalguuran_gem("Cleansing Flame"))
        self.assertTrue(is_kalguuran_gem("Scouring Flame"))
        self.assertFalse(is_kalguuran_gem("greater rune of craft"))
        selected = select_kalguuran_rows([ordinary, support, skill])
        self.assertEqual([row for row, _, _ in selected], [support, skill])
        self.assertEqual(
            [(name, level) for _, name, level in selected],
            [("Сотрясающие руны", None), ("Дождь клинков", None)],
        )

    def test_support_trade_link_has_no_level_quality_or_corruption_filters(self):
        support_name = SUPPORT_GEMS[0][1]
        payload = self.decode(build_trade_url(support_name, "Forbidden Rites", level=20))
        self.assertEqual(payload["type"], support_name)
        self.assertEqual(payload["status"]["option"], "securable")
        self.assertEqual(payload["stats"], [{"type": "and", "filters": []}])
        self.assertNotIn("filters", payload)

    def test_support_catalog_urls_contain_seven_league_only_searches(self):
        urls = build_support_catalog_urls("Forbidden Rites")
        self.assertEqual(len(urls), 7)
        for russian_name, url in urls.items():
            self.assertIn(
                "https://ru.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/",
                url,
            )
            payload = self.decode(url)
            self.assertEqual(payload["type"], russian_name)
            self.assertNotIn("filters", payload)

    def test_dictionary_contains_23_unique_skill_names_and_30_total_names(self):
        self.assertEqual(len(GEMS), 23)
        self.assertEqual(len({english.lower() for english, _ in GEMS}), 23)
        self.assertEqual(len({russian for _, russian in GEMS}), 23)
        self.assertEqual(len(ALL_KALGUURAN_GEMS), 30)
        self.assertEqual(len({english.casefold() for english, _ in ALL_KALGUURAN_GEMS}), 30)

    def test_all_five_level_20_skill_rewards_map_to_their_base_gems(self):
        for english_name, russian_name in GEMS[-5:]:
            with self.subTest(gem=english_name):
                self.assertEqual(
                    kalguuran_gem_details(english_name, gem_level=20),
                    (russian_name, 20),
                )

    def test_exact_english_name_detection_is_case_insensitive(self):
        self.assertTrue(is_kalguuran_gem("Rain of Blades"))
        self.assertTrue(is_kalguuran_gem("fragments of the past"))
        self.assertTrue(is_kalguuran_gem("Repulsion"))
        self.assertEqual(kalguuran_gem_details("Repulsion", gem_level=20), ("Отталкивание", 20))
        self.assertIsNone(kalguuran_gem_details("Repulsion", gem_level=0))
        self.assertFalse(is_kalguuran_gem("Rain of Blades (Level 20)"))
        self.assertFalse(is_kalguuran_gem("Orb of Alchemy"))

    def test_zero_buttons_for_ordinary_rows(self):
        rows = [SimpleNamespace(name=name) for name in ("orb of alchemy", "chaos orb")]
        self.assertEqual(select_kalguuran_rows(rows), [])

    def test_only_current_kalguuran_rows_are_selected(self):
        ordinary = SimpleNamespace(name="orb of alchemy")
        first = SimpleNamespace(name="rain of blades")
        second = SimpleNamespace(name="grim pillars")
        selected = select_kalguuran_rows([ordinary, first, second])
        self.assertEqual([row for row, _, _ in selected], [first, second])
        self.assertEqual(
            [(name, level) for _, name, level in selected],
            [("Дождь клинков", None), ("Мрачные столпы", None)],
        )

    def test_five_present_gems_produce_five_rows(self):
        rows = [SimpleNamespace(name=name.lower()) for name, _ in GEMS[:5]]
        self.assertEqual(len(select_kalguuran_rows(rows)), 5)

    def test_rows_disappearing_from_the_next_scan_are_not_retained(self):
        old_rows = [SimpleNamespace(name="rain of blades"), SimpleNamespace(name="grim pillars")]
        new_rows = [SimpleNamespace(name="grim pillars")]
        self.assertEqual(len(select_kalguuran_rows(old_rows)), 2)
        self.assertEqual(len(select_kalguuran_rows(new_rows)), 1)

    def test_trade_link_uses_supplied_league_and_russian_search(self):
        url = build_trade_url("Дождь клинков", "Forbidden Rites")
        self.assertTrue(
            url.startswith(
                "https://ru.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/"
            )
        )
        self.assertEqual(self.decode(url)["type"], "Дождь клинков")

    def test_trade_link_encodes_query_and_filters(self):
        payload = self.decode(build_trade_url("Питание веризием", "Forbidden Rites"))
        self.assertEqual(payload["status"]["option"], "securable")
        self.assertEqual(payload["stats"], [{"type": "and", "filters": []}])
        filters = payload["filters"]
        self.assertEqual(
            filters["type_filters"]["filters"]["quality"],
            {"min": 0, "max": 0},
        )
        self.assertEqual(
            filters["misc_filters"]["filters"]["corrupted"]["option"],
            "false",
        )
        self.assertNotIn("query", payload)
        self.assertNotIn("sort", payload)

    def test_skill_link_without_level_includes_both_supported_levels(self):
        payload = self.decode(build_trade_url("Питание веризием", "Forbidden Rites"))
        misc = payload["filters"]["misc_filters"]["filters"]
        self.assertNotIn("gem_level", misc)

    def test_optional_exact_level_filter(self):
        for level in (13, 20):
            payload = self.decode(build_trade_url("Дождь клинков", "Forbidden Rites", level))
            self.assertEqual(
                payload["filters"]["misc_filters"]["filters"]["gem_level"],
                {"min": level, "max": level},
            )

    def test_level_20_gem_search_uses_base_name_and_exact_gem_level_filter(self):
        russian_name, level = kalguuran_gem_details("repulsion", gem_level=20)
        payload = self.decode(build_trade_url(russian_name, "Forbidden Rites", level))
        self.assertEqual(payload["type"], "Отталкивание")
        self.assertEqual(
            payload["filters"]["misc_filters"]["filters"]["gem_level"],
            {"min": 20, "max": 20},
        )

    def test_league_is_required_not_hard_coded(self):
        with self.assertRaises(ValueError):
            build_trade_url("Дождь клинков", " ")

    def test_catalog_urls_use_supplied_league(self):
        urls = build_catalog_urls("Forbidden Rites")
        self.assertEqual(len(urls), 23)
        self.assertTrue(all("/Forbidden%20Rites/" in url for url in urls.values()))


if __name__ == "__main__":
    unittest.main()
