import { apiFetch } from './api';

export type CpuRuntimeStatus = 'missing' | 'installing' | 'ready' | 'error' | 'cancelled';

export interface CpuRuntimeInfo {
  status: CpuRuntimeStatus;
  ready: boolean;
  message: string;
  /** True when the backend returned an explicit status/ready field. */
  confirmed?: boolean;
}

const STATUSES: CpuRuntimeStatus[] = ['missing', 'installing', 'ready', 'error', 'cancelled'];

const DEFAULT_MESSAGES: Record<CpuRuntimeStatus, string> = {
  missing:
    'CPU runtime is not installed. It provides faster-whisper transcription and OpenCV vision.',
  installing: 'Installing CPU runtime…',
  ready: 'CPU runtime is ready.',
  error:
    'CPU runtime install failed. Check your internet connection and free disk space, then retry.',
  cancelled: 'CPU runtime install was cancelled.',
};

export function defaultCpuRuntimeMessage(status: CpuRuntimeStatus): string {
  return DEFAULT_MESSAGES[status];
}

export function normalizeCpuRuntime(data: unknown): CpuRuntimeInfo {
  const raw = data && typeof data === 'object' ? (data as Record<string, unknown>) : {};
  const rawStatus = typeof raw.status === 'string' ? raw.status : '';
  const hasExplicitStatus = STATUSES.includes(rawStatus as CpuRuntimeStatus);
  const hasExplicitReady = typeof raw.ready === 'boolean';
  const status: CpuRuntimeStatus = hasExplicitStatus
    ? (rawStatus as CpuRuntimeStatus)
    : raw.ready === true
      ? 'ready'
      : 'missing';
  const message =
    typeof raw.message === 'string' && raw.message.trim()
      ? raw.message
      : DEFAULT_MESSAGES[status];
  return {
    status,
    // Never claim ready unless the backend explicitly reports the ready state.
    ready: status === 'ready' && raw.ready !== false,
    message,
    confirmed: hasExplicitStatus || hasExplicitReady,
  };
}

async function readCpuRuntime(response: Response, action: string): Promise<CpuRuntimeInfo> {
  if (!response.ok) {
    let detail = '';
    try {
      const body = (await response.json()) as { detail?: unknown; message?: unknown };
      if (typeof body.detail === 'string') detail = body.detail;
      else if (typeof body.message === 'string') detail = body.message;
    } catch {
      // Ignore non-JSON error bodies.
    }
    throw new Error(detail || `Could not ${action} (${response.status}).`);
  }
  return normalizeCpuRuntime(await response.json());
}

export async function fetchCpuRuntime(signal?: AbortSignal): Promise<CpuRuntimeInfo> {
  const response = await apiFetch('/cpu-runtime', { signal });
  return readCpuRuntime(response, 'check CPU runtime');
}

export async function installCpuRuntime(): Promise<CpuRuntimeInfo> {
  const response = await apiFetch('/cpu-runtime/install', { method: 'POST' });
  return readCpuRuntime(response, 'start CPU runtime install');
}

export async function cancelCpuRuntime(): Promise<CpuRuntimeInfo> {
  const response = await apiFetch('/cpu-runtime/cancel', { method: 'POST' });
  return readCpuRuntime(response, 'cancel CPU runtime install');
}
