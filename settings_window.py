"""
settings_window.py

Оверлей в трее: при запуске разворачивается в правом нижнем углу экрана
(над панелью задач), имитируя системные флайауты Windows.
Дизайн полностью адаптирован под графический стиль Path of Exile 2.
Стандартное окно ОС скрыто, перетаскивание отключено для интеграции с треем.
"""
from __future__ import annotations

import os
import sys
import math
import base64
import gzip
import json
import re
import urllib.parse
from pathlib import Path
from typing import Iterable, TypeVar

from PySide6.QtCore import QEvent, QUrl, Qt, Signal, QObject, QThread, QTimer, QRect, QPoint
from PySide6.QtGui import (
    QIcon, QPixmap, QPainter, QColor, QKeySequence, QFont, QPen, QBrush,
    QLinearGradient, QPainterPath, QDesktopServices, QRegion
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton,
    QSystemTrayIcon, QMenu, QApplication, QKeySequenceEdit, QFrame, QMessageBox
)

from pynput import keyboard as kb

# Предполагается, что эти модули существуют в вашем проекте
import config as config_module
from config import AppConfig, AVAILABLE_LEAGUES, DEFAULT_HOTKEY, CLIENT_LANGUAGES
from calibration import run_calibration
from price_repository import PriceRepository
from scan_engine import ScanEngine, PriceRow
from overlay import PriceOverlay
from runeshape_database import check_database, update_database

TESSDATA_DIR = "tessdata"
JSON_PATH = "Runeshape_Combinations.json"
DATABASE_PATH = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / JSON_PATH
LOG_PATH = "scan_log.txt"

# --- Константы стилей PoE2 ---
POE_BG_COLOR = QColor("#121212")
POE_FRAME_COLOR = QColor("#8B6914")
POE_TEXT_GOLD = QColor("#FFD700")
POE_TEXT_GREY = QColor("#A0A0A0")
POE_BTN_BG_TOP = QColor("#4D4D4D")
POE_BTN_BG_BOTTOM = QColor("#2D2D2D")

# Шрифты
POE_FONT_SERIF = "Georgia"
POE_FONT_SANS = "Verdana"


def _make_tray_icon() -> QIcon:
    """Загрузка официальной иконки логотипа приложения по абсолютному пути."""
    base_dir = os.path.dirname(os.path.abspath(__file__))

    for name in ["logo.png", "logo.webp", "logo.ico", "Logo.png", "Logo.webp", "Logo.ico"]:
        for folder in ["icons", ""]:
            path = os.path.join(base_dir, folder, name)
            if os.path.exists(path):
                icon = QIcon(path)
                if not icon.isNull():
                    return icon

    pix = QPixmap(32, 32)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)

    painter.setBrush(QColor("#8B6914"))
    painter.setPen(QColor("#FFD700"))
    painter.drawEllipse(1, 1, 30, 30)

    painter.setPen(QPen(QColor("#B8860B"), 1))
    painter.drawEllipse(3, 3, 26, 26)

    painter.setPen(QColor("#FFD700"))
    font_rune = QFont(POE_FONT_SANS, 7)
    painter.setFont(font_rune)
    runes = ["ᚱ", "ᚢ", "ᚾ", "", "ᛋ", "ᚼ", "ᚷ", "ᛚ"]
    for i in range(8):
        angle = i * 45
        x = 16 + 11 * math.cos(math.radians(angle - 90))
        y = 16 + 11 * math.sin(math.radians(angle - 90))
        painter.drawText(QPoint(int(x - 3), int(y + 3)), runes[i])

    painter.setPen(QColor("#FFD700"))
    font_r = QFont(POE_FONT_SERIF, 16, QFont.Bold)
    painter.setFont(font_r)
    painter.drawText(pix.rect(), Qt.AlignCenter, "R")
    painter.end()
    return QIcon(pix)


