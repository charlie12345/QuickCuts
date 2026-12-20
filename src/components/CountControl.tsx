import { Minus, Plus } from 'lucide-react';
import { clampCustomCount, formatDuration, getShortCountBounds } from '../lib/shorts';
import type { CountMode, ShortLength } from '../types';

export interface CountControlProps {
  durationSec: number | null;
  lengthSec: ShortLength;
  mode: CountMode;
  customCount: number;
  onModeChange: (mode: CountMode) => void;
  onCustomCountChange: (count: number) => void;
}

export function CountControl({
  durationSec,
  lengthSec,
  mode,
  customCount,
  onModeChange,
  onCustomCountChange,
}: CountControlProps) {
  const bounds = durationSec == null ? null : getShortCountBounds(durationSec, lengthSec);
  const clamped = bounds ? clampCustomCount(customCount, bounds.cap) : 0;

  let helper: string;
  if (durationSec == null || bounds == null) {
    helper = 'Load a video to see how many shorts fit.';
  } else if (!bounds.canMake) {
    helper = 'This video is shorter than the selected short length. Pick a shorter length or use a longer video.';
  } else if (mode === 'auto') {
    helper = `Auto picked ${bounds.auto} shorts for this ${formatDuration(durationSec)} video. Custom lets you ask for 1–${bounds.cap}; we'll cap it at what the footage can realistically fill.`;
  } else {
    helper = `You asked for ${clamped}. This ${formatDuration(durationSec)} video can realistically fill up to ${bounds.cap} shorts at ${lengthSec}s.`;
  }

  const canCustom = bounds != null && bounds.canMake;

  return (
    <div className="count-control">
      <div className="segmented" role="group" aria-label="Short count mode">
        <button
          type="button"
          className="segment"
          aria-pressed={mode === 'auto'}
          onClick={() => onModeChange('auto')}
        >
          Auto
        </button>
        <button
          type="button"
          className="segment"
          aria-pressed={mode === 'custom'}
          onClick={() => onModeChange('custom')}
        >
          Custom
        </button>
      </div>

      {mode === 'auto' ? (
        <div className="count-readout">
          <span className="count-number">{bounds && bounds.canMake ? bounds.auto : 0}</span>
          <span className="count-unit">shorts</span>
        </div>
      ) : (
        <div className="stepper">
          <button
            type="button"
            className="stepper-btn"
            aria-label="Decrease short count"
            disabled={!canCustom || clamped <= 1}
            onClick={() => onCustomCountChange(clampCustomCount(clamped - 1, bounds?.cap ?? 0))}
          >
            <Minus size={15} aria-hidden="true" />
          </button>
          <span className="stepper-value" aria-live="polite">
            {canCustom ? clamped : 0}
          </span>
          <button
            type="button"
            className="stepper-btn"
            aria-label="Increase short count"
            disabled={!canCustom || clamped >= (bounds?.cap ?? 0)}
            onClick={() => onCustomCountChange(clampCustomCount(clamped + 1, bounds?.cap ?? 0))}
          >
            <Plus size={15} aria-hidden="true" />
          </button>
        </div>
      )}

      <p className="count-helper">{helper}</p>
    </div>
  );
}
