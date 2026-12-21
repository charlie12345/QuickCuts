import { API_BASE, apiFetch, withAuthToken } from './api';
import type { ClipService } from './clipService';
import { DEFAULT_SETTINGS } from '../lib/storage';
import type { CaptionStyleId, CaptionStyleSettings, EditorSettings, PastJob, ProcessProgress, ProcessRequest, Short, SourceVideo } from '../types';

const POLL_MS = 500;

export async function previewYouTube(url: string, signal: AbortSignal): Promise<SourceVideo> {
  const response = await apiFetch('/youtube/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
    signal,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok && typeof data?.detail === 'string') throw new Error(data.detail);
  if (!response.ok || typeof data?.id !== 'string' || typeof data.title !== 'string'
    || !Number.isFinite(data.durationSec) || data.durationSec <= 0) {
    throw new Error('Could not preview this video. Check the YouTube URL and try again.');
  }
  return { id: `youtube-${data.id}`, name: data.title, durationSec: data.durationSec, youtubeUrl: url };
}

interface BackendShort extends Omit<Short, 'videoUrl' | 'source' | 'jobId'> {
  videoUrl?: string;
}

interface BackendJob {
  id?: string;
  sourceName?: string;
  createdAt?: string;
  settings?: Partial<EditorSettings>;
  status?: PastJob['status'];
  progress?: Partial<ProcessProgress>;
  shorts?: BackendShort[];
  error?: string;
}

