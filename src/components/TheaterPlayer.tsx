import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import {
  Download,
  Pause,
  Play,
  RotateCcw,
  SlidersHorizontal,
  Trash2,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { DEMO_CLIP_URL } from '../data/demoShorts';
import { formatDuration } from '../lib/shorts';
import type { CaptionStyleId, CaptionStyleSettings, Short } from '../types';
import { CaptionPreview } from './CaptionPreview';

export interface TheaterPlayerProps {
  short: Short;
  styleId: CaptionStyleId;
  onDownload: (short: Short) => void;
  onDelete: (short: Short) => void;
  onCaptionStyleChange?: (short: Short, style: CaptionStyleSettings) => Promise<void> | void;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

function captionStyleFromShort(short: Short): CaptionStyleSettings {
  return {
    offsetX: short.captionOffsetX ?? 0,
    offsetY: short.captionOffsetY ?? 0,
    scale: short.captionScale ?? 1,
  };
}

function safeSetTime(video: HTMLVideoElement | null, time: number): void {
  if (!video) return;
  try {
    video.currentTime = time;
  } catch {
    // Some test environments do not implement seeking.
  }
}

export function TheaterPlayer({
  short,
  styleId,
  onDownload,
  onDelete,
  onCaptionStyleChange,
}: TheaterPlayerProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    baseX: number;
    baseY: number;
  } | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [editing, setEditing] = useState(false);
  const [applying, setApplying] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [draft, setDraft] = useState<CaptionStyleSettings>(() => captionStyleFromShort(short));
  const isReal = short.source === 'real';
  const videoSrc = short.videoUrl ?? DEMO_CLIP_URL;
  const baseStart = isReal ? 0 : short.startAtSec;

  useEffect(() => {
    const video = videoRef.current;
    video?.pause();
    safeSetTime(video, baseStart);
    setCurrentTime(0);
    setPlaying(false);
  }, [short.id, baseStart, videoSrc]);

  useEffect(() => {
    setEditing(false);
    setApplying(false);
    setEditError(null);
    setDraft(captionStyleFromShort(short));
  }, [short.id, short.captionOffsetX, short.captionOffsetY, short.captionScale]);

  useEffect(() => {
    return () => {
      videoRef.current?.pause();
    };
  }, []);

  const startPlayback = useCallback((targetTime: number) => {
    const video = videoRef.current;
    if (!video) return;

    const begin = () => {
      try {
        const result = video.play();
        if (result && typeof result.then === 'function') {
          result.then(() => setPlaying(true)).catch(() => setPlaying(false));
        } else {
          setPlaying(true);
        }
      } catch {
        setPlaying(false);
      }
    };

    if (Math.abs(video.currentTime - targetTime) > 0.05) {
      safeSetTime(video, targetTime);
      // Some browsers reject play() while a seek is settling. Retry once the
      // seek finishes instead of leaving the button stuck in a playing state.
      try {
        const result = video.play();
        if (result && typeof result.then === 'function') {
          result.then(() => setPlaying(true)).catch(() => {
            if (!video.seeking) {
              begin();
              return;
            }
            const onSeeked = () => {
              video.removeEventListener('seeked', onSeeked);
              begin();
            };
            video.addEventListener('seeked', onSeeked, { once: true });
          });
        } else {
          setPlaying(true);
        }
      } catch {
        setPlaying(false);
      }
    } else {
      begin();
    }
  }, []);

  const togglePlay = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    if (playing) {
      video.pause();
      setPlaying(false);
      return;
    }
    const atEnd = currentTime >= short.durationSec - 0.05 || video.ended;
    if (atEnd) {
      setCurrentTime(0);
      startPlayback(baseStart);
    } else {
      startPlayback(baseStart + currentTime);
    }
  }, [baseStart, currentTime, playing, short.durationSec, startPlayback]);

  const handleTimeUpdate = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    let rel = video.currentTime - baseStart;
    if (rel >= short.durationSec) {
      video.pause();
      rel = short.durationSec;
      safeSetTime(video, baseStart + short.durationSec);
      setPlaying(false);
    }
    setCurrentTime(clamp(rel, 0, short.durationSec));
  }, [baseStart, short.durationSec]);

  const handleSeek = useCallback(
    (value: number) => {
      const next = clamp(value, 0, short.durationSec);
      safeSetTime(videoRef.current, baseStart + next);
      setCurrentTime(next);
    },
    [baseStart, short.durationSec],
  );

  const toggleMute = useCallback(() => {
    const video = videoRef.current;
    const next = !muted;
    if (video) video.muted = next;
    setMuted(next);
  }, [muted]);

  const beginEditing = useCallback(() => {
    const video = videoRef.current;
    video?.pause();
    setPlaying(false);
    setDraft(captionStyleFromShort(short));
    setEditError(null);
    setEditing(true);
  }, [short]);

  const cancelEditing = useCallback(() => {
    if (applying) return;
    setEditing(false);
    setEditError(null);
    setDraft(captionStyleFromShort(short));
  }, [applying, short]);

  const resetCaptionStyle = useCallback(() => {
    setDraft({ offsetX: 0, offsetY: 0, scale: 1 });
    setEditError(null);
  }, []);

  const applyCaptionStyle = useCallback(async () => {
    if (!onCaptionStyleChange || applying) return;
    setApplying(true);
    setEditError(null);
    try {
      await onCaptionStyleChange(short, draft);
      setEditing(false);
    } catch (error) {
      setEditError(
        error instanceof Error && error.message
          ? error.message
          : 'Could not update the captions. Try again.',
      );
    } finally {
      setApplying(false);
    }
  }, [applying, draft, onCaptionStyleChange, short]);

  const handlePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (applying) return;
      const rect = frameRef.current?.getBoundingClientRect();
      if (!rect || rect.width <= 0 || rect.height <= 0) return;
      dragRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        baseX: draft.offsetX,
        baseY: draft.offsetY,
      };
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // Pointer capture is unavailable in some test environments.
      }
      event.preventDefault();
    },
    [applying, draft.offsetX, draft.offsetY],
  );

  const handlePointerMove = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const rect = frameRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return;
    const dx = (event.clientX - drag.startX) / rect.width;
    const dy = (event.clientY - drag.startY) / rect.height;
    setDraft((prev) => ({
      ...prev,
      offsetX: clamp(drag.baseX + dx, -0.5, 0.5),
      offsetY: clamp(drag.baseY + dy, -0.5, 0.5),
    }));
  }, []);

  const handlePointerUp = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (dragRef.current?.pointerId === event.pointerId) {
      dragRef.current = null;
    }
  }, []);

  const handleCaptionKeyDown = useCallback((event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 0.05 : 0.02;
    let handled = true;
    if (event.key === 'ArrowLeft') {
      setDraft((prev) => ({ ...prev, offsetX: clamp(prev.offsetX - step, -0.5, 0.5) }));
    } else if (event.key === 'ArrowRight') {
      setDraft((prev) => ({ ...prev, offsetX: clamp(prev.offsetX + step, -0.5, 0.5) }));
    } else if (event.key === 'ArrowUp') {
      setDraft((prev) => ({ ...prev, offsetY: clamp(prev.offsetY - step, -0.5, 0.5) }));
    } else if (event.key === 'ArrowDown') {
      setDraft((prev) => ({ ...prev, offsetY: clamp(prev.offsetY + step, -0.5, 0.5) }));
    } else {
      handled = false;
    }
    if (handled) event.preventDefault();
  }, []);

  const displayStyle = editing ? draft : captionStyleFromShort(short);
  const captionStyleVars = {
    '--caption-dx': displayStyle.offsetX,
    '--caption-dy': displayStyle.offsetY,
    '--caption-scale': displayStyle.scale,
  } as CSSProperties;
  const captionsBaked = isReal && short.captionsBaked !== false;
  const showCaptionOverlay = !captionsBaked || editing;

  return (
    <section className="theater" aria-label="Short preview">
      <h2 className="theater-title">{short.title}</h2>

      <div className="phone-frame" ref={frameRef}>
        <video
          ref={videoRef}
          className="theater-video"
          src={videoSrc}
          playsInline
          preload="metadata"
          onTimeUpdate={handleTimeUpdate}
          onEnded={() => {
            setPlaying(false);
            setCurrentTime(short.durationSec);
          }}
        />
        {showCaptionOverlay ? (
          <>
            {editing ? <div className="caption-edit-scrim" aria-hidden="true" /> : null}
            <div
              className={`theater-caption-layer${editing ? ' caption-edit-layer is-editing' : ''}`}
            >
              {editing ? (
                <div
                  className="caption-drag-handle"
                  role="button"
                  tabIndex={0}
                  aria-label="Move captions"
                  style={captionStyleVars}
                  onPointerDown={handlePointerDown}
                  onPointerMove={handlePointerMove}
                  onPointerUp={handlePointerUp}
                  onPointerCancel={handlePointerUp}
                  onKeyDown={handleCaptionKeyDown}
                >
                  <CaptionPreview
                    styleId={styleId}
                    lines={short.captionLines.map((line) => line.text)}
                    cues={isReal ? short.captionLines : undefined}
                    currentTimeSec={currentTime}
                    durationSec={short.durationSec}
                    playing={false}
                  />
                </div>
              ) : (
                <div className="caption-static-layer" style={captionStyleVars}>
                  <CaptionPreview
                    styleId={styleId}
                    lines={short.captionLines.map((line) => line.text)}
                    cues={isReal ? short.captionLines : undefined}
                    currentTimeSec={currentTime}
                    durationSec={short.durationSec}
                    playing={playing}
                  />
                </div>
              )}
            </div>
          </>
        ) : null}

        <button
          type="button"
          className="theater-play"
          aria-label={playing ? 'Pause preview' : 'Play preview'}
          onClick={togglePlay}
        >
          {playing ? <Pause size={22} fill="currentColor" /> : <Play size={22} fill="currentColor" />}
        </button>
      </div>

      {editing ? (
        <div className="caption-editor" aria-label="Caption editor">
          <p className="caption-editor-hint">
            Drag the captions on the preview or use the arrow keys to move them.
          </p>
          <label className="caption-size-control">
            <span>Caption size</span>
            <input
              type="range"
              min={0.5}
              max={2}
              step={0.05}
              value={draft.scale}
              aria-label="Caption size"
              onChange={(event) =>
                setDraft((prev) => ({ ...prev, scale: Number(event.target.value) }))
              }
            />
            <span className="caption-size-value">{Math.round(draft.scale * 100)}%</span>
          </label>
          {editError ? (
            <p className="caption-editor-error" role="alert">
              {editError}
            </p>
          ) : null}
          <div className="caption-editor-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void applyCaptionStyle()}
              disabled={applying}
            >
              {applying ? 'Applying…' : 'Apply'}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={resetCaptionStyle}
              disabled={applying}
            >
              <RotateCcw size={14} aria-hidden="true" />
              Reset
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={cancelEditing}
              disabled={applying}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      <div className="theater-controls">
        <input
          type="range"
          className="theater-scrubber"
          min={0}
          max={short.durationSec}
          step={0.1}
          value={currentTime}
          aria-label="Seek within short"
          onChange={(event) => handleSeek(Number(event.target.value))}
        />
        <div className="theater-controls-row">
          <span className="theater-time">
            {formatDuration(Math.floor(currentTime))} / {formatDuration(short.durationSec)}
          </span>
          <button
            type="button"
            className="icon-btn"
            aria-label={muted ? 'Unmute preview' : 'Mute preview'}
            onClick={toggleMute}
          >
            {muted ? <VolumeX size={16} aria-hidden="true" /> : <Volume2 size={16} aria-hidden="true" />}
          </button>
        </div>
      </div>

      <div className="theater-actions">
        {isReal && onCaptionStyleChange ? (
          <button
            type="button"
            className="btn btn-ghost"
            aria-label="Adjust captions"
            onClick={editing ? cancelEditing : beginEditing}
            disabled={applying}
          >
            <SlidersHorizontal size={15} aria-hidden="true" />
            {editing ? 'Close editor' : 'Adjust captions'}
          </button>
        ) : null}
        <button
          type="button"
          className="btn btn-primary"
          aria-label={`Download ${short.title}`}
          onClick={() => onDownload(short)}
        >
          <Download size={15} aria-hidden="true" />
          Download
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-danger"
          aria-label={`Delete ${short.title}`}
          onClick={() => onDelete(short)}
        >
          <Trash2 size={15} aria-hidden="true" />
          Delete
        </button>
      </div>
    </section>
  );
}
