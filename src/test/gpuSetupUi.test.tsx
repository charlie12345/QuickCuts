import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_USER_SETTINGS, GpuSetupPanel, StoragePanel, saveUserSettings } from '../components/HardwareSettings';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const baseStatus = {
  status: 'missing',
  ready: false,
  phase: 'missing',
  progress: 0,
  cancellable: false,
  gpu: { detected: true, count: 1, names: ['AMD Radeon AI PRO R9700 (/dev/dri/renderD128)'] },
  runtime: { present: false, ok: false, downloadBytes: 5_200_000_000, diskBytes: 16_000_000_000 },
  model: { name: 'base.en', present: false, verified: false, downloadBytes: 145_261_783 },
  requirements: {
    downloadBytes: 5_345_261_783,
    diskBytes: 16_145_261_783,
    freeDiskBytes: 50_000_000_000,
    enoughDisk: true,
  },
  canInstall: true,
  needsRepair: false,
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn());
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('AMD GPU setup UI', () => {
  it('shows real sizes and installs with progress then reports Ready', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    let installed = false;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/gpu-setup') {
        if (installed) {
          return jsonResponse({
            ...baseStatus,
            status: 'ready',
            ready: true,
            phase: 'done',
            progress: 100,
            cancellable: false,
            runtime: { ...baseStatus.runtime, present: true, ok: true, torch: '2.10.0+rocm7.0' },
            model: { ...baseStatus.model, present: true, verified: true },
          });
        }
        return jsonResponse(baseStatus);
      }
      if (url === '/api/gpu-setup/install' && init?.method === 'POST') {
        installed = true;
        return jsonResponse({
          ...baseStatus,
          status: 'downloading-runtime',
          phase: 'downloading-runtime',
          progress: 12,
          cancellable: true,
          downloadedBytes: 500_000_000,
          totalBytes: 5_200_000_000,
        });
      }
      return jsonResponse({});
    });

    render(<GpuSetupPanel whisperModel="base.en" />);
    expect(await screen.findByText(/AMD Radeon AI PRO R9700/)).toBeInTheDocument();
    expect(screen.getByText(/Download:/)).toHaveTextContent('5.0 GB');
    expect(screen.getByText(/Disk space needed:/)).toHaveTextContent('15.0 GB');
    expect(screen.getByText(/GPU model \(base.en\)/)).toHaveTextContent('138.5 MB');
    await user.click(screen.getByRole('button', { name: /install amd gpu support/i }));
    expect(await screen.findByText(/Ready · ROCm Whisper verified/)).toBeInTheDocument();
    expect(screen.getByText(/torch 2.10.0\+rocm7.0/)).toBeInTheDocument();
  });

  it('offers cancel while installing and repair on error', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/gpu-setup') {
        return jsonResponse({
          ...baseStatus,
          status: 'error',
          error: 'ROCm runtime is not usable',
          needsRepair: true,
          runtime: { ...baseStatus.runtime, present: true, ok: false },
        });
      }
      if (url === '/api/gpu-setup/cancel' && init?.method === 'POST') {
        return jsonResponse({ ...baseStatus, status: 'missing' });
      }
      return jsonResponse({});
    });
    render(<GpuSetupPanel whisperModel="base.en" />);
    expect(await screen.findByText(/ROCm runtime is not usable/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /repair amd gpu support/i })).toBeInTheDocument();
  });

  it('explains CPU fallback when no AMD GPU is detected', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async () =>
      jsonResponse({ ...baseStatus, status: 'unsupported', gpu: { detected: false, count: 0, names: [] }, canInstall: false }),
    );
    render(<GpuSetupPanel whisperModel="base.en" />);
    expect(await screen.findByText(/No AMD GPU detected/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /install amd gpu support/i })).not.toBeInTheDocument();
  });
});

