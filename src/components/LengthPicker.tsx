import { Lock } from 'lucide-react';
import type { ShortLength } from '../types';

export interface LengthPickerProps {
  value: ShortLength;
  onChange: (length: ShortLength) => void;
}

const LENGTHS: { value: ShortLength; label: string; sub: string }[] = [
  { value: 30, label: '30s', sub: 'Quick hit' },
  { value: 60, label: '60s', sub: 'Balanced' },
  { value: 90, label: '90s', sub: 'Deep cut' },
];

export function LengthPicker({ value, onChange }: LengthPickerProps) {
  return (
    <div className="length-row">
      <div className="length-options" role="group" aria-label="Short length">
        {LENGTHS.map((option) => (
          <button
            key={option.value}
            type="button"
            className="length-btn"
            aria-label={`${option.value}s`}
            aria-pressed={option.value === value}
            onClick={() => onChange(option.value)}
          >
            <span className="length-label">{option.label}</span>
            <span className="length-sub">{option.sub}</span>
          </button>
        ))}
      </div>
      <span className="ratio-chip">
        <Lock size={12} aria-hidden="true" />
        9:16 Vertical
      </span>
    </div>
  );
}
