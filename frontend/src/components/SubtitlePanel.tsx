import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { ApiError } from '../api/client';
import { updateReel, updateReelSegment } from '../api/reels';
import { getSubtitlePreview, listSubtitleFonts, listSubtitleTemplates } from '../api/subtitles';
import type { Reel, SubtitleGranularity, SubtitlePosition, SubtitleStyle } from '../types/reel';
import type { SubtitleCuePreview, SubtitlePreview, SubtitleTemplateInfo } from '../types/subtitle';
import { captionIsOmitted } from '../utils/reelCaptions';
import { buildOutputClock, outputTimeForSource } from '../utils/reelOutputClock';
import {
  SubtitlePreviewOverlay,
  type SubtitleLayoutPatch,
} from './SubtitlePreviewOverlay';
import { TextStyleControls } from './TextStyleControls';

interface SubtitlePanelProps {
  projectId: string;
  reel: Reel;
  /** Current source-clock time from the video element (logical preview). */
  sourceTime: number | null;
  /** Index of the reel segment currently playing in the logical preview. */
  previewSegmentIndex: number | null;
  onReelUpdated: (reel: Reel) => void;
  /** Put an omitted caption strip back on its fragment. */
  onRestoreCaptions?: (segmentIds: string[]) => void;
  /** Hide the duplicate gradient stage when the main player already shows cues. */
  hideStagePreview?: boolean;
  /** Allow drag / Alt+wheel on the program monitor overlay. */
  interactivePreview?: boolean;
  /** Project subtitle cues onto the program monitor (subtitles tab only). */
  mountPreviewOverlay?: boolean;
}

const GRANULARITY_OPTIONS: { value: SubtitleGranularity; label: string }[] = [
  { value: 'auto', label: 'Automático' },
  { value: 'segment', label: 'Por segmento' },
  { value: 'phrase', label: 'Por frase' },
  { value: 'word', label: 'Por palabra' },
];

const POSITION_OPTIONS: { value: SubtitlePosition; label: string }[] = [
  { value: 'bottom', label: 'Inferior' },
  { value: 'center', label: 'Centro' },
  { value: 'top', label: 'Superior' },
];

function sourceToOutput(reel: Reel, segmentIndex: number, sourceTime: number): number | null {
  const ordered = [...reel.segments].sort((a, b) => a.order - b.order);
  if (segmentIndex < 0 || segmentIndex >= ordered.length) return null;
  return outputTimeForSource(buildOutputClock(ordered), segmentIndex, sourceTime);
}