# --- Kalguuran Skill/Support Gem Trade links and dynamically positioned buttons ---
KALGUURAN_GEMS: tuple[tuple[str, str], ...] = (
    ("Rain of Blades", "Дождь клинков"),
    ("Wardbound Minions", "Барьерные приспешники"),
    ("Voltaic Barrier", "Электрический барьер"),
    ("Hollow Shell", "Пустая оболочка"),
    ("Explosive Transmutation", "Взрывное преображение"),
    ("Animus Splinters", "Осколки анимы"),
    ("Skyfall", "Падение небес"),
    ("Triskelion Cascade", "Каскад Трискелиона"),
    ("Refutation", "Отвержение"),
    ("Runic Reprieve", "Рунное отведение"),
    ("Leylines", "Силовые линии"),
    ("Animus Exchange", "Обмен анимой"),
    ("Verisium Manifestations", "Веризиевые проявления"),
    ("Powered by Verisium", "Питание веризием"),
    ("Remnants of Kalguur", "Реликты Калгуура"),
    ("Grim Pillars", "Мрачные столпы"),
    ("Bitter Dead", "Стылые трупы"),
    ("Conductive Runes", "Проводящие руны"),
    ("Repulsion", "Отталкивание"),
    ("Frostflame Nova", "Кольцо морозного пламени"),
    ("Fragments Of The Past", "Фрагменты прошлого"),
    ("Eternal March", "Вечный марш"),
    ("Detonate Living", "Взрывная агония"),
)
KALGUURAN_SUPPORT_GEMS: tuple[tuple[str, str], ...] = (
    ("Concussive Runes", "Сотрясающие руны"),
    ("Fist Of Kalguur", "Кулак Калгуура"),
    ("Healing Runes", "Исцеляющие руны"),
    ("Runeforged Blades", "Руннокованые клинки"),
    ("Runic Extraction", "Рунное извлечение"),
    ("Runic Infusion", "Рунное насыщение"),
    ("Scouring Flame", "Очищающее пламя"),
)
SUPPORT_GEMS = KALGUURAN_SUPPORT_GEMS
ALL_KALGUURAN_GEMS = KALGUURAN_GEMS + KALGUURAN_SUPPORT_GEMS
GEMS = KALGUURAN_GEMS
TRADE_WEB_BASE = "https://ru.pathofexile.com/trade2/search/poe2"


def _normalize_kalguuran_name(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(name).lower()).split())


_KALGUURAN_NAME_MAP = {
    _normalize_kalguuran_name(english): russian
    for english, russian in ALL_KALGUURAN_GEMS
}
# The current combinations database calls this reward "Cleansing Flame";
# older Kalguuran gem lists used "Scouring Flame" for the same Russian label.
_KALGUURAN_NAME_MAP[_normalize_kalguuran_name("Cleansing Flame")] = "Очищающее пламя"

_KALGUURAN_SUPPORT_RUSSIAN_NAMES = {
    " ".join(russian.casefold().split())
    for _english, russian in KALGUURAN_SUPPORT_GEMS
}


def kalguuran_gem_details(
    english_name: str,
    gem_level: int | None = None,
) -> tuple[str, int | None] | None:
    """Resolve the gem by its canonical name; keep level as separate metadata."""
    russian_name = _KALGUURAN_NAME_MAP.get(_normalize_kalguuran_name(english_name))
    if russian_name is None:
        return None
    level = int(gem_level) if gem_level is not None else None
    if level is not None and level < 1:
        return None
    return russian_name, level


def russian_name_for_gem(english_name: str) -> str | None:
    details = kalguuran_gem_details(english_name)
    return details[0] if details is not None else None


def is_kalguuran_gem(english_name: str) -> bool:
    return kalguuran_gem_details(english_name) is not None


_T = TypeVar("_T")


def select_kalguuran_rows(rows: Iterable[_T]) -> list[tuple[_T, str, int | None]]:
    """Select current Kalguuran rows with their Russian name and optional level."""
    selected: list[tuple[_T, str, int | None]] = []
    for row in rows:
        details = kalguuran_gem_details(
            getattr(row, "name", ""),
            getattr(row, "gem_level", None),
        )
        if details is not None:
            russian_name, level = details
            selected.append((row, russian_name, level))
    return selected


def build_trade_query(russian_name: str, level: int | None = None) -> dict:
    """Build Trade2 search JSON; support gems deliberately have no item filters."""
    query = {
        "status": {"option": "securable"},
        "stats": [{"type": "and", "filters": []}],
        "type": russian_name,
    }
    normalized_name = " ".join(str(russian_name).casefold().split())
    if normalized_name in _KALGUURAN_SUPPORT_RUSSIAN_NAMES:
        return query

    misc_filters = {"corrupted": {"option": "false"}}
    if level is not None:
        misc_filters["gem_level"] = {"min": int(level), "max": int(level)}
    query["filters"] = {
        "type_filters": {"filters": {"quality": {"min": 0, "max": 0}}},
        "misc_filters": {"filters": misc_filters},
    }
    return query


