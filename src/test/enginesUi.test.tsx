import { act, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useEngines } from '../hooks/useEngines';
import { EngineDrawer } from '../components/EngineDrawer';
import { MockEngineService } from '../services/engineService';
import { loadEngines } from '../lib/storage';

beforeEach(() => localStorage.clear());

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

describe('useEngines', () => {
  it('starts with whisper missing and installs it', async () => {
    const { result } = renderHook(() => useEngines(new MockEngineService({ detectMs: 1, downloadMs: 10, installMs: 1 })));
    expect(result.current.summary).toMatchObject({ ready: false, label: 'Set up Whisper', tone: 'amber' });
    await act(async () => { await result.current.install('whisper'); });
    expect(result.current.engines.whisper.status).toBe('installed');
    expect(result.current.summary).toMatchObject({ ready: true, label: 'Engines ready', tone: 'lime' });
  });

  it('returns to missing and persists when an install is cancelled', async () => {
    const { result } = renderHook(() => useEngines(new MockEngineService({ downloadMs: 60, installMs: 10 })));
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.install('whisper');
    });
    await act(async () => { await sleep(20); });
    act(() => { result.current.cancel('whisper'); });
    await act(async () => { await pending; });
    expect(result.current.engines.whisper.status).toBe('missing');
    expect(loadEngines()?.whisper.status).toBe('missing');
    await act(async () => { await sleep(120); });
    expect(result.current.engines.whisper.status).toBe('missing');
  });

  it('does not persist transient checking status when another engine settles', async () => {
    const service = new MockEngineService({ detectMs: 1 });
    const { result } = renderHook(() => useEngines(service));
    await act(async () => {
      await Promise.all([result.current.detect('ffmpeg'), result.current.detect('whisper')]);
    });
    expect(loadEngines()?.whisper.status).toBe('missing');
    expect(loadEngines()?.ffmpeg.status).toBe('installed');
  });

  it('does not cancel a backend install on unmount when it did not start one', () => {
    const service = new MockEngineService({ downloadMs: 10, installMs: 1 });
    const cancelSpy = vi.spyOn(service, 'cancel');
    const { unmount } = renderHook(() => useEngines(service));
    unmount();
    expect(cancelSpy).not.toHaveBeenCalled();
  });

  it('does not cancel a backend install on unmount so it can resume after refresh', async () => {
    const service = new MockEngineService({ downloadMs: 60, installMs: 10 });
    const cancelSpy = vi.spyOn(service, 'cancel');
    const { result, unmount } = renderHook(() => useEngines(service));
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.install('whisper');
    });
    await act(async () => { await sleep(20); });
    cancelSpy.mockClear();
    unmount();
    expect(cancelSpy).not.toHaveBeenCalledWith('whisper');
    await act(async () => { await pending; });
  });

  it('stops install all when the current install is cancelled', async () => {
    localStorage.setItem('clipforge.engines.v1', JSON.stringify({
      ffmpeg: { id: 'ffmpeg', status: 'missing' },
      whisper: { id: 'whisper', status: 'missing' },
    }));
    const { result } = renderHook(() => useEngines(new MockEngineService({ downloadMs: 60, installMs: 10 })));
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.installAll();
    });
    await act(async () => { await sleep(20); });
    act(() => { result.current.cancel('ffmpeg'); });
    await act(async () => { await pending; });
    expect(result.current.engines.ffmpeg.status).toBe('missing');
    expect(result.current.engines.whisper.status).toBe('missing');
  });
});

describe('EngineDrawer', () => {
  it('closes on Escape and shows engine actions', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<EngineDrawer open engines={{ ffmpeg: { id: 'ffmpeg', status: 'installed', version: 'v7.1.1' }, whisper: { id: 'whisper', status: 'missing' } }} onClose={onClose} onDetect={() => {}} onInstall={() => {}} onCancel={() => {}} onInstallAll={() => {}} />);
    expect(screen.getByRole('dialog', { name: /engines/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /install whisper/i })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('keeps focus on the focused control when parent re-renders during install', async () => {
    const user = userEvent.setup();
    const engines = {
      ffmpeg: { id: 'ffmpeg' as const, status: 'installed' as const, version: 'v7.1.1' },
      whisper: { id: 'whisper' as const, status: 'downloading' as const, progress: 40 },
    };
    const { rerender } = render(<EngineDrawer open engines={engines} onClose={() => {}} onDetect={() => {}} onInstall={() => {}} onCancel={() => {}} onInstallAll={() => {}} />);
    const cancel = screen.getByRole('button', { name: /cancel whisper install/i });
    await user.click(cancel);
    expect(cancel).toHaveFocus();
    rerender(<EngineDrawer open engines={{ ...engines, whisper: { ...engines.whisper, progress: 50 } }} onClose={() => {}} onDetect={() => {}} onInstall={() => {}} onCancel={() => {}} onInstallAll={() => {}} />);
    expect(cancel).toHaveFocus();
  });

  it('offers to install FFmpeg when it is missing', () => {
    render(<EngineDrawer open engines={{ ffmpeg: { id: 'ffmpeg', status: 'missing' }, whisper: { id: 'whisper', status: 'missing' } }} onClose={() => {}} onDetect={() => {}} onInstall={() => {}} onCancel={() => {}} onInstallAll={() => {}} />);
    expect(screen.getByRole('button', { name: /install ffmpeg/i })).toBeInTheDocument();
  });

  it('disables Install all while an engine is busy', () => {
    render(<EngineDrawer open engines={{ ffmpeg: { id: 'ffmpeg', status: 'installed', version: 'v7.1.1' }, whisper: { id: 'whisper', status: 'downloading', progress: 40 } }} onClose={() => {}} onDetect={() => {}} onInstall={() => {}} onCancel={() => {}} onInstallAll={() => {}} />);
    expect(screen.getByRole('button', { name: /install all/i })).toBeDisabled();
  });
});
