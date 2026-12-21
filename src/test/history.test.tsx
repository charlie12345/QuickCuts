import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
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

afterEach(() => vi.unstubAllGlobals());

describe('Jobs history', () => {
  it('previews a YouTube link and keeps the download in Jobs after leaving processing', async () => {
    const user = userEvent.setup();
    const url = 'https://youtu.be/abc123_DEF0?t=30';
    const title = 'Interview with a sound designer';
    const job = {
      id: 'from-link', sourceName: title, status: 'running',
      progress: { percent: 0, detail: { phase: 'downloading' } },
    };
    let created = false;
    const fetchMock = vi.fn(async (path: RequestInfo | URL, init?: RequestInit) => {
      if (path === '/api/cpu-runtime') return Response.json({ ready: true });
      if (path === '/api/youtube/preview') {
        return Response.json(init?.body === JSON.stringify({ url })
          ? { id: 'abc123_DEF0', title, durationSec: 2520 }
          : { id: 'abc123_DEF1', title: 'Teaser', durationSec: 15 });
      }
      if (path === '/api/jobs' && init?.method === 'POST') {
        created = true;
        return Response.json({ jobId: job.id }, { status: 202 });
      }
      if (path === '/api/jobs/from-link') return Response.json(job);
      if (path === '/api/jobs') return Response.json({ jobs: created ? [job] : [] });
      throw new Error(`Unexpected request: ${path}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<App engineService={installedEngines} backendStatus={{ reachable: true }} />);
    await user.click(screen.getByRole('textbox', { name: 'YouTube URL' }));
    await user.paste('https://youtu.be/abc123_DEF1');
    await user.keyboard('{Enter}');
    expect(await screen.findByText('Teaser')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Find my shorts' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Replace' }));
    expect(screen.getByRole('textbox', { name: 'YouTube URL' })).toHaveValue('');
    await user.click(screen.getByRole('textbox', { name: 'YouTube URL' }));
    await user.paste(`  ${url}  `);
    await user.click(screen.getByRole('button', { name: 'Preview video' }));
    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.getByText('YouTube · 42:00')).toBeInTheDocument();
    expect(screen.getByText(/Auto picked 6 shorts/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith('/api/youtube/preview', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ url }),
    }));
    expect(created).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Find my shorts' }));
    await screen.findByRole('heading', { name: 'Downloading from YouTube' }, { timeout: 3000 });
    expect(screen.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
    const form = fetchMock.mock.calls.find(([path, init]) => path === '/api/jobs' && init?.method === 'POST')?.[1]?.body as FormData;
    expect(form.get('youtubeUrl')).toBe(url);
    expect(form.has('file')).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Run in background' }));
    expect(await screen.findByText('Downloading')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: `Cancel job ${title}` })).toBeEnabled();
    expect(screen.getByRole('textbox', { name: 'YouTube URL' })).toHaveValue('');
    expect(fetchMock.mock.calls.some(([path]) => String(path).endsWith('/cancel'))).toBe(false);
  });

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
