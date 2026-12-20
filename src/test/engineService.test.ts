import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_ENGINES, MockEngineService } from '../services/engineService';
import { loadEngines, loadSettings, saveEngines, saveSettings } from '../lib/storage';

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe('engine defaults and storage', () => {
  it('starts with ffmpeg installed and whisper missing', () => {
    expect(DEFAULT_ENGINES.ffmpeg.status).toBe('installed');
    expect(DEFAULT_ENGINES.whisper.status).toBe('missing');
    expect(loadEngines()).toBeNull();
    expect(loadSettings().styleId).toBe('bold-pop');
  });

  it('round-trips settings and engines', () => {
    saveSettings({ ...loadSettings(), lengthSec: 90, countMode: 'custom', customCount: 4 });
    saveEngines({ ...DEFAULT_ENGINES, whisper: { ...DEFAULT_ENGINES.whisper, status: 'installed' } });
    expect(loadSettings().lengthSec).toBe(90);
    expect(loadEngines()?.whisper.status).toBe('installed');
  });
});

describe('MockEngineService', () => {
  it('detects the default state', async () => {
    const svc = new MockEngineService({ detectMs: 10 });
    const promise = svc.detect('whisper');
    await vi.advanceTimersByTimeAsync(10);
    await expect(promise).resolves.toMatchObject({ id: 'whisper', status: 'missing' });
  });

  it('installs whisper with progress and completes', async () => {
    const svc = new MockEngineService({ downloadMs: 100, installMs: 20 });
    const progress: number[] = [];
    const promise = svc.install('whisper', (p) => progress.push(p));
    await vi.advanceTimersByTimeAsync(60);
    expect(progress.at(-1)).toBeGreaterThan(0);
    expect(progress.at(-1)).toBeLessThan(100);
    await vi.advanceTimersByTimeAsync(80);
    await expect(promise).resolves.toMatchObject({ id: 'whisper', status: 'installed', progress: 100 });
  });

  it('cancels an in-flight install without completing later', async () => {
    const svc = new MockEngineService({ downloadMs: 100, installMs: 20 });
    const progress: number[] = [];
    const promise = svc.install('whisper', (p) => progress.push(p));
    await vi.advanceTimersByTimeAsync(40);
    svc.cancel('whisper');
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
    const count = progress.length;
    await vi.advanceTimersByTimeAsync(200);
    expect(progress.length).toBe(count);
  });
});
