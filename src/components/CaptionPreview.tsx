import { useMemo } from 'react';
import { buildCaptionLines, getActiveCaption } from '../lib/captions';
import type { CaptionLine, CaptionStyleId } from '../types';
import '../styles/captions.css';

export interface CaptionPreviewProps {
  styleId: CaptionStyleId;
  lines: string[];
  cues?: CaptionLine[];
  currentTimeSec: number;
  durationSec: number;
  playing?: boolean;
  className?: string;
}

function wordState(index: number, activeIndex: number): 'is-past' | 'is-active' | 'is-future' {
  if (index < activeIndex) return 'is-past';
  if (index === activeIndex) return 'is-active';
  return 'is-future';
}

export function CaptionPreview({
  styleId,
  lines,
  cues: cuesProp,
  currentTimeSec,
  durationSec,
  playing = true,
  className,
}: CaptionPreviewProps) {
  const cues = useMemo<CaptionLine[]>(
    () => (cuesProp && cuesProp.length > 0 ? cuesProp : buildCaptionLines(lines, durationSec)),
    [cuesProp, lines, durationSec],
  );
  const active = getActiveCaption(cues, currentTimeSec, Boolean(cuesProp && cuesProp.length > 0));

  const classes = ['caption-preview', `caption-${styleId}`];
  if (!playing) classes.push('is-paused');
  if (className) classes.push(className);

  if (!active) {
    return <div className={classes.join(' ')} aria-hidden="true" />;
  }

  const line = (
    <div
      className="caption-line"
      key={active.lineIndex}
      data-text={styleId === 'glitch-cut' ? active.line.text : undefined}
    >
      {active.words.map((word, index) => {
        const state = wordState(index, active.wordIndex);
        return (
          <span key={`${index}-${word}`} className={`word ${state}`}>
            {word}
            {styleId === 'typewriter' && state === 'is-active' ? <span className="caption-cursor" /> : null}
          </span>
        );
      })}
    </div>
  );

  return (
    <div className={classes.join(' ')} aria-hidden="true">
      {styleId === 'clean-lower' ? <div className="caption-plate">{line}</div> : line}
    </div>
  );
}
