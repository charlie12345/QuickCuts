import { describe, expect, it, vi } from 'vitest';
import { saveShortToFolder } from '../lib/download';

describe('saveShortToFolder', () => {
  it('writes the file into the chosen folder', async () => {
    const writes: Blob[] = [];
    const dir = {
      name: 'Shorts',
      getFileHandle: vi.fn(async () => ({
        createWritable: async () => ({
          write: async (b: Blob) => writes.push(b),
          close: async () => {},
        }),
      })),
    } as unknown as FileSystemDirectoryHandle;
    const result = await saveShortToFolder('clipforge-test.mp4', '/demo/demo-short.mp4', {
      picker: async () => dir,
      fetcher: async () => new Blob(['video'], { type: 'video/mp4' }),
    });
    expect(result).toEqual({ location: 'Shorts/clipforge-test.mp4', method: 'folder' });
    expect(writes).toHaveLength(1);
  });

  it('returns null when the picker is cancelled', async () => {
    const result = await saveShortToFolder('a.mp4', '/demo/demo-short.mp4', {
      picker: async () => {
        throw new DOMException('cancelled', 'AbortError');
      },
      fetcher: async () => new Blob(['x']),
    });
    expect(result).toBeNull();
  });

  it('falls back to a browser download when no picker exists', async () => {
    const trigger = vi.fn();
    const result = await saveShortToFolder('a.mp4', '/demo/demo-short.mp4', { triggerBrowserDownload: trigger });
    expect(result).toEqual({ location: 'Downloads', method: 'browser' });
    expect(trigger).toHaveBeenCalledWith('a.mp4', '/demo/demo-short.mp4');
  });
});
