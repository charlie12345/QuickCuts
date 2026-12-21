import { Check, Film, Loader2, Scissors, Sparkles, X } from 'lucide-react';
import { CAPTION_STYLES } from '../data/captionStyles';
import type { EditorSettings, ProcessProgress } from '../types';
import '../styles/processing.css';

export interface ProcessingScreenProps {
  sourceName: string;
  settings: EditorSettings;
  count: number;
  progress: ProcessProgress;
  onCancel: () => void;
  onBackground?: () => void;
}

const STAGES = [
  { name: 'Transcribe', sub: 'Whisper', icon: Sparkles },
  { name: 'Find moments', sub: 'scored', icon: Film },
  { name: 'Cut & caption', sub: 'captions', icon: Scissors },
  { name: 'Render 9:16', sub: 'vertical', icon: Check },
];

const PHASE_TITLES = {
  preparing: 'Preparing your YouTube video',
  queued: 'Waiting in the queue',
  downloading: 'Downloading from YouTube',
};

export function ProcessingScreen({ sourceName, settings, count, progress, onCancel, onBackground }: ProcessingScreenProps) {
  const styleName = CAPTION_STYLES.find((style) => style.id === settings.styleId)?.name ?? 'Bold Pop';
  const phase = progress.detail?.phase;
  const indeterminate = phase && !progress.percent;
  const activeStage = phase ? -1 : progress.stageIndex;

  return (
    <div className="processing-screen">
      <div className="processing-card">
        <div className="processing-top">
          <span className="processing-source">
            <Film size={13} aria-hidden="true" />
            {sourceName}
          </span>
          {progress.etaSec > 0 && <span className="processing-eta">about {progress.etaSec}s left</span>}
        </div>

        <div className="processing-head">
          <span className="processing-spinner" aria-hidden="true">
            <Loader2 size={20} className="spin" />
          </span>
          <div>
            <h1 className="processing-title" aria-live="polite">
              {phase ? PHASE_TITLES[phase] : 'Finding your best moments'}
            </h1>
            <p className="processing-sub">
              {settings.lengthSec}s each · {styleName} captions
            </p>
          </div>
        </div>

        <div className="processing-progress">
          <div
            className={`progress-track progress-track-lg${indeterminate ? ' is-indeterminate' : ''}`}
            role="progressbar"
            aria-label="Processing progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={indeterminate ? undefined : progress.percent}
          >
            <div className="progress-fill" style={indeterminate ? undefined : { width: `${progress.percent}%` }} />
          </div>
          {!indeterminate && <span className="processing-percent">{progress.percent}%</span>}
        </div>

        {progress.detail && !phase ? (
          <p className="processing-detail" role="status">
            {progress.detail.transcriptionBackend
              ? `Transcription: ${progress.detail.transcriptionBackend}${progress.detail.transcriptionDevice ? ` (${progress.detail.transcriptionDevice})` : ''}${progress.detail.transcriptionFallback ? ` · fallback: ${progress.detail.transcriptionFallback}` : ''}`
              : null}
            {progress.detail.encoder
              ? ` · Render: ${progress.detail.encoder}${progress.detail.encoderDevice ? ` (${progress.detail.encoderDevice})` : ''}${progress.detail.encoderFallback ? ` · fallback: ${progress.detail.encoderFallback}` : ''}`
              : null}
          </p>
        ) : null}

        <ol className="stage-list">
          {STAGES.map((stage, index) => {
            const state = index < activeStage ? 'done' : index === activeStage ? 'current' : 'future';
            const Icon = stage.icon;
            return (
              <li key={stage.name} className={`stage-card is-${state}`}>
                <span className="stage-icon" aria-hidden="true">
                  {state === 'done' ? <Check size={15} /> : <Icon size={15} />}
                </span>
                <span className="stage-text">
                  <span className="stage-name">{stage.name}</span>
                  <span className="stage-sub">{stage.sub}</span>
                </span>
                {state === 'current' ? <span className="stage-pulse" aria-hidden="true" /> : null}
              </li>
            );
          })}
        </ol>

        <div className="processing-foot">
          <p className="processing-found">
            {progress.foundCount >= count
              ? `${count} shorts found`
              : `${progress.foundCount} of ${count} shorts found`}
          </p>
          {onBackground && (
            <button type="button" className="btn btn-ghost" onClick={onBackground}>
              Run in background
            </button>
          )}
          <button type="button" className="btn btn-ghost" onClick={onCancel}>
            <X size={15} aria-hidden="true" />
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
