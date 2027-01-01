"""
ru_translator.py

Совместимый RU/EN переводчик названий наград в канонические английские имена.
Сохраняет старый API RuTranslator.try_translate() и добавляет подробный результат
для безопасной проверки найденных названий перед показом игрового оверлея.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz, process
from rapidfuzz.distance import Levenshtein


_CATEGORY_PREFIX_RE = re.compile(
    r"(Умение|Поддержка|Skill|Support)\s*:\s*",
    re.IGNORECASE,
)
# Runeshape rows may wrap a normal skill name in a level label. Keep the
# level as metadata while resolving the underlying gem through the dictionary.
_LEVEL_PREFIX_RE = re.compile(
    # The OCR crop sometimes drops the first character of 'Уровень'.
    # 'умения 20:' is the stable part of the marker, so accept it on its own.
    r"(?:уровень\s+умения|умения|skill\s+level|level)\s*(\d+)\s*[:：]\s*",
    re.IGNORECASE,
)

_FUZZY_RU_LEVEL_PREFIX_RE = re.compile(
    r"уровень\s+([а-яё]{4,10})\s*(\d+)\s*[:：]\s*",
    re.IGNORECASE,
)
_PAREN_SUFFIX_RE = re.compile(r"\(([^()]*)\)\s*$")
_OPEN_PAREN_QUANTITY_SUFFIX_RE = re.compile(
    r"\(([0-9IiLlOoЗзІі]{1,3})\s*$"
)
_X_QUANTITY_SUFFIX_RE = re.compile(r"\s+[xх×]\s*([^\s]+)\s*$", re.IGNORECASE)
_LEADING_X_QUANTITY_RE = re.compile(
    r"^\s*([0-9IiLlOoЗз]{1,3})\s*[xх×]\s*(.+?)\s*$",
    re.IGNORECASE,
)

_OCR_DIGIT_TRANSLATION = str.maketrans(
    {
        "О": "0", "о": "0", "O": "0", "o": "0",
        "З": "3", "з": "3",
        "I": "1", "i": "1", "l": "1", "І": "1", "і": "1",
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
_CANONICAL_LEVEL_SUFFIX_RE = re.compile(r"^(.*?)\s+(?:уровень|level)\s+(\d+)$", re.IGNORECASE)
_RU_WORD_RE = re.compile(r"[\u0430-\u044f\u0451]+", re.IGNORECASE)
_UNCUT_LEVELS = {19, 20}


@dataclass(frozen=True)
class TranslationMatch:
    en_name: str
    multiplier: int
    exact: bool
    method: str
    score: float = 1.0
    gem_level: int | None = None


_RU_LOOKALIKE_TRANSLATION = str.maketrans(
    {
        "ё": "е",
        "a": "а", "b": "в", "c": "с", "e": "е", "h": "н",
        "k": "к", "m": "м", "o": "о", "p": "р", "t": "т",
        "x": "х", "y": "у",
    }
)


def normalize(text: str) -> str:
    """Compose Unicode text, case-fold it, remove punctuation and collapse spaces."""
    value = unicodedata.normalize("NFC", text).casefold()
    value = unicodedata.normalize("NFC", value)
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def fold_russian_ocr(normalized: str) -> str:
    """Fold ё/е and Latin lookalikes only inside predominantly Cyrillic names."""
    if not _RU_WORD_RE.search(normalized):
        return normalized
    return normalized.translate(_RU_LOOKALIKE_TRANSLATION)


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
    Split stack quantity written as "(3)", a truncated "(3", or "x3"/"×3".
    An open parenthesis is accepted only when its entire trailing content is
    an OCR-compatible numeral. Level suffixes such as "(Level 20)" stay intact.
    Leading labels such as "5x Random Currency" are not treated as quantities.
    """
    value = text.strip()
    paren = _PAREN_SUFFIX_RE.search(value)
    if paren:
        quantity = _quantity_from_text(paren.group(1))
        if quantity is not None:
            return value[:paren.start()].rstrip(), quantity

    # A rare WinRT OCR failure drops the closing parenthesis at the screen
    # edge. Accept this only for a pure numeric suffix; text such as "(Level 5"
    # must remain part of the name and follow the level-handling path.
    open_paren = _OPEN_PAREN_QUANTITY_SUFFIX_RE.search(value)
    if open_paren:
        quantity = _quantity_from_text(open_paren.group(1))
        if quantity is not None:
            return value[:open_paren.start()].rstrip(), quantity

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


