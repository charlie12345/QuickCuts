import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, FileVideo, Link2, Loader2, Play, UploadCloud } from 'lucide-react';
import { DEMO_SOURCE } from '../data/demoShorts';
import { formatDuration, formatFileSize } from '../lib/shorts';
import { readVideoDuration } from '../lib/video';
import { previewYouTube } from '../services/httpClipService';
import type { SourceVideo } from '../types';

export interface DropZoneProps {
  source: SourceVideo | null;
  onSourceChange: (source: SourceVideo | null) => void;
  backendReachable?: boolean;
}

const ACCEPT = 'video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.mkv,.webm';
const VIDEO_EXTENSION = /\.(mp4|mov|mkv|webm)$/i;

async function readFile(file: File): Promise<SourceVideo> {
  if (!VIDEO_EXTENSION.test(file.name) || (file.type && !file.type.startsWith('video/'))) {
    throw new Error("That file type isn't supported. Use MP4, MOV, MKV, or WEBM.");
  }
  const duration = await readVideoDuration(file).catch(() => 0);
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error("Couldn't read this video in the browser. Try MP4, MOV, or WEBM.");
  }
  return { id: `file-${Date.now()}`, name: file.name, durationSec: Math.round(duration), sizeBytes: file.size, file };
}

type InputKind = 'file' | 'youtube';

export function DropZone({ source, onSourceChange, backendReachable }: DropZoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const pending = useRef<AbortController | null>(null);
  const [dragging, setDragging] = useState(false);
  const [url, setUrl] = useState('');
  const [loading, setLoading] = useState<InputKind | null>(null);
  const [error, setError] = useState<{ kind: InputKind; message: string } | null>(null);

  useEffect(() => () => pending.current?.abort(), []);

  function reset() {
    pending.current?.abort();
    pending.current = null;
    setLoading(null);
    setError(null);
  }

  function select(next: SourceVideo | null) {
    reset();
    setUrl('');
    onSourceChange(next);
  }

  async function load(input: string | File) {
    reset();
    const controller = new AbortController();
    pending.current = controller;
    const kind = typeof input === 'string' ? 'youtube' : 'file';
    setLoading(kind);
    try {
      const next = typeof input === 'string'
        ? await previewYouTube(input, controller.signal)
        : await readFile(input);
      if (!controller.signal.aborted) select(next);
    } catch (err) {
      if (controller.signal.aborted) return;
      setLoading(null);
      setError({ kind, message: err instanceof Error ? err.message : 'Could not load this video. Try again.' });
    }
  }

  const previewing = loading === 'youtube';
  const canPreview = url.trim() && !previewing && backendReachable !== false;
  const urlError = error?.kind === 'youtube';

  return (
    <div className="dropzone-wrap">
      <input
        ref={inputRef}
        className="sr-only"
        type="file"
        tabIndex={-1}
        accept={ACCEPT}
        aria-label="Choose a video file"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) void load(file);
          event.target.value = '';
        }}
      />

      {source ? (
        <div className="file-card">
          <span className="file-icon" aria-hidden="true">
            {source.youtubeUrl ? <Link2 size={22} /> : <FileVideo size={22} />}
          </span>
          <div className="file-info" role="status">
            <span className="file-name" dir="auto" title={source.name}>{source.name}</span>
            <span className="file-meta">
              {source.youtubeUrl !== undefined
                ? `YouTube · ${formatDuration(source.durationSec)}`
                : `${formatDuration(source.durationSec)} · ${formatFileSize(source.sizeBytes)} · 9:16 ready`}
            </span>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => select(null)}>
            Replace
          </button>
        </div>
      ) : (
        <>
          <div className="source-options">
            <button
              type="button"
              className={`dropzone${dragging ? ' is-dragging' : ''}`}
              aria-label="Drop a video here or open the file picker"
              onClick={() => inputRef.current?.click()}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                const file = event.dataTransfer.files[0];
                if (file) void load(file);
              }}
            >
              <span className="dropzone-icon" aria-hidden="true">
                {loading === 'file' ? <Loader2 className="spin" size={24} /> : <UploadCloud size={24} />}
              </span>
              <span className="dropzone-title">{loading === 'file' ? 'Reading video…' : 'Drag & drop your video'}</span>
              <span className="dropzone-sub">MP4, MOV, MKV, WEBM · up to 4 hours</span>
              <span className="btn btn-primary">Open video file…</span>
            </button>

            <span className="dropzone-or">or</span>

            <form
              className="youtube-form"
              noValidate
              onSubmit={(event) => {
                event.preventDefault();
                if (canPreview) void load(url.trim());
              }}
            >
              <label className="dropzone-title" htmlFor="youtube-url">
                <Link2 size={18} aria-hidden="true" /> YouTube URL
              </label>
              <p className="dropzone-sub" id="youtube-hint">
                One public video up to 4 hours. No playlists or live streams.
              </p>
              <input
                className="youtube-input"
                id="youtube-url"
                type="url"
                placeholder="https://www.youtube.com/watch?v=…"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={urlError}
                aria-describedby={urlError ? 'youtube-hint source-error' : 'youtube-hint'}
                value={url}
                onChange={(event) => {
                  reset();
                  setUrl(event.target.value);
                }}
              />
              <button type="submit" className="btn btn-primary" disabled={!canPreview}>
                {previewing && <Loader2 className="spin" size={15} aria-hidden="true" />}
                <span aria-live="polite">{previewing ? 'Loading preview…' : 'Preview video'}</span>
              </button>
            </form>
          </div>
          <button type="button" className="btn btn-ghost btn-sm dropzone-demo" onClick={() => select(DEMO_SOURCE)}>
            <Play size={13} aria-hidden="true" />
            No video handy? Try the demo video
          </button>
        </>
      )}

      {error && (
        <p className="inline-error" id="source-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          {error.message}
        </p>
      )}
    </div>
  );
}
