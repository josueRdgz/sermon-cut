/** Stored in/out when the user removes a caption strip without turning off all subtitles. */
export const OMITTED_CAPTION = { caption_in_ms: 0, caption_out_ms: 0 } as const;

export function captionIsOmitted(segment: {
  caption_in_ms?: number | null;
  caption_out_ms?: number | null;
}): boolean {
  const inn = segment.caption_in_ms;
  const out = segment.caption_out_ms;
  return inn != null && out != null && out <= inn;
}

export function captionWindowForPlacement(startSec: number, durationSec: number) {
  const inMs = Math.max(0, Math.round(startSec * 1000));
  return {
    caption_in_ms: inMs,
    caption_out_ms: Math.max(inMs + 200, Math.round((startSec + durationSec) * 1000)),
  };
}

const CAPTION_SYNC_SLACK_MS = 400;

/** Keep a caption on its video clip, with a small slack so it can match the voice. */
export function clampCaptionToClip(
  inMs: number,
  outMs: number,
  clipStartMs: number,
  clipEndMs: number,
): { inMs: number; outMs: number } {
  const minIn = Math.max(0, clipStartMs - CAPTION_SYNC_SLACK_MS);
  const maxOut = Math.max(minIn + 200, clipEndMs + CAPTION_SYNC_SLACK_MS);
  let nextIn = Math.max(minIn, Math.round(inMs));
  let nextOut = Math.min(maxOut, Math.round(outMs));
  if (nextOut < nextIn + 200) {
    nextOut = Math.min(maxOut, nextIn + 200);
    nextIn = Math.max(minIn, nextOut - 200);
  }
  return { inMs: nextIn, outMs: nextOut };
}