def _split_skill_level_prefix(text: str) -> tuple[str, int | None]:
    """Return the underlying gem label and an optional explicit gem level.

    The Russian "умения" token may be damaged by WinRT on small reward rows.
    Accept at most two character edits, and only in the strict
    "Уровень <single word> <number>:" structure. The reward name itself is
    still resolved by the normal dictionary gates.
    """
    match = _LEVEL_PREFIX_RE.search(text)
    if match is not None:
        return text[match.end():].strip(), int(match.group(1))

    fuzzy_match = _FUZZY_RU_LEVEL_PREFIX_RE.search(text)
    if fuzzy_match is None:
        return text, None

    marker = fuzzy_match.group(1).casefold()
    if Levenshtein.distance(marker, "умения") > 2:
        return text, None

    return text[fuzzy_match.end():].strip(), int(fuzzy_match.group(2))


def _split_canonical_level_suffix(en_name: str) -> tuple[str, int | None]:
    """Extract a level suffix from a dictionary's canonical name."""
    match = _CANONICAL_LEVEL_SUFFIX_RE.fullmatch(en_name)
    if match is None:
        return en_name, None
    return match.group(1).strip(), int(match.group(2))


def _uncut_gem_stem(text: str) -> bool:
    """Check the distinctive Russian uncut-stone phrase despite OCR slips."""
    tokens = _RU_WORD_RE.findall(normalize(text))
    uncut_prefixes = (
        "\u043d\u0435\u043e\u0433\u0440\u0430\u043d",
        "\u043e\u0433\u0440\u0430\u043d",
    )
    has_uncut_word = any(token.startswith(uncut_prefixes) for token in tokens)
    has_stone_word = any(
        Levenshtein.distance(token, "\u043a\u0430\u043c\u0435\u043d\u044c") <= 2
        for token in tokens
    )
    return has_uncut_word and has_stone_word


def _uncut_gem_kind(text: str) -> str | None:
    """Identify skill vs spirit gems from their Russian type word."""
    if not _uncut_gem_stem(text):
        return None

    tokens = _RU_WORD_RE.findall(normalize(text))
    is_skill = any(
        Levenshtein.distance(token, "\u0443\u043c\u0435\u043d\u0438\u044f") <= 2
        for token in tokens
    )
    is_spirit = any(
        Levenshtein.distance(token, "\u0434\u0443\u0445\u0430") <= 1
        for token in tokens
    )
    if is_skill == is_spirit:
        return None
    return "uncut skill gem" if is_skill else "uncut spirit gem"


def _uncut_level_suffix(text: str) -> tuple[str, int] | None:
    """Extract only explicit level 19/20 suffixes from an uncut-gem OCR line."""
    value = text.strip()
    suffix = _PAREN_SUFFIX_RE.search(value)
    if suffix:
        inside = suffix.group(1).strip()
        number = re.search(r"(\d+)\s*$", inside)
        if number is None or int(number.group(1)) not in _UNCUT_LEVELS:
            return None
        marker = inside[:number.start()].strip()
        if marker and not re.search(
            r"\u0443\u0440\u043e\u0432|level", marker, re.IGNORECASE
        ):
            return None
        return value[:suffix.start()].strip(), int(number.group(1))

    marker = re.search(
        r"(?:\u0443\u0440\u043e\u0432\w*|level)\s*(19|20)\s*$",
        value,
        re.IGNORECASE,
    )
    if marker is None:
        return None
    return value[:marker.start()].strip(), int(marker.group(1))


