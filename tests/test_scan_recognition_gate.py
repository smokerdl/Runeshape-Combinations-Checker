from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ocr_scanner import OcrRow
from price_repository import PriceEntry
from ru_translator import RuTranslator
from scan_engine import PriceRow, ScanEngine


class FakePriceRepository:
    def __init__(self):
        self.prices = {"orb of annulment": PriceEntry(1.0, 10.0)}


class ScanRecognitionGateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "database.json"
        self.database_path.write_text(
            '[{"en":"Orb of Annulment","ru":"Сфера отмены"},'
            '{"en":"New Rune","ru":"Новая руна"}]',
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

    def test_empty_recognition_pass_evicts_stale_rows(self):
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
        self.engine._merge_rows(slot_rows, [])
        self.assertEqual(self.engine._collect_display_rows(slot_rows), [])


if __name__ == "__main__":
    unittest.main()
