import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ShortQueue } from '../components/ShortQueue';
import { buildDemoShorts } from '../data/demoShorts';
import { ResultsScreen } from '../components/ResultsScreen';

const shorts = buildDemoShorts(3, 60, 'bold-pop');
const settings = { styleId: 'bold-pop' as const, lengthSec: 60 as const, countMode: 'auto' as const, customCount: 6, smartFraming: true };

describe('ShortQueue', () => {
  it('selects a row and triggers download and delete', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn(); const onDownload = vi.fn(); const onDelete = vi.fn();
    render(<ShortQueue shorts={shorts} activeShortId={shorts[0].id} onSelect={onSelect} onDownload={onDownload} onDelete={onDelete} />);
    await user.click(screen.getByRole('button', { name: /Play The one habit/ }));
    expect(onSelect).toHaveBeenCalledWith(shorts[1].id);
    await user.click(screen.getAllByRole('button', { name: /Download The one habit/ })[0]);
    expect(onDownload).toHaveBeenCalledWith(shorts[1]);
    await user.click(screen.getAllByRole('button', { name: /Delete The one habit/ })[0]);
    expect(onDelete).toHaveBeenCalledWith(shorts[1]);
  });
});

describe('ResultsScreen empty state', () => {
  it('offers new clip and undo when no shorts remain', async () => {
    const user = userEvent.setup();
    const onNewClip = vi.fn(); const onUndoDelete = vi.fn();
    render(<ResultsScreen sourceName="podcast-ep-142.mp4" settings={settings} shorts={[]} activeShortId={null} onSelect={() => {}} onDelete={() => {}} onDownload={() => {}} onNewClip={onNewClip} onUndoDelete={onUndoDelete} />);
    expect(screen.getByText(/No shorts left/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Undo/ }));
    expect(onUndoDelete).toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: /Start a new clip/ }));
    expect(onNewClip).toHaveBeenCalled();
  });
});