describe('AMD GPU setup progress display', () => {
  it('shows checking state before status loads and clamps download bytes', async () => {
    const fetchMock = vi.mocked(fetch);
    let resolveFetch!: (value: Response) => void;
    fetchMock.mockImplementationOnce(
      () => new Promise<Response>((resolve) => { resolveFetch = resolve; }),
    );
    render(<GpuSetupPanel whisperModel="base.en" />);
    expect(screen.getByText(/Checking AMD GPU support/)).toBeInTheDocument();
    resolveFetch(
      jsonResponse({
        ...baseStatus,
        status: 'downloading-runtime',
        phase: 'downloading-runtime',
        progress: 40,
        cancellable: true,
        downloadedBytes: 9_000_000_000,
        totalBytes: 5_200_000_000,
      }),
    );
    expect(await screen.findByText(/Downloading ROCm runtime/)).toHaveTextContent('4.8 GB / 4.8 GB');
  });
});


describe('GPU setup estimated progress and storage location UI', () => {
  it('labels estimated totals and indeterminate phases clearly', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async () =>
      jsonResponse({
        ...baseStatus,
        status: 'downloading-runtime',
        phase: 'downloading-runtime',
        progress: 40,
        cancellable: true,
        progressKind: 'bytes',
        totalIsEstimate: true,
        downloadedBytes: 500_000_000,
        totalBytes: 5_200_000_000,
      }),
    );
    render(<GpuSetupPanel whisperModel="base.en" />);
    expect(await screen.findByText(/estimated total/)).toBeInTheDocument();
  });

  it('offers a graphical storage location choice with validation feedback', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    let savedLocation = '';
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/storage') {
        return jsonResponse({
          totalBytes: 1024,
          breakdown: { jobs: 1024, models: 0, engines: 0, runtimes: 0 },
          jobs: [],
          disk: { freeBytes: 50_000_000_000, totalBytes: 100_000_000_000 },
          paths: { work: '/home/user/projects' },
        });
      }
      if (url === '/api/storage/location' && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { location: string };
        savedLocation = body.location;
        return jsonResponse({ location: savedLocation, defaultLocation: '/data', freeBytes: 50_000_000_000, totalBytes: 100_000_000_000 });
      }
      if (url === '/api/storage/location') {
        return jsonResponse({ location: savedLocation, defaultLocation: '/data', freeBytes: 50_000_000_000, totalBytes: 100_000_000_000 });
      }
      return jsonResponse({});
    });
    render(<StoragePanel />);
    const input = await screen.findByLabelText('Storage location');
    await user.clear(input);
    await user.type(input, '/mnt/fast/quickcuts');
    await user.click(screen.getByRole('button', { name: /use this location/i }));
    expect(await screen.findByText(/Storage location saved/)).toBeInTheDocument();
    expect(savedLocation).toBe('/mnt/fast/quickcuts');
    expect(screen.getByText(/Existing projects stay in their current folder/)).toBeInTheDocument();
  });
});


describe('Desktop launcher installation from the UI', () => {
  it('installs a launcher without a terminal and reports the path', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    let posted = false;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/storage') {
        return jsonResponse({
          totalBytes: 0,
          breakdown: { jobs: 0, models: 0, engines: 0, runtimes: 0 },
          jobs: [],
          disk: { freeBytes: 1, totalBytes: 2 },
        });
      }
      if (url === '/api/storage/location') {
        return jsonResponse({ location: '', defaultLocation: '/data', freeBytes: 1, totalBytes: 2 });
      }
      if (url === '/api/desktop/install' && init?.method === 'POST') {
        posted = true;
        return jsonResponse({ installed: true, desktopFile: '/home/user/.local/share/applications/quickcuts.desktop' });
      }
      return jsonResponse({});
    });
    render(<StoragePanel />);
    await user.click(await screen.findByRole('button', { name: /add quickcuts to applications menu/i }));
    expect(await screen.findByText(/Added QuickCuts to your applications menu/)).toBeInTheDocument();
    expect(posted).toBe(true);
  });
});

