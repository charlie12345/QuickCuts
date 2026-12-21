import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readVideoDuration } from '../lib/video';

class FakeVideo {
  duration = 60;
  preload = '';
  muted = false;
  src = '';
  private listeners = new Map<string, Set<() => void>>();

  addEventListener(type: string, listener: () => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: () => void) {
    this.listeners.get(type)?.delete(listener);
  }

  removeAttribute(name: string) {
    if (name === 'src') this.src = '';
  }

  load() {
    // Mirrors the HTML media element load algorithm: resetting src resets duration.
    this.duration = NaN;
  }

  emit(type: string) {
    for (const listener of [...(this.listeners.get(type) ?? [])]) listener();
  }
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('readVideoDuration', () => {
  const file = new File(['video'], 'test.mp4');
  beforeEach(() => {
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:test');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  });

  it('resolves the duration even though cleanup resets the element', async () => {
    const fake = new FakeVideo();
    vi.spyOn(document, 'createElement').mockReturnValue(fake as unknown as HTMLElement);
    const promise = readVideoDuration(file);
    fake.emit('loadedmetadata');
    await expect(promise).resolves.toBe(60);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:test');
  });

  it('rejects when the video errors', async () => {
    const fake = new FakeVideo();
    vi.spyOn(document, 'createElement').mockReturnValue(fake as unknown as HTMLElement);
    const promise = readVideoDuration(file);
    fake.emit('error');
    await expect(promise).rejects.toThrow(/metadata/i);
  });

  it('rejects after the timeout', async () => {
    vi.useFakeTimers();
    const fake = new FakeVideo();
    vi.spyOn(document, 'createElement').mockReturnValue(fake as unknown as HTMLElement);
    const promise = readVideoDuration(file, 100);
    const assertion = expect(promise).rejects.toThrow(/timed out/i);
    await vi.advanceTimersByTimeAsync(100);
    await assertion;
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:test');
    vi.useRealTimers();
  });
});
