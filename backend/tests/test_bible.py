"""Local Bible lookup used by the editorial prompts."""

from app.services.bible import passage_text


def test_passage_text_reads_john_range() -> None:
    text = passage_text("Juan 3:16-17")
    assert text is not None
    assert "Juan 3:16-17" in text
    assert "16 " in text
    assert "17 " in text


def test_passage_text_accepts_numbered_book() -> None:
    text = passage_text("1 Juan 4:8")
    assert text is not None
    assert "1 Juan 4:8" in text


def test_passage_text_returns_none_for_unknown_reference() -> None:
    assert passage_text("no es una cita") is None
    assert passage_text(None) is None
