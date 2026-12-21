import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchBackendStatus } from '../services/api';
import { HttpEngineService } from '../services/httpEngineService';
import { HttpClipService, normalizeVideoUrl } from '../services/httpClipService';
import type { ProcessProgress, ProcessRequest } from '../types';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const enginesPayload = {
  engines: [
    {
      id: 'ffmpeg',
      status: 'installed',
      version: 'ffmpeg version 7.1.1',
      path: '/usr/bin/ffmpeg',
    },
    {
      id: 'whisper',
      status: 'missing',
      modelPath: '/home/user/.clipforge/models',
    },
  ],
  backend: { version: '0.1.0', gpu: { available: false, devices: [] } },
};

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn());
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('HttpEngineService', () => {
  it('detect maps installed ffmpeg and missing whisper', async () => {
    vi.mocked(fetch).mockImplementation(async () => jsonResponse(enginesPayload));
    const svc = new HttpEngineService();

    const ffmpeg = await svc.detect('ffmpeg');
    expect(ffmpeg).toMatchObject({
      id: 'ffmpeg',
      status: 'installed',
      version: 'ffmpeg version 7.1.1',
      path: '/usr/bin/ffmpeg',
    });

    const whisper = await svc.detect('whisper');
    expect(whisper).toMatchObject({
      id: 'whisper',
      status: 'missing',
      modelPath: '/home/user/.clipforge/models',
    });
  });

  it('install whisper polls progress 0 to 100 and resolves installed', async () => {
    let enginePolls = 0;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/whisper/install' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'downloading', progress: 0 });
      }
      if (url === '/api/engines' && method === 'GET') {
        enginePolls += 1;
        if (enginePolls === 1) {
          return jsonResponse({
            engines: [{ id: 'whisper', status: 'downloading', progress: 50 }],
          });
        }
        return jsonResponse({
          engines: [{ id: 'whisper', status: 'installed', progress: 100, modelPath: '/models' }],
        });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpEngineService();
    const progress: number[] = [];
    const promise = svc.install('whisper', (p) => progress.push(p));

    await vi.advanceTimersByTimeAsync(500);
    await vi.advanceTimersByTimeAsync(500);
    const info = await promise;

    expect(info).toMatchObject({ id: 'whisper', status: 'installed', progress: 100 });
    expect(progress[0]).toBe(0);
    expect(progress).toContain(50);
    expect(progress.at(-1)).toBe(100);
    expect(fetch).not.toHaveBeenCalledWith(
      '/api/engines/whisper/install/cancel',
      expect.anything(),
    );
  });

  it('install ffmpeg posts to the managed ffmpeg installer', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/ffmpeg/install' && method === 'POST') {
        return jsonResponse({ id: 'ffmpeg', status: 'installing', progress: 10 });
      }
      return jsonResponse({ engines: [{ id: 'ffmpeg', status: 'installed', progress: 100, path: '/data/ffmpeg' }] });
    });
    const svc = new HttpEngineService();
    const promise = svc.install('ffmpeg', () => {});
    await vi.advanceTimersByTimeAsync(500);
    const info = await promise;
    expect(info.status).toBe('installed');
    expect(fetch).toHaveBeenCalledWith('/api/engines/ffmpeg/install', expect.objectContaining({ method: 'POST' }));
  });

  it('install whisper rejects clearly when the backend reports missing after POST', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/whisper/install' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'missing' });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpEngineService();
    await expect(svc.install('whisper', () => {})).rejects.toThrow(/did not start/i);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('install whisper rejects clearly if polling reports missing', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/whisper/install' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'downloading', progress: 0 });
      }
      if (url === '/api/engines' && method === 'GET') {
        return jsonResponse({ engines: [{ id: 'whisper', status: 'missing' }] });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpEngineService();
    const promise = svc.install('whisper', () => {});
    const expectation = expect(promise).rejects.toThrow(/stopped unexpectedly/i);
    await vi.advanceTimersByTimeAsync(500);
    await expectation;
  });

  it('install whisper abort rejects AbortError and POSTs cancel', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/whisper/install' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'downloading', progress: 0 });
      }
      if (url === '/api/engines' && method === 'GET') {
        return jsonResponse({ engines: [{ id: 'whisper', status: 'downloading', progress: 10 }] });
      }
      if (url === '/api/engines/whisper/install/cancel' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'missing' });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpEngineService();
    const controller = new AbortController();
    const promise = svc.install('whisper', () => {}, controller.signal);
    const expectation = expect(promise).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(500);
    const cancelCallsBeforeAbort = vi
      .mocked(fetch)
      .mock.calls.filter(([url]) => url === '/api/engines/whisper/install/cancel');
    expect(cancelCallsBeforeAbort).toHaveLength(0);

    controller.abort();
    await expectation;
    await vi.advanceTimersByTimeAsync(0);

    const cancelCallsAfterAbort = vi
      .mocked(fetch)
      .mock.calls.filter(([url]) => url === '/api/engines/whisper/install/cancel');
    expect(cancelCallsAfterAbort).toHaveLength(1);
    expect(cancelCallsAfterAbort[0][1]).toEqual(expect.objectContaining({ method: 'POST' }));
  });

  it('abort during the initial install POST still POSTs cancel', async () => {
    let releaseStart: (() => void) | undefined;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/whisper/install' && method === 'POST') {
        await new Promise<void>((resolve, reject) => {
          releaseStart = resolve;
          init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        });
        return jsonResponse({ id: 'whisper', status: 'downloading', progress: 0 });
      }
      if (url === '/api/engines/whisper/install/cancel' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'missing' });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpEngineService();
    const controller = new AbortController();
    const promise = svc.install('whisper', () => {}, controller.signal);
    const expectation = expect(promise).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(0);
    controller.abort();
    await expectation;
    await vi.advanceTimersByTimeAsync(0);
    releaseStart?.();
    const cancelCalls = vi
      .mocked(fetch)
      .mock.calls.filter(([url]) => url === '/api/engines/whisper/install/cancel');
    expect(cancelCalls).toHaveLength(1);
  });

  it('superseded install does not POST cancel racing the replacement install', async () => {
    let installPosts = 0;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/engines/whisper/install' && method === 'POST') {
        installPosts += 1;
        return jsonResponse({ id: 'whisper', status: 'downloading', progress: 0 });
      }
      if (url === '/api/engines' && method === 'GET') {
        return jsonResponse({ engines: [{ id: 'whisper', status: 'downloading', progress: 10 }] });
      }
      if (url === '/api/engines/whisper/install/cancel' && method === 'POST') {
        return jsonResponse({ id: 'whisper', status: 'missing' });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpEngineService();
    const first = svc.install('whisper', () => {});
    const firstExpectation = expect(first).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(0);
    const second = svc.install('whisper', () => {});
    await firstExpectation;
    await vi.advanceTimersByTimeAsync(0);

    const cancelCalls = vi
      .mocked(fetch)
      .mock.calls.filter(([url]) => url === '/api/engines/whisper/install/cancel');
    expect(cancelCalls).toHaveLength(0);
    expect(installPosts).toBe(2);
    second.catch(() => {});
  });
});

