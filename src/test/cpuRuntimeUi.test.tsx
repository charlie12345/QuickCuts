import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { EngineDrawer } from '../components/EngineDrawer';
import { SetupWizard, type UserSettings } from '../components/HardwareSettings';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 120) }));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const installedEngines = {
  ffmpeg: { id: 'ffmpeg' as const, status: 'installed' as const, version: 'v7.1.1' },
  whisper: { id: 'whisper' as const, status: 'installed' as const, version: 'base.en' },
};

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal('fetch', vi.fn());
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('CPU runtime in Engines', () => {
  it('shows missing, installs with progress, cancels, retries and refreshes', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    let mode: 'missing' | 'installing' | 'cancelled' | 'ready' = 'missing';
    let installAttempts = 0;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/cpu-runtime') {
        return jsonResponse({
          status: mode,
          ready: mode === 'ready',
          message: mode === 'missing' ? 'CPU runtime is missing.' : mode === 'ready' ? 'All set.' : 'Working…',
        });
      }
      if (url === '/api/cpu-runtime/install' && init?.method === 'POST') {
        installAttempts += 1;
        if (installAttempts === 1) {
          mode = 'installing';
          return jsonResponse({ status: 'installing', ready: false, message: 'Installing from PyPI…' });
        }
        mode = 'ready';
        return jsonResponse({ status: 'ready', ready: true, message: 'All set.' });
      }
      if (url === '/api/cpu-runtime/cancel' && init?.method === 'POST') {
        mode = 'cancelled';
        return jsonResponse({ status: 'cancelled', ready: false, message: 'Cancelled.' });
      }
      return jsonResponse({});
    });

    render(
      <EngineDrawer
        open
        engines={installedEngines}
        onClose={() => {}}
        onDetect={() => {}}
        onInstall={() => {}}
        onCancel={() => {}}
        onInstallAll={() => {}}
      />,
    );

    expect(await screen.findByText(/CPU runtime not installed/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /install cpu runtime/i }));
    expect(await screen.findByRole('progressbar', { name: /cpu runtime install progress/i })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /cancel cpu runtime install/i }));
    expect(await screen.findByRole('button', { name: /retry cpu runtime/i })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /retry cpu runtime/i }));
    expect(await screen.findByText(/CPU runtime ready/i)).toBeInTheDocument();
    expect(screen.getByText(/All set\./)).toBeInTheDocument();
  });

  it('shows actionable errors and license/source links', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === '/api/cpu-runtime') {
        return jsonResponse({ status: 'error', ready: false, message: 'Disk full while installing.' });
      }
      return jsonResponse({});
    });
    render(
      <EngineDrawer
        open
        engines={installedEngines}
        onClose={() => {}}
        onDetect={() => {}}
        onInstall={() => {}}
        onCancel={() => {}}
        onInstallAll={() => {}}
      />,
    );
    expect(await screen.findByText(/Disk full while installing\./)).toBeInTheDocument();
    expect(screen.getByText(/Check your internet connection and free disk space/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /license information/i })).toHaveAttribute('href', '/licenses/index.html');
    expect(screen.getByRole('link', { name: /matching quickcuts source download/i })).toHaveAttribute(
      'href',
      '/licenses/quickcuts-source.tar.gz',
    );
    expect(screen.getAllByText(/FFmpeg-Builds/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/SYSTRAN/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/OpenCV Zoo\s+YuNet/).length).toBeGreaterThan(0);
  });
});

