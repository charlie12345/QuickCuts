import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { RecentJobs } from '../components/RecentJobs';
import type { ClipService } from '../services/clipService';
import type { EngineService } from '../services/engineService';
import type { PastJob } from '../types';

const pastJob: PastJob = {
  id: 'job-past',
  status: 'done',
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

describe('Jobs history', () => {
  it('opens a completed job in results', async () => {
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

    expect(await screen.findByText('last-interview.mp4')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Jobs' })).toBeInTheDocument();
    expect(screen.getByText('Completed')).toBeInTheDocument();
    expect(screen.getByText(/1 clip · 30s/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Open last-interview.mp4' }));
    expect(await screen.findByText('Your shorts are ready.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Saved clip' })).toBeInTheDocument();
    expect(screen.getByText(/30s · 9:16 · Karaoke captions/)).toBeInTheDocument();
  });

  it('shows the empty state after deleting the last job', async () => {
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
    expect(await screen.findByText(/No jobs yet/)).toBeInTheDocument();
    expect(screen.queryByText('last-interview.mp4')).not.toBeInTheDocument();
  });

  it('tracks progress and offers cancellation but not deletion for active jobs', async () => {
    const user = userEvent.setup();
    const queued: PastJob = {
      ...pastJob, id: 'waiting', sourceName: 'waiting.mp4', status: 'queued', shorts: [],
    };
    const running: PastJob = {
      ...pastJob, status: 'running', shorts: [], progress: { percent: 42, etaSec: 18 },
    };
    const onJobAction = vi.fn(async () => {});
    render(
      <RecentJobs
        jobs={[queued, running]}
        onOpen={vi.fn()}
        onDelete={vi.fn()}
        onJobAction={onJobAction}
      />,
    );

    expect(screen.getByText('Queued')).toBeInTheDocument();
    expect(screen.getByText('Running')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: /waiting.mp4/ })).not.toHaveAttribute('aria-valuenow');
    expect(screen.getByRole('progressbar', { name: /last-interview.mp4/ })).toHaveAttribute('aria-valuenow', '42');
    expect(screen.getByText('42%')).toBeInTheDocument();
    expect(screen.getByText(/18s left/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Open|Delete|Retry/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel job waiting.mp4' }));
    expect(onJobAction).toHaveBeenCalledWith(queued, 'cancel');
    await user.click(screen.getByRole('button', { name: 'Cancel job last-interview.mp4' }));
    expect(onJobAction).toHaveBeenCalledWith(running, 'cancel');
  });

  it('shows retry failures inline and lets the user try again', async () => {
    const user = userEvent.setup();
    const failed: PastJob = {
      ...pastJob, status: 'error', error: 'Processing interrupted', shorts: [],
    };
    const cancelled: PastJob = {
      ...pastJob, id: 'stopped', sourceName: 'stopped.mp4', status: 'cancelled', shorts: [],
    };
    const onJobAction = vi.fn(async () => {}).mockRejectedValueOnce(new Error('Backend unavailable'));
    render(
      <RecentJobs
        jobs={[failed, cancelled]}
        onOpen={vi.fn()}
        onDelete={vi.fn()}
        onJobAction={onJobAction}
      />,
    );

    expect(screen.getByText('Failed')).toBeInTheDocument();
    expect(screen.getByText('Processing interrupted')).toBeInTheDocument();
    expect(screen.getByText('Cancelled')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete job stopped.mp4' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Open|Cancel/ })).not.toBeInTheDocument();
    const retry = screen.getByRole('button', { name: 'Retry job last-interview.mp4' });
    await user.click(retry);
    expect(await screen.findByRole('alert')).toHaveTextContent('Backend unavailable');
    await user.click(retry);
    expect(onJobAction).toHaveBeenLastCalledWith(failed, 'retry');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry job stopped.mp4' }));
    expect(onJobAction).toHaveBeenLastCalledWith(cancelled, 'retry');
  });
});