describe('HttpClipService', () => {
  const settings = {
    styleId: 'bold-pop' as const,
    lengthSec: 60 as const,
    countMode: 'auto' as const,
    customCount: 6,
    smartFraming: true,
  };

  function makeRequest(): ProcessRequest {
    const file = new File(['video-bytes'], 'clip.mp4', { type: 'video/mp4' });
    return {
      source: { id: 'local', name: file.name, durationSec: 2520, sizeBytes: file.size, file },
      settings,
      count: 6,
      sourceKind: 'real',
    };
  }

  it('uploads file and settings, polls running to done, and resolves shorts with videoUrl and jobId', async () => {
    let jobPolls = 0;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/jobs' && method === 'POST') {
        return jsonResponse({ jobId: 'job-1' }, 202);
      }
      if (url === '/api/jobs/job-1' && method === 'GET') {
        jobPolls += 1;
        if (jobPolls === 1) {
          return jsonResponse({
            id: 'job-1',
            status: 'running',
            progress: { percent: 20, stageIndex: 1, foundCount: 0, etaSec: 10 },
            shorts: [],
          });
        }
        if (jobPolls === 2) {
          return jsonResponse({
            id: 'job-1',
            status: 'running',
            progress: { percent: 60, stageIndex: 3, foundCount: 2, etaSec: 4 },
            shorts: [],
          });
        }
        return jsonResponse({
          id: 'job-1',
          status: 'done',
          progress: { percent: 100, stageIndex: 5, foundCount: 1, etaSec: 0 },
          shorts: [
            {
              id: 'short-1',
              title: 'Great moment',
              hookScore: 92,
              durationSec: 30,
              startAtSec: 12,
              captionLines: [{ text: 'Hello', startSec: 0, endSec: 1 }],
              gradient: 'linear-gradient(135deg, #f00, #00f)',
              fileName: 'short-1.mp4',
              videoUrl: '/api/jobs/job-1/shorts/short-1/file',
            },
          ],
        });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpClipService();
    const events: ProcessProgress[] = [];
    const promise = svc.process(makeRequest(), (p) => events.push(p));

    await vi.advanceTimersByTimeAsync(500);
    await vi.advanceTimersByTimeAsync(500);
    await vi.advanceTimersByTimeAsync(500);
    const shorts = await promise;

    const postCall = vi.mocked(fetch).mock.calls.find(([url]) => url === '/api/jobs');
    expect(postCall).toBeTruthy();
    const body = postCall?.[1]?.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect(body.has('youtubeUrl')).toBe(false);
    const file = body.get('file') as File;
    expect(file.name).toBe('clip.mp4');
    expect(JSON.parse(String(body.get('settings')))).toEqual({
      styleId: 'bold-pop',
      lengthSec: 60,
      countMode: 'auto',
      customCount: 6,
      smartFraming: true,
    });

    expect(events.map((e) => e.stageIndex)).toEqual([0, 2, 3]);
    expect(events.map((e) => e.percent)).toEqual([20, 60, 100]);
    expect(shorts).toHaveLength(1);
    expect(shorts[0]).toMatchObject({
      id: 'short-1',
      title: 'Great moment',
      source: 'real',
      jobId: 'job-1',
      videoUrl: '/api/jobs/job-1/shorts/short-1/file',
    });
  });

  it('submits only the YouTube URL and settings and reports the download before transcription', async () => {
    const youtubeUrl = 'https://youtu.be/abc123_DEF0?t=20';
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ jobId: 'from-link' }, 202))
      .mockResolvedValueOnce(jsonResponse({ status: 'queued' }))
      .mockResolvedValueOnce(jsonResponse({ status: 'running', progress: { detail: { phase: 'downloading' } } }))
      .mockResolvedValueOnce(jsonResponse({ status: 'running', progress: { stageIndex: 1, percent: 5 } }))
      .mockResolvedValueOnce(jsonResponse({ status: 'done', shorts: [] }));
    const events: ProcessProgress[] = [];
    const pending = new HttpClipService().process({
      source: { id: 'youtube-abc123_DEF0', name: 'Interview', durationSec: 2520, youtubeUrl },
      settings,
      count: 6,
    }, (progress) => events.push(progress));
    await vi.advanceTimersByTimeAsync(2000);
    await pending;

    const form = vi.mocked(fetch).mock.calls[0][1]?.body as FormData;
    expect(form.get('youtubeUrl')).toBe(youtubeUrl);
    expect(form.has('file')).toBe(false);
    expect(JSON.parse(String(form.get('settings')))).toEqual(settings);
    expect(events.map((p) => p.detail?.phase)).toEqual(['queued', 'downloading', undefined, undefined]);
    expect(events[2]).toMatchObject({ stageIndex: 0, percent: 5 });
  });

  it('rejects with backend error message when job status is error', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/jobs' && method === 'POST') {
        return jsonResponse({ jobId: 'job-2' }, 202);
      }
      if (url === '/api/jobs/job-2' && method === 'GET') {
        return jsonResponse({
          id: 'job-2',
          status: 'error',
          progress: { percent: 10, stageIndex: 0, foundCount: 0, etaSec: 0 },
          shorts: [],
          error: 'ffmpeg failed to transcode',
        });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpClipService();
    const promise = svc.process(makeRequest(), () => {});
    const expectation = expect(promise).rejects.toThrow('ffmpeg failed to transcode');
    await vi.advanceTimersByTimeAsync(500);
    await expectation;
  });

  it('abort rejects AbortError and POSTs cancel', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/jobs' && method === 'POST') {
        return jsonResponse({ jobId: 'job-3' }, 202);
      }
      if (url === '/api/jobs/job-3' && method === 'GET') {
        return jsonResponse({
          id: 'job-3',
          status: 'running',
          progress: { percent: 30, stageIndex: 2, foundCount: 1, etaSec: 5 },
          shorts: [],
        });
      }
      if (url === '/api/jobs/job-3/cancel' && method === 'POST') {
        return jsonResponse({ ok: true });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpClipService();
    const controller = new AbortController();
    const promise = svc.process(makeRequest(), () => {}, controller.signal);
    const expectation = expect(promise).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(500);
    controller.abort();
    await expectation;
    await vi.advanceTimersByTimeAsync(0);

    expect(fetch).toHaveBeenCalledWith(
      '/api/jobs/job-3/cancel',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('surfaces the backend detail when job creation is rejected', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/jobs' && method === 'POST') {
        return jsonResponse({ detail: 'lengthSec must be 30, 60, or 90' }, 400);
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpClipService();
    await expect(svc.process(makeRequest(), () => {})).rejects.toThrow(
      'lengthSec must be 30, 60, or 90',
    );
  });

  it('emits final 100% progress and remembers jobId when a job returns zero shorts', async () => {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/jobs' && method === 'POST') {
        return jsonResponse({ jobId: 'job-zero' }, 202);
      }
      if (url === '/api/jobs/job-zero' && method === 'GET') {
        return jsonResponse({
          id: 'job-zero',
          status: 'done',
          progress: { percent: 100, stageIndex: 5, foundCount: 0, etaSec: 0 },
          shorts: [],
        });
      }
      throw new Error(`Unexpected fetch ${method} ${url}`);
    });

    const svc = new HttpClipService();
    const events: ProcessProgress[] = [];
    const promise = svc.process(makeRequest(), (p) => events.push(p));
    await vi.advanceTimersByTimeAsync(500);
    const shorts = await promise;
    expect(shorts).toEqual([]);
    expect(svc.lastJobId).toBe('job-zero');
    expect(events.at(-1)).toMatchObject({ percent: 100, stageIndex: 3, foundCount: 0, etaSec: 0 });
  });
  it('leaves the uploaded job running when the view detaches', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ jobId: 'background' }));
    const controller = new AbortController();
    const service = new HttpClipService();
    const pending = service.process(makeRequest(), vi.fn(), controller.signal);
    await vi.advanceTimersByTimeAsync(1);
    expect(service.lastJobId).toBe('background');
    controller.abort('detach');
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith('/cancel'))).toBe(false);
  });
});

