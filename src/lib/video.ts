export function readVideoDuration(objectUrl: string, timeoutMs = 8000): Promise<number> {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video');
    video.preload = 'metadata';
    video.muted = true;

    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const cleanup = () => {
      if (timer) clearTimeout(timer);
      video.removeEventListener('loadedmetadata', onLoaded);
      video.removeEventListener('error', onError);
      video.removeAttribute('src');
      video.load();
    };

    const finish = (fn: () => void) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn();
    };

    const onLoaded = () => {
      const duration = video.duration;
      finish(() => resolve(duration));
    };
    const onError = () => finish(() => reject(new Error('Could not load video metadata')));

    video.addEventListener('loadedmetadata', onLoaded);
    video.addEventListener('error', onError);
    timer = setTimeout(() => finish(() => reject(new Error('Timed out reading video metadata'))), timeoutMs);
    video.src = objectUrl;
  });
}
