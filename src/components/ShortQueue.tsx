import { Download, Play, Trash2 } from 'lucide-react';
import { formatDuration } from '../lib/shorts';
import type { Short } from '../types';

export interface ShortQueueProps {
  shorts: Short[];
  activeShortId: string | null;
  onSelect: (id: string) => void;
  onDownload: (short: Short) => void;
  onDelete: (short: Short) => void;
}

export function ShortQueue({ shorts, activeShortId, onSelect, onDownload, onDelete }: ShortQueueProps) {
  return (
    <div className="short-queue" aria-label="Shorts queue">
      {shorts.map((short) => {
        const active = short.id === activeShortId;
        const snippet = short.captionLines[0]?.text ?? short.title;
        return (
          <div key={short.id} className={`queue-row${active ? ' active' : ''}`} aria-current={active ? 'true' : undefined}>
            <button
              type="button"
              className="queue-select"
              aria-label={`Play ${short.title}`}
              onClick={() => onSelect(short.id)}
            >
              <span className="queue-thumb" style={{ background: short.gradient }}>
                <span className="queue-thumb-caption">{snippet}</span>
                <span className="queue-thumb-play" aria-hidden="true">
                  <Play size={12} fill="currentColor" />
                </span>
              </span>
              <span className="queue-meta">
                <span className="queue-title">{short.title}</span>
                <span className="queue-sub">
                  Hook {short.hookScore} · {formatDuration(short.durationSec)}
                </span>
              </span>
            </button>
            <div className="queue-actions">
              <button
                type="button"
                className="icon-btn icon-btn-sm"
                aria-label={`Download ${short.title}`}
                onClick={() => onDownload(short)}
              >
                <Download size={14} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="icon-btn icon-btn-sm icon-btn-danger"
                aria-label={`Delete ${short.title}`}
                onClick={() => onDelete(short)}
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
