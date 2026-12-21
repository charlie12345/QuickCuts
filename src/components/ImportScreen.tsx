import { AlertTriangle, ArrowRight, Sparkles } from 'lucide-react';
import { DEMO_SOURCE } from '../data/demoShorts';
import { getShortCountBounds } from '../lib/shorts';
import { BACKEND_START_COMMAND } from '../services/api';
import type { EditorSettings, PastJob, SourceVideo } from '../types';
import { CountControl } from './CountControl';
import { DropZone } from './DropZone';
import { LengthPicker } from './LengthPicker';
import { RecentJobs, type RecentJobsProps } from './RecentJobs';
import { StylePicker } from './StylePicker';
import '../styles/import.css';

export interface ImportScreenProps {
  source: SourceVideo | null;
  fileError: string | null;
  settings: EditorSettings;
  enginesReady: boolean;
  missingEngineNames: string[];
  smartFraming: boolean;
  onSmartFramingChange: (value: boolean) => void;
  backendReachable?: boolean;
  onFile: (file: File) => void;
  onDemo: () => void;
  onClearSource: () => void;
  onSettingsChange: (patch: Partial<EditorSettings>) => void;
  onStart: () => void;
  onOpenEngines: () => void;
  recentJobs?: PastJob[];
  onOpenJob?: (job: PastJob) => void;
  onDeleteJob?: (job: PastJob) => void;
  onJobAction?: RecentJobsProps['onJobAction'];
}

export function ImportScreen({
  source,
  fileError,
  settings,
  enginesReady,
  missingEngineNames,
  smartFraming,
  onSmartFramingChange,
  backendReachable,
  onFile,
  onDemo,
  onClearSource,
  onSettingsChange,
  onStart,
  onOpenEngines,
  recentJobs = [],
  onOpenJob,
  onDeleteJob,
  onJobAction,
}: ImportScreenProps) {
  const bounds = source ? getShortCountBounds(source.durationSec, settings.lengthSec) : null;
  const canStart = Boolean(source && bounds?.canMake);
  const isDemo = source?.id === DEMO_SOURCE.id;

  return (
    <div className="import-screen">
      <section className="hero">
        <span className="hero-kicker">
          <Sparkles size={13} aria-hidden="true" />
          AI clip finder for short-form
        </span>
        <h1 className="hero-title">
          Drop a video. <span className="hero-accent">Get shorts.</span>
        </h1>
        <p className="hero-sub">We find the moments worth clipping.</p>
      </section>

      {backendReachable === false ? (
        <div className="backend-banner" role="status">
          <AlertTriangle size={16} aria-hidden="true" />
          <div>
            <p>QuickCuts backend is offline. Start it to clip real videos — the demo still works.</p>
            <code>{BACKEND_START_COMMAND}</code>
          </div>
        </div>
      ) : null}

      {!enginesReady && !isDemo ? (
        <div className="engine-banner" role="status">
          <AlertTriangle size={16} aria-hidden="true" />
          <p>
            {missingEngineNames.length > 0
              ? `${missingEngineNames.join(' and ')} ${missingEngineNames.length === 1 ? "isn't" : "aren't"} installed yet. QuickCuts needs ${missingEngineNames.length === 1 ? 'it' : 'them'} to transcribe and cut your video.`
              : 'QuickCuts needs its engines before it can cut your video.'}
          </p>
          <button type="button" className="btn btn-ghost btn-sm btn-amber" onClick={onOpenEngines}>
            Open Engines
          </button>
        </div>
      ) : null}

      {onOpenJob && onDeleteJob ? (
        <RecentJobs
          jobs={recentJobs}
          onOpen={onOpenJob}
          onDelete={onDeleteJob}
          onJobAction={onJobAction}
        />
      ) : null}

      <section className="panel import-panel">
        <DropZone source={source} error={fileError} onFile={onFile} onDemo={onDemo} onClear={onClearSource} />
      </section>

      <section className="panel import-panel">
        <div className="toggle-row">
          <div className="toggle-copy">
            <label className="toggle-label" htmlFor="smart-framing-toggle">
              Smart framing
            </label>
            <p className="toggle-helper">Follow the active speaker and switch when someone else talks.</p>
          </div>
          <input
            id="smart-framing-toggle"
            type="checkbox"
            className="toggle-input"
            aria-label="Smart framing"
            checked={smartFraming}
            onChange={(event) => onSmartFramingChange(event.target.checked)}
          />
        </div>
      </section>

      <section className="panel import-panel">
        <div className="section-head">
          <h2 className="section-title">Caption style</h2>
          <span className="section-hint">Pick the look burned into every short</span>
        </div>
        <StylePicker
          value={settings.styleId}
          onChange={(styleId) => onSettingsChange({ styleId })}
        />
      </section>

      <section className="panel import-panel">
        <div className="section-head">
          <h2 className="section-title">Short length</h2>
          <span className="section-hint">Vertical 9:16 is locked for shorts</span>
        </div>
        <LengthPicker
          value={settings.lengthSec}
          onChange={(lengthSec) => onSettingsChange({ lengthSec })}
        />
      </section>

      <section className="panel import-panel">
        <div className="section-head">
          <h2 className="section-title">How many shorts?</h2>
          <span className="section-hint">Let QuickCuts decide or set a target</span>
        </div>
        <CountControl
          durationSec={source?.durationSec ?? null}
          lengthSec={settings.lengthSec}
          mode={settings.countMode}
          customCount={settings.customCount}
          onModeChange={(countMode) => onSettingsChange({ countMode })}
          onCustomCountChange={(customCount) => onSettingsChange({ customCount })}
        />
      </section>

      <div className="import-cta-row">
        <button type="button" className="btn btn-primary btn-lg" disabled={!canStart} onClick={onStart}>
          Find my shorts
          <ArrowRight size={16} aria-hidden="true" />
        </button>
        {source && bounds && !bounds.canMake ? (
          <p className="cta-note">This video is too short for a {settings.lengthSec}s short.</p>
        ) : null}
      </div>
    </div>
  );
}
