import { describe, expect, it } from 'vitest';
import { DEMO_TRACKS, buildDemoShorts } from '../data/demoShorts';

describe('demo shorts', () => {
  it('has twelve tracks sorted by hook score', () => {
    expect(DEMO_TRACKS).toHaveLength(12);
    expect(DEMO_TRACKS[0]).toMatchObject({ title: 'Starting is messy', hookScore: 92 });
    expect(DEMO_TRACKS.map((t) => t.hookScore)).toEqual(
      [...DEMO_TRACKS.map((t) => t.hookScore)].sort((a, b) => b - a),
    );
  });

  it('builds the requested count with bounded start offsets', () => {
    const shorts = buildDemoShorts(6, 60, 'bold-pop');
    expect(shorts).toHaveLength(6);
    expect(shorts[0].fileName).toBe('quickcuts-starting-is-messy-60s-1.mp4');
    for (const s of shorts) {
      expect(s.durationSec).toBe(60);
      expect(s.startAtSec).toBeGreaterThanOrEqual(0);
      expect(s.startAtSec).toBeLessThanOrEqual(30);
      expect(s.captionLines.at(-1)?.endSec).toBe(60);
    }
  });

  it('starts every 90 second short at zero', () => {
    expect(buildDemoShorts(4, 90, 'karaoke').every((s) => s.startAtSec === 0)).toBe(true);
  });
});
