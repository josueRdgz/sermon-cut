"""Local Reina Valera 1960 lookup for editorial prompts."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from app.core.paths import ROOT_DIR

_BIBLE_DIRS = (
    ROOT_DIR / "frontend" / "public" / "bible" / "rv1960",
    ROOT_DIR / "frontend" / "dist" / "bible" / "rv1960",
)
_REF = re.compile(
    r"(?P<book>(?:\d\s*)?[A-Za-zÁÉÍÓÚÜÑáéíóúüñ.]+(?:\s+[A-Za-zÁÉÍÓÚÜÑáéíóúüñ.]+){0,3})"
    r"\s+(?P<chapter>\d{1,3})"
    r"(?:\s*[:.]\s*(?P<start>\d{1,3})(?:\s*[-–]\s*(?P<end>\d{1,3}))?)?",
    re.UNICODE,
)
_MAX_VERSES = 40
_MAX_CHARS = 3500


def _fold(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.casefold())
    stripped = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", "", stripped)


def _bible_dir() -> Path | None:
    for path in _BIBLE_DIRS:
        if (path / "index.json").is_file():
            return path
    return None


@lru_cache(maxsize=1)
def _book_index() -> tuple[tuple[str, str, str], ...]:
    directory = _bible_dir()
    if directory is None:
        return ()
    try:
        payload = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    books: list[tuple[str, str, str]] = []
    if not isinstance(payload, list):
        return ()
    for item in payload:
        if not isinstance(item, dict):
            continue
        book_id = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if book_id and name:
            books.append((book_id, name, _fold(name)))
    books.sort(key=lambda item: len(item[2]), reverse=True)
    return tuple(books)


@lru_cache(maxsize=32)
def _load_book(book_id: str) -> dict | None:
    directory = _bible_dir()
    if directory is None:
        return None
    path = directory / f"{book_id}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _match_book(raw: str) -> tuple[str, str] | None:
    needle = _fold(raw)
    if not needle:
        return None
    aliases = {
        "salmo": "salmos",
        "cantar": "cantares",
        "cantardeloscantares": "cantares",
        "apocalipsis": "apocalipsis",
    }
    needle = aliases.get(needle, needle)
    for book_id, name, folded in _book_index():
        if folded == needle or folded.startswith(needle) or needle.startswith(folded):
            return book_id, name
    return None


def passage_text(reference: str | None) -> str | None:
    """Return RV1960 verses for a free-text reference, or None if unresolved."""
    raw = (reference or "").strip()
    if not raw:
        return None
    match = _REF.search(raw)
    if match is None:
        return None
    book = _match_book(match.group("book"))
    if book is None:
        return None
    book_id, book_name = book
    payload = _load_book(book_id)
    if payload is None:
        return None
    chapters = payload.get("chapters")
    if not isinstance(chapters, list):
        return None
    chapter_no = int(match.group("chapter"))
    if chapter_no < 1 or chapter_no > len(chapters):
        return None
    verses = chapters[chapter_no - 1]
    if not isinstance(verses, list) or not verses:
        return None
    start = int(match.group("start") or 1)
    end = int(match.group("end") or (match.group("start") or len(verses)))
    start = max(1, start)
    end = min(len(verses), max(start, end))
    if end - start + 1 > _MAX_VERSES:
        end = start + _MAX_VERSES - 1
    heading = (
        f"{book_name} {chapter_no}:{start}-{end}"
        if end > start
        else f"{book_name} {chapter_no}:{start}"
    )
    lines = [heading]
    for number in range(start, end + 1):
        text = str(verses[number - 1] or "").strip()
        if text:
            lines.append(f"{number} {text}")
    blob = "\n".join(lines).strip()
    if len(blob) > _MAX_CHARS:
        blob = blob[: _MAX_CHARS - 1].rstrip() + "…"
    return blob or None