describe('CPU runtime in first-run wizard', () => {
  it('installs runtime before Whisper, refreshes hardware status, and keeps cancel/retry', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    const calls: string[] = [];
    let runtimeReady = false;
    let ffmpegInstalled = false;
    let whisperInstalled = false;
    let hardwareCalls = 0;

    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push(`${init?.method ?? 'GET'} ${url}`);
      if (url === '/api/cpu-runtime') {
        return jsonResponse({
          status: runtimeReady ? 'ready' : 'missing',
          ready: runtimeReady,
          message: runtimeReady ? 'CPU runtime ready.' : 'CPU runtime missing.',
        });
      }
      if (url === '/api/cpu-runtime/install' && init?.method === 'POST') {
        runtimeReady = true;
        return jsonResponse({ status: 'ready', ready: true, message: 'CPU runtime ready.' });
      }
      if (url === '/api/engines') {
        return jsonResponse({
          engines: [
            { id: 'ffmpeg', status: ffmpegInstalled ? 'installed' : 'missing' },
            { id: 'whisper', status: whisperInstalled ? 'installed' : 'missing' },
          ],
        });
      }
      if (url === '/api/engines/ffmpeg/install' && init?.method === 'POST') {
        ffmpegInstalled = true;
        return jsonResponse({ id: 'ffmpeg', status: 'installed', version: 'v7' });
      }
      if (url === '/api/engines/whisper/install' && init?.method === 'POST') {
        whisperInstalled = true;
        return jsonResponse({ id: 'whisper', status: 'installed', version: 'base.en' });
      }
      if (url === '/api/hardware') {
        hardwareCalls += 1;
        return jsonResponse({ gpus: [], encoders: [] });
      }
      if (url === '/api/transcription/status') {
        return jsonResponse({ backends: [] });
      }
      if (url === '/api/settings' && init?.method === 'PUT') {
        return jsonResponse({ ...JSON.parse(String(init.body)) });
      }
      return jsonResponse({});
    });

    const settings: UserSettings = {
      videoEncoder: 'auto',
      transcriptionBackend: 'auto',
      whisperModel: 'base.en',
      allowCpuFallback: true,
      allowTranscriptionFallback: true,
      setupCompleted: false,
    };
    render(
      <SetupWizard
        settings={settings}
        onChange={() => {}}
        onComplete={() => {}}
      />,
    );

    expect(await screen.findByText(/CPU runtime not installed/i)).toBeInTheDocument();
    const before = hardwareCalls;
    await user.click(screen.getByRole('button', { name: /install recommended setup/i }));
    await waitFor(
      () => expect(screen.getAllByText('Ready').length).toBeGreaterThanOrEqual(3),
      { timeout: 4000 },
    );
    await waitFor(() => expect(hardwareCalls).toBeGreaterThan(before), { timeout: 4000 });

    const runtimeIndex = calls.findIndex((call) => call === 'POST /api/cpu-runtime/install');
    const whisperIndex = calls.findIndex((call) => call === 'POST /api/engines/whisper/install');
    expect(runtimeIndex).toBeGreaterThanOrEqual(0);
    expect(whisperIndex).toBeGreaterThan(runtimeIndex);
    expect(calls).toContain('POST /api/engines/ffmpeg/install');
  });
});

describe('App readiness requires the CPU runtime', () => {
  it('does not show Engines ready or launch a job when only the CPU runtime is missing, but keeps the demo', async () => {
    const user = userEvent.setup();
    localStorage.setItem('clipforge.engines.v1', JSON.stringify(installedEngines));
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/cpu-runtime') {
        return jsonResponse({ status: 'missing', ready: false, message: 'CPU runtime missing.' });
      }
      if (url === '/api/engines') {
        return jsonResponse({
          engines: [
            { id: 'ffmpeg', status: 'installed', version: 'v7' },
            { id: 'whisper', status: 'installed', version: 'base.en' },
          ],
        });
      }
      if (url === '/api/settings') {
        return jsonResponse({
          videoEncoder: 'auto',
          transcriptionBackend: 'auto',
          whisperModel: 'base.en',
          allowCpuFallback: true,
          allowTranscriptionFallback: true,
          setupCompleted: true,
        });
      }
      if (url === '/api/jobs' || url === '/api/jobs?') return jsonResponse({ jobs: [] });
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
      return jsonResponse({});
    });

    render(<App backendStatus={{ reachable: true }} />);
    expect(await screen.findByRole('button', { name: /Engines: Set up CPU runtime/i })).toBeInTheDocument();
    expect(screen.queryByText('Engines ready')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(await screen.findByText('podcast-ep-142.mp4')).toBeInTheDocument();

    const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    await waitFor(() => expect(screen.getByText('clip.mp4')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByRole('dialog', { name: /engines/i })).toBeInTheDocument();
    expect(await screen.findByText(/Install CPU runtime to start clipping/i)).toBeInTheDocument();
  });
});