function cuePlainText(text: string): string {
  const spoken = text.split(/\n|\\N/)[0] ?? text;
  return spoken
    .replace(/\{[^}]*\}/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function activeCue(
  preview: SubtitlePreview | null,
  outputTime: number | null,
): SubtitleCuePreview | null {
  if (!preview || outputTime == null) return null;
  return preview.cues.find((cue) => outputTime >= cue.start && outputTime < cue.end) ?? null;
}

function highlightedText(cue: SubtitleCuePreview, outputTime: number): string {
  if (!cue.highlight || cue.words.length === 0) return cuePlainText(cue.text);
  return cue.words
    .map((word) => {
      const live = outputTime >= word.start && outputTime < word.end;
      return live ? `«${word.text}»` : word.text;
    })
    .join(' ');
}

export function SubtitlePanel({
  projectId,
  reel,
  sourceTime,
  previewSegmentIndex,
  onReelUpdated,
  onRestoreCaptions,
  hideStagePreview = false,
  interactivePreview = false,
  mountPreviewOverlay = true,
}: SubtitlePanelProps) {
  const [templates, setTemplates] = useState<SubtitleTemplateInfo[]>([]);
  const [fonts, setFonts] = useState<string[]>([]);
  const [preview, setPreview] = useState<SubtitlePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cueDraft, setCueDraft] = useState('');
  const [passDraft, setPassDraft] = useState('');
  const layoutTimerRef = useRef<number | null>(null);
  const pendingLayoutRef = useRef<SubtitleLayoutPatch>({});

  const loadPreview = useCallback(async () => {
    try {
      setPreview(await getSubtitlePreview(projectId, reel.id));
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 404)) {
        setError(err instanceof Error ? err.message : 'No se pudo cargar la vista previa');
      }
    }
  }, [projectId, reel.id]);

  useEffect(() => {
    listSubtitleTemplates()
      .then((data) => setTemplates(data.items))
      .catch(() => setTemplates([]));
    listSubtitleFonts()
      .then((data) => setFonts(data.items.map((item) => item.family)))
      .catch(() => setFonts(['Helvetica Neue', 'Georgia', 'Arial']));
  }, []);

  useEffect(() => {
    void loadPreview();
  }, [
    loadPreview,
    reel.subtitle_style,
    reel.subtitle_enabled,
    reel.subtitle_granularity,
    reel.subtitle_font_size,
    reel.subtitle_font_family,
    reel.subtitle_bold,
    reel.subtitle_italic,
    reel.subtitle_underline,
    reel.subtitle_strikethrough,
    reel.subtitle_x,
    reel.subtitle_y,
    reel.subtitle_max_words,
    reel.subtitle_uppercase,
    reel.subtitle_bible_reference,
    reel.updated_at,
    // Reload when any per-cut caption changes (fragment subtitle edits).
    reel.segments
      .map(
        (segment) =>
          `${segment.id}:${segment.transcript_text ?? ''}:${segment.caption_in_ms ?? ''}:${segment.caption_out_ms ?? ''}:${(segment.caption_phrases ?? []).join('¦')}`,
      )
      .join('|'),
  ]);

  const saveReelPatch = useCallback(
    async (payload: Parameters<typeof updateReel>[2]) => {
      setBusy(true);
      setError(null);
      try {
        const updated = await updateReel(projectId, reel.id, payload);
        onReelUpdated(updated);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'No se pudo guardar');
      } finally {
        setBusy(false);
      }
    },
    [projectId, reel.id, onReelUpdated],
  );

  const flushLayoutPatch = useCallback(
    (layoutPatch: SubtitleLayoutPatch) => {
      pendingLayoutRef.current = { ...pendingLayoutRef.current, ...layoutPatch };
      onReelUpdated({ ...reel, ...layoutPatch });
      if (layoutTimerRef.current != null) {
        window.clearTimeout(layoutTimerRef.current);
      }
      layoutTimerRef.current = window.setTimeout(() => {
        layoutTimerRef.current = null;
        const payload = pendingLayoutRef.current;
        pendingLayoutRef.current = {};
        if (Object.keys(payload).length > 0) {
          void saveReelPatch(payload);
        }
      }, 280);
    },
    [onReelUpdated, saveReelPatch, reel],
  );

  useEffect(
    () => () => {
      if (layoutTimerRef.current != null) {
        window.clearTimeout(layoutTimerRef.current);
      }
    },
    [],
  );

  const outputTime = useMemo(() => {
    if (sourceTime == null || previewSegmentIndex == null) return null;
    return sourceToOutput(reel, previewSegmentIndex, sourceTime);
  }, [reel, sourceTime, previewSegmentIndex]);

  const cue = activeCue(preview, outputTime);
  const editingCue = cue != null && cueDraft !== cuePlainText(cue.text ?? '');
  const liveCueText = editingCue
    ? cueDraft
    : cue && outputTime != null
      ? highlightedText(cue, outputTime)
      : null;
  const sample = cuePlainText(preview?.cues[0]?.text ?? 'Así dice el Señor: buscadme y viviréis.');
  const stageText = liveCueText ?? sample;
  const cueIndex = cue && preview ? preview.cues.findIndex((item) => item === cue) : -1;
  const nextCue = cueIndex >= 0 && preview ? preview.cues[cueIndex + 1] ?? null : null;

  const omittedSegments = useMemo(
    () =>
      [...reel.segments]
        .sort((left, right) => left.order - right.order)
        .map((segment, index) => ({ segment, index: index + 1 }))
        .filter(({ segment }) => captionIsOmitted(segment)),
    [reel.segments],
  );

  useEffect(() => {
    const text = cue?.text ?? '';
    const plain = cuePlainText(text);
    setCueDraft(plain);
    const words = plain.split(/\s+/).filter(Boolean);
    setPassDraft(words.slice(-2).join(' '));
  }, [cue?.start, cue?.text]);

  async function persistPhrases(nextCues: string[]) {
    if (!preview) return;
    const ordered = [...reel.segments].sort((a, b) => a.order - b.order);
    const grouped: Record<string, string[]> = {};
    for (const segment of ordered) grouped[segment.id] = [];
    nextCues.forEach((text, index) => {
      const cueItem = preview.cues[index];
      const segmentIndex = cueItem?.segment_index ?? 0;
      const segment = ordered[segmentIndex];
      const cleaned = cuePlainText(text);
      if (!segment || !cleaned) return;
      grouped[segment.id].push(cleaned);
    });
    let updated = reel;
    for (const segment of ordered) {
      const phrases = grouped[segment.id] ?? [];
      const previous = (segment.caption_phrases ?? []).join('\n');
      if (phrases.join('\n') === previous) continue;
      updated = await updateReelSegment(projectId, reel.id, segment.id, {
        caption_phrases: phrases,
      });
    }
    onReelUpdated(updated);
  }

  async function saveCueText(nextText: string) {
    if (!cue || !preview || cueIndex < 0) {
      setError('Coloca el playhead sobre un subtítulo para editarlo.');
      return;
    }
    const trimmed = cuePlainText(nextText);
    if (!trimmed) {
      setError('El subtítulo no puede quedar vacío.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const nextCues = preview.cues.map((item, index) =>
        index === cueIndex ? trimmed : cuePlainText(item.text),
      );
      await persistPhrases(nextCues);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'No se pudo guardar el subtítulo');
    } finally {
      setBusy(false);
    }
  }

  async function passPhraseToNext() {
    if (!cue || !preview || cueIndex < 0) {
      setError('Coloca el playhead sobre un subtítulo.');
      return;
    }
    if (!nextCue) {
      setError('No hay un recuadro siguiente.');
      return;
    }
    const phrase = passDraft.trim();
    if (!phrase) {
      setError('Escribe la palabra o frase que debe pasar al siguiente recuadro.');
      return;
    }
    const cueText = cuePlainText(cueDraft || cue.text);
    const lower = cueText.toLowerCase();
    const phraseLower = phrase.toLowerCase();
    const at = lower.lastIndexOf(phraseLower);
    if (at < 0) {
      setError('Esa frase no está en el subtítulo actual.');
      return;
    }
    const kept = cueText.slice(0, at).trim();
    if (!kept) {
      setError('Deja al menos una palabra en este recuadro.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const nextCues = preview.cues.map((item) => cuePlainText(item.text));
      nextCues[cueIndex] = kept;
      nextCues[cueIndex + 1] = `${phrase} ${nextCues[cueIndex + 1]}`.replace(/\s+/g, ' ').trim();
      await persistPhrases(nextCues);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'No se pudo pasar la frase al siguiente recuadro');
    } finally {
      setBusy(false);
    }
  }

  const styleClass = `subtitle-overlay subtitle-overlay--${reel.subtitle_style} subtitle-overlay--${reel.subtitle_position}`;
  const overlayHost =
    typeof document !== 'undefined' ? document.getElementById('reel-subtitle-overlay') : null;

  const overlayNode =
    mountPreviewOverlay && reel.subtitle_enabled && liveCueText && overlayHost ? (
      <SubtitlePreviewOverlay
        text={liveCueText}
        style={reel.subtitle_style}
        position={reel.subtitle_position}
        fontSize={reel.subtitle_font_size}
        opacity={reel.subtitle_opacity}
        marginBottom={reel.subtitle_margin_bottom}
        uppercase={reel.subtitle_uppercase}
        fontFamily={reel.subtitle_font_family}
        bold={reel.subtitle_bold}
        italic={reel.subtitle_italic}
        underline={reel.subtitle_underline}
        strikethrough={reel.subtitle_strikethrough}
        aspectRatio={reel.aspect_ratio}
        posX={reel.subtitle_x}
        posY={reel.subtitle_y}
        interactive={interactivePreview}
        onLayoutChange={flushLayoutPatch}
      />
    ) : null;

  return (
    <div className="subtitle-panel subtitle-panel--inspector">
      {overlayHost && overlayNode ? createPortal(overlayNode, overlayHost) : null}
      <div className="reel-editor__section-header">
        <label className="field field--inline field--checkbox">
          <input
            type="checkbox"
            checked={reel.subtitle_enabled}
            disabled={busy}
            onChange={(e) => void saveReelPatch({ subtitle_enabled: e.target.checked })}
          />
          <span>Incluir en el video</span>
        </label>
      </div>

      <p className="muted subtitle-panel__hint">
        {interactivePreview
          ? 'Arrastra el subtítulo en la vista previa para moverlo. Alt + rueda del ratón cambia el tamaño. Ortografía y mayúsculas se corrigen aquí, no en Cortes.'
          : 'Los subtítulos siguen al video. Ajusta el inicio o el fin en la línea de tiempo para cuadrarlos con la voz, y pasa palabras al siguiente recuadro aquí.'}
      </p>

      {omittedSegments.length > 0 && onRestoreCaptions ? (
        <div className="subtitle-panel__omitted">
          <div className="subtitle-panel__omitted-head">
            <h5>Fragmentos sin subtítulo</h5>
            {omittedSegments.length > 1 ? (
              <button
                type="button"
                className="button button--secondary button--inline"
                disabled={busy}
                onClick={() =>
                  onRestoreCaptions(omittedSegments.map((item) => item.segment.id))
                }
              >
                Cargar todos
              </button>
            ) : null}
          </div>
          <ul className="subtitle-panel__omitted-list">
            {omittedSegments.map(({ segment, index }) => {
              const previewText = (segment.transcript_text ?? '').trim();
              return (
                <li key={segment.id} className="subtitle-panel__omitted-row">
                  <span title={previewText || undefined}>
                    Fragmento {index}
                    {previewText ? ` · ${previewText}` : ''}
                  </span>
                  <button
                    type="button"
                    className="button button--secondary button--inline"
                    disabled={busy}
                    onClick={() => onRestoreCaptions([segment.id])}
                  >
                    Cargar
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      <div className="subtitle-panel__cue-editor">
        <label className="field">
          <span>Texto de este recuadro</span>
          <textarea
            rows={2}
            value={cueDraft}
            disabled={busy || !reel.subtitle_enabled || !cue}
            placeholder={cue ? 'Corrige ortografía, mayúsculas o añade un emoji con el teclado…' : 'Reproduce hasta un subtítulo para editarlo'}
            onChange={(event) => setCueDraft(event.target.value)}
            onBlur={() => {
              if (cue && cueDraft.trim() && cueDraft.trim() !== cuePlainText(cue.text)) {
                void saveCueText(cueDraft);
              }
            }}
          />
        </label>
        <div className="transcript-toolbar">
          <label className="field">
            <span>Pasar al siguiente recuadro</span>
            <input
              type="text"
              value={passDraft}
              disabled={busy || !cue}
              placeholder="palabra o frase"
              onChange={(event) => setPassDraft(event.target.value)}
            />
          </label>
          <button
            type="button"
            className="button button--secondary"
            disabled={busy || !cue || !passDraft.trim()}
            onClick={() => void passPhraseToNext()}
          >
            Pasar frase
          </button>
        </div>
      </div>

      <div className="transcript-toolbar">
        <label className="field field--inline">
          <span>Estilo</span>
          <select
            value={reel.subtitle_style}
            disabled={busy || !reel.subtitle_enabled}
            onChange={(e) => {
              const style = e.target.value as SubtitleStyle;
              const template = templates.find((item) => item.id === style);
              void saveReelPatch({
                subtitle_style: style,
                subtitle_font_size: template?.default_font_size,
                subtitle_max_words: template?.default_max_words,
                subtitle_uppercase: template?.default_uppercase,
                subtitle_margin_bottom: template?.default_margin_bottom,
                subtitle_granularity: template?.default_granularity,
                subtitle_bold: template?.default_bold ?? false,
                subtitle_italic: template?.default_italic ?? false,
              });
            }}
          >
            {(templates.length
              ? templates
              : [
                  { id: 'reformed_sober', label: 'Reformed sober' },
                  { id: 'modern_highlight', label: 'Modern highlight' },
                  { id: 'clear_reading', label: 'Clear reading' },
                  { id: 'sermon_quote', label: 'Sermon quote' },
                ]
            ).map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
        </label>

        <label className="field field--inline">
          <span>Granularidad</span>
          <select
            value={reel.subtitle_granularity}
            disabled={busy || !reel.subtitle_enabled}
            onChange={(e) =>
              void saveReelPatch({ subtitle_granularity: e.target.value as SubtitleGranularity })
            }
          >
            {GRANULARITY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>

        <label className="field field--inline">
          <span>Posición</span>
          <select
            value={reel.subtitle_position}
            disabled={busy || !reel.subtitle_enabled}
            onChange={(e) => {
              const next = e.target.value as SubtitlePosition;
              void saveReelPatch({
                subtitle_position: next,
                subtitle_x: 0.5,
                subtitle_y: next === 'top' ? 0.12 : next === 'center' ? 0.5 : 0.88,
              });
            }}
          >
            {POSITION_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <TextStyleControls
        fonts={fonts}
        disabled={busy || !reel.subtitle_enabled}
        value={{
          fontFamily: reel.subtitle_font_family || fonts[0] || 'Helvetica Neue',
          fontSize: reel.subtitle_font_size,
          bold: Boolean(reel.subtitle_bold),
          italic: Boolean(reel.subtitle_italic),
          underline: Boolean(reel.subtitle_underline),
          strikethrough: Boolean(reel.subtitle_strikethrough),
          opacity: reel.subtitle_opacity,
        }}
        onChange={(patch) => {
          if (patch.fontSize != null) flushLayoutPatch({ subtitle_font_size: patch.fontSize });
          if (patch.opacity != null) flushLayoutPatch({ subtitle_opacity: patch.opacity });
          const saved: Parameters<typeof saveReelPatch>[0] = {};
          if (patch.fontFamily != null) saved.subtitle_font_family = patch.fontFamily;
          if (patch.bold != null) saved.subtitle_bold = patch.bold;
          if (patch.italic != null) saved.subtitle_italic = patch.italic;
          if (patch.underline != null) saved.subtitle_underline = patch.underline;
          if (patch.strikethrough != null) saved.subtitle_strikethrough = patch.strikethrough;
          if (Object.keys(saved).length > 0) void saveReelPatch(saved);
        }}
      />

      <div className="transcript-toolbar">
        <label className="field field--inline">
          <span>Máx. palabras</span>
          <input
            type="number"
            min={1}
            max={24}
            value={reel.subtitle_max_words}
            disabled={busy || !reel.subtitle_enabled}
            onChange={(e) => void saveReelPatch({ subtitle_max_words: Number(e.target.value) })}
          />
        </label>
      </div>

      <label className="field field--checkbox">
        <input
          type="checkbox"
          checked={reel.subtitle_uppercase}
          disabled={busy || !reel.subtitle_enabled}
          onChange={(e) => void saveReelPatch({ subtitle_uppercase: e.target.checked })}
        />
        <span>Mayúsculas</span>
      </label>

      {reel.subtitle_style === 'sermon_quote' && (
        <label className="field">
          <span>Referencia bíblica (opcional)</span>
          <input
            type="text"
            value={reel.subtitle_bible_reference ?? ''}
            placeholder="p. ej. Juan 3:16"
            disabled={busy || !reel.subtitle_enabled}
            onBlur={(e) =>
              void saveReelPatch({
                subtitle_bible_reference: e.target.value.trim() || null,
              })
            }
            onChange={(e) => onReelUpdated({ ...reel, subtitle_bible_reference: e.target.value })}
          />
        </label>
      )}

      {!hideStagePreview && (
        <div className="subtitle-preview-stage">
          <div
            className={styleClass}
            style={{
              fontSize: `${Math.round(reel.subtitle_font_size * 0.45)}px`,
              fontFamily: reel.subtitle_font_family
                ? `"${reel.subtitle_font_family}", sans-serif`
                : undefined,
              fontWeight: reel.subtitle_bold ? 700 : undefined,
              fontStyle: reel.subtitle_italic ? 'italic' : undefined,
              textDecoration: [
                reel.subtitle_underline ? 'underline' : '',
                reel.subtitle_strikethrough ? 'line-through' : '',
              ]
                .filter(Boolean)
                .join(' ') || undefined,
              opacity: reel.subtitle_opacity,
              paddingBottom: `${Math.round(reel.subtitle_margin_bottom * 0.25)}px`,
              textTransform: reel.subtitle_uppercase ? 'uppercase' : 'none',
            }}
          >
            <span
              className="subtitle-overlay__text"
              style={
                reel.subtitle_font_family
                  ? { fontFamily: `"${reel.subtitle_font_family}", sans-serif` }
                  : undefined
              }
            >
              {stageText}
            </span>
          </div>
          <p className="muted">
            Vista previa sobre el reproductor
            {preview ? ` · ${preview.cues.length} cue(s) · ${preview.granularity_used}` : ''}
            {outputTime != null ? ` · t=${outputTime.toFixed(2)}s (salida)` : ''}
          </p>
        </div>
      )}

      {error && <p className="error">{error}</p>}
    </div>
  );
}
