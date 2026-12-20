import { useEffect, useState } from 'react';
import { CAPTION_STYLES } from '../data/captionStyles';
import type { CaptionStyleId } from '../types';
import { CaptionPreview } from './CaptionPreview';

export interface StylePickerProps {
  value: CaptionStyleId;
  onChange: (id: CaptionStyleId) => void;
}

export function StylePicker({ value, onChange }: StylePickerProps) {
  const [t, setT] = useState(0);

  useEffect(() => {
    const id = window.setInterval(() => {
      setT((prev) => (prev + 0.1) % 4);
    }, 100);
    return () => window.clearInterval(id);
  }, []);

  return (
    <div className="style-grid" role="group" aria-label="Caption style">
      {CAPTION_STYLES.map((style) => (
        <button
          key={style.id}
          type="button"
          className="style-tile"
          aria-pressed={style.id === value}
          onClick={() => onChange(style.id)}
        >
          <span className="style-stage">
            <CaptionPreview styleId={style.id} lines={style.sampleLines} currentTimeSec={t} durationSec={4} />
          </span>
          <span className="style-meta">
            <span className="style-name">{style.name}</span>
            <span className="style-tag">{style.tag}</span>
          </span>
          <span className="style-desc">{style.description}</span>
        </button>
      ))}
    </div>
  );
}
