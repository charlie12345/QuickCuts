import { apiFetch } from './api';

export type YunetStatus = 'installed' | 'missing' | 'downloading' | 'error' | 'cancelled';

export interface YunetInfo {
  id?: string;
  status: YunetStatus;
  sizeBytes?: number;
  provider?: string;
  license?: string;
  modelPath?: string;
  progress?: number;
  downloadedBytes?: number;
  totalBytes?: number;
  error?: string | null;
}

async function readYunet(response: Response, action: string): Promise<YunetInfo> {
  if (!response.ok) {
    let detail = '';
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === 'string') detail = body.detail;
    } catch {
      // Ignore non-JSON error bodies.
    }
    throw new Error(detail || `Could not ${action} (${response.status}).`);
  }
  return (await response.json()) as YunetInfo;
}

export async function fetchYunet(signal?: AbortSignal): Promise<YunetInfo> {
  const response = await apiFetch('/engines/yunet', { signal });
  return readYunet(response, 'check YuNet status');
}

export async function installYunet(): Promise<YunetInfo> {
  const response = await apiFetch('/engines/yunet/install', { method: 'POST' });
  return readYunet(response, 'start YuNet install');
}

export async function cancelYunet(): Promise<YunetInfo> {
  const response = await apiFetch('/engines/yunet/cancel', { method: 'POST' });
  return readYunet(response, 'cancel YuNet install');
}
