import { describe, expect, it } from 'vitest';
import {
  clampCustomCount,
  formatDuration,
  formatFileSize,
  getShortCountBounds,
  resolveShortCount,
  shortFileName,
  slugifyTitle,
} from '../lib/shorts';

describe('short count rules', () => {
  it('matches the spec examples for a 42 minute video', () => {
    expect(getShortCountBounds(2520, 30)).toEqual({ cap: 12, auto: 10, canMake: true });
    expect(getShortCountBounds(2520, 60)).toEqual({ cap: 12, auto: 6, canMake: true });
    expect(getShortCountBounds(2520, 90)).toEqual({ cap: 12, auto: 4, canMake: true });
  });

  it('allows one short when the source is between L and 1.5L', () => {
    expect(getShortCountBounds(70, 60)).toEqual({ cap: 1, auto: 1, canMake: true });
  });

  it('refuses when the source is shorter than the selected length', () => {
    expect(getShortCountBounds(50, 60)).toEqual({ cap: 0, auto: 0, canMake: false });
    expect(resolveShortCount(50, 60, 'auto', 6)).toBe(0);
    expect(resolveShortCount(50, 60, 'custom', 6)).toBe(0);
  });

  it('resolves auto and clamps custom counts', () => {
    expect(resolveShortCount(2520, 60, 'auto', 99)).toBe(6);
    expect(resolveShortCount(2520, 60, 'custom', 99)).toBe(12);
    expect(resolveShortCount(2520, 60, 'custom', 0)).toBe(1);
    expect(clampCustomCount(7.6, 12)).toBe(8);
    expect(clampCustomCount(5, 0)).toBe(0);
  });
});

describe('formatting', () => {
  it('formats durations and file sizes', () => {
    expect(formatDuration(58)).toBe('0:58');
    expect(formatDuration(2520)).toBe('42:00');
    expect(formatDuration(3723)).toBe('1:02:03');
    expect(formatFileSize(1_400_000_000)).toBe('1.4 GB');
    expect(formatFileSize(240_000_000)).toBe('240 MB');
  });

  it('builds safe file names', () => {
    expect(slugifyTitle('The 5-second rule!')).toBe('the-5-second-rule');
    expect(shortFileName('Starting is messy', 60, 0)).toBe('quickcuts-starting-is-messy-60s-1.mp4');
  });
});
