export interface DownloadDeps {
  picker?: () => Promise<FileSystemDirectoryHandle>;
  fetcher?: (url: string) => Promise<Blob>;
  triggerBrowserDownload?: (fileName: string, blobUrl: string) => void;
}

export interface SaveResult {
  location: string;
  method: 'folder' | 'browser';
}

type PickerWindow = Window & {
  showDirectoryPicker?: (options?: { mode?: 'read' | 'readwrite' }) => Promise<FileSystemDirectoryHandle>;
};

function defaultTriggerBrowserDownload(fileName: string, blobUrl: string): void {
  const anchor = document.createElement('a');
  anchor.href = blobUrl;
  anchor.download = fileName;
  anchor.rel = 'noopener';
  anchor.style.display = 'none';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

export async function saveShortToFolder(
  fileName: string,
  blobUrl: string,
  deps: DownloadDeps = {},
): Promise<SaveResult | null> {
  const pickerWindow = window as PickerWindow;
  const picker = deps.picker ?? pickerWindow.showDirectoryPicker?.bind(pickerWindow);

  if (!picker) {
    const trigger = deps.triggerBrowserDownload ?? defaultTriggerBrowserDownload;
    trigger(fileName, blobUrl);
    return { location: 'Downloads', method: 'browser' };
  }

  let handle: FileSystemDirectoryHandle;
  try {
    handle = await picker();
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') return null;
    throw error;
  }

  const fetcher = deps.fetcher ?? ((url: string) => fetch(url).then((response) => {
    if (!response.ok) throw new Error(`Failed to fetch clip: ${response.status}`);
    return response.blob();
  }));
  const blob = await fetcher(blobUrl);
  const fileHandle = await handle.getFileHandle(fileName, { create: true });
  const writable = await fileHandle.createWritable();
  await writable.write(blob);
  await writable.close();

  return { location: `${handle.name}/${fileName}`, method: 'folder' };
}
