import { apiFetch } from './api';
import type { EngineService } from './engineService';
import type { EngineId, EngineInfo, EngineStatus } from '../types';

const POLL_MS = 500;

interface BackendEngine {
  id?: string;
  status?: string;
  version?: string;
  path?: string;
  modelPath?: string;
  progress?: number;
  phase?: string;
  downloadedBytes?: number;
  totalBytes?: number;
  error?: string;
}

interface EnginesResponse {
  engines?: BackendEngine[];
}

function abortError(message: string): DOMException {
  return new DOMException(message, 'AbortError');
}

function mapStatus(status: string | undefined): EngineStatus {
  switch (status) {
    case 'installed':
    case 'missing':
    case 'downloading':
    case 'installing':
    case 'checking':
    case 'error':
      return status;
    default:
      return 'unknown';
  }
}

function mapEngine(id: EngineId, entry: BackendEngine | undefined): EngineInfo {
  if (!entry) return { id, status: 'unknown' };
  const info: EngineInfo = { id, status: mapStatus(entry.status) };
  if (typeof entry.version === 'string') info.version = entry.version;
  if (typeof entry.path === 'string') info.path = entry.path;
  if (typeof entry.modelPath === 'string') info.modelPath = entry.modelPath;
  if (typeof entry.progress === 'number') info.progress = entry.progress;
  if (typeof entry.phase === 'string') info.phase = entry.phase;
  if (typeof entry.downloadedBytes === 'number') info.downloadedBytes = entry.downloadedBytes;
  if (typeof entry.totalBytes === 'number') info.totalBytes = entry.totalBytes;
  if (typeof entry.error === 'string') info.error = entry.error;
  return info;
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(abortError('Install cancelled'));
      return;
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortError('Install cancelled'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

export class HttpEngineService implements EngineService {
  private readonly controllers = new Map<EngineId, AbortController>();

  private async fetchEngines(signal?: AbortSignal): Promise<EngineInfo[]> {
    const response = await apiFetch('/engines', { signal });
    if (!response.ok) throw new Error(`Engine detection failed (${response.status})`);
    const data = (await response.json()) as EnginesResponse;
    const entries = Array.isArray(data.engines) ? data.engines : [];
    return (['ffmpeg', 'whisper'] as EngineId[]).map((id) =>
      mapEngine(id, entries.find((entry) => entry.id === id)),
    );
  }

  async detect(id: EngineId, signal?: AbortSignal): Promise<EngineInfo> {
    if (signal?.aborted) throw abortError('Detection cancelled');
    try {
      const engines = await this.fetchEngines(signal);
      return engines.find((engine) => engine.id === id) ?? { id, status: 'unknown' };
    } catch (error) {
      if (signal?.aborted) throw abortError('Detection cancelled');
      if (error instanceof DOMException && error.name === 'AbortError') throw error;
      return {
        id,
        status: 'error',
        error: error instanceof Error ? error.message : 'Engine detection failed',
      };
    }
  }

  private async pollInstall(
    id: EngineId,
    onProgress: (percent: number) => void,
    signal: AbortSignal,
  ): Promise<EngineInfo> {
    for (;;) {
      await sleep(POLL_MS, signal);
      const engines = await this.fetchEngines(signal);
      const info = engines.find((engine) => engine.id === id) ?? { id, status: 'unknown' as const };
      if (typeof info.progress === 'number') onProgress(info.progress);
      if (info.status === 'installed') {
        onProgress(100);
        return { ...info, progress: 100 };
      }
      if (info.status === 'error') {
        throw new Error(info.error ?? `${id} install failed`);
      }
      if (info.status === 'missing' || info.status === 'unknown') {
        throw new Error(`${id} install stopped unexpectedly. Wait a moment and try again.`);
      }
    }
  }

  async watch(
    id: EngineId,
    onProgress: (percent: number) => void,
    signal?: AbortSignal,
  ): Promise<EngineInfo> {
    if (signal?.aborted) throw abortError('Install cancelled');
    const controller = new AbortController();
    this.controllers.set(id, controller);
    const onAbort = () => controller.abort();
    signal?.addEventListener('abort', onAbort, { once: true });
    const cleanup = () => {
      signal?.removeEventListener('abort', onAbort);
      if (this.controllers.get(id) === controller) this.controllers.delete(id);
    };
    try {
      const info = await this.pollInstall(id, onProgress, controller.signal);
      cleanup();
      return info;
    } catch (error) {
      cleanup();
      if (controller.signal.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
        throw abortError('Install cancelled');
      }
      throw error;
    }
  }

  async install(
    id: EngineId,
    onProgress: (percent: number) => void,
    signal?: AbortSignal,
  ): Promise<EngineInfo> {
    if (signal?.aborted) throw abortError('Install cancelled');

    const existing = this.controllers.get(id);
    if (existing) {
      existing.abort();
      this.controllers.delete(id);
    }
    const controller = new AbortController();
    this.controllers.set(id, controller);

    const onAbort = () => controller.abort();
    signal?.addEventListener('abort', onAbort, { once: true });

    const cleanup = () => {
      signal?.removeEventListener('abort', onAbort);
      if (this.controllers.get(id) === controller) this.controllers.delete(id);
    };

    try {
      const start = await apiFetch(`/engines/${id}/install`, { method: 'POST', signal: controller.signal });
      if (!start.ok) throw new Error(`${id} install failed (${start.status})`);
      const started = mapEngine(id, (await start.json()) as BackendEngine);
      if (started.status === 'error') {
        throw new Error(started.error ?? `${id} install failed`);
      }
      if (started.status === 'missing' || started.status === 'unknown') {
        throw new Error(
          `${id} install did not start. Wait for the previous cancel to finish and try again.`,
        );
      }
      onProgress(started.progress ?? 0);
      const info = await this.pollInstall(id, onProgress, controller.signal);
      cleanup();
      return info;
    } catch (error) {
      const isCurrent = this.controllers.get(id) === controller;
      cleanup();
      if (controller.signal.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
        if (isCurrent) {
          void apiFetch(`/engines/${id}/install/cancel`, { method: 'POST' }).catch(() => {});
        }
        throw abortError('Install cancelled');
      }
      throw error;
    }
  }

  cancel(id: EngineId): void {
    const controller = this.controllers.get(id);
    if (controller) {
      controller.abort();
      this.controllers.delete(id);
      void apiFetch(`/engines/${id}/install/cancel`, { method: 'POST' }).catch(() => {});
      return;
    }
    void apiFetch(`/engines/${id}/install/cancel`, { method: 'POST' }).catch(() => {});
  }
}
