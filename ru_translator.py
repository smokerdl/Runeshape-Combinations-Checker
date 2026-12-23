"""
ru_translator.py

Совместимый RU/EN переводчик названий наград в канонические английские имена.
Сохраняет старый API RuTranslator.try_translate() и добавляет подробный результат
для безопасной проверки найденных названий перед показом игрового оверлея.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from rapidfuzz import fuzz, process


_CATEGORY_PREFIX_RE = re.compile(
    r"(Умение|Поддержка|Skill|Support)\s*:\s*",
    re.IGNORECASE,
)
_PAREN_SUFFIX_RE = re.compile(r"\(([^()]*)\)\s*$")
_X_QUANTITY_SUFFIX_RE = re.compile(r"\s+[x×]\s*([^\s]+)\s*$", re.IGNORECASE)

_OCR_DIGIT_TRANSLATION = str.maketrans(
    {
        "О": "0", "о": "0", "O": "0", "o": "0",
        "З": "3", "з": "3",
        "I": "1", "l": "1", "І": "1", "і": "1",
    }
)

# Fuzzy recognition is intentionally conservative because an accepted name
# enables an in-game price overlay. Candidate must also win clearly over the
# second-best dictionary entry and repeat on the next OCR scan.
FUZZY_THRESHOLD_RU = 0.90
FUZZY_THRESHOLD_EN = 0.93
FUZZY_MAX_LEN_DIFF = 5
FUZZY_MIN_MARGIN = 3.0
_LEVEL_WORDS = ("уровень", "level")


@dataclass(frozen=True)
class TranslationMatch:
    en_name: str
    multiplier: int
    exact: bool
    method: str
    score: float = 1.0


def normalize(text: str) -> str:
    """Lowercase, punctuation to spaces, collapse whitespace."""
    value = text.casefold()
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _normalize_ocr_quantity(raw_value: str) -> str:
    return raw_value.strip().translate(_OCR_DIGIT_TRANSLATION)


def _quantity_from_text(raw_value: str) -> int | None:
    normalized = _normalize_ocr_quantity(raw_value)
    if not normalized.isdigit():
        return None
    quantity = int(normalized)
    return quantity if 1 <= quantity <= 999 else None


def split_quantity_suffix(text: str) -> tuple[str, int]:
    """
    Split stack quantity written either as "(3)" or "x3"/"×3".
    Level suffixes such as "(Level 20)" remain part of the item name.
    Leading labels such as "5x Random Currency" are not treated as quantities.
    """
    value = text.strip()
    paren = _PAREN_SUFFIX_RE.search(value)
    if paren:
        quantity = _quantity_from_text(paren.group(1))
        if quantity is not None:
            return value[:paren.start()].rstrip(), quantity

    x_suffix = _X_QUANTITY_SUFFIX_RE.search(value)
    if x_suffix:
        quantity = _quantity_from_text(x_suffix.group(1))
        if quantity is not None:
            return value[:x_suffix.start()].rstrip(), quantity

    return value, 1


def strip_category_prefix(text: str) -> str:
    """Remove OCR noise before RU/EN Skill:/Support: labels."""
    match = _CATEGORY_PREFIX_RE.search(text)
    return text[match.end():] if match else text


class RuTranslator:
    """
    Bilingual RU/EN name resolver. The class name remains unchanged for backwards
    compatibility with existing imports and the previous project API.
    """

    def __init__(self, json_path: str, log=None, language: str = "ru"):
        if language not in {"ru", "en"}:
            raise ValueError("language must be 'ru' or 'en'")
        self._log = log or (lambda msg: None)
        self._language = language
        self._dicts: dict[str, dict[str, str]] = {"ru": {}, "en": {}}
        self._dict: dict[str, str] = self._dicts[language]
        self._load(json_path)

    def _load(self, path: str) -> None:
        try:
            with open(path, encoding="utf-8") as source:
                entries = json.load(source)
            if not isinstance(entries, list):
                raise ValueError("database root must be a list")
        except Exception as ex:
            self._log(f"[RuneshapeTranslator] database load error '{path}': {ex}")
            return

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            ru_text = entry.get("ru")
            en_text = entry.get("en")
            if not isinstance(ru_text, str) or not isinstance(en_text, str):
                continue

            en_value = normalize(en_text)
            if not en_value:
                continue

            ru_key = normalize(ru_text)
            en_key = normalize(en_text)
            if ru_key:
                previous = self._dicts["ru"].setdefault(ru_key, en_value)
                if previous != en_value:
                    # Multiple English rewards can currently share one Russian
                    # localization. Keep the first row (the legacy database comes
                    # first after sync) instead of silently changing its meaning.
                    self._log(
                        f"[Translator] ambiguous RU label '{ru_text}': "
                        f"keeping '{previous}', ignoring '{en_value}'"
                    )
            if en_key:
                self._dicts["en"].setdefault(en_key, en_value)

            # Compatibility aliases for legacy records that may contain a
            # quantity suffix. Keep the canonical English target unchanged.
            for locale, original in (("ru", ru_text), ("en", en_text)):
                base_name, quantity = split_quantity_suffix(original)
                if quantity != 1 or normalize(base_name) != normalize(original):
                    base_key = normalize(base_name)
                    if base_key:
                        self._dicts[locale].setdefault(base_key, en_value)

        self._log(
            f"[RuneshapeTranslator] loaded {len(self._dicts['ru'])} RU and "
            f"{len(self._dicts['en'])} EN keys from {path}"
        )

    @property
    def is_available(self) -> bool:
        return bool(self._dict)

    @property
    def language(self) -> str:
        return self._language

    def try_translate_detailed(self, raw_ocr_text: str) -> tuple[TranslationMatch | None, int]:
        """Return a match and quantity; unrecognized OCR text returns (None, 1)."""
        no_prefix = strip_category_prefix(raw_ocr_text)
        name_text, multiplier = split_quantity_suffix(no_prefix)
        key = normalize(name_text)
        if not key:
            return None, multiplier

        if key in self._dict:
            en_name = self._dict[key]
            self._log(
                f"[Translator] EXACT {self._language} '{raw_ocr_text.strip()}' "
                f"-> '{en_name}' x{multiplier}"
            )
            return TranslationMatch(en_name, multiplier, True, "exact"), multiplier

        # Do not fuzzy-match levelled gems across adjacent levels.
        has_level = any(word in key for word in _LEVEL_WORDS)
        if not has_level:
            threshold = FUZZY_THRESHOLD_RU if self._language == "ru" else FUZZY_THRESHOLD_EN
            best_key, score = self._best_fuzzy(key, threshold)
            if best_key is not None:
                en_name = self._dict[best_key]
                self._log(
                    f"[Translator] FUZZY {self._language} '{raw_ocr_text.strip()}' "
                    f"-> '{en_name}' score={score:.2f} x{multiplier}"
                )
                return (
                    TranslationMatch(en_name, multiplier, False, "fuzzy", score),
                    multiplier,
                )
        else:
            self._log(
                f"[Translator] level marker in '{raw_ocr_text.strip()}'; "
                "fuzzy matching skipped"
            )

        # Deliberately no suffix matching: accepting arbitrary text that merely
        # ends with a known item name was a source of false in-game detections.
        self._log(
            f"[Translator] no match for '{raw_ocr_text.strip()}' "
            f"(locale={self._language}, key='{key}')"
        )
        return None, multiplier

    def try_translate(self, raw_ocr_text: str) -> tuple[str | None, int]:
        """Legacy API: return (canonical English name, multiplier)."""
        match, multiplier = self.try_translate_detailed(raw_ocr_text)
        return (match.en_name if match else None, multiplier)

    def _best_fuzzy(self, key: str, threshold: float) -> tuple[str | None, float]:
        candidates = [
            candidate
            for candidate in self._dict
            if abs(len(candidate) - len(key)) <= FUZZY_MAX_LEN_DIFF
        ]
        if not candidates:
            return None, 0.0

        results = process.extract(
            key,
            candidates,
            scorer=fuzz.ratio,
            score_cutoff=threshold * 100,
            limit=2,
        )
        if not results:
            return None, 0.0

        best_key, best_score, _ = results[0]
        if len(results) > 1:
            second_score = results[1][1]
            if best_score - second_score < FUZZY_MIN_MARGIN:
                self._log(
                    f"[Translator] ambiguous fuzzy match '{key}': "
                    f"{best_key} ({best_score:.1f}) vs "
                    f"{results[1][0]} ({second_score:.1f})"
                )
                return None, 0.0

        return best_key, best_score / 100.0


# New descriptive name; retain RuTranslator for existing application imports.
RuneshapeTranslator = RuTranslator


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print('Usage: python ru_translator.py <json> "<OCR text>" [ru|en]')
        raise SystemExit(1)

    translator = RuTranslator(
        sys.argv[1],
        log=print,
        language=sys.argv[3] if len(sys.argv) > 3 else "ru",
    )
    match, multiplier = translator.try_translate_detailed(sys.argv[2])
    print()
    print(f"Result: en='{match.en_name if match else None}' multiplier={multiplier}")
