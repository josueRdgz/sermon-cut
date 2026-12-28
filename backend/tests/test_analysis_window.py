"""Sermon vs whole-cult windows for editorial analysis."""

from types import SimpleNamespace

from app.models.project import ProjectSourceKind
from app.services.ai.schemas import TranscriptSegmentInput
from app.services.analysis.source_window import (
    analysis_source_window,
    filter_segments_to_window,
    output_kind_from_instructions,
    resolve_output_kind,
    stamp_output_kind,
)


def _project(**kwargs):
    data = {
        "source_kind": ProjectSourceKind.sermon_only,
        "sermon_start_seconds": 120.0,
        "sermon_end_seconds": 900.0,
        "sermon_range_confirmed": True,
    }
    data.update(kwargs)
    return SimpleNamespace(**data)


def test_highlights_keep_full_service_window() -> None:
    project = _project(source_kind=ProjectSourceKind.full_service)
    assert analysis_source_window(project, output_kind="highlights") is None


def test_shorts_use_sermon_range() -> None:
    project = _project()
    assert analysis_source_window(project, output_kind="shorts") == (120.0, 900.0)


def test_shorts_on_full_service_still_prefer_sermon() -> None:
    project = _project(
        source_kind=ProjectSourceKind.full_service,
        sermon_range_confirmed=False,
    )
    assert analysis_source_window(project, output_kind="shorts") == (120.0, 900.0)


def test_highlights_of_sermon_only_stay_on_the_sermon() -> None:
    project = _project()
    assert analysis_source_window(project, output_kind="highlights") == (120.0, 900.0)


def test_filter_segments_keeps_overlapping_lines() -> None:
    segments = [
        TranscriptSegmentInput(order=0, start=0.0, end=10.0, text="canto"),
        TranscriptSegmentInput(order=1, start=130.0, end=140.0, text="gracia"),
    ]
    kept = filter_segments_to_window(segments, (120.0, 900.0))
    assert [item.text for item in kept] == ["gracia"]


def test_output_kind_from_highlights_prompt() -> None:
    assert output_kind_from_instructions("Formato Video Highlights. Une los mejores") == "highlights"
    assert output_kind_from_instructions("Formato Shorts/Reels.") == "shorts"
    assert resolve_output_kind("highlights", "texto libre") == "highlights"
    stamped = stamp_output_kind("elige momentos largos", "highlights")
    assert stamped is not None and stamped.startswith("Formato Video Highlights")