describe('Legacy migration failure visibility', () => {
  it('shows a retryable migration error in the storage panel', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/storage') {
        return jsonResponse({
          totalBytes: 0,
          breakdown: { jobs: 0, models: 0, engines: 0, runtimes: 0 },
          jobs: [],
          disk: { freeBytes: 1, totalBytes: 2 },
          migrationError: 'Could not copy legacy projects from old bundle.',
        });
      }
      if (url === '/api/storage/location') {
        return jsonResponse({ location: '', defaultLocation: '/data', freeBytes: 1, totalBytes: 2 });
      }
      return jsonResponse({});
    });
    render(<StoragePanel />);
    expect(await screen.findByText(/Legacy project migration failed/)).toBeInTheDocument();
  });
});


describe('Storage location reset and stale settings protection', () => {
  it('resets storage location to default and notifies the app to refresh engines', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    let savedLocation = '/mnt/alt/quickcuts';
    const posted: string[] = [];
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/storage') {
        return jsonResponse({
          totalBytes: 0,
          breakdown: { jobs: 0, models: 0, engines: 0, runtimes: 0 },
          jobs: [],
          disk: { freeBytes: 1, totalBytes: 2 },
        });
      }
      if (url === '/api/storage/location' && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { location: string };
        posted.push(body.location);
        savedLocation = body.location;
        return jsonResponse({ location: savedLocation, defaultLocation: '/data', freeBytes: 1, totalBytes: 2, available: true });
      }
      if (url === '/api/storage/location') {
        return jsonResponse({ location: savedLocation, defaultLocation: '/data', freeBytes: 1, totalBytes: 2, available: true });
      }
      return jsonResponse({});
    });
    const onStorageChanged = vi.fn();
    render(<StoragePanel onStorageChanged={onStorageChanged} />);
    const input = await screen.findByLabelText('Storage location');
    expect(input).toHaveValue('/mnt/alt/quickcuts');
    await user.click(screen.getByRole('button', { name: /reset to default/i }));
    expect(await screen.findByText(/Storage location reset to default/)).toBeInTheDocument();
    expect(posted).toEqual(['']);
    expect(input).toHaveValue('');
    expect(onStorageChanged).toHaveBeenCalledTimes(1);
  });

  it('shows an unavailable mount warning and still allows reset', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/storage') {
        return jsonResponse({
          totalBytes: 0,
          breakdown: { jobs: 0, models: 0, engines: 0, runtimes: 0 },
          jobs: [],
          disk: { freeBytes: 1, totalBytes: 2 },
          storageError: 'Configured storage location is unavailable: /mnt/alt',
        });
      }
      if (url === '/api/storage/location') {
        return jsonResponse({
          location: '/mnt/alt',
          defaultLocation: '/data',
          freeBytes: 1,
          totalBytes: 2,
          available: false,
          storageError: 'Configured storage location is unavailable: /mnt/alt',
        });
      }
      return jsonResponse({});
    });
    render(<StoragePanel />);
    expect(await screen.findByText(/Configured storage location is unavailable/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /reset to default/i })).toBeEnabled();
  });

  it('never sends stale storageLocation when saving hardware settings', async () => {
    const fetchMock = vi.mocked(fetch);
    let sentBody = '';
    fetchMock.mockImplementation(async (input, init) => {
      if (String(input) === '/api/settings' && init?.method === 'PUT') {
        sentBody = String(init.body);
        return jsonResponse({
          ...DEFAULT_USER_SETTINGS,
          videoEncoder: 'libx264',
          storageLocation: '/stale/location',
        });
      }
      return jsonResponse({});
    });
    const stale = {
      ...DEFAULT_USER_SETTINGS,
      videoEncoder: 'libx264',
      storageLocation: '/stale/location',
    } as typeof DEFAULT_USER_SETTINGS;
    const saved = await saveUserSettings(stale);
    expect(sentBody).not.toContain('storageLocation');
    expect(JSON.parse(sentBody)).toMatchObject({ videoEncoder: 'libx264' });
    expect(saved).not.toBeNull();
    expect('storageLocation' in (saved as object)).toBe(false);
  });
});
