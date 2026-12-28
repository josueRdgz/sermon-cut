"""Caption text helpers for split, join and repeated copies."""

from app.services.reels.service import (
    collapse_repeated_caption,
    join_caption_text,
    split_caption_text,
)


def test_collapse_repeated_caption_unwraps_looped_copies() -> None:
    unit = "Bienvenidos. Este es un video de prueba local."
    assert collapse_repeated_caption(" ".join([unit] * 6)) == unit
    assert collapse_repeated_caption(unit) == unit


def test_split_and_join_keep_each_word_once() -> None:
    left, right = split_caption_text(
        "hola mundo desde el editor",
        start=10.0,
        cut=14.0,
        end=20.0,
    )
    assert left
    assert right
    assert f"{left} {right}" == "hola mundo desde el editor"
    assert join_caption_text(left, right) == "hola mundo desde el editor"
    assert join_caption_text("hola mundo", "hola mundo") == "hola mundo"
