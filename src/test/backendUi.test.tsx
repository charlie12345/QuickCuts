import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { EngineDrawer } from '../components/EngineDrawer';
import { ImportScreen } from '../components/ImportScreen';
import { useEngines } from '../hooks/useEngines';
import { readVideoDuration } from '../lib/video';
import { DEFAULT_SETTINGS, loadEngines } from '../lib/storage';
import type { EngineService } from '../services/engineService';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 2520) }));

const START_COMMAND = 'cd backend && uv run uvicorn clipforge_backend.main:app --port 8000';

beforeEach(() => {
  localStorage.clear();
  vi.mocked(readVideoDuration).mockReset();
  vi.mocked(readVideoDuration).mockResolvedValue(2520);
});

describe('ImportScreen smart framing', () => {
  it('renders the Smart framing toggle checked by default and toggles it off', async () => {
    const user = userEvent.setup();
    const onSmartFramingChange = vi.fn();
    render(
      <ImportScreen
        source={null}
        fileError={null}
        settings={DEFAULT_SETTINGS}
        enginesReady
        missingEngineNames={[]}
        smartFraming
        onSmartFramingChange={onSmartFramingChange}
        backendReachable
        onFile={() => {}}
        onDemo={() => {}}
        onClearSource={() => {}}
        onSettingsChange={() => {}}
        onStart={() => {}}
        onOpenEngines={() => {}}
      />,
    );

    const toggle = screen.getByRole('checkbox', { name: 'Smart framing' });
    expect(toggle).toBeChecked();
    expect(screen.getByText('Follow the active speaker and switch when someone else talks.')).toBeInTheDocument();

    await user.click(toggle);
    expect(onSmartFramingChange).toHaveBeenCalledWith(false);
  });
});

