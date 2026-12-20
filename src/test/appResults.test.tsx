import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('clipforge.engines.v1', JSON.stringify({
    ffmpeg: { id: 'ffmpeg', status: 'installed', version: 'v7.1.1', path: '~/.clipforge/engines/ffmpeg/ffmpeg' },
    whisper: { id: 'whisper', status: 'installed', version: 'v1.7.4', path: '~/.clipforge/engines/whisper/whisper-cli', modelPath: '~/.clipforge/engines/whisper/models/ggml-base.en.bin' },
  }));
});

describe('App results flow', () => {
  it('reaches results, deletes the active short, and undoes', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByText('Your shorts are ready.', {}, { timeout: 12000 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Starting is messy' })).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: /Delete Starting is messy/ })[0]);
    expect(screen.queryByRole('heading', { name: 'Starting is messy' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'The one habit' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Undo/ }));
    expect(await screen.findByRole('heading', { name: 'Starting is messy' })).toBeInTheDocument();
  }, 20000);

  it('downloads via the browser fallback and shows a toast', async () => {
    const user = userEvent.setup();
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    await screen.findByText('Your shorts are ready.', {}, { timeout: 12000 });
    await user.click(screen.getAllByRole('button', { name: /Download Starting is messy/ })[0]);
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(/Downloads/));
    expect(clickSpy).toHaveBeenCalled();
  }, 20000);
});
