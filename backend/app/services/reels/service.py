"""Business logic for Reels and non-consecutive ReelSegments."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import NotFoundError, ValidationAppError
from app.models.project import Project, ProjectStatus
from app.models.reel import Reel, ReelSegment, TransitionType
from app.models.transcript import TranscriptSegment
from app.schemas.reel import (
    ReelCreate,
    ReelFromTranscriptRequest,
    ReelResponse,
    ReelSegmentCreate,
    ReelSegmentReorderRequest,
    ReelSegmentResponse,
    ReelSegmentSplitRequest,
    ReelSegmentUpdate,
    ReelUpdate,
)
from app.services import projects as projects_service
from app.services.audio.volume_envelope import dump_keyframes, parse_keyframes
from app.services.reels.validate import (
    SegmentTiming,
    content_duration_seconds,
    total_duration_seconds,
    validate_order_sequence,
    validate_segment_timing,
    validate_transition_duration,
)


def _touch(reel: Reel) -> None:
    reel.updated_at = datetime.now(UTC)


def _timing_view(segments: list[ReelSegment]) -> list[SegmentTiming]:
    return [
        SegmentTiming(
            source_start_seconds=s.source_start_seconds,
            source_end_seconds=s.source_end_seconds,
            transition_type=s.transition_type,
            transition_duration_ms=s.transition_duration_ms,
            pad_before_ms=getattr(s, "pad_before_ms", 0) or 0,
        )
        for s in sorted(segments, key=lambda s: s.order)
    ]


def collapse_repeated_caption(text: str | None) -> str | None:
    """Undo captions that were concatenated onto themselves by split/join loops."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    tokens = cleaned.split()
    count = len(tokens)
    if count >= 8:
        for size in range(1, count // 3 + 1):
            if count % size != 0:
                continue
            repeats = count // size
            if repeats < 3:
                continue
            block = tokens[:size]
            if tokens == block * repeats:
                return " ".join(block)
    return cleaned


def split_caption_text(
    text: str | None,
    *,
    start: float,
    cut: float,
    end: float,
) -> tuple[str | None, str | None]:
    cleaned = collapse_repeated_caption(text)
    if not cleaned:
        return None, None
    tokens = cleaned.split()
    if len(tokens) < 2 or end <= start:
        return cleaned, cleaned
    ratio = min(1.0, max(0.0, (cut - start) / (end - start)))
    index = max(1, min(len(tokens) - 1, round(ratio * len(tokens))))
    return " ".join(tokens[:index]), " ".join(tokens[index:])


def join_caption_text(left: str | None, right: str | None) -> str | None:
    first = collapse_repeated_caption(left) or ""
    second = collapse_repeated_caption(right) or ""
    if not first:
        return second or None
    if not second or first == second:
        return first
    return f"{first} {second}"


def _caption_phrases(segment: ReelSegment) -> list[str]:
    raw = getattr(segment, "caption_phrases_json", None)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [str(item).strip() for item in data if str(item).strip()]


def _segment_response(segment: ReelSegment) -> ReelSegmentResponse:
    return ReelSegmentResponse(
        id=segment.id,
        reel_id=segment.reel_id,
        order=segment.order,
        source_start_seconds=segment.source_start_seconds,
        source_end_seconds=segment.source_end_seconds,
        transcript_text=collapse_repeated_caption(segment.transcript_text),
        transition_type=segment.transition_type,
        transition_duration_ms=segment.transition_duration_ms,
        duration_seconds=segment.source_end_seconds - segment.source_start_seconds,
        manual_crop_x=getattr(segment, "manual_crop_x", None),
        manual_crop_y=getattr(segment, "manual_crop_y", None),
        manual_crop_zoom=getattr(segment, "manual_crop_zoom", None),
        selection_reason=getattr(segment, "selection_reason", None),
        selection_score=getattr(segment, "selection_score", None),
        narrative_category=getattr(segment, "narrative_category", None),
        caption_in_ms=getattr(segment, "caption_in_ms", None),
        caption_out_ms=getattr(segment, "caption_out_ms", None),
        caption_phrases=_caption_phrases(segment),
        volume_keyframes=parse_keyframes(getattr(segment, "volume_keyframes_json", None)),
        audio_offset_ms=getattr(segment, "audio_offset_ms", 0) or 0,
        pad_before_ms=getattr(segment, "pad_before_ms", 0) or 0,
    )


def _coherence_dismissals(reel: Reel) -> list[dict]:
    raw = getattr(reel, "coherence_dismissals_json", None)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def to_response(reel: Reel) -> ReelResponse:
    ordered = sorted(reel.segments, key=lambda s: s.order)
    timings = _timing_view(ordered)
    return ReelResponse(
        id=reel.id,
        project_id=reel.project_id,
        title=reel.title,
        hook=reel.hook,
        description=reel.description,
        editorial_score=reel.editorial_score,
        content_kind=reel.content_kind,
        subtitle_style=reel.subtitle_style,
        subtitle_enabled=reel.subtitle_enabled,
        subtitle_granularity=reel.subtitle_granularity,
        subtitle_font_size=reel.subtitle_font_size,
        subtitle_position=reel.subtitle_position,
        subtitle_uppercase=reel.subtitle_uppercase,
        subtitle_max_words=reel.subtitle_max_words,
        subtitle_opacity=reel.subtitle_opacity,
        subtitle_margin_bottom=reel.subtitle_margin_bottom,
        subtitle_bible_reference=reel.subtitle_bible_reference,
        subtitle_font_family=getattr(reel, "subtitle_font_family", None),
        subtitle_bold=bool(getattr(reel, "subtitle_bold", False)),
        subtitle_italic=bool(getattr(reel, "subtitle_italic", False)),
        subtitle_underline=bool(getattr(reel, "subtitle_underline", False)),
        subtitle_strikethrough=bool(getattr(reel, "subtitle_strikethrough", False)),
        subtitle_x=getattr(reel, "subtitle_x", None),
        subtitle_y=getattr(reel, "subtitle_y", None),
        aspect_ratio=reel.aspect_ratio,
        status=reel.status,
        framing_mode=getattr(reel, "framing_mode", None) or "center_crop",
        audio_offset_ms=getattr(reel, "audio_offset_ms", 0) or 0,
        voice_center=float(getattr(reel, "voice_center", 0.0) or 0.0),
        created_at=reel.created_at,
        updated_at=reel.updated_at,
        segments=[_segment_response(s) for s in ordered],
        content_duration_seconds=content_duration_seconds(timings),
        total_duration_seconds=total_duration_seconds(timings),
        coherence_dismissals=_coherence_dismissals(reel),
    )


def _load_reel_query():
    return select(Reel).options(selectinload(Reel.segments))


def get_reel(db: Session, reel_id: UUID) -> Reel:
    reel = db.scalars(_load_reel_query().where(Reel.id == reel_id)).first()
    if reel is None:
        raise NotFoundError("Reel not found.", code="reel_not_found")
    return reel


def get_reel_for_project(db: Session, project_id: UUID, reel_id: UUID) -> Reel:
    projects_service.get_project(db, project_id)
    reel = db.scalars(
        _load_reel_query().where(Reel.id == reel_id, Reel.project_id == project_id)
    ).first()
    if reel is None:
        raise NotFoundError("Reel not found.", code="reel_not_found")
    return reel


def list_reels(db: Session, project_id: UUID) -> list[Reel]:
    projects_service.get_project(db, project_id)
    return list(
        db.scalars(
            _load_reel_query()
            .where(Reel.project_id == project_id)
            .order_by(Reel.updated_at.desc())
        ).all()
    )


def _video_duration(project: Project) -> float | None:
    return project.duration_seconds


def _validate_payload_segment(
    *,
    start: float,
    end: float,
    transition_type: TransitionType,
    transition_duration_ms: int,
    video_duration: float | None,
    label: str,
) -> None:
    validate_segment_timing(
        start=start,
        end=end,
        video_duration=video_duration,
        label=label,
    )
    validate_transition_duration(
        transition_type=transition_type,
        duration_ms=transition_duration_ms,
    )


def _renumber(segments: list[ReelSegment]) -> None:
    for index, segment in enumerate(sorted(segments, key=lambda s: s.order)):
        segment.order = index


def create_reel(db: Session, project_id: UUID, payload: ReelCreate) -> Reel:
    project = projects_service.get_project(db, project_id)
    video_duration = _video_duration(project)

    reel = Reel(
        project_id=project_id,
        title=payload.title.strip(),
        hook=payload.hook.strip() if payload.hook else None,
        description=payload.description,
        editorial_score=payload.editorial_score,
        content_kind=payload.content_kind,
        subtitle_style=payload.subtitle_style,
        subtitle_enabled=payload.subtitle_enabled,
        subtitle_granularity=payload.subtitle_granularity,
        subtitle_font_size=payload.subtitle_font_size,
        subtitle_position=payload.subtitle_position,
        subtitle_uppercase=payload.subtitle_uppercase,
        subtitle_max_words=payload.subtitle_max_words,
        subtitle_opacity=payload.subtitle_opacity,
        subtitle_margin_bottom=payload.subtitle_margin_bottom,
        subtitle_bible_reference=payload.subtitle_bible_reference,
        subtitle_font_family=payload.subtitle_font_family,
        subtitle_bold=payload.subtitle_bold,
        subtitle_italic=payload.subtitle_italic,
        subtitle_underline=payload.subtitle_underline,
        subtitle_strikethrough=payload.subtitle_strikethrough,
        subtitle_x=payload.subtitle_x,
        subtitle_y=payload.subtitle_y,
        aspect_ratio=payload.aspect_ratio,
        status=payload.status,
        audio_offset_ms=payload.audio_offset_ms,
        voice_center=payload.voice_center,
    )

    for index, seg in enumerate(payload.segments):
        order = seg.order if seg.order is not None else index
        _validate_payload_segment(
            start=seg.source_start_seconds,
            end=seg.source_end_seconds,
            transition_type=seg.transition_type,
            transition_duration_ms=seg.transition_duration_ms,
            video_duration=video_duration,
            label=f"Segment {index + 1}",
        )
        reel.segments.append(
            ReelSegment(
                order=order,
                source_start_seconds=seg.source_start_seconds,
                source_end_seconds=seg.source_end_seconds,
                transcript_text=seg.transcript_text,
                transition_type=seg.transition_type,
                transition_duration_ms=seg.transition_duration_ms,
            )
        )

    validate_order_sequence([s.order for s in reel.segments])
    _renumber(list(reel.segments))

    if project.status in {ProjectStatus.created, ProjectStatus.ready}:
        project.status = ProjectStatus.editing

    db.add(reel)
    db.commit()
    return get_reel(db, reel.id)


def update_reel(db: Session, project_id: UUID, reel_id: UUID, payload: ReelUpdate) -> Reel:
    reel = get_reel_for_project(db, project_id, reel_id)
    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise ValidationAppError("No fields to update.", code="empty_update")

    for key, value in data.items():
        if key in {"title", "hook"} and isinstance(value, str):
            value = value.strip() or None if key == "hook" else value.strip()
        setattr(reel, key, value)

    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def delete_reel(db: Session, project_id: UUID, reel_id: UUID) -> None:
    reel = get_reel_for_project(db, project_id, reel_id)
    db.delete(reel)
    db.commit()


def add_segment(
    db: Session,
    project_id: UUID,
    reel_id: UUID,
    payload: ReelSegmentCreate,
) -> Reel:
    reel = get_reel_for_project(db, project_id, reel_id)
    project = projects_service.get_project(db, project_id)

    _validate_payload_segment(
        start=payload.source_start_seconds,
        end=payload.source_end_seconds,
        transition_type=payload.transition_type,
        transition_duration_ms=payload.transition_duration_ms,
        video_duration=_video_duration(project),
        label="Segment",
    )

    order = payload.order
    if order is None:
        order = len(reel.segments)
    else:
        # Shift existing segments at/after this order.
        for segment in reel.segments:
            if segment.order >= order:
                segment.order += 1

    reel.segments.append(
        ReelSegment(
            order=order,
            source_start_seconds=payload.source_start_seconds,
            source_end_seconds=payload.source_end_seconds,
            transcript_text=payload.transcript_text,
            transition_type=payload.transition_type,
            transition_duration_ms=payload.transition_duration_ms,
        )
    )
    _renumber(list(reel.segments))
    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def update_segment(
    db: Session,
    project_id: UUID,
    reel_id: UUID,
    segment_id: UUID,
    payload: ReelSegmentUpdate,
) -> Reel:
    reel = get_reel_for_project(db, project_id, reel_id)
    project = projects_service.get_project(db, project_id)
    segment = next((s for s in reel.segments if s.id == segment_id), None)
    if segment is None:
        raise NotFoundError("Reel segment not found.", code="reel_segment_not_found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise ValidationAppError("No fields to update.", code="empty_update")
    if "volume_keyframes" in data:
        data["volume_keyframes_json"] = dump_keyframes(data.pop("volume_keyframes"))
    if "transcript_text" in data:
        data["transcript_text"] = collapse_repeated_caption(data.get("transcript_text"))
    if "caption_phrases" in data:
        phrases = data.pop("caption_phrases")
        if phrases:
            cleaned = [str(item).strip() for item in phrases if str(item).strip()]
            data["caption_phrases_json"] = (
                json.dumps(cleaned, ensure_ascii=False) if cleaned else None
            )
        else:
            data["caption_phrases_json"] = None

    start = data.get("source_start_seconds", segment.source_start_seconds)
    end = data.get("source_end_seconds", segment.source_end_seconds)
    transition_type = data.get("transition_type", segment.transition_type)
    transition_ms = data.get("transition_duration_ms", segment.transition_duration_ms)

    validate_segment_timing(
        start=start,
        end=end,
        video_duration=_video_duration(project),
        label="Segment",
    )
    validate_transition_duration(
        transition_type=transition_type,
        duration_ms=transition_ms,
    )

    for key, value in data.items():
        setattr(segment, key, value)

    # Keep transcript_text even when the cut window moves — wiping it on every
    # timing nudge made subtitle edits look like they never saved.

    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def delete_segment(
    db: Session,
    project_id: UUID,
    reel_id: UUID,
    segment_id: UUID,
) -> Reel:
    reel = get_reel_for_project(db, project_id, reel_id)
    segment = next((s for s in reel.segments if s.id == segment_id), None)
    if segment is None:
        raise NotFoundError("Reel segment not found.", code="reel_segment_not_found")
    reel.segments.remove(segment)
    _renumber(list(reel.segments))
    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def split_segment(
    db: Session,
    project_id: UUID,
    reel_id: UUID,
    segment_id: UUID,
    payload: ReelSegmentSplitRequest,
) -> Reel:
    reel = get_reel_for_project(db, project_id, reel_id)
    segment = next((item for item in reel.segments if item.id == segment_id), None)
    if segment is None:
        raise NotFoundError("Reel segment not found.", code="reel_segment_not_found")
    cut = float(payload.source_seconds)
    start = segment.source_start_seconds
    end = segment.source_end_seconds
    if cut <= start + 0.2 or cut >= end - 0.2:
        raise ValidationAppError(
            "El corte debe quedar dentro del clip, con margen a ambos lados.",
            code="split_out_of_range",
        )
    left_text, right_text = split_caption_text(
        segment.transcript_text,
        start=start,
        cut=cut,
        end=end,
    )
    right = ReelSegment(
        order=segment.order + 1,
        source_start_seconds=cut,
        source_end_seconds=end,
        transcript_text=right_text,
        transition_type=segment.transition_type,
        transition_duration_ms=segment.transition_duration_ms,
        manual_crop_x=segment.manual_crop_x,
        manual_crop_y=segment.manual_crop_y,
        manual_crop_zoom=segment.manual_crop_zoom,
        caption_in_ms=None,
        caption_out_ms=None,
        caption_phrases_json=None,
        volume_keyframes_json=segment.volume_keyframes_json,
        audio_offset_ms=getattr(segment, "audio_offset_ms", 0) or 0,
        pad_before_ms=0,
    )
    segment.source_end_seconds = cut
    segment.transcript_text = left_text
    segment.caption_phrases_json = None
    segment.transition_type = TransitionType.hard_cut
    segment.transition_duration_ms = 0
    for other in reel.segments:
        if other.id != segment.id and other.order >= right.order:
            other.order += 1
    reel.segments.append(right)
    _renumber(list(reel.segments))
    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def join_segment(
    db: Session,
    project_id: UUID,
    reel_id: UUID,
    segment_id: UUID,
) -> Reel:
    """Merge a clip with the next one on the output clock (undo a cut)."""
    reel = get_reel_for_project(db, project_id, reel_id)
    segment = next((item for item in reel.segments if item.id == segment_id), None)
    if segment is None:
        raise NotFoundError("Reel segment not found.", code="reel_segment_not_found")
    nxt = next((item for item in reel.segments if item.order == segment.order + 1), None)
    if nxt is None:
        raise ValidationAppError(
            "No hay un clip siguiente para unir.",
            code="join_no_next",
        )
    if abs(segment.source_end_seconds - nxt.source_start_seconds) > 0.05:
        raise ValidationAppError(
            "Solo se pueden unir cortes que hayas partido tú en el editor.",
            code="join_not_user_split",
        )
    project = projects_service.get_project(db, project_id)
    new_start = min(segment.source_start_seconds, nxt.source_start_seconds)
    new_end = max(segment.source_end_seconds, nxt.source_end_seconds)
    validate_segment_timing(
        start=new_start,
        end=new_end,
        video_duration=_video_duration(project),
        label="Segment",
    )
    segment.source_start_seconds = new_start
    segment.source_end_seconds = new_end
    segment.transcript_text = join_caption_text(segment.transcript_text, nxt.transcript_text)
    segment.transition_type = nxt.transition_type
    segment.transition_duration_ms = nxt.transition_duration_ms
    segment.caption_phrases_json = None
    reel.segments.remove(nxt)
    _renumber(list(reel.segments))
    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def reorder_segments(
    db: Session,
    project_id: UUID,
    reel_id: UUID,
    payload: ReelSegmentReorderRequest,
) -> Reel:
    reel = get_reel_for_project(db, project_id, reel_id)
    by_id = {s.id: s for s in reel.segments}

    if len(payload.items) != len(by_id):
        raise ValidationAppError(
            "Reorder payload must include every segment exactly once.",
            code="incomplete_reorder",
        )

    seen: set[UUID] = set()
    for item in payload.items:
        if item.id in seen:
            raise ValidationAppError(
                "Duplicate segment id in reorder payload.",
                code="duplicate_reorder_id",
            )
        seen.add(item.id)
        if item.id not in by_id:
            raise NotFoundError("Reel segment not found.", code="reel_segment_not_found")

    validate_order_sequence([item.order for item in payload.items])

    for item in payload.items:
        by_id[item.id].order = item.order

    _touch(reel)
    db.commit()
    return get_reel(db, reel_id)


def create_or_append_from_transcript(
    db: Session,
    project_id: UUID,
    payload: ReelFromTranscriptRequest,
) -> Reel:
    """Build ReelSegments from transcript segment timings (non-contiguous OK)."""
    projects_service.get_project(db, project_id)

    transcript_segments: list[TranscriptSegment] = []
    for seg_id in payload.transcript_segment_ids:
        segment = db.get(TranscriptSegment, seg_id)
        if segment is None:
            raise NotFoundError(
                f"Transcript segment {seg_id} not found.",
                code="segment_not_found",
            )
        if segment.start_seconds is None or segment.end_seconds is None:
            raise ValidationAppError(
                "Transcript segment has no timing; cannot add to a Reel.",
                code="segment_unsynced",
            )
        transcript_segments.append(segment)

    # Preserve the caller's selection order (may intentionally skip source time).
    built: list[ReelSegmentCreate] = []
    for ts in transcript_segments:
        assert ts.start_seconds is not None and ts.end_seconds is not None
        built.append(
            ReelSegmentCreate(
                source_start_seconds=ts.start_seconds,
                source_end_seconds=ts.end_seconds,
                # Leave null so captions follow live word clocks until the user
                # edits this cut; storing the full Whisper span here made every
                # trimmed fragment re-pack the same long text.
                transcript_text=None,
                transition_type=payload.transition_type,
                transition_duration_ms=payload.transition_duration_ms,
            )
        )

    if payload.reel_id is not None:
        reel = get_reel_for_project(db, project_id, payload.reel_id)
        for seg in built:
            add_segment(db, project_id, reel.id, seg)
        return get_reel(db, reel.id)

    return create_reel(
        db,
        project_id,
        ReelCreate(
            title=payload.title,
            aspect_ratio=payload.aspect_ratio,
            segments=built,
        ),
    )
