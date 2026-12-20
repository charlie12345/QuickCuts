import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ProcessingScreen } from '../components/ProcessingScreen';
import { buildDemoShorts } from '../data/demoShorts';
import { readVideoDuration } from '../lib/video';
import type { ClipService } from '../services/clipService';
import { MockEngineService } from '../services/engineService';
import App from '../App';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 120) }));

const settings = { styleId: 'bold-pop' as const, lengthSec: 60 as const, countMode: 'auto' as const, customCount: 6, smartFraming: true };

describe('ProcessingScreen', () => {
  it('shows stages, progress, and cancel', async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    render(<ProcessingScreen sourceName="podcast-ep-142.mp4" settings={settings} count={6} progress={{ percent: 64, stageIndex: 2, foundCount: 6, etaSec: 12 }} onCancel={onCancel} />);
    expect(screen.getByText(/Finding your best moments/)).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '64');
    expect(screen.getByText('Cut & caption')).toBeInTheDocument();
    expect(screen.getByText(/6 shorts/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /cancel/i }));
    expect(onCancel).toHaveBeenCalled();
  });
});

describe('App processing flow', () => {
  it('installs whisper for a real file and reaches the results step', async () => {
    const user = userEvent.setup();
    vi.mocked(readVideoDuration).mockResolvedValue(120);
    const clipService: ClipService = {
      process: vi.fn(async (request) =>
        buildDemoShorts(request.count, request.settings.lengthSec, request.settings.styleId),
      ),
    };
    render(
      <App
        engineService={new MockEngineService({ downloadMs: 10, installMs: 1 })}
        clipService={clipService}
        backendStatus={{ reachable: true }}
      />,
    );
    const file = new File(['video'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    await waitFor(() => expect(screen.getByText('clip.mp4')).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    await user.click(await screen.findByRole('button', { name: /install whisper/i }));
    expect(await screen.findByText('Engines ready', {}, { timeout: 6000 })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByText('Your shorts are ready.', {}, { timeout: 12000 })).toBeInTheDocument();
  }, 20000);
});
