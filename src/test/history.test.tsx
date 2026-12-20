import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import type { ClipService } from '../services/clipService';
import type { EngineService } from '../services/engineService';
import type { PastJob } from '../types';

const pastJob: PastJob = {
  id: 'job-past',
  sourceName: 'last-interview.mp4',
  createdAt: '2026-12-15T20:00:00Z',
  settings: {
    styleId: 'karaoke',
    lengthSec: 30,
    countMode: 'auto',
    customCount: 3,
    smartFraming: true,
  },
  shorts: [
    {
      id: 'short-1',
      title: 'Saved clip',
      hookScore: 91,
      durationSec: 30,
      startAtSec: 0,
      captionLines: [{ text: 'Saved caption', startSec: 0, endSec: 2 }],
      gradient: 'linear-gradient(160deg, #000 0%, #fff 100%)',
      fileName: 'saved-clip.mp4',
      videoUrl: '/api/jobs/job-past/shorts/short-1/file',
      source: 'real',
      jobId: 'job-past',
    },
  ],
};

const installedEngines: EngineService = {
  detect: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
  install: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
  cancel: vi.fn(),
};

beforeEach(() => {
  localStorage.clear();
});

describe('Past jobs history', () => {
  it('shows recent clips on load and opens a past job in results', async () => {
    const clipService: ClipService = {
      process: vi.fn(async () => []),
      listJobs: vi.fn(async () => [pastJob]),
      deleteJob: vi.fn(async () => {}),
    };
    const user = userEvent.setup();
    render(
      <App
        clipService={clipService}
        engineService={installedEngines}
        backendStatus={{ reachable: true }}
      />,
    );

    expect(await screen.findByRole('heading', { name: 'Recent clips' })).toBeInTheDocument();
    expect(screen.getByText('last-interview.mp4')).toBeInTheDocument();
    expect(screen.getByText(/1 clip · 30s/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Open last-interview.mp4' }));
    expect(await screen.findByText('Your shorts are ready.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Saved clip' })).toBeInTheDocument();
    expect(screen.getByText(/30s · 9:16 · Karaoke captions/)).toBeInTheDocument();
  });

  it('deletes a past job from the recent clips list', async () => {
    const deleteJob = vi.fn(async () => {});
    const clipService: ClipService = {
      process: vi.fn(async () => []),
      listJobs: vi.fn(async () => [pastJob]),
      deleteJob,
    };
    const user = userEvent.setup();
    render(
      <App
        clipService={clipService}
        engineService={installedEngines}
        backendStatus={{ reachable: true }}
      />,
    );

    await screen.findByText('last-interview.mp4');
    await user.click(screen.getByRole('button', { name: 'Delete job last-interview.mp4' }));
    await waitFor(() => expect(deleteJob).toHaveBeenCalledWith('job-past'));
    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: 'Recent clips' })).not.toBeInTheDocument(),
    );
  });
});