const STYLE_IDS = new Set<CaptionStyleId>([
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

function normalizeSettings(raw: Partial<EditorSettings> | undefined): EditorSettings {
  const value = raw ?? {};
  return {
    styleId:
      typeof value.styleId === 'string' && STYLE_IDS.has(value.styleId as CaptionStyleId)
        ? (value.styleId as CaptionStyleId)
        : DEFAULT_SETTINGS.styleId,
    lengthSec:
      value.lengthSec === 30 || value.lengthSec === 60 || value.lengthSec === 90
        ? value.lengthSec
        : DEFAULT_SETTINGS.lengthSec,
    countMode: value.countMode === 'custom' ? 'custom' : 'auto',
    customCount:
      typeof value.customCount === 'number' && Number.isFinite(value.customCount)
        ? Math.max(1, Math.round(value.customCount))
        : DEFAULT_SETTINGS.customCount,
    smartFraming:
      typeof value.smartFraming === 'boolean'
        ? value.smartFraming
        : DEFAULT_SETTINGS.smartFraming,
  };
}

function abortError(message: string): DOMException {
  return new DOMException(message, 'AbortError');
}

function mapStageIndex(stageIndex: number | undefined): number {
  if (typeof stageIndex !== 'number' || !Number.isFinite(stageIndex)) return 0;
  if (stageIndex <= 1) return 0;
  if (stageIndex === 2) return 1;
  if (stageIndex <= 4) return 2;
  return 3;
}

export function normalizeVideoUrl(
  videoUrl: string | undefined,
  jobId: string,
  shortId: string,
  base: string = API_BASE,
): string {
  const raw = videoUrl ?? `/api/jobs/${jobId}/shorts/${shortId}/file`;
  if (/^https?:\/\//.test(raw)) return withAuthToken(raw);
  const normalizedBase = base.replace(/\/+$/, '');
  if (raw === '/api' || raw.startsWith('/api/')) {
    if (/^https?:\/\//.test(normalizedBase)) {
      return withAuthToken(`${normalizedBase}${raw.slice(4)}`);
    }
    return withAuthToken(raw);
  }
  return withAuthToken(`${normalizedBase}/${raw.replace(/^\//, '')}`);
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(abortError('Processing cancelled'));
      return;
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortError('Processing cancelled'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

export class HttpClipService implements ClipService {
  lastJobId: string | null = null;

  async listJobs(): Promise<PastJob[]> {
    const response = await apiFetch('/jobs');
    if (!response.ok) {
      throw new Error(`Failed to load past jobs (${response.status})`);
    }
    const data = (await response.json()) as { jobs?: BackendJob[] };
    const jobs: PastJob[] = [];
    for (const job of data.jobs ?? []) {
      if (!job.id || !job.status) continue;
      const jobId = job.id;
      const shorts = (job.shorts ?? []).map((short) => ({
        ...short,
        source: 'real' as const,
        jobId,
        videoUrl: normalizeVideoUrl(short.videoUrl, jobId, short.id),
        downloadUrl: normalizeVideoUrl(
          short.downloadUrl ?? `/api/jobs/${jobId}/shorts/${short.id}/download`,
          jobId,
          short.id,
        ),
      }));
      jobs.push({
        id: jobId,
        status: job.status,
        progress: job.progress,
        error: job.error,
        sourceName: job.sourceName || 'Uploaded video',
        createdAt: job.createdAt || new Date().toISOString(),
        settings: normalizeSettings(job.settings),
        shorts,
      });
    }
    return jobs;
  }

  async deleteJob(jobId: string): Promise<void> {
    const response = await apiFetch(`/jobs/${encodeURIComponent(jobId)}`, {
      method: 'DELETE',
    });
    if (!response.ok) {
      throw new Error(`Failed to delete job (${response.status})`);
    }
  }

  async updateCaptionStyle(
    jobId: string,
    shortId: string,
    style: CaptionStyleSettings,
  ): Promise<Partial<Short>> {
    const response = await apiFetch(
      `/jobs/${encodeURIComponent(jobId)}/shorts/${encodeURIComponent(shortId)}/caption-style`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(style),
      },
    );
    if (!response.ok) {
      let detail: string | undefined;
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body?.detail === 'string') detail = body.detail;
      } catch {
        // Ignore non-JSON error bodies.
      }
      throw new Error(detail ?? `Failed to update captions (${response.status})`);
    }
    const data = (await response.json()) as { short?: BackendShort };
    if (!data.short) throw new Error('Backend did not return the updated short');
    return {
      ...data.short,
      captionOffsetX: data.short.captionOffsetX ?? style.offsetX,
      captionOffsetY: data.short.captionOffsetY ?? style.offsetY,
      captionScale: data.short.captionScale ?? style.scale,
    };
  }

  async process(
    request: ProcessRequest,
    onProgress: (progress: ProcessProgress) => void,
    signal?: AbortSignal,
  ): Promise<Short[]> {
    if (signal?.aborted) throw abortError('Processing cancelled');
    this.lastJobId = null;

    const controller = new AbortController();
    const onAbort = () => controller.abort();
    signal?.addEventListener('abort', onAbort, { once: true });

    let jobId: string | undefined;
    const cleanup = () => {
      signal?.removeEventListener('abort', onAbort);
    };

    try {
      const form = new FormData();
      const { file, youtubeUrl } = request.source;
      if (youtubeUrl) form.append('youtubeUrl', youtubeUrl);
      else if (file) form.append('file', file);
      else throw new Error('Choose a video file or a YouTube URL.');
      form.append(
        'settings',
        JSON.stringify({
          styleId: request.settings.styleId,
          lengthSec: request.settings.lengthSec,
          countMode: request.settings.countMode,
          customCount: request.settings.customCount,
          smartFraming: request.settings.smartFraming,
        }),
      );

      const createResponse = await apiFetch('/jobs', {
        method: 'POST',
        body: form,
        signal: controller.signal,
      });
      if (!createResponse.ok) {
        let detail: string | undefined;
        try {
          const body = (await createResponse.json()) as { detail?: unknown };
          if (typeof body?.detail === 'string') detail = body.detail;
        } catch {
          // Ignore non-JSON error bodies.
        }
        throw new Error(detail ?? `Failed to create job (${createResponse.status})`);
      }
      const created = (await createResponse.json()) as { jobId?: string };
      if (!created.jobId) throw new Error('Backend did not return a jobId');
      jobId = created.jobId;
      this.lastJobId = jobId;
      if (!controller.signal.aborted) request.onUploaded?.();

      for (;;) {
        await sleep(POLL_MS, controller.signal);
        const response = await apiFetch(`/jobs/${encodeURIComponent(jobId)}`, {
          signal: controller.signal,
        });
        if (!response.ok) {
          throw new Error(`Failed to fetch job status (${response.status})`);
        }
        const job = (await response.json()) as BackendJob;
        if (job.status !== 'done' && job.status !== 'error' && job.status !== 'cancelled') {
          const progress = job.progress ?? {};
          onProgress({
            percent: typeof progress.percent === 'number' ? progress.percent : 0,
            stageIndex: mapStageIndex(progress.stageIndex),
            foundCount: typeof progress.foundCount === 'number' ? progress.foundCount : 0,
            etaSec: typeof progress.etaSec === 'number' ? progress.etaSec : 0,
            detail: job.status === 'queued' ? { phase: 'queued' } : progress.detail,
          });
        }

        if (job.status === 'done') {
          const shorts = (job.shorts ?? []).map((short) => ({
            ...short,
            source: 'real' as const,
            jobId,
            videoUrl: normalizeVideoUrl(short.videoUrl, jobId as string, short.id),
            downloadUrl: normalizeVideoUrl(
              short.downloadUrl ?? `/api/jobs/${jobId}/shorts/${short.id}/download`,
              jobId as string,
              short.id,
            ),
          }));
          onProgress({ percent: 100, stageIndex: 3, foundCount: shorts.length, etaSec: 0 });
          cleanup();
          return shorts;
        }
        if (job.status === 'error') {
          cleanup();
          throw new Error(job.error ?? 'Processing failed');
        }
        if (job.status === 'cancelled') {
          cleanup();
          throw abortError('Processing cancelled');
        }
      }
    } catch (error) {
      cleanup();
      if (controller.signal.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
        if (jobId && signal?.aborted && signal.reason !== 'detach') {
          void apiFetch(`/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }).catch(() => {});
        }
        throw abortError('Processing cancelled');
      }
      throw error;
    }
  }
}
