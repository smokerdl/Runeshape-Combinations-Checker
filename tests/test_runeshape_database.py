from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runeshape_database import (
    check_database,
    find_missing_records,
    merge_database,
    parse_source_page,
    update_database,
)


def _page(locale: str, rows: list[tuple[str, str, str]]) -> str:
    heading = "Runeshape Combinations" if locale == "en" else "Рунотворческие комбинации"
    cards = []
    for slug, name, quantity in rows:
        if slug:
            label = f'<span><a class="whiteitem" href="{slug}">{name}</a>{quantity}</span>'
        else:
            label = f"<span>{name}{quantity}</span>"
        cards.append(f'<div class="col"><div>{label}</div></div>')
    return (
        '<div class="card mb-2">'
        f'<h5 class="card-header">{heading} /{len(rows)}</h5>'
        '<form></form>'
        '<div class="row row-cols-1 row-cols-lg-3" id="test-list">'
        + "".join(cards)
        + "</div></div>"
    )


class RuneshapeDatabaseTests(unittest.TestCase):
    def test_parse_page_uses_reward_name_and_removes_only_trailing_stack_count(self):
        html = _page(
            "en",
            [
                ("Orb_of_Annulment", "Orb of Annulment", " x3"),
                ("", "5x Random Currency", ""),
            ],
        )
        count, rows = parse_source_page(html, "en")
        self.assertEqual(count, 2)
        self.assertEqual([row.name for row in rows], ["Orb of Annulment", "5x Random Currency"])
        self.assertEqual(rows[0].slug, "Orb_of_Annulment")
        self.assertIsNone(rows[1].slug)

    def test_merge_preserves_old_entries_and_adds_new_unique_names(self):
        existing = [
            {"en": "Aldur's Legacy", "ru": "Наследие Альдура"},
            {"en": "Legacy Reward", "ru": "Старый перевод"},
        ]
        source = [
            {"en": "Aldur's Legacy", "ru": "Изменённый перевод"},
            {"en": "New Rune", "ru": "Новая руна"},
        ]
        merged, added = merge_database(existing, source)
        self.assertEqual(added, 1)
        self.assertEqual(merged[:2], existing)
        self.assertIn({"en": "Legacy Reward", "ru": "Старый перевод"}, merged)
        self.assertIn({"en": "Aldur's Legacy", "ru": "Наследие Альдура"}, merged)
        self.assertNotIn({"en": "Aldur's Legacy", "ru": "Изменённый перевод"}, merged)
        self.assertIn({"en": "New Rune", "ru": "Новая руна"}, merged)

    def test_missing_records_compares_by_canonical_english_name(self):
        existing = [{"en": "Orb of Annulment", "ru": "Сфера отмены"}]
        source = [
            {"en": "Orb of Annulment", "ru": "Другая локализация"},
            {"en": "New Rune", "ru": "Новая руна"},
        ]
        self.assertEqual(find_missing_records(existing, source), [source[1]])


    def test_parser_refuses_incomplete_or_mismatched_page(self):
        html = _page("en", [("New_Rune", "New Rune", "")])
        html = html.replace("Runeshape Combinations /1", "Runeshape Combinations /2")
        with self.assertRaises(ValueError):
            parse_source_page(html, "en")

    def test_startup_check_reports_new_and_legacy_only_records(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Runeshape_Combinations.json"
            path.write_text(
                json.dumps(
                    [
                        {"en": "Old Rune", "ru": "Старая руна"},
                        {"en": "Existing Rune", "ru": "Существующая руна"},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            source_records = [
                {"en": "Existing Rune", "ru": "Существующая руна"},
                {"en": "New Rune", "ru": "Новая руна"},
            ]
            source = {
                "records": source_records,
                "source_rows": 2,
                "unique_records": 2,
            }
            with patch("runeshape_database.fetch_source_pages", return_value=source):
                result = check_database(path)

            self.assertEqual(result["missing_count"], 1)
            self.assertEqual(result["legacy_only_count"], 1)
            self.assertFalse(result["source_has_more"])
            self.assertEqual(result["missing"], [source_records[1]])

    def test_startup_check_offers_update_only_when_source_unique_count_is_greater(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Runeshape_Combinations.json"
            path.write_text(
                json.dumps([{"en": "Existing Rune", "ru": "Существующая руна"}], ensure_ascii=False),
                encoding="utf-8",
            )
            source_records = [
                {"en": "Existing Rune", "ru": "Существующая руна"},
                {"en": "New Rune", "ru": "Новая руна"},
            ]
            source = {
                "records": source_records,
                "source_rows": 2,
                "unique_records": 2,
            }
            with patch("runeshape_database.fetch_source_pages", return_value=source):
                result = check_database(path)

            self.assertTrue(result["source_has_more"])
            self.assertEqual(result["missing_count"], 1)

    def test_update_creates_backup_and_keeps_json_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Runeshape_Combinations.json"
            original = [{"en": "Old Rune", "ru": "Старая руна"}]
            path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
            result = update_database(
                path,
                [
                    {"en": "Old Rune", "ru": "Не менять"},
                    {"en": "New Rune", "ru": "Новая руна"},
                ],
            )
            self.assertEqual(result["added_count"], 1)
            self.assertTrue(path.with_suffix(".json.bak").exists())
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved[0], {"en": "Old Rune", "ru": "Старая руна"})
            self.assertIn({"en": "New Rune", "ru": "Новая руна"}, saved)
            self.assertTrue(all(set(item) == {"en", "ru"} for item in saved))


if __name__ == "__main__":
    unittest.main()