def _match_uncut_level_gem(text: str) -> tuple[str, int, int] | None:
    """Resolve the four commonly misread Russian level-19/20 uncut gems."""
    value, quantity = split_quantity_suffix(text)
    parsed = _uncut_level_suffix(value)

    # A bare '(19)' or '(20)' is normally parsed as a stack quantity. For an
    # otherwise clearly identified uncut gem, treat it as the explicit level.
    if parsed is None and quantity in _UNCUT_LEVELS:
        kind = _uncut_gem_kind(value)
        if kind:
            return kind, quantity, 1
    if parsed is None:
        return None

    base_text, level = parsed
    kind = _uncut_gem_kind(base_text)
    if kind is None:
        return None
    return kind, level, quantity


def _has_uncut_level_marker(text: str) -> bool:
    """Prevent generic fuzzy matching when an uncut gem's level text is damaged."""
    if not _uncut_gem_stem(text):
        return False
    suffix = _PAREN_SUFFIX_RE.search(text.strip())
    if suffix:
        inside = suffix.group(1).strip()
        if re.search(r"\u0443\u0440\u043e\u0432|level", inside, re.IGNORECASE):
            return True
        if re.fullmatch(r"(?:19|20)", inside):
            return True
    return bool(
        re.search(
            r"(?:\u0443\u0440\u043e\u0432\w*|level)\s*\d*",
            text,
            re.IGNORECASE,
        )
    )


def _repair_common_ocr_glyphs(text: str) -> str:
    """Repair narrowly scoped OCR confusions confirmed in the reward panel."""
    value = text.replace("±", "i")
    value = re.sub(r"\bun[\W_]+que\b", "unique", value, flags=re.IGNORECASE)
    # Windows OCR repeatedly reads the first word of "Дождь клинков" as
    # "Д40>кдь" / "ДО>кдь". Repair only this distinctive two-part pattern.
    value = re.sub(r"\bд(?:40|о)\s*>\s*кдь\b", "дождь", value, flags=re.IGNORECASE)
    # A second observed variant reads "клинков" as "юпинков" on the same row.
    value = re.sub(r"\bдождь\s+юпинков\b", "дождь клинков", value, flags=re.IGNORECASE)
    # In "Взрывное преображение", OCR can confuse ж with к after a broken glyph.
    value = re.sub(r"\bпреобра\s*>\s*кение\b", "преображение", value, flags=re.IGNORECASE)
    # On the runes panel, WinRT OCR reads "Руна освобождения" as the very
    # specific string "гуна освоб0>кдения". Repair only this observed phrase.
    value = re.sub(
        r"\bгуна\s+освоб0\s*>\s*кдения\b",
        "руна освобождения",
        value,
        flags=re.IGNORECASE,
    )
    # English UI occasionally splits the distinctive word "Thaumaturgic".
    value = re.sub(
        r"\bthaumatur\s+ic\b",
        "thaumaturgic",
        value,
        flags=re.IGNORECASE,
    )
    # WinRT can omit the apostrophe in "The Greatwolf's Rune".
    value = re.sub(
        r"\bthe\s+greatwolfs\s+rune\b",
        "the greatwolf's rune",
        value,
        flags=re.IGNORECASE,
    )
    # General Windows OCR confusion: Cyrillic "ж" is often split into ">к"
    # (or ">k" when the final glyph is read as Latin). Keep this after the
    # item-specific repairs above so their more distinctive patterns stay intact.
    value = re.sub(r">[кk]", "ж", value, flags=re.IGNORECASE)
    return value