describe('normalizeVideoUrl', () => {
  it('keeps relative /api URLs when API_BASE is relative', () => {
    expect(normalizeVideoUrl('/api/jobs/j/shorts/s/file', 'j', 's', '/api')).toBe(
      '/api/jobs/j/shorts/s/file',
    );
  });

  it('rewrites /api URLs onto an absolute API_BASE', () => {
    expect(
      normalizeVideoUrl('/api/jobs/j/shorts/s/file', 'j', 's', 'http://127.0.0.1:9000/api/'),
    ).toBe('http://127.0.0.1:9000/api/jobs/j/shorts/s/file');
  });

  it('does not treat /apiary as an /api prefix', () => {
    expect(normalizeVideoUrl('/apiary/short.mp4', 'j', 's', '/api')).toBe('/api/apiary/short.mp4');
  });

  it('leaves absolute http(s) URLs untouched', () => {
    expect(
      normalizeVideoUrl('https://cdn.example.com/short.mp4', 'j', 's', 'http://127.0.0.1:9000/api'),
    ).toBe('https://cdn.example.com/short.mp4');
  });
});

describe('fetchBackendStatus', () => {
  it('returns reachable false on network error', async () => {
    vi.mocked(fetch).mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(fetchBackendStatus()).resolves.toEqual({ reachable: false });
  });
});

