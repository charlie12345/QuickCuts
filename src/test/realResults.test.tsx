import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { TheaterPlayer } from '../components/TheaterPlayer';
import { DEMO_CLIP_URL, buildDemoShorts } from '../data/demoShorts';
import { saveShortToFolder } from '../lib/download';
import { readVideoDuration } from '../lib/video';
import type { ClipService } from '../services/clipService';
import type { EngineService } from '../services/engineService';
import type { Short } from '../types';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 120) }));
vi.mock('../lib/download', () => ({
  saveShortToFolder: vi.fn(async () => ({ location: 'Downloads', method: 'browser' as const })),
}));

const realShort: Short = {
  id: 'short-1',
  title: 'Real rendered short',
  hookScore: 90,
  durationSec: 30,
  startAtSec: 12,
  captionLines: [{ text: 'Burned in caption', startSec: 0, endSec: 5 }],
  gradient: 'linear-gradient(160deg, #000 0%, #fff 100%)',
  fileName: 'real-short.mp4',
  videoUrl: '/api/jobs/job-1/shorts/short-1/file',
  downloadUrl: '/api/jobs/job-1/shorts/short-1/download',
  captionsBaked: false,
  source: 'real',
  jobId: 'job-1',
};

const secondRealShort: Short = {
  ...realShort,
  id: 'short-2',
  title: 'Second real short',
  fileName: 'second-real-short.mp4',
  videoUrl: '/api/jobs/job-1/shorts/short-2/file',
};

function installEngines() {
  localStorage.setItem('clipforge.engines.v1', JSON.stringify({
    ffmpeg: { id: 'ffmpeg', status: 'installed', version: 'v7.1.1', path: '~/.clipforge/engines/ffmpeg/ffmpeg' },
    whisper: { id: 'whisper', status: 'installed', version: 'v1.7.4', path: '~/.clipforge/engines/whisper/whisper-cli', modelPath: '~/.clipforge/engines/whisper/models/ggml-base.en.bin' },
  }));
}

async function renderRealResults(shorts: Short[] = [realShort, secondRealShort]) {
  const clipService: ClipService = {
    process: vi.fn(async () => shorts),
  };
  const engineService: EngineService = {
    detect: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
    install: vi.fn(async (id) => ({ id, status: 'installed' as const, version: 'v1' })),
    cancel: vi.fn(),
  };
  const user = userEvent.setup();
  render(<App clipService={clipService} engineService={engineService} backendStatus={{ reachable: true }} />);
  const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' });
  await user.upload(screen.getByLabelText(/choose a video file/i), file);
  await waitFor(() => expect(screen.getByText('clip.mp4')).toBeInTheDocument());
  await user.click(screen.getByRole('button', { name: /find my shorts/i }));
  await screen.findByText('Your shorts are ready.');
  return user;
}

beforeEach(() => {
  localStorage.clear();
  installEngines();
  vi.mocked(readVideoDuration).mockReset();
  vi.mocked(readVideoDuration).mockResolvedValue(120);
  vi.mocked(saveShortToFolder).mockClear();
});

