import { Play, Plus } from 'lucide-react';
import type { EngineSummary } from '../hooks/useEngines';
import '../styles/engines.css';

export interface TopBarProps {
  engineSummary: EngineSummary;
  onOpenEngines: () => void;
  sourceName?: string;
  onNewClip?: () => void;
}

export function TopBar({ engineSummary, onOpenEngines, sourceName, onNewClip }: TopBarProps) {
  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          <Play size={14} fill="currentColor" strokeWidth={0} />
        </span>
        <h1 className="brand-name">QuickCuts</h1>
      </div>

      <div className="topbar-right">
        {sourceName ? (
          <span className="source-pill" title={sourceName}>
            {sourceName}
          </span>
        ) : null}
        {onNewClip ? (
          <button type="button" className="btn btn-ghost btn-sm" onClick={onNewClip}>
            <Plus size={14} aria-hidden="true" />
            New clip
          </button>
        ) : null}
        <a
          className="license-pill"
          href="/licenses/index.html"
          target="_blank"
          rel="noreferrer"
          aria-label="AGPL-3.0-only licenses and corresponding source"
        >
          AGPL-3.0-only · Licenses &amp; Source
        </a>
        <button
          type="button"
          className={`engine-pill tone-${engineSummary.tone}`}
          onClick={onOpenEngines}
          aria-label={`Engines: ${engineSummary.label}`}
        >
          <span className="engine-dot" aria-hidden="true" />
          {engineSummary.label}
        </button>
      </div>
    </header>
  );
}
