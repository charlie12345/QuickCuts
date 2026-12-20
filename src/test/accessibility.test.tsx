import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import App from '../App';

beforeEach(() => localStorage.clear());

describe('App shell accessibility', () => {
  it('shows the real-backend disclosure and labelled controls', () => {
    render(<App />);
    expect(
      screen.getByText(
        'Imported videos are processed locally by the QuickCuts backend. The demo uses preview shorts.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/choose a video file/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /engines:/i })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Caption style' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Short length' })).toBeInTheDocument();
  });
});
