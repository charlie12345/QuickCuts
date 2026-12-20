import type { CaptionLine } from '../types';

export interface ActiveCaption {
  line: CaptionLine;
  lineIndex: number;
  wordIndex: number;
  words: string[];
}

export function buildCaptionLines(lines: string[], durationSec: number): CaptionLine[] {
  const clean = lines.map((line) => line.trim()).filter(Boolean);
  if (clean.length === 0 || !Number.isFinite(durationSec) || durationSec <= 0) return [];

  const weights = clean.map((line) => Math.max(1, line.length));
  const totalWeight = weights.reduce((sum, weight) => sum + weight, 0);
  let cursor = 0;

  return clean.map((text, index) => {
    const startSec = cursor;
    const isLast = index === clean.length - 1;
    const endSec = isLast ? durationSec : cursor + (weights[index] / totalWeight) * durationSec;
    cursor = endSec;
    return { text, startSec, endSec };
  });
}

export function getActiveCaption(
  lines: CaptionLine[],
  currentTimeSec: number,
  strict = false,
): ActiveCaption | null {
  if (lines.length === 0) return null;

  const t = Number.isFinite(currentTimeSec) ? currentTimeSec : 0;
  let lineIndex = lines.findIndex((line) => t >= line.startSec && t < line.endSec);
  if (lineIndex === -1) {
    if (strict) return null;
    lineIndex = t < lines[0].startSec ? 0 : lines.length - 1;
  }

  const line = lines[lineIndex];
  const words = line.text.split(/\s+/).filter(Boolean);
  if (words.length === 0) return null;

  const span = Math.max(0.0001, line.endSec - line.startSec);
  const progress = Math.min(1, Math.max(0, (t - line.startSec) / span));
  const wordIndex = Math.min(words.length - 1, Math.floor(progress * words.length));

  return { line, lineIndex, wordIndex, words };
}
