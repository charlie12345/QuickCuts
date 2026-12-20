import { useRef, useState, type DragEvent, type KeyboardEvent } from 'react';
import { AlertTriangle, FileVideo, Play, UploadCloud } from 'lucide-react';
import { formatDuration, formatFileSize } from '../lib/shorts';
import type { SourceVideo } from '../types';

export interface DropZoneProps {
  source: SourceVideo | null;
  error: string | null;
  onFile: (file: File) => void;
  onDemo: () => void;
  onClear: () => void;
}

const ACCEPT = 'video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.mkv,.webm';

export function DropZone({ source, error, onFile, onDemo, onClear }: DropZoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  const openPicker = () => inputRef.current?.click();

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(true);
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file) onFile(file);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.target !== event.currentTarget) return;
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      openPicker();
    }
  };

  return (
    <div className="dropzone-wrap">
      <input
        ref={inputRef}
        className="sr-only"
        type="file"
        accept={ACCEPT}
        aria-label="Choose a video file"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) onFile(file);
          event.target.value = '';
        }}
      />

      {source ? (
        <div className="file-card">
          <span className="file-icon" aria-hidden="true">
            <FileVideo size={22} />
          </span>
          <div className="file-info">
            <span className="file-name">{source.name}</span>
            <span className="file-meta">
              {formatDuration(source.durationSec)} · {formatFileSize(source.sizeBytes)} · 9:16 ready
            </span>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClear}>
            Replace
          </button>
        </div>
      ) : (
        <div
          className={`dropzone${dragging ? ' is-dragging' : ''}`}
          role="button"
          tabIndex={0}
          aria-label="Drop a video here or open the file picker"
          onClick={openPicker}
          onKeyDown={handleKeyDown}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
        >
          <span className="dropzone-icon" aria-hidden="true">
            <UploadCloud size={26} />
          </span>
          <p className="dropzone-title">Drag &amp; drop your video</p>
          <p className="dropzone-sub">MP4, MOV, MKV, WEBM · up to 4 hours</p>
          <p className="dropzone-or">or</p>
          <button
            type="button"
            className="btn btn-primary"
            onClick={(event) => {
              event.stopPropagation();
              openPicker();
            }}
          >
            Open video file…
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm dropzone-demo"
            onClick={(event) => {
              event.stopPropagation();
              onDemo();
            }}
          >
            <Play size={13} aria-hidden="true" />
            No video handy? Try the demo video
          </button>
        </div>
      )}

      {error ? (
        <p className="inline-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          {error}
        </p>
      ) : null}
    </div>
  );
}
