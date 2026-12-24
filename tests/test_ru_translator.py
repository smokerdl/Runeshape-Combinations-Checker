from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ru_translator import RuTranslator, split_quantity_suffix, strip_category_prefix


class BilingualTranslatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "database.json"
        self.database_path.write_text(
            json.dumps(
                [
                    {"en": "Orb of Annulment", "ru": "Сфера отмены"},
                    {
                        "en": "Uncut Skill Gem (Level 19)",
                        "ru": "Неогранённый камень умения (уровень 19)",
                    },
                    {"en": "5x Random Currency", "ru": "5 шт. случайной валюты"},
                    {"en": "Unique Quarterstaff", "ru": "Уникальный боевой посох"},
                    {"en": "Very Rare Unique item", "ru": "Очень редкий уникальный предмет"},
                    {"en": "Wardbound Minions", "ru": "Барьерные приспешники"},
                    {"en": "Explosive Transmutation", "ru": "Взрывное преображение"},
                    {"en": "Repulsion", "ru": "Отталкивание"},
                    {"en": "Repulsion (Level 20)", "ru": "Отталкивание (Level 20)"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_russian_prefix_and_x_quantity_are_recognized(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        match, multiplier = translator.try_translate_detailed(
            "OCR noise Умение: Сфера отмены x3"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "orb of annulment")
        self.assertTrue(match.exact)
        self.assertEqual(multiplier, 3)

    def test_english_prefix_and_quantity_are_recognized(self):
        translator = RuTranslator(str(self.database_path), language="en")
        match, multiplier = translator.try_translate_detailed(
            "OCR noise Support: Orb of Annulment ×3"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "orb of annulment")
        self.assertTrue(match.exact)
        self.assertEqual(multiplier, 3)

    def test_russian_client_uses_english_dictionary_for_latin_ocr(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed("Unique Quarterstaff")
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "unique quarterstaff")
        self.assertTrue(match.exact)

    def test_russian_client_repairs_split_unique_and_fuzzy_english_ocr(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        for raw in ("Un±que Quarterstafft", "Unique Quarterstaf", "Very Rare Unique itemt"):
            with self.subTest(raw=raw):
                match, _ = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertIn(match.en_name, {"unique quarterstaff", "very rare unique item"})
                self.assertFalse(match.exact)

    def test_english_client_uses_russian_dictionary_for_cyrillic_ocr(self):
        translator = RuTranslator(str(self.database_path), language="en")
        match, _ = translator.try_translate_detailed("Уникальный боевой посох")
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "unique quarterstaff")
        self.assertTrue(match.exact)

    def test_script_fallback_does_not_restore_suffix_matching(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed("I found a Unique Quarterstaff")
        self.assertIsNone(match)

    def test_unlevelled_skill_keeps_level_metadata_empty(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed("Отталкивание")
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "repulsion")
        self.assertIsNone(match.gem_level)

    def test_russian_skill_level_prefix_resolves_base_gem_and_preserves_level(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        for raw in (
            "Уровень умения 20: Отталкивание",
            "OCR noise Уровень умения 20: Отталкивание",
        ):
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, "repulsion")
                self.assertEqual(match.gem_level, 20)
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, 1)

    def test_truncated_russian_level_prefix_still_resolves_level_20_kalguuran_gems(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        cases = (
            (
                "ювень умения 20: Барьерные приспешники",
                "wardbound minions",
            ),
            (
                "ювень умения 20: Взрывное преображение",
                "explosive transmutation",
            ),
            (
                "умения 20: Барьерные приспешники",
                "wardbound minions",
            ),
        )
        for raw, expected_name in cases:
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, expected_name)
                self.assertEqual(match.gem_level, 20)
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, 1)

    def test_english_skill_level_prefix_resolves_base_gem_and_preserves_level(self):
        translator = RuTranslator(str(self.database_path), language="en")
        for raw in ("Skill Level 20: Repulsion", "Level 20: Repulsion"):
            with self.subTest(raw=raw):
                match, _ = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, "repulsion")
                self.assertEqual(match.gem_level, 20)
                self.assertTrue(match.exact)

    def test_ru_dictionary_level_suffix_is_split_into_separate_metadata(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed("Отталкивание (Level 20)")
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "repulsion")
        self.assertEqual(match.gem_level, 20)

    def test_levelled_names_do_not_fuzzy_match_adjacent_levels(self):
        translator = RuTranslator(str(self.database_path), language="en")
        match, _ = translator.try_translate_detailed("Uncut Skill Gem (Level 10)")
        self.assertIsNone(match)

    def test_leading_five_x_label_is_not_a_quantity_suffix(self):
        translator = RuTranslator(str(self.database_path), language="en")
        match, multiplier = translator.try_translate_detailed("5x Random Currency")
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "5x random currency")
        self.assertEqual(multiplier, 1)

    def test_quantity_parser_supports_old_and_new_formats(self):
        self.assertEqual(split_quantity_suffix("Сфера отмены (З)"), ("Сфера отмены", 3))
        self.assertEqual(split_quantity_suffix("Orb of Annulment x3"), ("Orb of Annulment", 3))
        self.assertEqual(split_quantity_suffix("Orb of Annulment ×4"), ("Orb of Annulment", 4))
        self.assertEqual(
            split_quantity_suffix("Uncut Skill Gem (Level 19)"),
            ("Uncut Skill Gem (Level 19)", 1),
        )

    def test_both_language_category_prefixes_are_removed(self):
        self.assertEqual(strip_category_prefix("OCR Skill: Rain of Blades"), "Rain of Blades")
        self.assertEqual(strip_category_prefix("OCR Поддержка: Сфера отмены"), "Сфера отмены")

    def test_existing_russian_label_wins_a_localization_collision(self):
        self.database_path.write_text(
            json.dumps(
                [
                    {"en": "Warding Rune of Fortification", "ru": "Барьерная руна укрепления"},
                    {"en": "Warding Rune of Reinforcement", "ru": "Барьерная руна укрепления"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed("Барьерная руна укрепления")
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "warding rune of fortification")

    def test_arbitrary_sentence_ending_in_known_item_is_not_suffix_matched(self):
        translator = RuTranslator(str(self.database_path), language="en")
        match, _ = translator.try_translate_detailed("I found an Orb of Annulment")
        self.assertIsNone(match)


if __name__ == "__main__":
    unittest.main()
