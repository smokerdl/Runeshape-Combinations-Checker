"""
scan_engine.py

Главный цикл: захват экрана -> Windows OCR -> двуязычное распознавание названия
-> поиск цены -> вывод в оверлей.

Проверка яркости области выполняется каждые 0.2 секунды. OCR вызывается не чаще
одного раза за MIN_SCAN_INTERVAL_SECONDS. Незнакомые строки не создают записи
для оверлея; нечёткие совпадения должны повториться на следующем OCR-скане.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image
from rapidfuzz.distance import Levenshtein

from ocr_scanner import OcrScanner, OcrRow
from ru_translator import RuTranslator
from price_repository import PriceRepository, PriceEntry
from screen_capture import capture_region

# --- Тайминги цикла ---
MIN_SCAN_INTERVAL_SECONDS = 0.2   # OCR дважды в секунду (было 1.0)
BRIGHTNESS_POLL_INTERVAL_SECONDS = 0.2  # дешёвая проверка яркости — чаще, для отзывчивости
HEARTBEAT_EVERY_N_POLLS = 25      # ~раз в 5 секунд при BRIGHTNESS_POLL_INTERVAL_SECONDS=0.2

# --- Гистерезис яркости (см. ТЗ 8.1 / ListDetector.cs) ---
OPEN_BRIGHTNESS = 100
CLOSE_BRIGHTNESS = 80
BRIGHT_STREAK_TO_OPEN = 2
DARK_STREAK_TO_CLOSE = 3

LEFT_FRACTION = 0.40
RIGHT_FRACTION = 0.98
ROW_FRACTIONS = (0.20, 0.35, 0.50, 0.65, 0.80)
SAMPLE_COLS = 12

# --- Анти-дребезг блокировки строк (см. ТЗ 8.2 / RowSlot в C#) ---
MERGE_Y_TOLERANCE = 20
CONFIRM_READS_FOR_FUZZY = 2   # нечёткие совпадения подтверждаются 2 одинаковыми чтениями подряд
EVICT_AFTER_MISSES = 2        # сохраняем строку после единичного сбоя OCR

# --- Обнаружение смены панели (портировано из C# ScanEngine.MergeReads) ---
# Если столько заблокированных строк одновременно читают ДРУГОЙ предмет —
# считаем что содержимое панели сменилось и сбрасываем все слоты немедленно.
PANEL_SWITCH_THRESHOLD = 2

# --- Поиск цены по переведённому EN-имени (см. ТЗ 6.5) ---
PRICE_FUZZY_THRESHOLD = 0.84
PRICE_FUZZY_MAX_LEN_DIFF = 3
PRICE_PREFIX_MIN_LEN = 10

NOT_FOUND_MARKER = "—"


# Sharpened OCR is reserved for unresolved skill-level reward rows.
_LEVELLED_REWARD_ROW_RE = re.compile(
    r"(?:уровень(?:\s+[а-яё]{4,10})?\s+|умения\s+|skill\s+level\s+|level\s+)"
    r"(?:19|20)\s*[:：]",
    re.IGNORECASE,
)


@dataclass
class PriceRow:
    center_y: int
    ocr_text: str
    name: str        # canonical English reward name
    multiplier: int
    has_price: bool
    divine_value: float = 0.0
    exalted_value: float = 0.0
    exact_match: bool = False       # price key matched exactly
    recognition_exact: bool = True  # OCR name matched the dictionary exactly
    recognized: bool = True
    gem_level: int | None = None     # explicit level metadata; never part of name


def _price_row_identity(row: PriceRow) -> tuple[str, int | None]:
    """Stable identity includes gem level without contaminating its item name."""
    return row.name, row.gem_level


def _sample_brightness(image: Image.Image) -> int:
    """Среднее по сетке пикселей в правой части региона (см. ТЗ / ListDetector.cs).
    Иконки в левой ~30-40% дают тёмные провалы, искажающие среднее — поэтому
    сэмплируем только правую часть."""
    w, h = image.size
    x0 = int(w * LEFT_FRACTION)
    x1 = int(w * RIGHT_FRACTION)
    span = max(1, x1 - x0)
    px = image.load()
    total = 0
    count = 0
    for yf in ROW_FRACTIONS:
        cy = min(max(int(h * yf), 0), h - 1)
        for i in range(SAMPLE_COLS):
            cx = min(max(x0 + int((i + 0.5) * span / SAMPLE_COLS), 0), w - 1)
            r, g, b = px[cx, cy][:3]
            total += (r + g + b) // 3
            count += 1
    return total // max(1, count)


def _resolve_price(
    en_name: str,
    prices: dict[str, PriceEntry],
    gem_level: int | None = None,
) -> tuple[PriceEntry | None, bool]:
    """
    Поиск цены: точное -> префиксное -> нечёткое.

    КРИТИЧНО: для наград с gem_level выполняется только точный поиск по
    нормализованному ключу "имя level N". Для старых канонических имён,
    содержащих "level", также сохраняется только точное совпадение. Соседние
    уровни могут сильно отличаться в цене (см. ТЗ 6.5).
    """
    if gem_level is not None:
        # poe.ninja keys are normalized; keep exact-level lookup only so a
        # level-19 or unlevelled quote can never be used for a level-20 gem.
        levelled_key = f"{en_name} level {int(gem_level)}"
        entry = prices.get(levelled_key)
        return (entry, True) if entry else (None, False)

    if "level" in en_name:
        entry = prices.get(en_name)
        return (entry, True) if entry else (None, False)

    if en_name in prices:
        return prices[en_name], True

    if len(en_name) >= PRICE_PREFIX_MIN_LEN:
        candidates = [k for k in prices if k.startswith(en_name)]
        if candidates:
            best = min(candidates, key=len)
            return prices[best], False

    if len(en_name) >= 6:
        best_key = None
        best_score = PRICE_FUZZY_THRESHOLD
        for key in prices:
            if abs(len(key) - len(en_name)) > PRICE_FUZZY_MAX_LEN_DIFF:
                continue
            score = Levenshtein.normalized_similarity(en_name, key)
            if score > best_score:
                best_score = score
                best_key = key
        if best_key is not None:
            return prices[best_key], False

    return None, False


@dataclass
class _RowSlot:
    y: int
    latest: PriceRow | None = None
    locked: bool = False
    locked_row: PriceRow | None = None
    pending_identity: tuple[str, int | None] | None = None
    pending_count: int = 0
    unseen: int = 0


class ScanEngine:
    """
    Главный цикл сканирования. Запускается в отдельном потоке через start().

    on_state(rows, confirmed, reading) вызывается при каждом обновлении состояния
    оверлея — подключить отрисовку оверлея через этот callback.
    """

    def __init__(
        self,
        region: tuple[int, int, int, int],   # (x, y, width, height)
        tessdata_dir: str,
        json_path: str,
        price_repo: PriceRepository,
        log_path: str = "scan_log.txt",
        on_state=None,   # callback(rows: list[PriceRow], confirmed: bool, reading: bool)
        debug: bool = False,
        language: str = "ru",
    ):
        if language not in {"ru", "en"}:
            raise ValueError("language must be 'ru' or 'en'")
        self._region = region
        self._tessdata_dir = tessdata_dir
        self._json_path = json_path
        self._price_repo = price_repo
        self._log_path = log_path
        self._on_state = on_state or (lambda rows, confirmed, reading: None)
        self._debug = debug
        self._language = language

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._log_lock = threading.Lock()

    # --- Управление ---

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop_and_wait(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    # --- Логирование ---

    def _log(self, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {msg}"
        with self._log_lock:
            try:
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass
        if self._debug:
            print(line)

    # --- Основной цикл ---

    def _run(self) -> None:
        Path(self._log_path).write_text("", encoding="utf-8")  # перезаписываем при каждом запуске

        x, y, w, h = self._region
        try:
            scanner = OcrScanner(
                self._tessdata_dir,
                log=self._log,
                debug=self._debug,
                language=self._language,
            )
            translator = RuTranslator(
                self._json_path,
                log=self._log,
                language=self._language,
            )
        except Exception as ex:
            self._log(f"ERROR initializing {self._language.upper()} OCR: {type(ex).__name__}: {ex}")
            self._on_state([], False, False)
            return

        if not translator.is_available:
            self._log("[DB] WARNING: combination database is unavailable")
        else:
            self._log(f"[DB] {self._language.upper()} recognition dictionary ready")

        self._log(f"START region=({x},{y},{w},{h})")

        slots: dict[int, _RowSlot] = {}
        is_open = False
        confirmed_open = False
        bright_streak = 0
        dark_streak = 0
        last_ocr_at = 0.0
        poll_count = 0

        try:
            while not self._stop_event.is_set():
                poll_count += 1
                try:
                    region_img = capture_region(x, y, w, h)
                    brightness = _sample_brightness(region_img)

                    bright_frame = brightness > OPEN_BRIGHTNESS
                    dark_frame = brightness < CLOSE_BRIGHTNESS

                    if bright_frame:
                        bright_streak += 1
                        dark_streak = 0
                    elif dark_frame:
                        dark_streak += 1
                        bright_streak = 0
                    else:
                        bright_streak = 0
                        dark_streak = 0

                    prev_is_open = is_open
                    if not is_open and bright_streak >= BRIGHT_STREAK_TO_OPEN:
                        is_open = True
                    elif is_open and dark_streak >= DARK_STREAK_TO_CLOSE:
                        is_open = False

                    if poll_count % HEARTBEAT_EVERY_N_POLLS == 0:
                        self._log(
                            f"heartbeat poll={poll_count} open={is_open} confirmed={confirmed_open} "
                            f"brightness={brightness} rows={len(slots)}"
                        )

                    if is_open != prev_is_open:
                        self._log(f"panel {'OPEN' if is_open else 'CLOSED'} brightness={brightness}")
                        if not is_open:
                            slots.clear()
                            confirmed_open = False

                    if is_open:
                        now = time.monotonic()
                        if now - last_ocr_at >= MIN_SCAN_INTERVAL_SECONDS:
                            last_ocr_at = now
                            ocr_rows = scanner.scan(region_img)
                            if not ocr_rows:
                                self._log("OCR returned 0 rows")
                            else:
                                ocr_rows = self._recover_unmatched_rows(
                                    scanner, region_img, ocr_rows, translator
                                )
                            price_rows = self._build_price_rows(ocr_rows, translator)
                            # Update slots even on an empty/unrecognized scan so stale
                            # candidates disappear promptly.
                            self._merge_rows(slots, price_rows)
                            display_rows = self._collect_display_rows(slots)
                            if not confirmed_open and display_rows:
                                confirmed_open = True
                                self._log("panel CONFIRMED (known combination name recognized)")

                    # Do not show a "reading..." placeholder based on brightness alone.
                    # The price overlay appears only after a database name is confirmed.
                    display_rows = self._collect_display_rows(slots)
                    self._on_state(display_rows, confirmed_open, False)

                except Exception as ex:
                    self._log(f"ERROR {type(ex).__name__}: {ex}")

                self._stop_event.wait(BRIGHTNESS_POLL_INTERVAL_SECONDS)

        finally:
            scanner.close()
            self._on_state([], False, False)
            self._log("loop exited")

    # --- Построение строк с ценами из OCR-результатов ---

    def _build_price_rows(self, ocr_rows: list[OcrRow], translator: RuTranslator) -> list[PriceRow]:
        prices = self._price_repo.prices
        result: list[PriceRow] = []

        for row in ocr_rows:
            self._log(f"OCR: raw='{row.raw_text}' y={row.center_y} conf={row.confidence:.0f}")

            match, multiplier = translator.try_translate_detailed(row.raw_text)
            if match is None:
                # Arbitrary text is not a result row and must never reach the overlay.
                self._log(f"  -> ignored: not a known combination ({self._language.upper()})")
                continue

            en_name = match.en_name
            gem_level = match.gem_level
            entry, price_exact = _resolve_price(en_name, prices, gem_level=gem_level)
            if entry is not None:
                result.append(PriceRow(
                    center_y=row.center_y,
                    ocr_text=row.raw_text,
                    name=en_name,
                    multiplier=multiplier,
                    has_price=True,
                    divine_value=entry.divine_value * multiplier,
                    exalted_value=entry.exalted_value * multiplier,
                    exact_match=price_exact,
                    recognition_exact=match.exact,
                    gem_level=gem_level,
                ))
                self._log(
                    f"  -> price found: '{en_name}' x{multiplier} "
                    f"= {entry.divine_value * multiplier:.4f} div"
                )
            else:
                # A known reward without a poe.ninja quote is still a valid
                # recognition and may be displayed with the normal not-found marker.
                result.append(PriceRow(
                    center_y=row.center_y,
                    ocr_text=row.raw_text,
                    name=en_name,
                    multiplier=multiplier,
                    has_price=False,
                    recognition_exact=match.exact,
                    gem_level=gem_level,
                ))
                self._log(f"  -> known reward, but no poe.ninja price: '{en_name}'")

        return result

    def _recover_unmatched_rows(
        self,
        scanner: OcrScanner,
        region_image: Image.Image,
        ocr_rows: list[OcrRow],
        translator: RuTranslator,
    ) -> list[OcrRow]:
        """Retry only rows that the primary OCR text cannot resolve.

        A focused candidate is accepted only when every successful retry agrees
        on the same canonical reward and gem level. Conflicting readings are
        rejected rather than choosing whichever happens to appear first.
        """
        result: list[OcrRow] = []

        for row in ocr_rows:
            primary_match, _ = translator.try_translate_detailed(row.raw_text)
            if primary_match is not None:
                result.append(row)
                continue

            # Avoid spending two extra OCR passes on panel headings and the
            # search placeholder; neither can be a Runeshape reward row.
            words = row.normalized.split()
            if len(words) < 2 or "здесь" in words or "search" in words:
                result.append(row)
                continue

            candidates: list[tuple[OcrRow, tuple[str, int | None]]] = []
            for retry_row in scanner.retry_row(region_image, row.center_y):
                retry_match, _ = translator.try_translate_detailed(retry_row.raw_text)
                if retry_match is None:
                    continue
                identity = (retry_match.en_name, retry_match.gem_level)
                candidates.append((retry_row, identity))

            identities = {identity for _, identity in candidates}
            if not identities and _LEVELLED_REWARD_ROW_RE.search(row.raw_text):
                self._log(
                    f"  -> standard focused OCR found no match at y={row.center_y}; "
                    "trying sharpened fallback for a levelled reward row"
                )
                sharpened_candidates: list[
                    tuple[OcrRow, tuple[str, int | None]]
                ] = []
                for sharpened_row in scanner.retry_row_sharpened(
                    region_image, row.center_y
                ):
                    sharpened_match, _ = translator.try_translate_detailed(
                        sharpened_row.raw_text
                    )
                    if sharpened_match is None:
                        continue
                    identity = (
                        sharpened_match.en_name,
                        sharpened_match.gem_level,
                    )
                    sharpened_candidates.append((sharpened_row, identity))

                candidates = sharpened_candidates
                identities = {identity for _, identity in candidates}

            if not identities and not _LEVELLED_REWARD_ROW_RE.search(row.raw_text):
                result.append(row)
                continue

            if len(identities) == 1:
                selected = candidates[0][0]
                identity = next(iter(identities))
                self._log(
                    f"  -> focused OCR recovered y={row.center_y}: "
                    f"'{row.raw_text}' -> '{identity[0]}'"
                    + (f" level={identity[1]}" if identity[1] is not None else "")
                )
                result.append(selected)
            elif len(identities) > 1:
                self._log(
                    f"  -> focused OCR ambiguous at y={row.center_y}: "
                    + ", ".join(
                        f"'{name}' level={level}" for name, level in sorted(
                            identities, key=lambda item: (item[0], item[1] or 0)
                        )
                    )
                )
                result.append(row)
            else:
                result.append(row)

        return result

    # --- Блокировка строк по позиции (анти-дребезг, см. ТЗ 8.2) ---

    def _merge_rows(self, slots: dict[int, _RowSlot], reads: list[PriceRow]) -> None:
        # Only rows already resolved against the selected-language dictionary
        # participate in slot matching and panel-switch detection.
        changed_positions = 0
        for read in reads:
            if not read.recognized:
                continue
            for sy, slot in slots.items():
                if slot.locked and slot.locked_row is not None:
                    if abs(sy - read.center_y) <= MERGE_Y_TOLERANCE:
                        if _price_row_identity(slot.locked_row) != _price_row_identity(read):
                            changed_positions += 1
                        break

        if changed_positions >= PANEL_SWITCH_THRESHOLD:
            self._log(f"panel switch detected ({changed_positions} rows changed) — resetting slots")
            slots.clear()

        matched_ys: set[int] = set()
        for read in reads:
            if not read.recognized:
                continue

            slot = None
            best_distance = None
            for sy, candidate in slots.items():
                if sy in matched_ys:
                    continue
                distance = abs(sy - read.center_y)
                if distance <= MERGE_Y_TOLERANCE and (
                    best_distance is None or distance < best_distance
                ):
                    best_distance = distance
                    slot = candidate

            if slot is None:
                slot = _RowSlot(y=read.center_y)
                slots[slot.y] = slot

            matched_ys.add(slot.y)
            slot.unseen = 0
            slot.latest = read

            read_identity = _price_row_identity(read)
            if slot.pending_identity == read_identity:
                slot.pending_count += 1
            else:
                slot.pending_identity = read_identity
                slot.pending_count = 1

            # Exact recognized names are shown immediately. Fuzzy/suffix matches
            # need repeated agreement; a price fuzzy-match also requires confirmation.
            exact_unpriced_name = read.recognition_exact and not read.has_price
            needed = (
                1
                if exact_unpriced_name or (read.recognition_exact and read.exact_match)
                else CONFIRM_READS_FOR_FUZZY
            )
            if slot.pending_count >= needed:
                if not slot.locked or (
                    slot.locked_row
                    and _price_row_identity(slot.locked_row) != read_identity
                ):
                    level_suffix = f" gem_level={read.gem_level}" if read.gem_level is not None else ""
                    self._log(f"locked y={slot.y} '{read.name}'{level_suffix}")
                slot.locked = True
                slot.locked_row = read

        # Empty and unrecognized OCR passes also age existing rows out.
        for sy in list(slots.keys()):
            if sy not in matched_ys:
                slots[sy].unseen += 1
                if slots[sy].unseen >= EVICT_AFTER_MISSES:
                    del slots[sy]

    @staticmethod
    def _collect_display_rows(slots: dict[int, _RowSlot]) -> list[PriceRow]:
        return [
            slot.locked_row
            for slot in sorted(slots.values(), key=lambda item: item.y)
            if slot.locked and slot.locked_row is not None
        ]
