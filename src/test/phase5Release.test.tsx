import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TopBar } from '../components/TopBar';
import { EngineDrawer } from '../components/EngineDrawer';
import { SetupWizard, type UserSettings } from '../components/HardwareSettings';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const engines = {
  ffmpeg: { id: 'ffmpeg' as const, status: 'missing' as const },
  whisper: { id: 'whisper' as const, status: 'missing' as const },
};

const settings: UserSettings = {
  videoEncoder: 'auto',
  transcriptionBackend: 'auto',
  whisperModel: 'base.en',
  allowCpuFallback: true,
  allowTranscriptionFallback: true,
  setupCompleted: false,
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({})));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Phase 5 licensing and transparency UI', () => {
  it('shows a persistent AGPL-3.0-only licenses and source link in TopBar', () => {
    render(
      <TopBar
        engineSummary={{ ready: true, label: 'Engines ready', tone: 'lime', missing: [] }}
        onOpenEngines={() => {}}
      />,
    );
    const link = screen.getByRole('link', { name: /AGPL-3.0-only licenses and corresponding source/i });
    expect(link).toHaveTextContent(/AGPL-3.0-only/);
    expect(link).toHaveTextContent(/Licenses & Source/);
    expect(link).toHaveAttribute('href', '/licenses/index.html');
    expect(link).toHaveAttribute('target', '_blank');
  });

  it('states AGPL-3.0-only and uses token-free license links', async () => {
    sessionStorage.setItem('quickcuts.authToken', 'secret-token');
    vi.resetModules();
    const { LicenseNotice: FreshNotice } = await import('../components/CpuRuntimePanel');
    render(<FreshNotice />);
    expect(screen.getByText(/AGPL-3.0-only/)).toBeInTheDocument();
    expect(screen.getByText(/optional opt-in/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /license information/i })).toHaveAttribute(
      'href',
      '/licenses/index.html',
    );
    expect(screen.getByRole('link', { name: /matching quickcuts source download/i })).toHaveAttribute(
      'href',
      '/licenses/quickcuts-source.tar.gz',
    );
    expect(screen.queryByText(/token=/)).not.toBeInTheDocument();
  });

  it('shows individual sizes, providers, and licenses in SetupWizard', async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/cpu-runtime') {
        return jsonResponse({ status: 'missing', ready: false, message: 'CPU runtime missing.' });
      }
      if (url === '/api/engines/yunet') {
        return jsonResponse({ status: 'missing', sizeBytes: 232589, provider: 'OpenCV Zoo', license: 'MIT' });
      }
      if (url === '/api/hardware') return jsonResponse({ gpus: [], encoders: [] });
      if (url === '/api/transcription/status') return jsonResponse({ backends: [] });
      if (url === '/api/gpu-setup') return jsonResponse({ status: 'unsupported', gpu: { detected: false } });
      return jsonResponse({});
    });
    render(<SetupWizard settings={settings} onChange={() => {}} onComplete={() => {}} />);
    expect((await screen.findAllByText(/~350 MB download \(~900 MB disk\)/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/faster-whisper MIT, OpenCV Apache-2.0/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/~61\.5 MB \(64\.5 MB decimal \/ 61\.5 MiB\)/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/FFmpeg-Builds · GPL-3\.0-or-later/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/~145 MB for base\.en · Hugging Face \(SYSTRAN \/ OpenAI Whisper\) · MIT/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/~227 KB \(233 KB\) · OpenCV Zoo · MIT/).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /install yunet \(optional\)/i })).toBeInTheDocument();
  });

  it('shows engine download details and opt-in YuNet controls in EngineDrawer', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    let yunetStatus = 'missing';
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/cpu-runtime') {
        return jsonResponse({ status: 'missing', ready: false, message: 'CPU runtime missing.' });
      }
      if (url === '/api/engines/yunet') {
        return jsonResponse({ status: yunetStatus, sizeBytes: 232589, provider: 'OpenCV Zoo', license: 'MIT', progress: 10 });
      }
      if (url === '/api/engines/yunet/install' && init?.method === 'POST') {
        yunetStatus = 'downloading';
        return jsonResponse({ status: 'downloading', progress: 10 });
      }
      if (url === '/api/engines/yunet/cancel' && init?.method === 'POST') {
        yunetStatus = 'cancelled';
        return jsonResponse({ status: 'cancelled' });
      }
      return jsonResponse({});
    });
    render(
      <EngineDrawer
        open
        engines={engines}
        userSettings={settings}
        onClose={() => {}}
        onDetect={() => {}}
        onInstall={() => {}}
        onCancel={() => {}}
        onInstallAll={() => {}}
      />,
    );
    expect(await screen.findByText(/~350 MB download \(~900 MB disk\)/)).toBeInTheDocument();
    expect(screen.getByText(/~61\.5 MB \(64\.5 MB decimal \/ 61\.5 MiB\)/)).toBeInTheDocument();
    expect(screen.getByText(/~145 MB for base\.en · Hugging Face/)).toBeInTheDocument();
    expect(screen.getByText(/OpenCV Zoo · MIT · SHA-256 verified/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /install yunet \(optional\)/i }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/engines/yunet/install', expect.objectContaining({ method: 'POST' })));
    expect(await screen.findByRole('button', { name: /cancel yunet install/i })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /cancel yunet install/i }));
    expect(await screen.findByRole('button', { name: /retry yunet install/i })).toBeInTheDocument();
  });

  it('shows ROCm provider and licenses in GPU setup panel', async () => {
    const { GpuSetupPanel } = await import('../components/HardwareSettings');
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async () =>
      jsonResponse({
        status: 'missing',
        ready: false,
        gpu: { detected: true, count: 1, names: ['AMD GPU'] },
        runtime: { present: false, ok: false, downloadBytes: 5_200_000_000, diskBytes: 16_000_000_000 },
        model: { name: 'base.en', present: false, downloadBytes: 145_261_783 },
        requirements: { downloadBytes: 5_345_261_783, diskBytes: 16_145_261_783, enoughDisk: true },
        canInstall: true,
      }),
    );
    render(<GpuSetupPanel whisperModel="base.en" />);
    expect(await screen.findByText(/PyTorch ROCm \(BSD-3-Clause\)/)).toBeInTheDocument();
    expect(screen.getByText(/OpenAI Whisper \(MIT\)/)).toBeInTheDocument();
  });
});
