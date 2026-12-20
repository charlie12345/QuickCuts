import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CountControl } from '../components/CountControl';
import { DropZone } from '../components/DropZone';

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
    const onFile = vi.fn();
    const onDemo = vi.fn();
    render(<DropZone source={null} error={null} onFile={onFile} onDemo={onDemo} onClear={() => {}} />);
    const file = new File(['x'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    expect(onFile).toHaveBeenCalledWith(file);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(onDemo).toHaveBeenCalled();
  });
});
