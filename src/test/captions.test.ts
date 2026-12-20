import { describe, expect, it } from 'vitest';
import { CAPTION_STYLES } from '../data/captionStyles';
import { buildCaptionLines, getActiveCaption } from '../lib/captions';

describe('caption styles', () => {
  it('ships ten unique styles in spec order', () => {
    expect(CAPTION_STYLES.map((s) => s.id)).toEqual([
      'bold-pop',
      'karaoke',
      'word-reveal',
      'neon-pulse',
      'clean-lower',
      'comic-bounce',
      'typewriter',
      'glitch-cut',
      'gradient-wave',
      'spotlight',
    ]);
    expect(new Set(CAPTION_STYLES.map((s) => s.id)).size).toBe(10);
  });
});

describe('caption timing', () => {
  it('fills the duration with ordered, proportional lines', () => {
    const cues = buildCaptionLines(['Short line', 'A much longer caption line here'], 10);
    expect(cues).toHaveLength(2);
    expect(cues[0].startSec).toBe(0);
    expect(cues[1].endSec).toBe(10);
    expect(cues[0].endSec).toBe(cues[1].startSec);
    expect(cues[1].endSec - cues[1].startSec).toBeGreaterThan(cues[0].endSec - cues[0].startSec);
  });

  it('finds the active line and word', () => {
    const cues = buildCaptionLines(['one two three four', 'five six'], 10);
    const active = getActiveCaption(cues, 1);
    expect(active?.lineIndex).toBe(0);
    expect(active?.words).toEqual(['one', 'two', 'three', 'four']);
    expect(active?.wordIndex).toBeGreaterThanOrEqual(0);
    expect(active?.wordIndex).toBeLessThan(4);
    expect(getActiveCaption(cues, 99)?.lineIndex).toBe(1);
    expect(getActiveCaption([], 1)).toBeNull();
  });
});
