import type { CountMode, ShortLength } from '../types';

export interface ShortCountBounds {
  cap: number;
  auto: number;
  canMake: boolean;
}

const MIN_CAP = 1;
const MAX_CAP = 12;
const MAX_AUTO = 10;

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

export function getShortCountBounds(durationSec: number, lengthSec: ShortLength): ShortCountBounds {
  if (!Number.isFinite(durationSec) || durationSec < lengthSec) {
    return { cap: 0, auto: 0, canMake: false };
  }

  const cap = clamp(Math.floor(durationSec / (lengthSec * 1.5)), MIN_CAP, MAX_CAP);
  const auto = clamp(Math.round(durationSec / (lengthSec * 7)), MIN_CAP, Math.min(MAX_AUTO, cap));
  return { cap, auto, canMake: true };
}

export function clampCustomCount(value: number, cap: number): number {
  if (cap <= 0) return 0;
  if (!Number.isFinite(value)) return MIN_CAP;
  return clamp(Math.round(value), MIN_CAP, cap);
}

export function resolveShortCount(
  durationSec: number,
  lengthSec: ShortLength,
  mode: CountMode,
  customCount: number,
): number {
  const bounds = getShortCountBounds(durationSec, lengthSec);
  if (!bounds.canMake) return 0;
  return mode === 'auto' ? bounds.auto : clampCustomCount(customCount, bounds.cap);
}

export function formatDuration(totalSec: number): string {
  const safe = Number.isFinite(totalSec) && totalSec > 0 ? Math.floor(totalSec) : 0;
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const seconds = safe % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  if (hours > 0) return `${hours}:${pad(minutes)}:${pad(seconds)}`;
  return `${minutes}:${pad(seconds)}`;
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 MB';
  const gb = bytes / 1_000_000_000;
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  const mb = bytes / 1_000_000;
  if (mb >= 1) return `${Math.round(mb)} MB`;
  const kb = bytes / 1_000;
  return `${Math.max(1, Math.round(kb))} KB`;
}

export function slugifyTitle(title: string): string {
  const slug = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return slug || 'short';
}

export function shortFileName(title: string, lengthSec: ShortLength, index: number): string {
  return `quickcuts-${slugifyTitle(title)}-${lengthSec}s-${index + 1}.mp4`;
}
