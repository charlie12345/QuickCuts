import type { BackendStatus } from '../types';

export const API_BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? '/api';

export const BACKEND_START_COMMAND = 'cd backend && uv run uvicorn clipforge_backend.main:app --port 8000';

const AUTH_TOKEN_KEY = 'quickcuts.authToken';

function apiPathPrefix(): string {
  try {
    const raw = /^https?:\/\//i.test(API_BASE) ? new URL(API_BASE).pathname : API_BASE;
    const trimmed = raw.replace(/\/+$/, '');
    return trimmed.startsWith('/') && trimmed.length > 1 ? trimmed : '/api';
  } catch {
    return '/api';
  }
}

function trustedApiOrigins(): Set<string> {
  const origins = new Set<string>();
  try {
    if (typeof window !== 'undefined' && window.location?.origin && window.location.origin !== 'null') {
      origins.add(window.location.origin);
    }
  } catch {
    // Ignore unavailable location in restricted contexts.
  }
  try {
    if (/^https?:\/\//i.test(API_BASE)) {
      origins.add(new URL(API_BASE).origin);
    }
  } catch {
    // Ignore malformed configured base.
  }
  return origins;
}

function isTrustedApiUrl(url: string): boolean {
  try {
    const base =
      typeof window !== 'undefined' && window.location?.href
        ? window.location.href
        : 'http://localhost/';
    const parsed = new URL(url, base);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
    if (!trustedApiOrigins().has(parsed.origin)) return false;
    const prefix = apiPathPrefix();
    return parsed.pathname === prefix || parsed.pathname.startsWith(`${prefix}/`);
  } catch {
    return false;
  }
}

function scrubAuthFromAddress(): void {
  try {
    if (typeof window === 'undefined' || !window.location || !window.history?.replaceState) {
      return;
    }
    const { pathname, search, hash } = window.location;
    const searchParams = new URLSearchParams(search);
    let changed = false;
    if (searchParams.has('token')) {
      searchParams.delete('token');
      changed = true;
    }
    let nextHash = hash;
    if (hash.length > 1) {
      const hashParams = new URLSearchParams(hash.slice(1));
      if (hashParams.has('token')) {
        hashParams.delete('token');
        const remaining = hashParams.toString();
        nextHash = remaining ? `#${remaining}` : '';
        changed = true;
      }
    }
    if (!changed) return;
    const nextSearch = searchParams.toString();
    const nextUrl = `${pathname}${nextSearch ? `?${nextSearch}` : ''}${nextHash}`;
    window.history.replaceState(window.history.state, '', nextUrl);
  } catch {
    // History may be unavailable in restricted contexts.
  }
}

function readStoredToken(): string | null {
  try {
    if (typeof window === 'undefined') return null;
    const hashParams = new URLSearchParams(window.location.hash.slice(1));
    const queryParams = new URLSearchParams(window.location.search);
    const fromUrl = hashParams.get('token') || queryParams.get('token');
    scrubAuthFromAddress();
    if (fromUrl) {
      try {
        window.sessionStorage.setItem(AUTH_TOKEN_KEY, fromUrl);
      } catch {
        // Session storage may be unavailable in restricted contexts.
      }
      return fromUrl;
    }
    return window.sessionStorage.getItem(AUTH_TOKEN_KEY);
  } catch {
    return null;
  }
}

let authToken: string | null = readStoredToken();

export function getAuthToken(): string | null {
  return authToken;
}

export function withAuthToken(url: string): string {
  if (!authToken || !isTrustedApiUrl(url)) return url;
  try {
    const base =
      typeof window !== 'undefined' && window.location?.href
        ? window.location.href
        : 'http://localhost/';
    const parsed = new URL(url, base);
    parsed.searchParams.set('token', authToken);
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(url)) return parsed.toString();
    if (url.startsWith('//')) {
      return `//${parsed.host}${parsed.pathname}${parsed.search}${parsed.hash}`;
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return url;
  }
}

export function apiUrl(path: string): string {
  if (/^https?:\/\//.test(path)) return path;
  const base = API_BASE.replace(/\/$/, '');
  const suffix = path.startsWith('/') ? path : `/${path}`;
  return `${base}${suffix}`;
}

export function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  const target = apiUrl(path);
  if (!authToken || !isTrustedApiUrl(target)) return fetch(target, init);
  const headers = new Headers(init?.headers);
  headers.set('Authorization', `Bearer ${authToken}`);
  return fetch(target, { ...init, headers });
}

export async function fetchBackendStatus(): Promise<BackendStatus> {
  try {
    const response = await apiFetch('/health');
    if (!response.ok) return { reachable: false };
    const data = (await response.json()) as {
      ok?: boolean;
      version?: unknown;
      gpu?: { available?: unknown; devices?: unknown };
    };
    const gpu =
      data.gpu && typeof data.gpu === 'object'
        ? {
            available: Boolean(data.gpu.available),
            devices: Array.isArray(data.gpu.devices)
              ? data.gpu.devices.filter((device): device is string => typeof device === 'string')
              : [],
          }
        : undefined;
    return {
      reachable: true,
      version: typeof data.version === 'string' ? data.version : undefined,
      gpu,
    };
  } catch {
    return { reachable: false };
  }
}
