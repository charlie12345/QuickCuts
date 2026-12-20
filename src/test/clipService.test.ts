import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MockClipService } from '../services/clipService';
import { DEMO_SOURCE } from '../data/demoShorts';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const request = {
  source: DEMO_SOURCE,
  settings: { styleId: 'bold-pop' as const, lengthSec: 60 as const, countMode: 'auto' as const, customCount: 6, smartFraming: true },
  count: 6,
};

describe('MockClipService', () => {
  it('emits staged progress and resolves the requested shorts', async () => {
    const svc = new MockClipService({ totalMs: 900 });
    const events: number[] = [];
    const promise = svc.process(request, (p) => events.push(p.stageIndex));
    await vi.advanceTimersByTimeAsync(950);
    const shorts = await promise;
    expect(shorts).toHaveLength(6);
    expect(new Set(events)).toEqual(new Set([0, 1, 2, 3]));
    expect(events.at(-1)).toBe(3);
  });

  it('rejects with AbortError when cancelled', async () => {
    const svc = new MockClipService({ totalMs: 900 });
    const controller = new AbortController();
    const promise = svc.process(request, () => {}, controller.signal);
    await vi.advanceTimersByTimeAsync(100);
    controller.abort();
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
  });
});
