from __future__ import annotations

import base64
import gzip
import json
import os
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from settings_window import _KalguuranPriceOverlay as PriceOverlay, KalguuranTradeOverlay


class KalguuranOverlayLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def row(name: str, center_y: int, gem_level: int | None = None):
        return SimpleNamespace(
            name=name,
            gem_level=gem_level,
            center_y=center_y,
            has_price=False,
            divine_value=0.0,
            exalted_value=0.0,
        )

    def setUp(self):
        self.price_overlay = PriceOverlay((100, 200, 400, 320))
        self.trade_overlay = KalguuranTradeOverlay(self.price_overlay, "Forbidden Rites")
        self.price_overlay.show()
        self.app.processEvents()

    def tearDown(self):
        self.trade_overlay.hide()
        self.price_overlay.hide()
        self.app.processEvents()
        self.trade_overlay.deleteLater()
        self.price_overlay.deleteLater()
        self.app.processEvents()

    def test_support_gem_rows_get_buttons_and_no_price_dash(self):
        support_row = self.row("concussive runes", 110)
        self.price_overlay.update_state([support_row], False, False)
        self.trade_overlay.update_state([support_row], False, False)
        self.app.processEvents()
        self.assertEqual(self.trade_overlay.button_count, 1)
        self.assertEqual(self.price_overlay._format_row(support_row)[0], "")
        self.assertEqual(
            self.trade_overlay._buttons[0][1],
            "Сотрясающие руны",
        )

    def test_buttons_follow_the_price_overlay_row_positions(self):
        rows = [
            self.row("orb of alchemy", 60),
            self.row("rain of blades", 110),
            self.row("grim pillars", 170),
        ]
        self.price_overlay.update_state(rows, False, False)
        self.trade_overlay.update_state(rows, False, False)
        self.app.processEvents()

        self.assertEqual(self.trade_overlay.button_count, 2)
        initial = [button[0].y() for button in self.trade_overlay._buttons]
        self.assertEqual(self.trade_overlay.geometry(), self.price_overlay.geometry())

        scrolled_rows = [
            self.row("orb of alchemy", 100),
            self.row("rain of blades", 150),
            self.row("grim pillars", 210),
        ]
        self.price_overlay.update_state(scrolled_rows, False, False)
        self.trade_overlay.update_state(scrolled_rows, False, False)
        self.app.processEvents()

        shifted = [button[0].y() for button in self.trade_overlay._buttons]
        self.assertEqual([new - old for old, new in zip(initial, shifted)], [40, 40])

    def test_button_count_is_exactly_the_number_of_current_gem_rows(self):
        rows = [
            self.row("orb of alchemy", 55),
            self.row("rain of blades", 110),
            self.row("chaos orb", 165),
            self.row("grim pillars", 220),
        ]
        self.price_overlay.update_state(rows, False, False)
        self.trade_overlay.update_state(rows, False, False)
        self.app.processEvents()
        self.assertEqual(self.trade_overlay.button_count, 2)

        rows = [self.row("orb of alchemy", 55), self.row("chaos orb", 110)]
        self.price_overlay.update_state(rows, False, False)
        self.trade_overlay.update_state(rows, False, False)
        self.app.processEvents()
        self.assertEqual(self.trade_overlay.button_count, 0)
        self.assertFalse(self.trade_overlay.isVisible())

    def test_price_overlay_does_not_draw_a_dash_for_kalguuran_gems(self):
        gem_row = self.row("rain of blades", 100)
        self.assertEqual(self.price_overlay._format_row(gem_row)[0], "")

    def test_button_hit_region_and_click_open_the_russian_trade_search(self):
        rows = [self.row("rain of blades", 110)]
        self.price_overlay.update_state(rows, False, False)
        self.trade_overlay.update_state(rows, False, False)
        self.app.processEvents()

        self.assertEqual(self.trade_overlay.button_count, 1)
        rect = self.trade_overlay._buttons[0][0]
        mask = self.trade_overlay.mask()
        self.assertTrue(mask.contains(rect.center()))
        self.assertFalse(mask.contains(QPoint(1, 1)))

        point = QPointF(rect.center())
        press = QMouseEvent(
            QEvent.MouseButtonPress,
            point,
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        release = QMouseEvent(
            QEvent.MouseButtonRelease,
            point,
            Qt.LeftButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        with patch("settings_window.QDesktopServices.openUrl") as open_url:
            self.trade_overlay.mousePressEvent(press)
            self.trade_overlay.mouseReleaseEvent(release)
            open_url.assert_called_once()
            opened_url = open_url.call_args.args[0].toEncoded().data().decode("ascii")
            self.assertIn(
                "https://ru.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/",
                opened_url,
            )
            token = urllib.parse.urlparse(opened_url).path.rsplit("/", 1)[-1]
            token += "=" * (-len(token) % 4)
            payload = json.loads(gzip.decompress(base64.urlsafe_b64decode(token)))
            self.assertNotIn("gem_level", payload["filters"]["misc_filters"]["filters"])

    def test_level_20_skill_button_opens_exact_level_trade_search(self):
        row = self.row("repulsion", 150, gem_level=20)
        self.price_overlay.update_state([row], False, False)
        self.trade_overlay.update_state([row], False, False)
        self.app.processEvents()

        self.assertEqual(self.trade_overlay.button_count, 1)
        self.assertEqual(self.trade_overlay._buttons[0][1:], ("Отталкивание", 20))
        self.assertEqual(self.price_overlay._format_row(row)[0], "")

        rect = self.trade_overlay._buttons[0][0]
        point = QPointF(rect.center())
        press = QMouseEvent(
            QEvent.MouseButtonPress, point, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
        )
        release = QMouseEvent(
            QEvent.MouseButtonRelease, point, Qt.LeftButton, Qt.NoButton, Qt.NoModifier
        )
        with patch("settings_window.QDesktopServices.openUrl") as open_url:
            self.trade_overlay.mousePressEvent(press)
            self.trade_overlay.mouseReleaseEvent(release)
            open_url.assert_called_once()
            opened_url = open_url.call_args.args[0].toEncoded().data().decode("ascii")

        token = urllib.parse.urlparse(opened_url).path.rsplit("/", 1)[-1]
        token += "=" * (-len(token) % 4)
        payload = json.loads(gzip.decompress(base64.urlsafe_b64decode(token)))
        self.assertEqual(payload["type"], "Отталкивание")
        self.assertEqual(
            payload["filters"]["misc_filters"]["filters"]["gem_level"],
            {"min": 20, "max": 20},
        )

    def test_support_button_link_uses_no_gem_filters(self):
        row = self.row("scouring flame", 130)
        self.price_overlay.update_state([row], False, False)
        self.trade_overlay.update_state([row], False, False)
        self.app.processEvents()
        self.assertEqual(self.trade_overlay.button_count, 1)
        self.assertEqual(
            self.trade_overlay._buttons[0][1],
            "Очищающее пламя",
        )

    def test_current_database_alias_cleansing_flame_gets_support_button(self):
        row = self.row("cleansing flame", 130)
        self.price_overlay.update_state([row], False, False)
        self.trade_overlay.update_state([row], False, False)
        self.app.processEvents()
        self.assertEqual(self.trade_overlay.button_count, 1)
        self.assertEqual(
            self.trade_overlay._buttons[0][1],
            "Очищающее пламя",
        )


if __name__ == "__main__":
    unittest.main()
