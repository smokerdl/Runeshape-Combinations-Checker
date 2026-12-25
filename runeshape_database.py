"""Bilingual Runeshape Combinations database sync from PoE2DB.

The application database intentionally stores one unique reward label per locale,
not every recipe row shown by PoE2DB. Repeated rows such as "Orb of Annulment x2"
and "Orb of Annulment x3" are therefore normalized to the same canonical reward.
The public JSON contract remains a list of {"en": ..., "ru": ...} objects.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests


DATABASE_URLS = {
    "en": "https://poe2db.tw/us/Runeshape_Combinations",
    "ru": "https://poe2db.tw/ru/Runeshape_Combinations",
}
REQUEST_TIMEOUT_SECONDS = 12.0
REQUEST_RETRIES = 1
USER_AGENT = (
    "Runeshape-Combinations-Checker/1.0 "
    "(https://github.com/smokerdl/Runeshape-Combinations-Checker)"
)
_HEADER_RE = re.compile(
    r"(?:Runeshape\s+Combinations|Рунотворческие\s+комбинации)\s*/\s*(\d+)",
    re.IGNORECASE,
)
_TRAILING_QUANTITY_RE = re.compile(r"\s+[x×]\s*\d+\s*$", re.IGNORECASE)
_NORMALIZE_RE = re.compile(r"[^\w\s]", re.UNICODE)


@dataclass(frozen=True)
class SourceRow:
    index: int
    name: str
    slug: str | None


class _Node:
    def __init__(self, tag: str, attrs: list[tuple[str, str | None]], parent=None):
        self.tag = tag
        self.attrs = {key: value or "" for key, value in attrs}
        self.parent = parent
        self.children: list[_Node | str] = []

    def descendants(self):
        for child in self.children:
            if isinstance(child, _Node):
                yield child
                yield from child.descendants()

    def text(self) -> str:
        return "".join(
            child.text() if isinstance(child, _Node) else child
            for child in self.children
        )


class _TreeBuilder(HTMLParser):
    _VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", [])
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs) -> None:
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in self._VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs) -> None:
        self.stack[-1].children.append(_Node(tag, attrs, self.stack[-1]))

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(data)

    def handle_endtag(self, tag: str) -> None:
        # PoE2DB occasionally omits closing table tags; recover to the nearest
        # matching ancestor without discarding the rest of the document.
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.stack = self.stack[:index]
                return


def _classes(node: _Node) -> set[str]:
    return set(node.attrs.get("class", "").split())


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalize_name(value: str) -> str:
    value = _NORMALIZE_RE.sub(" ", value.casefold())
    return re.sub(r"\s+", " ", value).strip()


def _canonical_reward_name(value: str) -> str:
    """Remove only the trailing reward stack count; retain leading names like 5x Random Currency."""
    value = _clean_text(value)
    return _TRAILING_QUANTITY_RE.sub("", value).strip()


def _name_slug(span: _Node) -> str | None:
    # Only use a link that actually contains the reward name. Rune icon links
    # in the same card have no text and are not valid identity keys.
    anchor = next(
        (
            node for node in span.descendants()
            if node.tag == "a" and _clean_text(node.text())
        ),
        None,
    )
    if anchor is None:
        return None
    href = anchor.attrs.get("href", "").strip()
    path = urlparse(href).path.rstrip("/")
    raw_slug = path.rsplit("/", 1)[-1] if path else ""
    slug = unquote(raw_slug).strip()
    return slug or None


def parse_source_page(html_text: str, locale: str) -> tuple[int, list[SourceRow]]:
    """Parse the main Runeshape Combinations list for one PoE2DB locale."""
    if locale not in DATABASE_URLS:
        raise ValueError(f"Unsupported locale: {locale!r}")
    if not html_text or not html_text.strip():
        raise ValueError(f"PoE2DB returned an empty {locale} page.")

    parser = _TreeBuilder()
    parser.feed(html_text)
    parser.close()

    header = next(
        (
            node for node in parser.root.descendants()
            if node.tag == "h5"
            and "card-header" in _classes(node)
            and _HEADER_RE.search(_clean_text(node.text()))
        ),
        None,
    )
    if header is None:
        raise ValueError(
            f"Could not find the Runeshape Combinations header on the {locale} page."
        )

    header_match = _HEADER_RE.search(_clean_text(header.text()))
    assert header_match is not None
    declared_count = int(header_match.group(1))

    card = header.parent
    while card is not None and not (card.tag == "div" and "card" in _classes(card)):
        card = card.parent
    if card is None:
        raise ValueError(f"Could not locate the combinations card on the {locale} page.")

    container = next(
        (
            node for node in card.descendants()
            if node.tag == "div"
            and {"row", "row-cols-1"}.issubset(_classes(node))
            and node.attrs.get("id")
        ),
        None,
    )
    if container is None:
        raise ValueError(f"Could not locate the combinations row container on {locale}.")

    cards = [
        child for child in container.children
        if isinstance(child, _Node)
        and child.tag == "div"
        and "col" in _classes(child)
    ]
    if len(cards) != declared_count:
        raise ValueError(
            f"{locale}: header declares {declared_count} rows, "
            f"but parser found {len(cards)} cards. Refusing an unsafe update."
        )

    rows: list[SourceRow] = []
    for index, item_card in enumerate(cards):
        label_span = next(
            (
                node for node in item_card.descendants()
                if node.tag == "span"
                and _clean_text(node.text())
                and "default" not in _classes(node)
            ),
            None,
        )
        if label_span is None:
            raise ValueError(f"{locale}: combination card #{index + 1} has no name.")
        name = _canonical_reward_name(label_span.text())
        if not name:
            raise ValueError(f"{locale}: combination card #{index + 1} has an empty name.")
        rows.append(SourceRow(index=index, name=name, slug=_name_slug(label_span)))

    return declared_count, rows


def fetch_source_pages(
    session: requests.Session | None = None,
    *,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
    retries: int = REQUEST_RETRIES,
) -> dict[str, object]:
    """Download both locales and pair rows using verified matching page slugs."""
    if timeout <= 0 or retries < 0:
        raise ValueError("timeout must be positive and retries must be non-negative.")

    http = session or requests.Session()
    http.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
        }
    )

    parsed: dict[str, tuple[int, list[SourceRow]]] = {}
    for locale, url in DATABASE_URLS.items():
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                response = http.get(url, timeout=timeout)
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "")
                if content_type and "html" not in content_type.casefold():
                    raise ValueError(
                        f"{locale}: expected HTML, received Content-Type {content_type!r}"
                    )
                # requests defaults text/html without an explicit charset to ISO-8859-1.
                # PoE2DB serves UTF-8; prefer an explicit charset, otherwise use the
                # detector rather than requests' generic default.
                charset_match = re.search(r"charset\s*=\s*([^;\s]+)", content_type, re.IGNORECASE)
                if charset_match:
                    response.encoding = charset_match.group(1).strip("\"'")
                else:
                    response.encoding = response.apparent_encoding or "utf-8"
                parsed[locale] = parse_source_page(response.text, locale)
                break
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if attempt >= retries:
                    raise RuntimeError(f"Failed to parse PoE2DB {locale} page: {exc}") from exc
        if locale not in parsed:
            raise RuntimeError(f"Failed to download PoE2DB {locale} page: {last_error}")

    en_count, en_rows = parsed["en"]
    ru_count, ru_rows = parsed["ru"]
    if en_count != ru_count or len(en_rows) != len(ru_rows):
        raise ValueError(
            f"PoE2DB locale pages disagree: EN={en_count}/{len(en_rows)}, "
            f"RU={ru_count}/{len(ru_rows)}."
        )

    by_en: dict[str, str] = {}
    by_ru: dict[str, str] = {}
    for en_row, ru_row in zip(en_rows, ru_rows):
        if en_row.index != ru_row.index:
            raise ValueError("PoE2DB row indexes are not aligned.")
        # Rows are paired in source order only after validating the stable slug.
        # This fallback is necessary for a small number of plain-text rewards
        # which have no named anchor on either localized page.
        if (en_row.slug or "").casefold() != (ru_row.slug or "").casefold():
            raise ValueError(
                f"PoE2DB locale identity mismatch at row {en_row.index + 1}: "
                f"{en_row.slug!r} != {ru_row.slug!r}."
            )

        en_name = en_row.name
        ru_name = ru_row.name
        en_key = normalize_name(en_name)
        ru_key = normalize_name(ru_name)
        if not en_key or not ru_key:
            raise ValueError(f"Empty localized name at PoE2DB row {en_row.index + 1}.")

        existing_ru = by_en.get(en_key)
        if existing_ru is not None and normalize_name(existing_ru) != ru_key:
            raise ValueError(
                f"Ambiguous Russian localization for {en_name!r}: "
                f"{existing_ru!r} vs {ru_name!r}."
            )
        existing_en = by_ru.get(ru_key)
        if existing_en is not None and normalize_name(existing_en) != en_key:
            raise ValueError(
                f"Ambiguous English localization for {ru_name!r}: "
                f"{existing_en!r} vs {en_name!r}."
            )
        by_en.setdefault(en_key, ru_name)
        by_ru.setdefault(ru_key, en_name)

    records: list[dict[str, str]] = []
    emitted_en: set[str] = set()
    for row in en_rows:
        key = normalize_name(row.name)
        if key in by_en and key not in emitted_en:
            records.append({"en": row.name, "ru": by_en[key]})
            emitted_en.add(key)

    return {
        "records": records,
        "source_rows": en_count,
        "unique_records": len(records),
    }


def load_database(path: str | Path) -> list[dict[str, str]]:
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Runeshape database root must be a JSON array.")
    records: list[dict[str, str]] = []
    for index, item in enumerate(data):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("en"), str)
            or not isinstance(item.get("ru"), str)
            or not item["en"].strip()
            or not item["ru"].strip()
        ):
            raise ValueError(f"Invalid database record at index {index}.")
        records.append({"en": item["en"], "ru": item["ru"]})
    return records


def find_missing_records(
    existing: list[dict[str, str]],
    source_records: list[dict[str, str]],
) -> list[dict[str, str]]:
    existing_names = {normalize_name(item["en"]) for item in existing}
    return [
        {"en": item["en"], "ru": item["ru"]}
        for item in source_records
        if normalize_name(item["en"]) not in existing_names
    ]


def _merge_database_details(
    existing: list[dict[str, str]],
    source_records: list[dict[str, str]],
) -> tuple[list[dict[str, str]], int, int, int]:
    """Merge using current PoE2DB labels as canonical, retaining unmatched legacy records."""
    source_by_en: dict[str, dict[str, str]] = {}
    source_by_ru: dict[str, dict[str, str]] = {}
    for item in source_records:
        en_key = normalize_name(item["en"])
        ru_key = normalize_name(item["ru"])
        previous_en = source_by_en.get(en_key)
        if previous_en is not None and normalize_name(previous_en["ru"]) != ru_key:
            raise ValueError(f"Ambiguous source localization for {item['en']!r}.")
        previous_ru = source_by_ru.get(ru_key)
        if previous_ru is not None and normalize_name(previous_ru["en"]) != en_key:
            raise ValueError(f"Ambiguous source English name for {item['ru']!r}.")
        source_by_en.setdefault(en_key, item)
        source_by_ru.setdefault(ru_key, item)

    existing_by_en: dict[str, dict[str, str]] = {}
    existing_by_ru: dict[str, dict[str, str]] = {}
    for item in existing:
        existing_by_en.setdefault(normalize_name(item["en"]), item)
        existing_by_ru.setdefault(normalize_name(item["ru"]), item)

    added_count = sum(
        1
        for item in source_records
        if normalize_name(item["en"]) not in existing_by_en
        and normalize_name(item["ru"]) not in existing_by_ru
    )
    replaced_keys: set[str] = set()
    merged: list[dict[str, str]] = []
    emitted_en: set[str] = set()

    for old_item in existing:
        en_key = normalize_name(old_item["en"])
        ru_key = normalize_name(old_item["ru"])
        current_item = source_by_en.get(en_key) or source_by_ru.get(ru_key)
        item = current_item or old_item
        item_key = normalize_name(item["en"])

        if current_item is not None and old_item != current_item:
            replaced_keys.add(item_key)

        # Multiple historical English labels can point to the same current
        # Russian label. Keep the current source row once, not as duplicate
        # dictionary keys whose first entry would win during translation.
        if item_key in emitted_en:
            continue
        merged.append({"en": item["en"], "ru": item["ru"]})
        emitted_en.add(item_key)

    for item in source_records:
        key = normalize_name(item["en"])
        if key not in emitted_en:
            merged.append({"en": item["en"], "ru": item["ru"]})
            emitted_en.add(key)

    removed_count = max(0, len(existing) + added_count - len(merged))
    return merged, added_count, len(replaced_keys), removed_count


def merge_database(
    existing: list[dict[str, str]],
    source_records: list[dict[str, str]],
) -> tuple[list[dict[str, str]], int]:
    """Return the merged records and the number of genuinely new rewards."""
    merged, added_count, _replaced_count, _removed_count = _merge_database_details(
        existing,
        source_records,
    )
    return merged, added_count


def write_database_atomic(path: str | Path, records: list[dict[str, str]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(records, ensure_ascii=False, indent=4) + "\n"
    backup = target.with_suffix(target.suffix + ".bak")
    if target.exists():
        shutil.copy2(target, backup)

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n",
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(content)
            temporary.flush()
            temporary_path = Path(temporary.name)
        temporary_path.replace(target)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def check_database(path: str | Path) -> dict:
    existing = load_database(path)
    source = fetch_source_pages()
    source_records = source["records"]
    missing = find_missing_records(existing, source_records)
    merged, added_count, replaced_count, removed_count = _merge_database_details(
        existing,
        source_records,
    )
    source_names = {normalize_name(item["en"]) for item in source_records}
    source_russian_names = {normalize_name(item["ru"]) for item in source_records}
    legacy_only_names = {
        normalize_name(item["en"])
        for item in existing
        if normalize_name(item["en"]) not in source_names
        and normalize_name(item["ru"]) not in source_russian_names
    }
    update_available = merged != existing
    return {
        "database_count": len(existing),
        "source_rows": source["source_rows"],
        "source_unique_count": source["unique_records"],
        "source_has_more": update_available,
        "update_available": update_available,
        "missing": missing,
        "missing_count": len(missing),
        "added_count": added_count,
        "replaced_count": replaced_count,
        "removed_count": removed_count,
        "legacy_only_count": len(legacy_only_names),
        "source_records": source_records,
    }


def update_database(path: str | Path, source_records: list[dict[str, str]]) -> dict:
    existing = load_database(path)
    merged, added_count, replaced_count, removed_count = _merge_database_details(
        existing,
        source_records,
    )
    changed = merged != existing
    if changed:
        write_database_atomic(path, merged)
    return {
        "previous_count": len(existing),
        "new_count": len(merged),
        "added_count": added_count,
        "replaced_count": replaced_count,
        "removed_count": removed_count,
        "changed": changed,
        "backup_path": (
            str(Path(path).with_suffix(Path(path).suffix + ".bak"))
            if changed else None
        ),
    }