describe('TheaterPlayer real vs demo shorts', () => {
  it('plays the clean real videoUrl with an editable CSS caption overlay', () => {
    const { container } = render(
      <TheaterPlayer short={realShort} styleId="bold-pop" onDownload={() => {}} onDelete={() => {}} />,
    );
    const video = container.querySelector('video');
    expect(video).toHaveAttribute('src', realShort.videoUrl);
    expect(container.querySelector('.theater-caption-layer')).toBeInTheDocument();
  });

  it('hides the overlay for legacy real shorts whose captions are already baked in', () => {
    const legacyShort: Short = { ...realShort, captionsBaked: true };
    const { container } = render(
      <TheaterPlayer short={legacyShort} styleId="bold-pop" onDownload={() => {}} onDelete={() => {}} />,
    );
    expect(container.querySelector('.theater-caption-layer')).not.toBeInTheDocument();
  });

  it('starts playback from the play button and replays after the clip ends', async () => {
    const playSpy = vi.spyOn(HTMLMediaElement.prototype, 'play');
    const user = userEvent.setup();
    const { container } = render(
      <TheaterPlayer short={realShort} styleId="bold-pop" onDownload={() => {}} onDelete={() => {}} />,
    );
    const video = container.querySelector('video') as HTMLVideoElement;

    await user.click(screen.getByRole('button', { name: 'Play preview' }));
    await waitFor(() => expect(playSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole('button', { name: 'Pause preview' })).toBeInTheDocument();

    // Simulate the clip finishing.
    Object.defineProperty(video, 'ended', { configurable: true, value: true });
    video.currentTime = realShort.durationSec;
    video.dispatchEvent(new Event('ended'));
    expect(await screen.findByRole('button', { name: 'Play preview' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Play preview' }));
    await waitFor(() => expect(playSpy).toHaveBeenCalledTimes(2));
    expect(video.currentTime).toBe(0);
    expect(await screen.findByRole('button', { name: 'Pause preview' })).toBeInTheDocument();
    playSpy.mockRestore();
  });

  it('keeps the demo URL and caption overlay for demo shorts', () => {
    const demoShort = buildDemoShorts(1, 60, 'bold-pop')[0];
    const { container } = render(
      <TheaterPlayer short={demoShort} styleId="bold-pop" onDownload={() => {}} onDelete={() => {}} />,
    );
    const video = container.querySelector('video');
    expect(video).toHaveAttribute('src', DEMO_CLIP_URL);
    expect(container.querySelector('.theater-caption-layer')).toBeInTheDocument();
  });
});

describe('App real results actions', () => {
  it('downloads using the caption-baking downloadUrl', async () => {
    const user = await renderRealResults();
    await user.click(screen.getAllByRole('button', { name: /Download Real rendered short/ })[0]);
    await waitFor(() =>
      expect(saveShortToFolder).toHaveBeenCalledWith(realShort.fileName, realShort.downloadUrl),
    );
  });

  it('deletes a real short via the backend and Undo restores it in the queue', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    );
    const user = await renderRealResults();
    await user.click(screen.getAllByRole('button', { name: /Delete Real rendered short/ })[0]);

    await waitFor(() =>
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/jobs/job-1/shorts/short-1',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    );
    expect(screen.queryByRole('heading', { name: 'Real rendered short' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Undo/ }));
    expect(await screen.findByRole('heading', { name: 'Real rendered short' })).toBeInTheDocument();
    await waitFor(() =>
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/jobs/job-1/shorts/short-1/restore',
        expect.objectContaining({ method: 'POST' }),
      ),
    );
    fetchSpy.mockRestore();
  });

  it('keeps the job alive when deleting the last real short and restores it on Undo', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    );
    const user = await renderRealResults([realShort]);
    await user.click(screen.getAllByRole('button', { name: /Delete Real rendered short/ })[0]);

    await waitFor(() =>
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/jobs/job-1/shorts/short-1',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    );
    expect(screen.queryByRole('heading', { name: 'Real rendered short' })).not.toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalledWith(
      '/api/jobs/job-1',
      expect.objectContaining({ method: 'DELETE' }),
    );

    await user.click(screen.getAllByRole('button', { name: /Undo/ })[0]);
    expect(await screen.findByRole('heading', { name: 'Real rendered short' })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalledWith(
      '/api/jobs/job-1',
      expect.objectContaining({ method: 'DELETE' }),
    );
    fetchSpy.mockRestore();
  });

  it('keeps the job in history when starting a new clip after real results', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    );
    const user = await renderRealResults();
    await user.click(screen.getAllByRole('button', { name: /New clip/i })[0]);

    await screen.findByLabelText(/choose a video file/i);
    expect(fetchSpy).not.toHaveBeenCalledWith(
      '/api/jobs/job-1',
      expect.objectContaining({ method: 'DELETE' }),
    );
    fetchSpy.mockRestore();
  });

  it('shows the real-backend footer disclosure', () => {
    render(<App backendStatus={{ reachable: false }} />);
    expect(
      screen.getByText('Imported videos are processed locally by the QuickCuts backend. The demo uses preview shorts.'),
    ).toBeInTheDocument();
  });
});


describe('Manual caption adjustment', () => {
  it('lets the user drag/keyboard-move captions and resize the font before applying', async () => {
    const onCaptionStyleChange = vi.fn(async () => {});
    const user = userEvent.setup();
    render(
      <TheaterPlayer
        short={realShort}
        styleId="bold-pop"
        onDownload={() => {}}
        onDelete={() => {}}
        onCaptionStyleChange={onCaptionStyleChange}
      />,
    );

    await user.click(screen.getByRole('button', { name: /adjust captions/i }));
    const handle = screen.getByRole('button', { name: /move captions/i });
    expect(handle).toBeInTheDocument();
    const size = screen.getByLabelText(/caption size/i);
    fireEvent.change(size, { target: { value: '1.5' } });
    handle.focus();
    await user.keyboard('{ArrowUp}{ArrowRight}');

    await user.click(screen.getByRole('button', { name: /^apply$/i }));
    await waitFor(() =>
      expect(onCaptionStyleChange).toHaveBeenCalledWith(
        realShort,
        expect.objectContaining({ offsetX: 0.02, offsetY: -0.02, scale: 1.5 }),
      ),
    );
  });

  it('saves caption position and size through the backend without reloading the video', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      if (String(input).includes('/caption-style')) {
        return new Response(
          JSON.stringify({
            ok: true,
            short: {
              ...realShort,
              captionOffsetX: 0.1,
              captionOffsetY: -0.05,
              captionScale: 1.25,
            },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    const user = await renderRealResults();
    await user.click(screen.getByRole('button', { name: /adjust captions/i }));
    const size = screen.getByLabelText(/caption size/i);
    fireEvent.change(size, { target: { value: '1.25' } });
    await user.click(screen.getByRole('button', { name: /^apply$/i }));

    await waitFor(() =>
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/jobs/job-1/shorts/short-1/caption-style',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ offsetX: 0, offsetY: 0, scale: 1.25 }),
        }),
      ),
    );
    const video = document.querySelector('video');
    expect(video?.getAttribute('src')).toBe(realShort.videoUrl);
    const layer = document.querySelector('.caption-static-layer') as HTMLElement | null;
    await waitFor(() => expect(layer?.style.getPropertyValue('--caption-scale')).toBe('1.25'));
    fetchSpy.mockRestore();
  });
});