describe('HttpClipService history', () => {
  it('keeps unfinished jobs alongside completed jobs with normalized results', async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({
        jobs: [
          {
            id: 'job-9',
            sourceName: 'podcast.mp4',
            createdAt: '2026-12-15T20:00:00+00:00',
            status: 'done',
            settings: { styleId: 'karaoke', lengthSec: 30, smartFraming: false },
            shorts: [
              {
                id: 'short-1',
                title: 'Past moment',
                hookScore: 88,
                durationSec: 30,
                startAtSec: 0,
                captionLines: [{ text: 'Hi', startSec: 0, endSec: 1 }],
                gradient: 'linear-gradient(135deg, #f00, #00f)',
                fileName: 'past.mp4',
                videoUrl: '/api/jobs/job-9/shorts/short-1/file',
              },
            ],
          },
          { id: 'running', status: 'running', progress: { percent: 38, etaSec: 20 }, shorts: [] },
          { id: 'failed', status: 'error', error: 'Encoding failed' },
        ],
      }),
    );

    const svc = new HttpClipService();
    const jobs = await svc.listJobs();

    expect(fetch).toHaveBeenCalledWith('/api/jobs', undefined);
    expect(jobs[1]).toMatchObject({ status: 'running', progress: { percent: 38, etaSec: 20 } });
    expect(jobs[2]).toMatchObject({ status: 'error', error: 'Encoding failed' });
    expect(jobs[0]).toMatchObject({
      id: 'job-9',
      sourceName: 'podcast.mp4',
      createdAt: '2026-12-15T20:00:00+00:00',
      settings: {
        styleId: 'karaoke',
        lengthSec: 30,
        countMode: 'auto',
        customCount: 6,
        smartFraming: false,
      },
    });
    expect(jobs[0].shorts[0]).toMatchObject({
      id: 'short-1',
      source: 'real',
      jobId: 'job-9',
      videoUrl: '/api/jobs/job-9/shorts/short-1/file',
    });
  });

  it('deletes a past job via DELETE', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ ok: true }));
    const svc = new HttpClipService();
    await svc.deleteJob('job-9');
    expect(fetch).toHaveBeenCalledWith(
      '/api/jobs/job-9',
      expect.objectContaining({ method: 'DELETE' }),
    );
  });
});
