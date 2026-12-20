import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { readVideoDuration } from '../lib/video';
import type { ClipService } from '../services/clipService';
import type { EngineService } from '../services/engineService';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 2520) }));

beforeEach(() => { localStorage.clear(); vi.mocked(readVideoDuration).mockReset(); vi.mocked(readVideoDuration).mockResolvedValue(2520); });

describe('App import flow', () => {
  it('loads the demo video and computes auto counts', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(await screen.findByText('podcast-ep-142.mp4')).toBeInTheDocument();
    expect(screen.getByText(/Auto picked 6 shorts/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '90s' }));
    expect(screen.getByText(/Auto picked 4 shorts/)).toBeInTheDocument();
  });
  it('opens the engine drawer when starting a real file without whisper', async () => {
    const user = userEvent.setup();
    const engineService: EngineService = {
      detect: vi.fn(async (id) =>
        id === 'ffmpeg'
          ? { id, status: 'installed' as const, version: 'v7' }
          : { id, status: 'missing' as const },
      ),
      install: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      cancel: vi.fn(),
    };
    render(<App engineService={engineService} backendStatus={{ reachable: true }} />);
    const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    await waitFor(() => expect(screen.getByText('clip.mp4')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByRole('dialog', { name: /engines/i })).toBeInTheDocument();
    expect(screen.getByText(/install whisper to start clipping/i)).toBeInTheDocument();
  });

  it('shows the backend error message in the toast when processing fails', async () => {
    const user = userEvent.setup();
    const engineService: EngineService = {
      detect: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      install: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
      cancel: vi.fn(),
    };
    const clipService: ClipService = {
      process: vi.fn(async () => {
        throw new Error('This video is too short for a 30s short.');
      }),
    };
    render(
      <App
        engineService={engineService}
        clipService={clipService}
        backendStatus={{ reachable: true }}
      />,
    );
    const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    await waitFor(() => expect(screen.getByText('clip.mp4')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByText('This video is too short for a 30s short.')).toBeInTheDocument();
  });
  it('rejects an unreadable file and keeps the previous source', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    vi.mocked(readVideoDuration).mockRejectedValueOnce(new Error('unreadable'));
    const bad = new File(['not a video'], 'broken.mkv', { type: 'video/x-matroska' });
    await user.upload(screen.getByLabelText(/choose a video file/i), bad);
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/couldn't read this video/i));
    expect(screen.getByText('podcast-ep-142.mp4')).toBeInTheDocument();
  });
});
