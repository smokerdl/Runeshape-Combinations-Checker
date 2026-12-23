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
