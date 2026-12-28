"""Choose which timed transcript window the editorial analysis should see."""

from __future__ import annotations

from app.models.project import Project, ProjectSourceKind
from app.services.ai.schemas import TranscriptSegmentInput


def output_kind_from_instructions(text: str | None) -> str:
    blob = (text or "").casefold()
    if "formato video highlights" in blob or "formato highlights" in blob:
        return "highlights"
    return "shorts"


def resolve_output_kind(explicit: str | None, instructions: str | None) -> str:
    kind = (explicit or "").strip().casefold()
    if kind in {"highlights", "shorts"}:
        return kind
    return output_kind_from_instructions(instructions)


def stamp_output_kind(instructions: str | None, output_kind: str) -> str | None:
    """Keep the format visible in the saved job so later replacements stay consistent."""
    text = (instructions or "").strip()
    if output_kind == "highlights" and "formato video highlights" not in text.casefold():
        text = f"Formato Video Highlights.\n\n{text}".strip()
    return text or None


def analysis_source_window(project: Project, *, output_kind: str) -> tuple[float, float] | None:
    """Return a source window, or None to analyse the whole working video.

    Shorts always prefer the sermon. Highlights use the sermon when the user
    kept only the preaching, and the whole cult when the source is the service.
    """
    source = project.source_kind
    source_value = source.value if hasattr(source, "value") else str(source or "")
    start = project.sermon_start_seconds
    end = project.sermon_end_seconds
    has_range = start is not None and end is not None and float(end) > float(start)
    sermon_only = source_value == ProjectSourceKind.sermon_only.value
    if output_kind == "highlights":
        if sermon_only and has_range:
            return float(start), float(end)
        return None
    if has_range:
        return float(start), float(end)
    return None


def filter_segments_to_window(
    segments: list[TranscriptSegmentInput],
    window: tuple[float, float] | None,
) -> list[TranscriptSegmentInput]:
    if window is None:
        return segments
    start, end = window
    kept = [item for item in segments if item.end > start and item.start < end]
    return kept or segments
