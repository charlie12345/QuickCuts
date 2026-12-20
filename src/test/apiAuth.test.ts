import { afterEach, describe, expect, it, vi } from 'vitest';

afterEach(() => {
  window.history.replaceState({}, '', '/');
  window.sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.resetModules();
});

function mockFetch() {
  const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('remote access token forwarding', () => {
  it('continues to accept and scrub a legacy query token', async () => {
    window.history.replaceState({}, '', '/?foo=1&token=secret-token&bar=2#section');
    const fetchMock = mockFetch();
    vi.resetModules();
    const api = await import('../services/api');
    expect(window.location.search).toBe('?foo=1&bar=2');
    expect(window.location.hash).toBe('#section');
    expect(window.sessionStorage.getItem('quickcuts.authToken')).toBe('secret-token');
    await api.apiFetch('/jobs');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/jobs',
      expect.objectContaining({
        headers: expect.any(Headers),
      }),
    );
    const headers = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].headers as Headers;
    expect(headers.get('Authorization')).toBe('Bearer secret-token');
    expect(api.withAuthToken('/api/jobs/j/shorts/s/file')).toBe(
      '/api/jobs/j/shorts/s/file?token=secret-token',
    );
  });

  it('bootstraps from the URL fragment and scrubs it while preserving other state', async () => {
    window.history.replaceState({}, '', '/?foo=1#token=frag-token&view=grid');
    const fetchMock = mockFetch();
    vi.resetModules();
    const api = await import('../services/api');
    expect(window.location.search).toBe('?foo=1');
    expect(window.location.hash).toBe('#view=grid');
    expect(window.location.href).not.toContain('frag-token');
    expect(window.sessionStorage.getItem('quickcuts.authToken')).toBe('frag-token');
    expect(api.getAuthToken()).toBe('frag-token');
    await api.apiFetch('/api/jobs');
    const headers = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].headers as Headers;
    expect(headers.get('Authorization')).toBe('Bearer frag-token');
  });

  it('uses a session-stored token when the URL has none', async () => {
    window.sessionStorage.setItem('quickcuts.authToken', 'stored-token');
    const fetchMock = mockFetch();
    vi.resetModules();
    const api = await import('../services/api');
    expect(api.getAuthToken()).toBe('stored-token');
    await api.apiFetch('/api/jobs');
    const headers = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].headers as Headers;
    expect(headers.get('Authorization')).toBe('Bearer stored-token');
  });

  it('only forwards bearer and query tokens to trusted API origins and paths', async () => {
    window.history.replaceState({}, '', '/#token=secret-token');
    const fetchMock = mockFetch();
    vi.resetModules();
    const api = await import('../services/api');

    expect(api.withAuthToken('/api/jobs/j/shorts/s/file')).toBe(
      '/api/jobs/j/shorts/s/file?token=secret-token',
    );
    expect(api.withAuthToken(`${window.location.origin}/api/jobs?x=1`)).toBe(
      `${window.location.origin}/api/jobs?x=1&token=secret-token`,
    );
    expect(api.withAuthToken('/licenses/index.html')).toBe('/licenses/index.html');
    expect(api.withAuthToken('/licenses/quickcuts-source.tar.gz')).toBe(
      '/licenses/quickcuts-source.tar.gz',
    );
    expect(api.withAuthToken('https://evil.example/api/jobs')).toBe('https://evil.example/api/jobs');
    expect(api.withAuthToken('/other/path')).toBe('/other/path');

    await api.apiFetch('https://evil.example/api/jobs');
    expect(fetchMock).toHaveBeenLastCalledWith('https://evil.example/api/jobs', undefined);
    await api.apiFetch('/api/jobs');
    const headers = (fetchMock.mock.calls.at(-1) as unknown as [string, RequestInit])[1].headers as Headers;
    expect(headers.get('Authorization')).toBe('Bearer secret-token');
  });
});
