from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ru_translator import RuTranslator, normalize, split_quantity_suffix, strip_category_prefix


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
                    {"en": "Detonate Living", "ru": "Взрывная агония"},
                    {"en": "Rain of Blades", "ru": "Дождь клинков"},
                    {"en": "Repulsion", "ru": "Отталкивание"},
                    {"en": "Repulsion (Level 20)", "ru": "Отталкивание (Level 20)"},
                    {"en": "Fragments Of The Past", "ru": "Фрагменты прошлого"},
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

    def test_fuzzy_russian_level_marker_recovers_long_reward_rows(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        cases = (
            "Уровень утиения 20: Фрагменты прошлого",
            "Уровень утаения 20: Фрагменты прошлого",
            "Уровень увления 20: Фрагменты прошлого",
        )
        for raw in cases:
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, "fragments of the past")
                self.assertEqual(match.gem_level, 20)
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, 1)

        unrelated, _ = translator.try_translate_detailed(
            "Уровень монстров 79: Фрагменты прошлого"
        )
        self.assertIsNone(unrelated)

        unlevelled, _ = translator.try_translate_detailed(
            "Умение: Фрагменты прошлого"
        )
        self.assertIsNotNone(unlevelled)
        self.assertIsNone(unlevelled.gem_level)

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

    def test_known_rain_of_blades_ocr_confusions_are_repaired_before_lookup(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        cases = (
            ("Умение: Д40>кдь клинков", None),
            ("Умение: ДО>кдь клинков", None),
            ("Уровень умения 20: Д40>кдь клинков", 20),
            ("Уровень умения 20: ДО>кдь юпинков", 20),
        )
        for raw, expected_level in cases:
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, "rain of blades")
                self.assertEqual(match.gem_level, expected_level)
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, 1)

    def test_known_explosive_transmutation_ocr_confusion_is_repaired_with_level(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        cases = (
            ("Умение: Взрывное преобра>кение", None),
            ("ювень умения 20: Взрывное преобра>кение", 20),
        )
        for raw, expected_level in cases:
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, "explosive transmutation")
                self.assertEqual(match.gem_level, expected_level)
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, 1)

    def test_skill_ocr_repairs_do_not_accept_unrelated_names(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        unrelated, _ = translator.try_translate_detailed("Умение: другой текст клинков")
        distinct_skill, _ = translator.try_translate_detailed("Умение: Взрывная агония")
        self.assertIsNone(unrelated)
        self.assertIsNotNone(distinct_skill)
        self.assertEqual(distinct_skill.en_name, "detonate living")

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

    def test_corrupted_level_word_does_not_fuzzy_match_an_adjacent_uncut_gem_level(self):
        self.database_path.write_text(
            json.dumps(
                [
                    {
                        "en": "Uncut Spirit Gem (Level 19)",
                        "ru": (
                            "\u041d\u0435\u043e\u0433\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 "
                            "\u043a\u0430\u043c\u0435\u043d\u044c \u0434\u0443\u0445\u0430 "
                            "(\u0443\u0440\u043e\u0432\u0435\u043d\u044c 19)"
                        ),
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed(
            (
                "\u041d\u0435\u043e\u0433\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 "
                "\u043a\u0430\u043c\u0435\u043d\u044c \u0434\u0443\u0445\u0430 "
                "(\u0443\u0440\u043e\u0432\u0435\u0436 18)"
            )
        )
        self.assertIsNone(match)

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
        self.assertEqual(split_quantity_suffix("Сфера отмены (2"), ("Сфера отмены", 2))
        self.assertEqual(split_quantity_suffix("Сфера отмены (10"), ("Сфера отмены", 10))
        self.assertEqual(split_quantity_suffix("Сфера отмены (З"), ("Сфера отмены", 3))
        self.assertEqual(split_quantity_suffix("Сфера отмены (2,"), ("Сфера отмены (2,", 1))
        self.assertEqual(split_quantity_suffix("Orb of Annulment x3"), ("Orb of Annulment", 3))
        self.assertEqual(split_quantity_suffix("Orb of Annulment ×4"), ("Orb of Annulment", 4))
        self.assertEqual(
            split_quantity_suffix("Uncut Skill Gem (Level 19)"),
            ("Uncut Skill Gem (Level 19)", 1),
        )
        self.assertEqual(
            split_quantity_suffix("Uncut Skill Gem (Level 19"),
            ("Uncut Skill Gem (Level 19", 1),
        )

    def test_truncated_numeric_parenthesis_multiplier_is_recognized(self):
        translator = RuTranslator(str(self.database_path), language="ru")

        for raw, expected_quantity in (
            ("Сфера отмены (2", 2),
            ("Сфера отмены (10", 10),
            ("Сфера отмены (З", 3),
        ):
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, "orb of annulment")
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, expected_quantity)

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


    def test_repository_database_resolves_swift_and_expansive_alloys_separately(self):
        database_path = Path(__file__).resolve().parents[1] / "Runeshape_Combinations.json"
        translator = RuTranslator(str(database_path), language="ru")
        light_label = "\u041b\u0451\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"
        no_diaeresis_label = "\u041b\u0435\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"
        expansive_label = "\u042d\u043a\u0441\u043f\u0430\u043d\u0441\u0438\u0432\u043d\u044b\u0439 \u0441\u043f\u043b\u0430\u0432"

        light_alloy, _ = translator.try_translate_detailed(light_label)
        expansive_alloy, _ = translator.try_translate_detailed(expansive_label)
        no_diaeresis_alloy, _ = translator.try_translate_detailed(no_diaeresis_label)

        self.assertIsNotNone(light_alloy)
        self.assertEqual(light_alloy.en_name, "swift alloy")
        self.assertTrue(light_alloy.exact)

        self.assertIsNotNone(expansive_alloy)
        self.assertEqual(expansive_alloy.en_name, "expansive alloy")
        self.assertTrue(expansive_alloy.exact)

        self.assertIsNotNone(no_diaeresis_alloy)
        self.assertEqual(no_diaeresis_alloy.en_name, "swift alloy")
        self.assertFalse(no_diaeresis_alloy.exact)

    def test_repairs_observed_liberation_rune_ocr_corruption(self):
        database_path = Path(__file__).resolve().parents[1] / "Runeshape_Combinations.json"
        translator = RuTranslator(str(database_path), language="ru")

        match, multiplier = translator.try_translate_detailed("гуна освоб0>кдения (1)")

        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "rune of liberation")
        self.assertTrue(match.exact)
        self.assertEqual(multiplier, 1)

    def test_english_leading_ocr_quantities_resolve_known_rewards(self):
        database_path = Path(__file__).resolve().parents[1] / "Runeshape_Combinations.json"
        translator = RuTranslator(str(database_path), language="en")
        cases = (
            ("3x Perfect Regal Orb", "perfect regal orb", 3),
            ("IOX Chaos Orb", "chaos orb", 10),
            ("i3x Greater Exalted Orb", "greater exalted orb", 13),
            ("lx Rune of Liberation", "rune of liberation", 1),
        )

        for raw, expected_name, expected_quantity in cases:
            with self.subTest(raw=raw):
                match, multiplier = translator.try_translate_detailed(raw)
                self.assertIsNotNone(match)
                self.assertEqual(match.en_name, expected_name)
                self.assertTrue(match.exact)
                self.assertEqual(multiplier, expected_quantity)

    def test_leading_quantity_preserves_uncut_gem_level(self):
        database_path = Path(__file__).resolve().parents[1] / "Runeshape_Combinations.json"
        translator = RuTranslator(str(database_path), language="en")

        match, multiplier = translator.try_translate_detailed(
            "lx Uncut Skill Gem (Level 20)"
        )

        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "uncut skill gem")
        self.assertEqual(match.gem_level, 20)
        self.assertTrue(match.exact)
        self.assertEqual(multiplier, 1)

    def test_repairs_split_english_thaumaturgic_flux_ocr(self):
        database_path = Path(__file__).resolve().parents[1] / "Runeshape_Combinations.json"
        translator = RuTranslator(str(database_path), language="en")

        match, multiplier = translator.try_translate_detailed(
            "lx Thaumatur ic Flux Level 11"
        )

        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "thaumaturgic flux")
        self.assertEqual(match.gem_level, 11)
        self.assertTrue(match.exact)
        self.assertEqual(multiplier, 1)

    def test_repairs_missing_apostrophe_in_greatwolf_rune_ocr(self):
        database_path = Path(__file__).resolve().parents[1] / "Runeshape_Combinations.json"
        translator = RuTranslator(str(database_path), language="en")

        match, multiplier = translator.try_translate_detailed(
            "lx The Greatwolfs Rune of Claws"
        )

        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "the greatwolf s rune of claws")
        self.assertTrue(match.exact)
        self.assertEqual(multiplier, 1)


    def test_normalize_composes_decomposed_cyrillic_yo(self):
        composed = "\u041b\u0451\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"
        decomposed = "\u041b\u0435\u0308\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"
        self.assertEqual(normalize(decomposed), normalize(composed))

    def test_russian_folded_lookup_treats_yo_and_e_as_equivalent(self):
        entries = json.loads(self.database_path.read_text(encoding="utf-8"))
        entries.append(
            {"en": "Swift Alloy", "ru": "\u041b\u0451\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"}
        )
        self.database_path.write_text(
            json.dumps(entries, ensure_ascii=False), encoding="utf-8"
        )
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed(
            "\u041b\u0435\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "swift alloy")
        self.assertEqual(match.method, "folded")

    def test_russian_folded_lookup_repairs_mixed_latin_glyphs(self):
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed(
            "C\u0444\u0435\u0440\u0430 o\u0442\u043c\u0435\u043d\u044b"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "orb of annulment")
        self.assertEqual(match.method, "folded")
        self.assertFalse(match.exact)

    def test_ambiguous_russian_folded_key_is_rejected(self):
        self.database_path.write_text(
            json.dumps(
                [
                    {"en": "Swift Alloy", "ru": "\u041b\u0451\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"},
                    {"en": "Alternative Light Alloy", "ru": "\u041b\u0435\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed(
            "\u041b\u0435\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "alternative light alloy")

        mixed_script, _ = translator.try_translate_detailed(
            "\u041b\u0435\u0433\u043a\u0438\u0439 \u0441\u043f\u043b\u0430\u0432".replace(
                "\u0435", "e", 1
            )
        )
        self.assertIsNone(mixed_script)

    def test_generic_split_zhe_ocr_confusion_is_repaired_before_fuzzy(self):
        entries = json.loads(self.database_path.read_text(encoding="utf-8"))
        entries.append(
            {"en": "Rune of Vitality", "ru": "\u0420\u0443\u043d\u0430 \u0436\u0438\u0432\u0443\u0447\u0435\u0441\u0442\u0438"}
        )
        self.database_path.write_text(
            json.dumps(entries, ensure_ascii=False), encoding="utf-8"
        )
        translator = RuTranslator(str(self.database_path), language="ru")
        match, _ = translator.try_translate_detailed(
            "\u0420\u0443\u043d\u0430 >\u043a\u0438\u0432\u0443\u0447\u0435\u0441\u0442\u0438"
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.en_name, "rune of vitality")
        self.assertTrue(match.exact)
        self.assertEqual(match.method, "exact")

    def test_cyrillic_x_is_supported_in_leading_and_trailing_quantities(self):
        translator = RuTranslator(str(self.database_path), language="ru")

        trailing, trailing_quantity = translator.try_translate_detailed(
            "\u0421\u0444\u0435\u0440\u0430 \u043e\u0442\u043c\u0435\u043d\u044b \u04453"
        )
        self.assertIsNotNone(trailing)
        self.assertEqual(trailing.en_name, "orb of annulment")
        self.assertEqual(trailing_quantity, 3)

        leading, leading_quantity = translator.try_translate_detailed(
            "3\u0445 \u0421\u0444\u0435\u0440\u0430 \u043e\u0442\u043c\u0435\u043d\u044b"
        )
        self.assertIsNotNone(leading)
        self.assertEqual(leading.en_name, "orb of annulment")
        self.assertEqual(leading_quantity, 3)



if __name__ == "__main__":
    unittest.main()