def _split_leading_known_quantity(
    text: str,
    dictionaries: dict[str, dict[str, str]],
) -> tuple[str, int | None]:
    """Strip a leading OCR'd stack count only when the remaining name is known.

    Runeshape rows display counts as "3x Item". Windows OCR often reads "1x"
    as "lx" or "i x", and "10x" as "IOX". Requiring an exact dictionary key
    after the count prevents this from consuming the intentional reward name
    "5x Random Currency".
    """
    match = _LEADING_X_QUANTITY_RE.match(text.strip())
    if match is None:
        return text, None

    quantity = _quantity_from_text(match.group(1))
    if quantity is None:
        return text, None

    candidate = _repair_common_ocr_glyphs(match.group(2).strip())
    candidate_key = normalize(candidate)
    if not candidate_key or not any(
        candidate_key in dictionary for dictionary in dictionaries.values()
    ):
        return text, None

    return match.group(2).strip(), quantity


def _dominant_script_locale(text: str) -> str | None:
    """Identify whether OCR text is predominantly Latin (EN) or Cyrillic (RU)."""
    latin = 0
    cyrillic = 0
    for char in text:
        if not char.isalpha():
            continue
        char_name = unicodedata.name(char, "")
        if "LATIN" in char_name:
            latin += 1
        elif "CYRILLIC" in char_name:
            cyrillic += 1

    if latin >= 3 and latin >= cyrillic * 1.5:
        return "en"
    if cyrillic >= 3 and cyrillic >= latin * 1.5:
        return "ru"
    return None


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
        self._folded_ru_dict = self._build_folded_russian_index()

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

    def _build_folded_russian_index(self) -> dict[str, str]:
        """Build an OCR-tolerant RU index, dropping keys that map to different items."""
        folded: dict[str, str] = {}
        ambiguous: set[str] = set()

        for russian_key, english_name in self._dicts["ru"].items():
            folded_key = fold_russian_ocr(russian_key)
            if folded_key in ambiguous:
                continue

            previous = folded.get(folded_key)
            if previous is not None and previous != english_name:
                folded.pop(folded_key, None)
                ambiguous.add(folded_key)
                self._log(
                    f"[Translator] ambiguous folded RU key '{folded_key}': "
                    "disabled to prevent a wrong item match"
                )
            else:
                folded[folded_key] = english_name

        return folded

    @property
    def is_available(self) -> bool:
        return bool(self._dict)

    @property
    def language(self) -> str:
        return self._language

    def try_translate_detailed(self, raw_ocr_text: str) -> tuple[TranslationMatch | None, int]:
        """Return a dictionary match and quantity; unknown OCR text is rejected."""
        no_category = strip_category_prefix(raw_ocr_text)
        lookup_text, leading_multiplier = _split_leading_known_quantity(
            no_category,
            self._dicts,
        )
        structured_uncut = _match_uncut_level_gem(lookup_text)
        if structured_uncut is not None:
            en_name, gem_level, suffix_multiplier = structured_uncut
            multiplier = leading_multiplier or suffix_multiplier
            self._log(
                f"[Translator] STRUCTURED RU '{raw_ocr_text.strip()}' "
                f"-> '{en_name}' gem_level={gem_level} x{multiplier}"
            )
            return (
                TranslationMatch(
                    en_name, multiplier, False, "structured", gem_level=gem_level
                ),
                multiplier,
            )

        gem_text, gem_level = _split_skill_level_prefix(lookup_text)
        name_text, suffix_multiplier = split_quantity_suffix(gem_text)
        multiplier = leading_multiplier or suffix_multiplier
        repaired_name = _repair_common_ocr_glyphs(name_text)
        key = normalize(repaired_name)
        if not key:
            return None, multiplier

        # OCR can read Latin reward names on an RU client (and vice versa).
        # Prefer the dictionary matching the actual script, while retaining the
        # selected locale whenever the text is mixed or ambiguous.
        detected_locale = _dominant_script_locale(repaired_name)
        lookup_order = (
            [detected_locale, self._language]
            if detected_locale and detected_locale != self._language
            else [self._language]
        )

        has_level = (
            gem_level is not None
            or any(word in key for word in _LEVEL_WORDS)
            or _has_uncut_level_marker(no_category)
        )
        for locale in lookup_order:
            dictionary = self._dicts[locale]
            if key in dictionary:
                en_name, dictionary_level = _split_canonical_level_suffix(dictionary[key])
                if gem_level is not None and dictionary_level is not None and gem_level != dictionary_level:
                    self._log(
                        f"[Translator] conflicting gem levels in '{raw_ocr_text.strip()}': "
                        f"OCR={gem_level}, dictionary={dictionary_level}"
                    )
                    return None, multiplier
                resolved_level = gem_level if gem_level is not None else dictionary_level
                self._log(
                    f"[Translator] EXACT {locale} '{raw_ocr_text.strip()}' "
                    f"-> '{en_name}' gem_level={resolved_level} x{multiplier}"
                    + (" (script fallback)" if locale != self._language else "")
                )
                return (
                    TranslationMatch(
                        en_name, multiplier, True, "exact", gem_level=resolved_level
                    ),
                    multiplier,
                )

            # Russian OCR can mix Latin glyphs into Cyrillic words or confuse ё/е.
            # Use this exact secondary index before fuzzy matching; collisions were
            # removed while building the index, so it cannot silently pick a rival item.
            if locale == "ru":
                folded_key = fold_russian_ocr(key)
                folded_match = self._folded_ru_dict.get(folded_key)
                if folded_match is not None:
                    en_name, dictionary_level = _split_canonical_level_suffix(folded_match)
                    if (
                        gem_level is not None
                        and dictionary_level is not None
                        and gem_level != dictionary_level
                    ):
                        self._log(
                            f"[Translator] conflicting gem levels in '{raw_ocr_text.strip()}': "
                            f"OCR={gem_level}, dictionary={dictionary_level}"
                        )
                        return None, multiplier

                    resolved_level = (
                        gem_level if gem_level is not None else dictionary_level
                    )
                    self._log(
                        f"[Translator] FOLDED RU '{raw_ocr_text.strip()}' "
                        f"-> '{en_name}' gem_level={resolved_level} x{multiplier}"
                    )
                    return (
                        TranslationMatch(
                            en_name, multiplier, False, "folded",
                            score=1.0, gem_level=resolved_level,
                        ),
                        multiplier,
                    )

            # Never fuzzy-match levelled names: adjacent gem levels can have
            # different prices even when their labels differ by one character.
            if has_level:
                continue

            threshold = FUZZY_THRESHOLD_RU if locale == "ru" else FUZZY_THRESHOLD_EN
            best_key, score = self._best_fuzzy(key, threshold, dictionary=dictionary)
            if best_key is not None:
                en_name = dictionary[best_key]
                self._log(
                    f"[Translator] FUZZY {locale} '{raw_ocr_text.strip()}' "
                    f"-> '{en_name}' score={score:.2f} x{multiplier}"
                    + (" (script fallback)" if locale != self._language else "")
                )
                return TranslationMatch(en_name, multiplier, False, "fuzzy", score), multiplier

        if has_level:
            self._log(
                f"[Translator] level marker in '{raw_ocr_text.strip()}'; "
                "fuzzy matching skipped"
            )

        # Deliberately no suffix matching: accepting arbitrary text that merely
        # ends with a known item name remains forbidden.
        self._log(
            f"[Translator] no match for '{raw_ocr_text.strip()}' "
            f"(locale={self._language}, detected={detected_locale}, key='{key}')"
        )
        return None, multiplier

    def try_translate(self, raw_ocr_text: str) -> tuple[str | None, int]:
        """Legacy API: return (canonical English name, multiplier)."""
        match, multiplier = self.try_translate_detailed(raw_ocr_text)
        return (match.en_name if match else None, multiplier)

    def _best_fuzzy(
        self,
        key: str,
        threshold: float,
        dictionary: dict[str, str] | None = None,
    ) -> tuple[str | None, float]:
        source = dictionary if dictionary is not None else self._dict
        candidates = [
            candidate
            for candidate in source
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
