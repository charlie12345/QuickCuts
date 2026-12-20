import { loadEngines } from '../lib/storage';
import type { EngineId, EngineInfo } from '../types';

export const DEFAULT_ENGINES: Record<EngineId, EngineInfo> = {
  ffmpeg: {
    id: 'ffmpeg',
    status: 'installed',
    version: 'v7.1.1',
    path: '~/.clipforge/engines/ffmpeg/ffmpeg',
  },
  whisper: {
    id: 'whisper',
    status: 'missing',
    path: '~/.clipforge/engines/whisper/whisper-cli',
    modelPath: '~/.clipforge/engines/whisper/models/ggml-base.en.bin',
  },
};

export interface EngineService {
  detect(id: EngineId, signal?: AbortSignal): Promise<EngineInfo>;
  install(id: EngineId, onProgress: (percent: number) => void, signal?: AbortSignal): Promise<EngineInfo>;
  cancel(id: EngineId): void;
  /** Reattach to an install already running on the backend (e.g. after refresh). */
  watch?(id: EngineId, onProgress: (percent: number) => void, signal?: AbortSignal): Promise<EngineInfo>;
}

export interface EngineTimings {
  detectMs?: number;
  downloadMs?: number;
  installMs?: number;
}

const INSTALLED_VERSIONS: Record<EngineId, string> = {
  ffmpeg: 'v7.1.1',
  whisper: 'v1.7.4',
};

function abortError(message: string): DOMException {
  return new DOMException(message, 'AbortError');
}

export class MockEngineService implements EngineService {
  private readonly detectMs: number;
  private readonly downloadMs: number;
  private readonly installMs: number;
  private readonly controllers = new Map<EngineId, AbortController>();

  constructor(timings: EngineTimings = {}) {
    this.detectMs = timings.detectMs ?? 500;
    this.downloadMs = timings.downloadMs ?? 3000;
    this.installMs = timings.installMs ?? 400;
  }

  private current(id: EngineId): EngineInfo {
    return loadEngines()?.[id] ?? DEFAULT_ENGINES[id];
  }

  detect(id: EngineId, signal?: AbortSignal): Promise<EngineInfo> {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) {
        reject(abortError('Detection cancelled'));
        return;
      }
      const timer = setTimeout(() => {
        signal?.removeEventListener('abort', onAbort);
        resolve({ ...this.current(id) });
      }, this.detectMs);
      const onAbort = () => {
        clearTimeout(timer);
        reject(abortError('Detection cancelled'));
      };
      signal?.addEventListener('abort', onAbort, { once: true });
    });
  }

  install(id: EngineId, onProgress: (percent: number) => void, signal?: AbortSignal): Promise<EngineInfo> {
    if (this.current(id).status === 'installed') {
      return Promise.resolve({ ...this.current(id) });
    }

    this.cancel(id);
    const controller = new AbortController();
    this.controllers.set(id, controller);

    return new Promise((resolve, reject) => {
      let settled = false;
      let downloadTimer: ReturnType<typeof setInterval> | undefined;
      let installTimer: ReturnType<typeof setTimeout> | undefined;
      let elapsed = 0;

      const cleanup = () => {
        if (downloadTimer) clearInterval(downloadTimer);
        if (installTimer) clearTimeout(installTimer);
        controller.signal.removeEventListener('abort', onAbort);
        signal?.removeEventListener('abort', onAbort);
        if (this.controllers.get(id) === controller) this.controllers.delete(id);
      };

      const fail = (error: DOMException) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(error);
      };

      const onAbort = () => fail(abortError('Install cancelled'));
      controller.signal.addEventListener('abort', onAbort, { once: true });
      signal?.addEventListener('abort', onAbort, { once: true });

      if (signal?.aborted) {
        onAbort();
        return;
      }

      const tickMs = Math.max(10, Math.min(100, this.downloadMs / 20));
      onProgress(0);

      downloadTimer = setInterval(() => {
        elapsed += tickMs;
        const percent = Math.min(100, Math.round((elapsed / this.downloadMs) * 100));
        onProgress(percent);
        if (percent >= 100) {
          if (downloadTimer) clearInterval(downloadTimer);
          downloadTimer = undefined;
          installTimer = setTimeout(() => {
            if (settled) return;
            settled = true;
            cleanup();
            resolve({
              id,
              status: 'installed',
              version: INSTALLED_VERSIONS[id],
              path: DEFAULT_ENGINES[id].path,
              modelPath: DEFAULT_ENGINES[id].modelPath,
              progress: 100,
            });
          }, this.installMs);
        }
      }, tickMs);
    });
  }

  cancel(id: EngineId): void {
    const controller = this.controllers.get(id);
    if (controller) {
      controller.abort();
      this.controllers.delete(id);
    }
  }
}
