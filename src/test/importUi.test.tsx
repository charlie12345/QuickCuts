import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CountControl } from '../components/CountControl';
import { DropZone } from '../components/DropZone';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 120) }));

afterEach(() => vi.unstubAllGlobals());

describe('CountControl', () => {
  it('shows auto count and updates when length changes', () => {
    const { rerender } = render(<CountControl durationSec={2520} lengthSec={60} mode="auto" customCount={6} onModeChange={() => {}} onCustomCountChange={() => {}} />);
    expect(screen.getByText(/Auto picked 6 shorts/)).toBeInTheDocument();
    rerender(<CountControl durationSec={2520} lengthSec={90} mode="auto" customCount={6} onModeChange={() => {}} onCustomCountChange={() => {}} />);
    expect(screen.getByText(/Auto picked 4 shorts/)).toBeInTheDocument();
  });
  it('explains when the video is too short', () => {
    render(<CountControl durationSec={50} lengthSec={60} mode="auto" customCount={6} onModeChange={() => {}} onCustomCountChange={() => {}} />);
    expect(screen.getByText(/shorter than the selected short length/i)).toBeInTheDocument();
  });
  it('clamps custom counts at the cap', async () => {
    const onCustomCountChange = vi.fn();
    render(<CountControl durationSec={300} lengthSec={90} mode="custom" customCount={2} onModeChange={() => {}} onCustomCountChange={onCustomCountChange} />);
    expect(screen.getByRole('button', { name: /increase/i })).toBeDisabled();
  });
});

describe('DropZone', () => {
  it('accepts a dropped file and offers the demo', async () => {
    const user = userEvent.setup();
    const onSourceChange = vi.fn();
    render(<DropZone source={null} onSourceChange={onSourceChange} />);
    const file = new File(['x'], 'clip.mp4', { type: 'video/mp4' });
    fireEvent.drop(screen.getByRole('button', { name: /drop a video/i }), { dataTransfer: { files: [file] } });
    await waitFor(() => expect(onSourceChange).toHaveBeenCalledWith(expect.objectContaining({ file, durationSec: 120 })));
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(onSourceChange).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'demo' }));
  });

  it('associates YouTube rejection details with the input and clears them on edit', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ detail: 'Playlists are not supported.' }, { status: 400 })));
    const onSourceChange = vi.fn();
    render(<DropZone source={null} onSourceChange={onSourceChange} />);
    const input = screen.getByRole('textbox', { name: 'YouTube URL' });
    await user.click(input);
    await user.paste('https://www.youtube.com/playlist?list=PL123');
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent('Playlists are not supported.');
    expect(input).toHaveAccessibleDescription(/Playlists are not supported/);
    expect(input).toBeInvalid();
    expect(onSourceChange).not.toHaveBeenCalled();
    await user.clear(input);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preview video' })).toBeDisabled();
  });

  it('ignores late previews after editing the URL or selecting a local file', async () => {
    vi.stubGlobal('fetch', vi.fn(async () =>
      Response.json({ id: 'abc123_DEF0', title: 'Late preview', durationSec: 90 }),
    ));
    const onSourceChange = vi.fn();
    render(<DropZone source={null} onSourceChange={onSourceChange} />);
    const input = screen.getByRole('textbox', { name: 'YouTube URL' });
    // Change the selection before the preview promises get a chance to resolve.
    fireEvent.change(input, { target: { value: 'https://youtu.be/abc123_DEF0' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview video' }));
    expect(screen.getByRole('button', { name: /Loading preview/ })).toBeDisabled();
    fireEvent.change(input, { target: { value: 'https://youtu.be/abc123_DEF1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview video' }));
    const file = new File(['video'], 'new.mp4', { type: 'video/mp4' });
    await act(async () => {
      fireEvent.change(screen.getByLabelText(/choose a video file/i), { target: { files: [file] } });
    });
    expect(onSourceChange).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ file }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