describe('App backend status', () => {
  it('shows the start-command banner when the backend is unreachable and still runs the demo flow', async () => {
    const user = userEvent.setup();
    render(<App backendStatus={{ reachable: false }} />);

    expect(screen.getByText(START_COMMAND)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(await screen.findByText('podcast-ep-142.mp4')).toBeInTheDocument();
    expect(screen.queryByText(/isn't installed yet/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByText('Your shorts are ready.', {}, { timeout: 12000 })).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: /engines/i })).not.toBeInTheDocument();
  }, 20000);

  it('reports engines unavailable and does not simulate installs while the backend is unreachable', async () => {
    const user = userEvent.setup();
    render(<App backendStatus={{ reachable: false }} />);

    await user.click(screen.getByRole('button', { name: /engines:/i }));
    await user.click(screen.getByRole('button', { name: /re-check ffmpeg/i }));
    await waitFor(() => expect(loadEngines()?.ffmpeg.status).toBe('missing'));
    await user.click(screen.getByRole('button', { name: /install ffmpeg/i }));
    await waitFor(() => expect(screen.getAllByText('QuickCuts backend is unreachable.').length).toBeGreaterThan(0));
    expect(loadEngines()?.ffmpeg.status).not.toBe('installed');

    await user.click(screen.getByRole('button', { name: /install whisper/i }));
    await waitFor(() => expect(screen.getAllByText('QuickCuts backend is unreachable.').length).toBeGreaterThan(0));
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(loadEngines()?.whisper.status).not.toBe('installed');
  });

  it('re-detects engines when the backend transitions back to reachable', async () => {
    const engineService: EngineService = {
      detect: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      install: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      cancel: vi.fn(),
    };
    const { rerender } = render(
      <App engineService={engineService} backendStatus={{ reachable: false }} />,
    );
    expect(engineService.detect).not.toHaveBeenCalled();
    rerender(<App engineService={engineService} backendStatus={{ reachable: true }} />);
    await waitFor(() => expect(engineService.detect).toHaveBeenCalledTimes(2));
    rerender(<App engineService={engineService} backendStatus={{ reachable: false }} />);
    rerender(<App engineService={engineService} backendStatus={{ reachable: true }} />);
    await waitFor(() => expect(engineService.detect).toHaveBeenCalledTimes(4));
  });

  it('shows the backend toast when starting a real file while unreachable', async () => {
    const user = userEvent.setup();
    render(<App backendStatus={{ reachable: false }} />);

    const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    await waitFor(() => expect(screen.getByText('clip.mp4')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));

    expect(await screen.findByText('Start the QuickCuts backend to clip your video.')).toBeInTheDocument();
  });
});

describe('EngineDrawer backend status', () => {
  const engines = {
    ffmpeg: { id: 'ffmpeg' as const, status: 'installed' as const, version: 'v7.1.1', path: '/usr/bin/ffmpeg' },
    whisper: { id: 'whisper' as const, status: 'missing' as const },
  };

  const baseProps = {
    open: true,
    engines,
    onClose: () => {},
    onDetect: () => {},
    onInstall: () => {},
    onCancel: () => {},
    onInstallAll: () => {},
  };

  it('shows reachable backend status and version', () => {
    render(<EngineDrawer {...baseProps} backendStatus={{ reachable: true, version: '0.1.0' }} />);
    expect(screen.getByText(/backend connected/i)).toHaveTextContent('0.1.0');
  });

  it('shows unreachable backend status with the start command', () => {
    render(<EngineDrawer {...baseProps} backendStatus={{ reachable: false }} />);
    expect(screen.getByText(START_COMMAND)).toBeInTheDocument();
  });

  it('describes FFmpeg and Whisper installation accurately', () => {
    render(<EngineDrawer {...baseProps} backendStatus={{ reachable: true }} />);
    expect(
      screen.getByText(/QuickCuts can install a verified build into your user data folder/i),
    ).toBeInTheDocument();
  });

  it('shows a checking state while backend status is still loading', () => {
    render(<EngineDrawer {...baseProps} />);
    expect(screen.getByText(/checking backend/i)).toBeInTheDocument();
  });

  it('offers to install FFmpeg when it is missing', () => {
    render(
      <EngineDrawer
        {...baseProps}
        engines={{
          ffmpeg: { id: 'ffmpeg', status: 'missing' },
          whisper: { id: 'whisper', status: 'installed', version: 'base.en' },
        }}
      />,
    );
    expect(screen.getByRole('button', { name: /install ffmpeg/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /install all/i })).toBeEnabled();
  });
});

describe('useEngines with a fake service', () => {
  it('installs and cancels through the injected EngineService and exposes backendStatus', async () => {
    const service: EngineService = {
      detect: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      install: vi.fn(async (id, onProgress) => {
        onProgress(50);
        return { id, status: 'installed' as const, version: 'v1' };
      }),
      cancel: vi.fn(),
    };
    const backendStatus = { reachable: true, version: '0.1.0' };
    const { result } = renderHook(() => useEngines(service, backendStatus));

    expect(result.current.backendStatus).toEqual(backendStatus);

    await act(async () => {
      await result.current.install('whisper');
    });
    expect(service.install).toHaveBeenCalledWith('whisper', expect.any(Function));
    expect(result.current.engines.whisper.status).toBe('installed');

    act(() => {
      result.current.cancel('whisper');
    });
    expect(service.cancel).toHaveBeenCalledWith('whisper');
  });

  it('does not mark an engine installed when the service returns a non-installed status', async () => {
    const service: EngineService = {
      detect: vi.fn(async (id) => ({ id, status: 'missing' as const })),
      install: vi.fn(async (id) => ({ id, status: 'missing' as const, error: 'still missing' })),
      cancel: vi.fn(),
    };
    const { result } = renderHook(() => useEngines(service));
    await act(async () => {
      await result.current.install('whisper');
    });
    expect(result.current.engines.whisper.status).toBe('missing');
    expect(loadEngines()?.whisper.status).toBe('missing');
  });

  it('detect preserves backend error status and message', async () => {
    const service: EngineService = {
      detect: vi.fn(async (id) => ({ id, status: 'error' as const, error: 'boom' })),
      install: vi.fn(async (id) => ({ id, status: 'installed' as const })),
      cancel: vi.fn(),
    };
    const { result } = renderHook(() => useEngines(service));
    await act(async () => {
      await result.current.detect('whisper');
    });
    expect(result.current.engines.whisper.status).toBe('error');
    expect(result.current.engines.whisper.error).toBe('boom');
  });

  it('install all installs both missing FFmpeg and Whisper', async () => {
    localStorage.setItem('clipforge.engines.v1', JSON.stringify({
      ffmpeg: { id: 'ffmpeg', status: 'missing' },
      whisper: { id: 'whisper', status: 'missing' },
    }));
    const service: EngineService = {
      detect: vi.fn(async (id) => ({ id, status: 'missing' as const })),
      install: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      cancel: vi.fn(),
    };
    const { result } = renderHook(() => useEngines(service));
    await act(async () => {
      await result.current.installAll();
    });
    expect(service.install).toHaveBeenCalledTimes(2);
    expect(service.install).toHaveBeenCalledWith('ffmpeg', expect.any(Function));
    expect(service.install).toHaveBeenCalledWith('whisper', expect.any(Function));
  });
});
