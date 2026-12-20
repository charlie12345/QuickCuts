import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CaptionPreview } from '../components/CaptionPreview';
import { StylePicker } from '../components/StylePicker';

describe('CaptionPreview', () => {
  it('marks the active word and hides future words for word-reveal', () => {
    const { container } = render(
      <CaptionPreview styleId="word-reveal" lines={['one two three four']} currentTimeSec={0.1} durationSec={4} />,
    );
    expect(container.querySelector('.word.is-active')).toHaveTextContent('one');
    expect(container.querySelectorAll('.word.is-future')).toHaveLength(3);
  });
});

describe('StylePicker', () => {
  it('shows all ten styles and reports a selection', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<StylePicker value="bold-pop" onChange={onChange} />);
    expect(screen.getAllByRole('button')).toHaveLength(10);
    expect(screen.getByRole('button', { name: /Bold Pop/ })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: /Glitch Cut/ }));
    expect(onChange).toHaveBeenCalledWith('glitch-cut');
  });
});
