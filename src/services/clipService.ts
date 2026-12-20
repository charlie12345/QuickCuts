import { buildDemoShorts } from '../data/demoShorts';
import type { CaptionStyleSettings, PastJob, ProcessProgress, ProcessRequest, Short } from '../types';

export interface ClipService {
  process(
    request: ProcessRequest,
    onProgress: (progress: ProcessProgress) => void,
    signal?: AbortSignal,
  ): Promise<Short[]>;
  listJobs?(): Promise<PastJob[]>;
  deleteJob?(jobId: string): Promise<void>;
  updateCaptionStyle?(
    jobId: string,
    shortId: string,
    style: CaptionStyleSettings,
  ): Promise<Partial<Short>>;
}

export interface ClipTimings {
  totalMs?: number;
}

const TICK_MS = 50;
const STAGE_FRACTIONS = [2.5 / 9, 4.5 / 9, 7.5 / 9];

export class MockClipService implements ClipService {
  private readonly totalMs: number;

  constructor(timings: ClipTimings = {}) {
    this.totalMs = timings.totalMs ?? 9000;
  }

  process(
    request: ProcessRequest,
    onProgress: (progress: ProcessProgress) => void,
    signal?: AbortSignal,
  ): Promise<Short[]> {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) {
        reject(new DOMException('Processing cancelled', 'AbortError'));
        return;
      }

      let elapsed = 0;
      let settled = false;
      const boundaries = STAGE_FRACTIONS.map((fraction) => fraction * this.totalMs);

      const cleanup = () => {
        clearInterval(timer);
        signal?.removeEventListener('abort', onAbort);
      };

      const onAbort = () => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(new DOMException('Processing cancelled', 'AbortError'));
      };

      const emit = () => {
        const stageIndex = elapsed < boundaries[0] ? 0 : elapsed < boundaries[1] ? 1 : elapsed < boundaries[2] ? 2 : 3;
        let foundCount = 0;
        if (stageIndex === 1) {
          const stageProgress = (elapsed - boundaries[0]) / (boundaries[1] - boundaries[0]);
          foundCount = Math.min(request.count, Math.floor(stageProgress * request.count));
        } else if (stageIndex >= 2) {
          foundCount = request.count;
        }
        const percent = Math.min(100, Math.round((elapsed / this.totalMs) * 100));
        const etaSec = Math.max(0, Math.ceil((this.totalMs - elapsed) / 1000));
        onProgress({ percent, stageIndex, foundCount, etaSec });
      };

      signal?.addEventListener('abort', onAbort, { once: true });
      emit();

      const timer = setInterval(() => {
        if (settled) return;
        elapsed = Math.min(this.totalMs, elapsed + TICK_MS);
        emit();
        if (elapsed >= this.totalMs) {
          settled = true;
          cleanup();
          resolve(buildDemoShorts(request.count, request.settings.lengthSec, request.settings.styleId));
        }
      }, TICK_MS);
    });
  }
}
