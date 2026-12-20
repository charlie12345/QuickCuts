import { Film, RotateCcw, Sparkles } from 'lucide-react';
import { CAPTION_STYLES } from '../data/captionStyles';
import type { CaptionStyleSettings, EditorSettings, Short } from '../types';
import { ShortQueue } from './ShortQueue';
import { TheaterPlayer } from './TheaterPlayer';
import '../styles/results.css';

export interface ResultsScreenProps {
  sourceName: string;
  settings: EditorSettings;
  shorts: Short[];
  activeShortId: string | null;
  onSelect: (id: string) => void;
  onDelete: (short: Short) => void;
  onDownload: (short: Short) => void;
  onCaptionStyleChange?: (short: Short, style: CaptionStyleSettings) => Promise<void> | void;
  onNewClip: () => void;
  onUndoDelete?: () => void;
}

export function ResultsScreen({
  sourceName,
  settings,
  shorts,
  activeShortId,
  onSelect,
  onDelete,
  onDownload,
  onCaptionStyleChange,
  onNewClip,
  onUndoDelete,
}: ResultsScreenProps) {
  const styleName = CAPTION_STYLES.find((style) => style.id === settings.styleId)?.name ?? 'Bold Pop';
  const activeShort = shorts.find((short) => short.id === activeShortId) ?? shorts[0] ?? null;

  return (
    <div className="results-screen">
      <header className="results-head">
        <div>
          <span className="results-kicker">
            <Sparkles size={13} aria-hidden="true" />
            {sourceName}
          </span>
          <h1 className="results-title">Your shorts are ready.</h1>
          <p className="results-meta">
            {settings.lengthSec}s · 9:16 · {styleName} captions · {shorts.length}{' '}
            {shorts.length === 1 ? 'clip' : 'clips'} found
          </p>
        </div>
        <button type="button" className="btn btn-ghost" onClick={onNewClip}>
          <Film size={15} aria-hidden="true" />
          New clip
        </button>
      </header>

      {shorts.length === 0 || !activeShort ? (
        <section className="results-empty">
          <span className="empty-icon" aria-hidden="true">
            <Film size={26} />
          </span>
          <h2 className="empty-title">No shorts left.</h2>
          <p className="empty-sub">
            You cleared the queue. Undo the last delete or start fresh with another video.
          </p>
          <div className="empty-actions">
            <button type="button" className="btn btn-primary" onClick={onNewClip}>
              Start a new clip
            </button>
            {onUndoDelete ? (
              <button type="button" className="btn btn-ghost" onClick={onUndoDelete}>
                <RotateCcw size={14} aria-hidden="true" />
                Undo
              </button>
            ) : null}
          </div>
        </section>
      ) : (
        <div className="results-grid">
          <TheaterPlayer
            short={activeShort}
            styleId={settings.styleId}
            onDownload={onDownload}
            onDelete={onDelete}
            onCaptionStyleChange={onCaptionStyleChange}
          />
          <aside className="queue-panel" aria-label="Queue">
            <div className="queue-head">
              <h2 className="queue-heading">Queue</h2>
              <span className="queue-count">{shorts.length} clips</span>
            </div>
            <ShortQueue
              shorts={shorts}
              activeShortId={activeShort.id}
              onSelect={onSelect}
              onDownload={onDownload}
              onDelete={onDelete}
            />
          </aside>
        </div>
      )}
    </div>
  );
}
