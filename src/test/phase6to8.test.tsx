import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SetupWizard, StoragePanel, formatBytes, type UserSettings } from '../components/HardwareSettings';
import { ProcessingScreen } from '../components/ProcessingScreen';
import { DEFAULT_SETTINGS } from '../lib/storage';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn());
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Phase 6 hardware settings and wizard', () => {
  it('saves setup choices through the backend settings API', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/hardware') {
        return jsonResponse({
          gpus: [{ id: '0000:c3:00.0', name: 'AMD Radeon AI PRO R9700', render_device: '/dev/dri/renderD128', vaapi_encode: true }],
          encoders: [{ id: 'auto', label: 'Automatic', available: true }],
        });
      }
      if (url === '/api/transcription/status') {
        return jsonResponse({ backends: [{ name: 'whisper-rocm', device: 'rocm', available: true }] });
      }
      if (url === '/api/settings' && init?.method === 'PUT') {
        return jsonResponse({ ...JSON.parse(String(init.body)) });
      }
      return jsonResponse({});
    });
    const settings: UserSettings = {
      videoEncoder: 'auto', transcriptionBackend: 'auto', whisperModel: 'base.en',
      allowCpuFallback: true, allowTranscriptionFallback: true, setupCompleted: false,
    };
    const onChange = vi.fn();
    const onComplete = vi.fn();
    render(<SetupWizard settings={settings} onChange={onChange} onComplete={onComplete} />);
    expect((await screen.findAllByText(/AMD Radeon AI PRO R9700/)).length).toBeGreaterThan(0);
    await user.selectOptions(screen.getByLabelText('Whisper model'), 'small.en');
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ whisperModel: 'small.en' }));
    await user.click(screen.getByRole('button', { name: /save and continue/i }));
    await waitFor(() => expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({ setupCompleted: true })));
    expect(fetchMock).toHaveBeenCalledWith('/api/settings', expect.objectContaining({ method: 'PUT' }));
  });

  it('shows actual transcription and encoder activity during processing', () => {
    render(
      <ProcessingScreen
        sourceName="clip.mp4"
        settings={DEFAULT_SETTINGS}
        count={2}
        progress={{
          percent: 50, stageIndex: 2, foundCount: 1, etaSec: 10,
          detail: {
            transcriptionBackend: 'whisper-rocm', transcriptionDevice: 'gpu',
            encoder: 'h264_vaapi', encoderDevice: '/dev/dri/renderD128',
          },
        }}
        onCancel={() => {}}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('whisper-rocm (gpu)');
    expect(screen.getByRole('status')).toHaveTextContent('h264_vaapi (/dev/dri/renderD128)');
  });
});

describe('Phase 8 storage UI', () => {
  it('formats bytes and shows real storage breakdown with cleanup', async () => {
    expect(formatBytes(1536)).toBe('1.5 KB');
    const user = userEvent.setup();
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/storage') {
        return jsonResponse({
          totalBytes: 3_000_000,
          breakdown: { jobs: 1_000_000, models: 2_000_000, engines: 0, runtimes: 0 },
          jobs: [{ id: 'j1', sourceName: 'talk.mp4', bytes: 1_000_000, shortCount: 2 }],
          disk: { freeBytes: 5_000_000_000, totalBytes: 10_000_000_000 },
        });
      }
      if (url === '/api/storage/cleanup' && init?.method === 'POST') {
        return jsonResponse({ removedFiles: 2, removedBytes: 2048 });
      }
      return jsonResponse({});
    });
    render(<StoragePanel />);
    expect(await screen.findByText(/Jobs & clips:/)).toHaveTextContent('976.6 KB');
    expect(screen.getByText(/talk.mp4/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /clean regenerable caches/i }));
    expect(await screen.findByText(/Removed 2 cache files/)).toBeInTheDocument();
  });
});
