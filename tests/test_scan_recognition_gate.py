from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ocr_scanner import OcrRow
from price_repository import PriceEntry
from ru_translator import RuTranslator
from scan_engine import PriceRow, ScanEngine, _resolve_price


class FakePriceRepository:
    def __init__(self):
        self.prices = {
            "orb of annulment": PriceEntry(1.0, 10.0),
            "uncut skill gem level 19": PriceEntry(0.19, 1.9),
            "uncut skill gem level 20": PriceEntry(0.20, 2.0),
            "uncut spirit gem level 19": PriceEntry(0.29, 2.9),
            "uncut spirit gem level 20": PriceEntry(0.30, 3.0),
            "olroth s saga": PriceEntry(0.3565, 103.9),
            "vorana s saga": PriceEntry(0.07176, 20.9),
            "uhtred s saga": PriceEntry(0.6165, 179.6),
            "medved s saga": PriceEntry(0.3033, 88.4),
        }


class ScanRecognitionGateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "database.json"
        self.database_path.write_text(
            '[{"en":"Orb of Annulment","ru":"Сфера отмены"},'
            '{"en":"New Rune","ru":"Новая руна"},'
            '{"en":"Unique Quarterstaff","ru":"Уникальный боевой посох"},'
            '{"en":"Wardbound Minions","ru":"Барьерные приспешники"},'
            '{"en":"Explosive Transmutation","ru":"Взрывное преображение"},'
            '{"en":"Olroth\'s Saga","ru":"Сага Олрота"},'
            '{"en":"Vorana\'s Saga","ru":"Сага Вораны"},'
            '{"en":"Uhtred\'s Saga","ru":"Сага Утреда"},'
            '{"en":"Medved\'s Saga","ru":"Сага Медведя"},'
            '{"en":"Repulsion","ru":"Отталкивание"},'
            '{"en":"Runic Reprieve","ru":"Рунное отведение"},'
            '{"en":"Fragments of the Past","ru":"Фрагменты прошлого"},'
            '{"en":"Healing Runes","ru":"Исцеляющие руны"}]',
            encoding="utf-8",
        )
        self.translator = RuTranslator(str(self.database_path), language="en")
        self.engine = ScanEngine(
            region=(0, 0, 300, 200),
            tessdata_dir="",
            json_path=str(self.database_path),
            price_repo=FakePriceRepository(),
            log_path=str(Path(self.temp_dir.name) / "scan.log"),
            language="en",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_unrelated_text_never_becomes_a_overlay_row(self):
        rows = self.engine._build_price_rows(
            [OcrRow("Random unrelated text", "random unrelated text", 80, 90.0)],
            self.translator,
        )
        self.assertEqual(rows, [])

    def test_known_reward_is_recognized_even_when_price_is_missing(self):
        rows = self.engine._build_price_rows(
            [OcrRow("New Rune", "new rune", 80, 90.0)],
            self.translator,
        )
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].recognized)
        self.assertFalse(rows[0].has_price)
        self.assertEqual(rows[0].name, "new rune")

    def test_saga_rewards_resolve_to_ritual_market_prices(self):
        samples = (
            ("Сага Олрота (1)", "olroth s saga", 0.3565),
            ("Сага Вораны (1)", "vorana s saga", 0.07176),
            ("Сага Утреда (1)", "uhtred s saga", 0.6165),
            ("Сага Медведя (1)", "medved s saga", 0.3033),
        )
        ocr_rows = [
            OcrRow(raw, raw, 80 + index * 30, 90.0)
            for index, (raw, _name, _price) in enumerate(samples)
        ]

        rows = self.engine._build_price_rows(ocr_rows, self.translator)

        self.assertEqual(len(rows), len(samples))
        resolved = {row.name: row for row in rows}
        for _raw, name, expected_divine in samples:
            with self.subTest(name=name):
                row = resolved[name]
                self.assertTrue(row.recognized)
                self.assertTrue(row.has_price)
                self.assertTrue(row.exact_match)
                self.assertAlmostEqual(row.divine_value, expected_divine)

    def test_unlevelled_skill_remains_unlevelled_through_the_full_scan_pipeline(self):
        rows = self.engine._build_price_rows(
            [OcrRow("Отталкивание", "отталкивание", 80, 90.0)],
            self.translator,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].name, "repulsion")
        self.assertIsNone(rows[0].gem_level)

    def test_level_20_skill_gem_prefix_survives_the_full_scan_pipeline(self):
        rows = self.engine._build_price_rows(
            [
                OcrRow(
                    "Уровень умения 20: Отталкивание",
                    "уровень умения 20 отталкивание",
                    80,
                    90.0,
                )
            ],
            self.translator,
        )
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].recognized)
        self.assertTrue(rows[0].recognition_exact)
        self.assertFalse(rows[0].has_price)
        self.assertEqual(rows[0].name, "repulsion")
        self.assertEqual(rows[0].gem_level, 20)

    def test_truncated_russian_level_prefix_survives_the_full_scan_pipeline(self):
        rows = self.engine._build_price_rows(
            [
                OcrRow(
                    "ювень умения 20: Барьерные приспешники",
                    "ювень умения 20 барьерные приспешники",
                    80,
                    90.0,
                ),
                OcrRow(
                    "ювень умения 20: Взрывное преображение",
                    "ювень умения 20 взрывное преображение",
                    160,
                    90.0,
                ),
            ],
            self.translator,
        )
        self.assertEqual(len(rows), 2)
        resolved = {row.name: row for row in rows}
        for name in ("wardbound minions", "explosive transmutation"):
            with self.subTest(name=name):
                row = resolved[name]
                self.assertTrue(row.recognized)
                self.assertTrue(row.recognition_exact)
                self.assertFalse(row.has_price)
                self.assertEqual(row.gem_level, 20)

    def test_all_four_uncut_gem_level_19_20_variants_resolve_their_own_prices(self):
        samples = (
            (
                (
                    "\u043e\u0433\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 "
                    "\u043a\u0430\u043c\u0435\u043d\u044c \u0443\u043c\u0435\u043d\u0438\u044f "
                    "(\u0443\u0440\u043e\u0432\u0435\u043d\u044c 20) (1)"
                ),
                "uncut skill gem",
                20,
            ),
            (
                (
                    "\u041d\u0435\u043e\u0433\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 "
                    "\u043a\u0430\u043c\u0435\u043d\u044c \u0440\u0435\u043d\u0438\u044f "
                    "(\u0443\u0440\u043e\u0432\u0435\u043d\u044c 19) (1)"
                ),
                "uncut skill gem",
                19,
            ),
            (
                (
                    "\u041d\u0435\u043e\u0433\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 "
                    "\u043a\u0430\u043c\u0435\u043d\u044c \u0434\u0443\u0445\u0430 "
                    "(\u0443\u0440\u043e\u0432\u0435\u043d\u044c 20) (1)"
                ),
                "uncut spirit gem",
                20,
            ),
            (
                (
                    "\u041d\u0435\u043e\u0433\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u0439 "
                    "\u043a\u0430\u043c\u0435\u044e \u0434\u0443\u0445\u0430 "
                    "(\u0443\u0440\u043e\u0432\u0435\u0436 19) (1)"
                ),
                "uncut spirit gem",
                19,
            ),
        )
        ocr_rows = [
            OcrRow(raw, raw, 80 + index * 30, 90.0)
            for index, (raw, _name, _level) in enumerate(samples)
        ]

        rows = self.engine._build_price_rows(ocr_rows, self.translator)

        self.assertEqual(len(rows), 4)
        resolved = {(row.name, row.gem_level): row for row in rows}
        for _raw, name, level in samples:
            with self.subTest(name=name, level=level):
                row = resolved[(name, level)]
                self.assertTrue(row.recognized)
                self.assertTrue(row.has_price)
                self.assertFalse(row.recognition_exact)
                self.assertGreater(row.divine_value, 0)

    def test_level_20_price_lookup_never_falls_back_to_unlevelled_or_level_19(self):
        prices = {
            "repulsion": PriceEntry(1.0, 10.0),
            "repulsion level 19": PriceEntry(2.0, 20.0),
            "repulsion level 20": PriceEntry(3.0, 30.0),
        }
        entry, exact = _resolve_price("repulsion", prices, gem_level=20)
        self.assertEqual(entry, PriceEntry(3.0, 30.0))
        self.assertTrue(exact)

        missing_entry, missing_exact = _resolve_price(
            "repulsion", {"repulsion": prices["repulsion"]}, gem_level=20
        )
        self.assertIsNone(missing_entry)
        self.assertFalse(missing_exact)

    def test_same_gem_at_different_levels_are_distinct_row_identities(self):
        slots = {}
        unlevelled = PriceRow(
            center_y=80,
            ocr_text="Отталкивание",
            name="repulsion",
            multiplier=1,
            has_price=False,
            gem_level=None,
        )
        level_20 = PriceRow(
            center_y=80,
            ocr_text="Уровень умения 20: Отталкивание",
            name="repulsion",
            multiplier=1,
            has_price=False,
            gem_level=20,
        )

        self.engine._merge_rows(slots, [unlevelled])
        self.assertIsNone(self.engine._collect_display_rows(slots)[0].gem_level)
        self.engine._merge_rows(slots, [level_20])
        displayed = self.engine._collect_display_rows(slots)
        self.assertEqual(len(displayed), 1)
        self.assertEqual(displayed[0].name, "repulsion")
        self.assertEqual(displayed[0].gem_level, 20)

    def test_fuzzy_candidate_is_not_displayed_until_second_matching_scan(self):
        slot_rows = {}
        candidate = PriceRow(
            center_y=80,
            ocr_text="Orb annulment",
            name="orb of annulment",
            multiplier=1,
            has_price=True,
            divine_value=1.0,
            exalted_value=10.0,
            exact_match=True,
            recognition_exact=False,
        )

        self.engine._merge_rows(slot_rows, [candidate])
        self.assertEqual(self.engine._collect_display_rows(slot_rows), [])

        self.engine._merge_rows(slot_rows, [candidate])
        self.assertEqual(len(self.engine._collect_display_rows(slot_rows)), 1)

    def test_script_fallback_fuzzy_candidate_still_requires_two_matching_scans(self):
        russian_translator = RuTranslator(str(self.database_path), language="ru")
        rows = self.engine._build_price_rows(
            [OcrRow("Un±que Quarterstafft", "un±que quarterstafft", 80, 90.0)],
            russian_translator,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].name, "unique quarterstaff")
        self.assertFalse(rows[0].recognition_exact)
        self.assertFalse(rows[0].has_price)

        slot_rows = {}
        self.engine._merge_rows(slot_rows, rows)
        self.assertEqual(self.engine._collect_display_rows(slot_rows), [])

        self.engine._merge_rows(slot_rows, rows)
        self.assertEqual(len(self.engine._collect_display_rows(slot_rows)), 1)

    def test_focused_retry_recovers_a_missed_level_20_name(self):
        russian_translator = RuTranslator(str(self.database_path), language="ru")
        original = OcrRow(
            "Уровень умения 20: гунное отведение",
            "уровень умения 20 гунное отведение",
            80,
            90.0,
        )
        focused = OcrRow(
            "Уровень умения 20: Рунное отведение",
            "уровень умения 20 рунное отведение",
            80,
            90.0,
        )

        class FakeScanner:
            def retry_row(self, _image, _center_y):
                return [focused]

        recovered = self.engine._recover_unmatched_rows(
            FakeScanner(), None, [original], russian_translator
        )
        rows = self.engine._build_price_rows(recovered, russian_translator)

        self.assertEqual([row.name for row in rows], ["runic reprieve"])
        self.assertEqual(rows[0].gem_level, 20)
        self.assertEqual(rows[0].ocr_text, focused.raw_text)

    def test_focused_retry_recovers_fragments_of_the_past_but_preserves_level(self):
        russian_translator = RuTranslator(str(self.database_path), language="ru")
        original = OcrRow(
            "Уровень 20: Фрагтиенты прошлого",
            "уровень 20 фрагтиенты прошлого",
            120,
            90.0,
        )
        focused = OcrRow(
            "Уровень умения 20: Фрагменты прошлого",
            "уровень умения 20 фрагменты прошлого",
            120,
            90.0,
        )

        class FakeScanner:
            def retry_row(self, _image, _center_y):
                return [focused]

        recovered = self.engine._recover_unmatched_rows(
            FakeScanner(), None, [original], russian_translator
        )
        rows = self.engine._build_price_rows(recovered, russian_translator)

        self.assertEqual([row.name for row in rows], ["fragments of the past"])
        self.assertEqual(rows[0].gem_level, 20)

    def test_sharpened_focused_fallback_recovers_row_after_standard_retry_fails(self):
        original = OcrRow(
            "Уровень 20: Фг»гменты грошлого",
            "уровень 20 фг гменты грошлого",
            160,
            90.0,
        )
        sharpened = OcrRow(
            "Уровень умения 20: Фрагменты прошлого",
            "уровень умения 20 фрагменты прошлого",
            160,
            90.0,
        )

        class FakeScanner:
            standard_calls = 0
            sharpened_calls = 0

            def retry_row(self, _image, _center_y):
                self.standard_calls += 1
                return []

            def retry_row_sharpened(self, _image, _center_y):
                self.sharpened_calls += 1
                return [sharpened]

        scanner = FakeScanner()
        russian_translator = RuTranslator(str(self.database_path), language="ru")
        recovered = self.engine._recover_unmatched_rows(
            scanner, None, [original], russian_translator
        )
        rows = self.engine._build_price_rows(recovered, russian_translator)

        self.assertEqual(scanner.standard_calls, 1)
        self.assertEqual(scanner.sharpened_calls, 1)
        self.assertEqual([row.name for row in rows], ["fragments of the past"])
        self.assertEqual(rows[0].gem_level, 20)
        self.assertEqual(rows[0].ocr_text, sharpened.raw_text)

    def test_sharpened_fallback_is_skipped_for_non_levelled_unknown_rows(self):
        original = OcrRow(
            "Unrecognized long reward text",
            "unrecognized long reward text",
            160,
            90.0,
        )

        class FakeScanner:
            standard_calls = 0

            def retry_row(self, _image, _center_y):
                self.standard_calls += 1
                return []

            def retry_row_sharpened(self, _image, _center_y):
                raise AssertionError("sharpened retry must be level-row only")

        scanner = FakeScanner()
        recovered = self.engine._recover_unmatched_rows(
            scanner, None, [original], self.translator
        )
        self.assertEqual(scanner.standard_calls, 1)
        self.assertEqual(recovered, [original])

    def test_conflicting_focused_retries_are_rejected(self):
        russian_translator = RuTranslator(str(self.database_path), language="ru")
        original = OcrRow(
            "Уровень 20: неизвестное название",
            "уровень 20 неизвестное название",
            160,
            90.0,
        )
        conflicting = [
            OcrRow(
                "Уровень умения 20: Рунное отведение",
                "уровень умения 20 рунное отведение",
                160,
                90.0,
            ),
            OcrRow(
                "Уровень умения 20: Фрагменты прошлого",
                "уровень умения 20 фрагменты прошлого",
                160,
                90.0,
            ),
        ]

        class FakeScanner:
            def retry_row(self, _image, _center_y):
                return conflicting

        recovered = self.engine._recover_unmatched_rows(
            FakeScanner(), None, [original], russian_translator
        )
        self.assertEqual(recovered, [original])
        self.assertEqual(self.engine._build_price_rows(recovered, russian_translator), [])

    def test_empty_recognition_pass_keeps_row_after_one_miss_and_evicts_after_two(self):
        slot_rows = {}
        recognized = PriceRow(
            center_y=80,
            ocr_text="Orb of Annulment",
            name="orb of annulment",
            multiplier=1,
            has_price=True,
            divine_value=1.0,
            exalted_value=10.0,
            exact_match=True,
            recognition_exact=True,
        )
        self.engine._merge_rows(slot_rows, [recognized])
        self.assertEqual(len(self.engine._collect_display_rows(slot_rows)), 1)
        self.engine._merge_rows(slot_rows, [])
        self.assertEqual(
            [row.name for row in self.engine._collect_display_rows(slot_rows)],
            ["orb of annulment"],
        )
        self.engine._merge_rows(slot_rows, [])
        self.assertEqual(self.engine._collect_display_rows(slot_rows), [])

    def test_new_scrolled_row_replaces_old_unmatched_row_after_two_scans(self):
        slot_rows = {}
        previous = PriceRow(
            center_y=80,
            ocr_text="Orb of Annulment",
            name="orb of annulment",
            multiplier=1,
            has_price=True,
            divine_value=1.0,
            exalted_value=10.0,
            exact_match=True,
            recognition_exact=True,
        )
        current = PriceRow(
            center_y=110,
            ocr_text="New Rune",
            name="new rune",
            multiplier=1,
            has_price=False,
            recognition_exact=True,
        )

        self.engine._merge_rows(slot_rows, [previous])
        self.assertEqual(
            [row.name for row in self.engine._collect_display_rows(slot_rows)],
            ["orb of annulment"],
        )

        # A scroll moves the new line outside the old slot's Y tolerance.
        # The newly recognized row should be shown without retaining the stale one.
        self.engine._merge_rows(slot_rows, [current])
        self.assertEqual(
            [row.name for row in self.engine._collect_display_rows(slot_rows)],
            ["orb of annulment", "new rune"],
        )

        self.engine._merge_rows(slot_rows, [current])
        self.assertEqual(
            [row.name for row in self.engine._collect_display_rows(slot_rows)],
            ["new rune"],
        )


if __name__ == "__main__":
    unittest.main()