def encode_trade_query(query: dict) -> str:
    """Trade2 path token: base64url(gzip(JSON(query))), without Base64 padding."""
    raw = json.dumps(query, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed = gzip.compress(raw, mtime=0)
    return base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")


def build_trade_url(russian_name: str, league: str, level: int | None = None) -> str:
    """Build a local official Trade2 link using the league from active app config."""
    if not isinstance(league, str) or not league.strip():
        raise ValueError("League must be a non-empty string")
    token = encode_trade_query(build_trade_query(russian_name, level=level))
    return f"{TRADE_WEB_BASE}/{urllib.parse.quote(league.strip(), safe='')}/{token}"


def build_catalog_urls(league: str, level: int | None = None) -> dict[str, str]:
    return {
        russian_name: build_trade_url(russian_name, league, level)
        for _english_name, russian_name in KALGUURAN_GEMS
    }


def build_support_catalog_urls(league: str) -> dict[str, str]:
    """Build league-only Trade searches for all Kalguuran support gems."""
    return {
        russian_name: build_trade_url(russian_name, league)
        for _english_name, russian_name in KALGUURAN_SUPPORT_GEMS
    }


class _KalguuranPriceOverlay(PriceOverlay):
    """Reuse the original price overlay and share its row-position transform."""

    def __init__(self, region):
        super().__init__(region)
        self._companion_overlay = None

    @property
    def row_font_size(self) -> int:
        return self._config.font_size

    def row_top_for(self, row: PriceRow) -> int:
        return max(0, row.center_y - self._config.font_size)

    def set_companion_overlay(self, overlay) -> None:
        self._companion_overlay = overlay

    def _refresh_topmost(self) -> None:
        super()._refresh_topmost()
        companion = self._companion_overlay
        if self.isVisible() and companion is not None and companion.isVisible():
            companion.raise_()

    def _format_row(self, row: PriceRow) -> tuple[str, str]:
        if is_kalguuran_gem(row.name):
            return ("", self._config.fg_found)
        return super()._format_row(row)


class KalguuranTradeOverlay(QWidget):
    """Transparent topmost window; only dynamically created gem buttons receive input."""

    BUTTON_SIZE = 24
    BUTTON_TEXT = "🌐"

    def __init__(self, anchor: _KalguuranPriceOverlay, league: str) -> None:
        flags = Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        super().__init__(None, flags)
        self._anchor = anchor
        self._league = league
        self._rows: list[PriceRow] = []
        self._buttons: list[tuple[QRect, str, int | None]] = []
        self._hovered_index = -1
        self._pressed_index = -1

        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self._anchor.installEventFilter(self)
        self._anchor.set_companion_overlay(self)
        self.setGeometry(self._anchor.geometry())
        self.hide()

    @property
    def button_count(self) -> int:
        return len(self._buttons)

    def update_state(self, rows: list[PriceRow], confirmed: bool, reading: bool) -> None:
        # The main scanner passes already-recognized rows. This overlay does no OCR.
        # The button count always equals the current Kalguuran gem row count.
        self._rows = list(rows)
        if not self._anchor.isVisible():
            self._buttons = []
            self.hide()
            return
        self._rebuild_layout()

    def _sync_geometry(self) -> None:
        geometry = self._anchor.geometry()
        if self.geometry() != geometry:
            self.setGeometry(geometry)

    def _rebuild_layout(self) -> None:
        self._sync_geometry()
        self._buttons = []
        width, height = self.width(), self.height()
        if width <= 0 or height <= 0:
            self.hide()
            return

        size = min(self.BUTTON_SIZE, width, height)
        x = (width - size) // 2
        font_size = self._anchor.row_font_size

        for row, russian_name, gem_level in select_kalguuran_rows(self._rows):
            # Reuse the exact row_top conversion used to place the old price text.
            row_top = self._anchor.row_top_for(row)
            center_y = row_top + font_size // 2
            y = max(0, min(height - size, center_y - size // 2))
            self._buttons.append((QRect(x, y, size, size), russian_name, gem_level))

        if not self._buttons:
            self.hide()
            self.clearMask()
            return

        hit_region = QRegion()
        for rect, _russian_name, _gem_level in self._buttons:
            hit_region = hit_region.united(QRegion(rect))
        self.setMask(hit_region)

        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._anchor and event.type() in (QEvent.Move, QEvent.Resize):
            self._sync_geometry()
            if self._rows:
                self._rebuild_layout()
        return super().eventFilter(watched, event)

    def _button_at(self, point) -> int:
        for index, (rect, _name, _gem_level) in enumerate(self._buttons):
            if rect.contains(point):
                return index
        return -1

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pressed_index = self._button_at(event.position().toPoint())
            if self._pressed_index >= 0:
                event.accept()
                return
        self._pressed_index = -1
        event.ignore()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            index = self._button_at(event.position().toPoint())
            if index >= 0 and index == self._pressed_index:
                _rect, russian_name, gem_level = self._buttons[index]
                QDesktopServices.openUrl(
                    QUrl(build_trade_url(russian_name, self._league, level=gem_level))
                )
                event.accept()
                self._pressed_index = -1
                return
        self._pressed_index = -1
        event.ignore()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = self._button_at(event.position().toPoint())
        if index != self._hovered_index:
            self._hovered_index = index
            self.setCursor(Qt.PointingHandCursor if index >= 0 else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered_index = -1
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._buttons:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(QFont("Segoe UI Emoji", 11))
        for index, (rect, _name, _gem_level) in enumerate(self._buttons):
            hovered = index == self._hovered_index
            painter.setBrush(QColor(35, 40, 48, 242 if hovered else 228))
            painter.setPen(QPen(QColor("#D2AD52" if hovered else "#8D7748"), 1.2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 5, 5)
            painter.setPen(QColor("#D7E8F4"))
            painter.drawText(rect.adjusted(0, -1, 0, 0), Qt.AlignCenter, self.BUTTON_TEXT)
        painter.end()


class _Bridge(QObject):
    state_changed = Signal(list, bool, bool)

    prices_updated = Signal()
    hotkey_pressed = Signal()
    hotkey_captured = Signal(str)


class _PriceFetchWorker(QThread):
    finished_ok = Signal()
    failed = Signal(str)

    def __init__(self, repo: PriceRepository, league_name: str):
        super().__init__()
        self._repo = repo
        self._league_name = league_name

    def run(self) -> None:
        try:
            self._repo.initial_fetch(self._league_name)
            self.finished_ok.emit()
        except Exception as ex:
            self.failed.emit(str(ex))


class _DatabaseCheckWorker(QThread):
    finished_ok = Signal(dict)
    failed = Signal(str)

    def run(self) -> None:
        try:
            result = check_database(DATABASE_PATH)
            self.finished_ok.emit(result)
        except Exception as ex:
            self.failed.emit(str(ex))


class PoeLabel(QLabel):
    def __init__(self, text="", parent=None, is_title=False, is_secondary=False):
        super().__init__(text, parent)
        font_family = POE_FONT_SERIF if is_title or not is_secondary else POE_FONT_SANS
        font_size = 11 if is_title else (9 if is_secondary else 10)
        self.setFont(QFont(font_family, font_size))

        if is_secondary:
            self.setStyleSheet(f"color: {POE_TEXT_GREY.name()};")
        else:
            self.setStyleSheet(f"color: {POE_TEXT_GOLD.name()};")
        self.setWordWrap(True)


class PoeComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(False)
        self.setFont(QFont(POE_FONT_SERIF, 10))

        self.setStyleSheet(f"""
            QComboBox {{
                color: {POE_TEXT_GOLD.name()};
                background-color: {POE_BG_COLOR.name()};
                border: 2px solid {POE_FRAME_COLOR.name()};
                border-radius: 2px;
                padding: 3px 10px 3px 5px;
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 20px;
                border-left: 1px solid {POE_FRAME_COLOR.name()};
            }}
            QComboBox::down-arrow {{
                image: none;
            }}
            QComboBox QAbstractItemView {{
                background-color: {POE_BG_COLOR.name()};
                color: {POE_TEXT_GOLD.name()};
                selection-background-color: {POE_FRAME_COLOR.name()};
                selection-color: {POE_BG_COLOR.name()};
                border: 2px solid {POE_FRAME_COLOR.name()};
                outline: 0px;
            }}
        """)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        arrow_width = 8
        arrow_height = 6
        rect = self.rect()
        x = rect.width() - 14
        y = rect.height() // 2 - arrow_height // 2 + 1

        painter.setPen(Qt.NoPen)
        painter.setBrush(POE_FRAME_COLOR)
        path = QPainterPath()
        path.moveTo(x, y)
        path.lineTo(x + arrow_width, y)
        path.lineTo(x + arrow_width // 2, y + arrow_height)
        path.closeSubpath()
        painter.drawPath(path)


class PoeButton(QPushButton):
    def __init__(self, text="", parent=None, is_primary=False):
        super().__init__(text, parent)
        self.setFont(QFont(POE_FONT_SERIF, 10, QFont.Bold))
        self._is_primary = is_primary
        self.setMinimumHeight(28)
        self.setStyleSheet(f"""
            QPushButton {{
                color: {POE_TEXT_GOLD.name()};
                border: none;
                background: transparent;
            }}
            QPushButton:pressed {{
                color: {POE_TEXT_GREY.name()};
            }}
        """)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()

        gradient = QLinearGradient(0, 0, 0, rect.height())
        if self._is_primary:
            gradient.setColorAt(0, POE_BG_COLOR.lighter(150))
            gradient.setColorAt(1, POE_BG_COLOR)
        else:
            gradient.setColorAt(0, POE_BTN_BG_TOP)
            gradient.setColorAt(1, POE_BTN_BG_BOTTOM)

        painter.setBrush(gradient)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 2, 2)

        painter.setPen(QPen(POE_FRAME_COLOR, 1.5))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 2, 2)

        painter.setPen(QPen(POE_FRAME_COLOR, 1))
        c = 5
        painter.drawLine(0, c, 0, 0)
        painter.drawLine(0, 0, c, 0)
        painter.drawLine(rect.width() - c, 0, rect.width(), 0)
        painter.drawLine(rect.width(), 0, rect.width(), c)
        painter.drawLine(rect.width(), rect.height() - c, rect.width(), rect.height())
        painter.drawLine(rect.width(), rect.height(), rect.width() - c, rect.height())
        painter.drawLine(c, rect.height(), 0, rect.height())
        painter.drawLine(0, rect.height(), 0, rect.height() - c)

        super().paintEvent(event)


class PoePrimaryButton(PoeButton):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent, is_primary=True)


class PoeSecondaryButton(PoeButton):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent, is_primary=False)


class PoeMinimizeButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.setCursor(Qt.ArrowCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()

        bg = QColor("#332A15") if self.underMouse() else QColor("#1A150B")
        painter.setBrush(bg)
        painter.setPen(QPen(POE_FRAME_COLOR, 1.5))
        painter.drawEllipse(rect.adjusted(1, 1, -1, -1))

        painter.setPen(QPen(POE_TEXT_GOLD, 2))
        painter.drawLine(6, 10, 14, 10)


class PoeCloseButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.setCursor(Qt.ArrowCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()

        bg = QColor("#661111") if self.underMouse() else QColor("#3D0A0A")
        painter.setBrush(bg)
        painter.setPen(QPen(POE_FRAME_COLOR, 1.5))
        painter.drawEllipse(rect.adjusted(1, 1, -1, -1))

        painter.setPen(QPen(POE_TEXT_GOLD, 2))
        painter.drawLine(6, 6, 14, 14)
        painter.drawLine(14, 6, 6, 14)


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Runeshape Combinations Checker")
        self.setFixedWidth(400)

        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setStyleSheet(f"background-color: {POE_BG_COLOR.name()};")

        self._config: AppConfig = AppConfig()
        self._repo: PriceRepository | None = None
        self._engine: ScanEngine | None = None
        self._overlay: _KalguuranPriceOverlay | None = None
        self._trade_overlay: KalguuranTradeOverlay | None = None
        self._fetch_worker: _PriceFetchWorker | None = None
        self._database_check_worker: _DatabaseCheckWorker | None = None
        self._database_check_result: dict | None = None
        self._database_prompt_shown = False
        self._hotkey_listener = None
        self._rebinding = False
        self._restart_after_league_change = False

        self._bridge = _Bridge()
        self._bridge.prices_updated.connect(self._update_status_label)
        self._bridge.hotkey_pressed.connect(self._on_start_stop)
        self._bridge.hotkey_captured.connect(self._on_hotkey_captured)

        self._build_ui()
        self._build_tray()
        self._load_config_and_start()
        self._start_hotkey_listener()

        self._position_at_bottom_right()

    def _position_at_bottom_right(self) -> None:
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen:
            geom = screen.availableGeometry()
            margin = 12
            bottom_margin = 60

            x = geom.right() - self.width() - margin
            y = geom.bottom() - self.height() - bottom_margin
            self.move(x, y)

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.rect()
        painter.setPen(QPen(POE_FRAME_COLOR, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(rect.adjusted(1, 1, -1, -1))

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(15, 12, 15, 15)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 5)
        title_row.addSpacing(46)

        title_label = PoeLabel("RUNESHAPE COMBINATIONS CHECKER", is_title=True)
        title_label.setAlignment(Qt.AlignCenter)
        title_row.addWidget(title_label, 1)

        self.minimize_button = PoeMinimizeButton()
        self.minimize_button.clicked.connect(self.showMinimized)
        title_row.addWidget(self.minimize_button)

        self.close_button = PoeCloseButton()
        self.close_button.clicked.connect(self.close)
        title_row.addWidget(self.close_button)

        layout.addLayout(title_row)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet(f"background-color: {POE_FRAME_COLOR.name()}; max-height: 1px; border: none;")
        layout.addWidget(line)

        league_row = QHBoxLayout()
        league_row.addWidget(PoeLabel("Лига:"))
        self.league_box = PoeComboBox()
        self.league_box.addItems(AVAILABLE_LEAGUES)
        league_row.addWidget(self.league_box)
        layout.addLayout(league_row)

        language_row = QHBoxLayout()
        language_row.addWidget(PoeLabel("Язык клиента:"))
        self.language_box = PoeComboBox()
        for code, label in CLIENT_LANGUAGES.items():
            self.language_box.addItem(label, code)
        language_row.addWidget(self.language_box)
        layout.addLayout(language_row)

        self.region_label = PoeLabel("Не откалибровано", is_secondary=True)
        self.region_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.region_label)

        self.database_status_label = PoeLabel(
            "База комбинаций: проверка PoE2DB…",
            is_secondary=True,
        )
        self.database_status_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.database_status_label)

        self.calibrate_button = PoeSecondaryButton("Калибровать область")
        self.calibrate_button.clicked.connect(self._on_calibrate)
        layout.addWidget(self.calibrate_button)

        self.status_label = PoeLabel("Ожидание — цены не загружены", is_secondary=True)
        self.status_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status_label)

        self.start_stop_button = PoePrimaryButton("Старт")
        self.start_stop_button.setEnabled(False)
        self.start_stop_button.clicked.connect(self._on_start_stop)
        layout.addWidget(self.start_stop_button)

        hotkey_row = QHBoxLayout()
        hotkey_row.addWidget(PoeLabel("Хоткей старт/стоп:"))
        self.hotkey_label = PoeLabel(DEFAULT_HOTKEY.upper(), is_secondary=True)
        self.hotkey_label.setFont(QFont(POE_FONT_SANS, 10, QFont.Bold))
        hotkey_row.addWidget(self.hotkey_label)
        hotkey_row.addStretch()

        self.rebind_button = PoeSecondaryButton("Изменить")
        self.rebind_button.setFixedWidth(80)
        self.rebind_button.clicked.connect(self._on_rebind_click)
        hotkey_row.addWidget(self.rebind_button)
        layout.addLayout(hotkey_row)

    def _build_tray(self) -> None:
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(_make_tray_icon())
        self._tray.setToolTip("Runeshape Combinations Checker")

        menu = QMenu()
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: {POE_BG_COLOR.name()};
                color: {POE_TEXT_GOLD.name()};
                border: 1px solid {POE_FRAME_COLOR.name()};
            }}
            QMenu::item:selected {{
                background-color: {POE_FRAME_COLOR.name()};
                color: {POE_BG_COLOR.name()};
            }}
        """)
        show_action = menu.addAction("Открыть")
        show_action.triggered.connect(self._show_from_tray)
        menu.addSeparator()
        quit_action = menu.addAction("Выход")
        quit_action.triggered.connect(self._quit_app)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_from_tray()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self._position_at_bottom_right()

        if self.isMinimized():
            self.setWindowState(Qt.WindowNoState)

        self.show()
        self.raise_()
        self.activateWindow()

    def _load_config_and_start(self) -> None:
        self._config = config_module.load()
        idx = self.league_box.findText(self._config.league_name)
        self.league_box.setCurrentIndex(idx if idx >= 0 else 0)
        language_index = self.language_box.findData(self._config.client_language)
        self.language_box.setCurrentIndex(language_index if language_index >= 0 else 0)

        self._update_region_label()
        self._update_hotkey_label()
        self.league_box.currentIndexChanged.connect(self._on_league_changed)
        self.language_box.currentIndexChanged.connect(self._on_language_changed)
        self._start_price_fetch()
        self._start_database_check()

    def _on_language_changed(self, index: int) -> None:
        language = self.language_box.itemData(index)
        if language not in CLIENT_LANGUAGES or language == self._config.client_language:
            return

        was_running = self._engine is not None
        if was_running:
            self._stop_engine()

        self._config.client_language = language
        config_module.save(self._config)

        if was_running and self._start_engine():
            self.start_stop_button.setText("Стоп")
            self.hide()
        else:
            self._refresh_start_button_enabled()

    def _start_database_check(self) -> None:
        self.database_status_label.setText("База комбинаций: проверка PoE2DB…")
        self._database_check_worker = _DatabaseCheckWorker(self)
        self._database_check_worker.finished_ok.connect(self._on_database_check_done)
        self._database_check_worker.failed.connect(self._on_database_check_failed)
        self._database_check_worker.start()

    def _on_database_check_done(self, result: dict) -> None:
        self._database_check_result = result
        database_count = result["database_count"]
        source_rows = result["source_rows"]
        source_unique = result["source_unique_count"]
        if result["update_available"]:
            self.database_status_label.setText(
                f"База: {database_count} записей · PoE2DB: {source_rows} строк / "
                f"{source_unique} уникальных · новых: {result['added_count']} · "
                f"названий обновлено: {result['replaced_count']}"
            )
            if not self._database_prompt_shown:
                self._database_prompt_shown = True
                self._offer_database_update(result)
        else:
            self.database_status_label.setText(
                f"База комбинаций актуальна: {database_count} записей "
                f"(PoE2DB: {source_unique} уникальных)"
            )

    def _on_database_check_failed(self, message: str) -> None:
        self.database_status_label.setText(
            "База комбинаций: проверка PoE2DB недоступна; используется локальная база"
        )
        print(f"[database] startup check failed: {message}")

    def _offer_database_update(self, result: dict) -> None:
        message = QMessageBox(self)
        message.setWindowTitle("Доступно обновление базы комбинаций")
        message.setText(
            f"PoE2DB содержит {result['source_rows']} строк "
            f"({result['source_unique_count']} уникальных наград).\n"
            f"В локальной базе: {result['database_count']}.\n"
            f"Новых записей: {result['added_count']}.\n"
            f"Устаревших названий для замены: {result['replaced_count']}.\n"
            f"Дубликатов будет удалено: {result['removed_count']}.\n\n"
            "Обновить базу по текущим названиям PoE2DB?"
        )
        message.setInformativeText(
            f"{result['legacy_only_count']} уникальных старых записей не имеют "
            "соответствия в текущем источнике и останутся в базе. Если русская "
            "локализация совпадает, актуальное английское название PoE2DB заменит "
            "устаревшее. Перед обновлением будет создан файл .json.bak."
        )
        update_button = message.addButton("Обновить базу", QMessageBox.AcceptRole)
        message.addButton("Позже", QMessageBox.RejectRole)
        message.setDefaultButton(update_button)
        message.exec()

        if message.clickedButton() is not update_button:
            return

        was_running = self._engine is not None
        if was_running:
            self._stop_engine()

        try:
            update = update_database(DATABASE_PATH, result["source_records"])
            self.database_status_label.setText(
                f"База обновлена: +{update['added_count']} · "
                f"названий обновлено: {update['replaced_count']} · "
                f"дублей удалено: {update['removed_count']} · всего {update['new_count']}"
            )
            print(
                f"[database] updated: added={update['added_count']} "
                f"replaced={update['replaced_count']} removed={update['removed_count']} "
                f"total={update['new_count']} backup={update['backup_path']}"
            )
            if was_running and self._start_engine():
                self.start_stop_button.setText("Стоп")
                self.hide()
        except Exception as ex:
            self.database_status_label.setText("Ошибка обновления базы комбинаций")
            QMessageBox.warning(
                self,
                "Ошибка обновления базы",
                f"Не удалось обновить локальную базу:\n{ex}",
            )

    def _update_region_label(self) -> None:
        if self._config.is_calibrated:
            r = self._config.region
            self.region_label.setText(f"x={r.x} y={r.y} {r.width}×{r.height}")
        else:
            self.region_label.setText("Не откалибровано")
        self._refresh_start_button_enabled()
        self._position_at_bottom_right()

    def _update_hotkey_label(self) -> None:
        self.hotkey_label.setText(self._config.start_stop_hotkey.upper())

    def _refresh_start_button_enabled(self) -> None:
        ready = (
            self._config.is_calibrated
            and self._repo is not None
            and self._repo.item_count > 0
        )
        if self._engine is None:
            self.start_stop_button.setEnabled(ready)

    def _start_price_fetch(self) -> None:
        self.status_label.setText("Загрузка цен с poe.ninja…")
        self.start_stop_button.setEnabled(False)
        self.league_box.setEnabled(False)
        if self._repo is not None:
            self._repo.stop_auto_refresh()
        self._repo = PriceRepository(log=print)
        self._repo.on_prices_updated(lambda: self._bridge.prices_updated.emit())
        self._fetch_worker = _PriceFetchWorker(self._repo, self._config.league_name)
        self._fetch_worker.finished_ok.connect(self._on_fetch_done)
        self._fetch_worker.failed.connect(self._on_fetch_failed)
        self._fetch_worker.start()

    def _on_fetch_done(self) -> None:
        self.league_box.setEnabled(True)
        self._repo.start_auto_refresh(self._config.league_name)
        self._update_status_label()

        if self._restart_after_league_change:
            self._restart_after_league_change = False
            if self._start_engine():
                self.start_stop_button.setText("Стоп")
                self.hide()
                return

        self._refresh_start_button_enabled()

    def _on_fetch_failed(self, msg: str) -> None:
        self.league_box.setEnabled(True)
        self._restart_after_league_change = False
        self.status_label.setText(f"Ошибка загрузки цен: {msg}")
        self._position_at_bottom_right()

    def _update_status_label(self) -> None:
        if self._repo is None:
            return
        fetched = self._repo.last_fetched_at
        fetched_str = fetched.strftime("%d.%m %H:%M") if fetched else "никогда"
        self.status_label.setText(
            f"{self._repo.item_count} позиции загружено  ·  обновлено {fetched_str}"
        )
        self._refresh_start_button_enabled()
        self._position_at_bottom_right()

    def _on_league_changed(self, idx: int) -> None:
        text = self.league_box.itemText(idx)
        if not text or text == self._config.league_name:
            return

        # Если сканирование уже активно, запоминаем это состояние и полностью
        # останавливаем старый ScanEngine/overlay перед загрузкой новой лиги.
        self._restart_after_league_change = self._engine is not None
        if self._restart_after_league_change:
            self._stop_engine()

        self._config.league_name = text
        config_module.save(self._config)
        self._start_price_fetch()

    def _on_calibrate(self) -> None:
        region = run_calibration()
        if region is None:
            return
        self._config.region = region
        config_module.save(self._config)
        self._update_region_label()

    def _start_engine(self) -> bool:
        if not self._config.is_calibrated or self._repo is None or self._repo.item_count == 0:
            return False

        self._overlay = _KalguuranPriceOverlay(self._config.region.as_tuple())
        self._trade_overlay = KalguuranTradeOverlay(
            anchor=self._overlay,
            league=self._config.league_name,
        )
        self._bridge.state_changed.connect(self._overlay.update_state)
        self._bridge.state_changed.connect(self._trade_overlay.update_state)
        self._engine = ScanEngine(
            region=self._config.region.as_tuple(),
            tessdata_dir=TESSDATA_DIR,
            json_path=JSON_PATH,
            price_repo=self._repo,
            log_path=LOG_PATH,
            on_state=self._on_engine_state,
            debug=False,
            language=self._config.client_language,
        )
        self._engine.start()
        return True

    def _stop_engine(self) -> None:
        if self._engine is not None:
            self._engine.stop_and_wait()
            self._engine = None

        if self._trade_overlay is not None:
            try:
                self._bridge.state_changed.disconnect(self._trade_overlay.update_state)
            except (RuntimeError, TypeError):
                pass
            self._trade_overlay.hide()
            self._trade_overlay.clearMask()
            self._trade_overlay.deleteLater()
            self._trade_overlay = None

        if self._overlay is not None:
            try:
                self._bridge.state_changed.disconnect(self._overlay.update_state)
            except (RuntimeError, TypeError):
                pass
            self._overlay.set_companion_overlay(None)
            self._overlay.hide()
            self._overlay = None

        self.start_stop_button.setText("Старт")

    def _on_start_stop(self) -> None:
        if self._engine is None:
            if self._start_engine():
                self.start_stop_button.setText("Стоп")
                self.hide()
        else:
            self._stop_engine()

    def _on_engine_state(self, rows: list[PriceRow], confirmed: bool, reading: bool) -> None:
        self._bridge.state_changed.emit(rows, confirmed, reading)

    def _start_hotkey_listener(self) -> None:
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
        key = self._config.start_stop_hotkey
        key_combo = key if len(key) == 1 else f"<{key}>"
        try:
            self._hotkey_listener = kb.GlobalHotKeys({
                key_combo: lambda: self._bridge.hotkey_pressed.emit()
            })
            self._hotkey_listener.start()
        except Exception as ex:
            print(f"[hotkey] не удалось зарегистрировать хоткей '{key}': {ex}")

    def _on_rebind_click(self) -> None:
        if self._rebinding:
            return
        self._rebinding = True
        self.rebind_button.setEnabled(False)
        self.rebind_button.setText("...")
        self.hotkey_label.setText("Нажмите клавишу")

        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass

        _VK_ALPHA = {vk: chr(vk).lower() for vk in range(65, 91)}
        _VK_DIGIT = {vk: chr(vk) for vk in range(48, 58)}
        _VK_TO_EN = {**_VK_ALPHA, **_VK_DIGIT}

        def on_press(key):
            try:
                vk = getattr(key, 'vk', None)
                if vk is not None and vk in _VK_TO_EN:
                    key_name = _VK_TO_EN[vk]
                elif hasattr(key, 'name') and key.name:
                    key_name = key.name.lower()
                elif hasattr(key, 'char') and key.char and key.char.isprintable():
                    key_name = key.char.lower()
                else:
                    key_name = str(key).replace("Key.", "").lower()
            except Exception:
                key_name = str(key).replace("Key.", "").lower()

            if key_name:
                self._bridge.hotkey_captured.emit(key_name)

            return False

        listener = kb.Listener(on_press=on_press)
        listener.start()

    def _on_hotkey_captured(self, new_key: str) -> None:
        if new_key not in ("esc", "escape"):
            self._config.start_stop_hotkey = new_key
            config_module.save(self._config)

        self._update_hotkey_label()
        self._start_hotkey_listener()

        self._rebinding = False
        self.rebind_button.setEnabled(True)
        self.rebind_button.setText("Изменить")

    def changeEvent(self, event) -> None:
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.WindowStateChange:
            if self.isMinimized():
                QTimer.singleShot(0, self.hide)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self._quit_app()
        event.accept()

    def _quit_app(self) -> None:
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
        self._stop_engine()
        if self._repo is not None:
            self._repo.stop_auto_refresh()
        if self._overlay is not None:
            self._overlay.hide()
        if self._tray is not None:
            self._tray.hide()
        QApplication.quit()
