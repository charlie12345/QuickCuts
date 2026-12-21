import { useState } from 'react';
import { ArrowRight, Film, RotateCcw, Trash2, X } from 'lucide-react';
import type { PastJob } from '../types';
import '../styles/recent.css';

export interface RecentJobsProps {
  jobs: PastJob[];
  onOpen: (job: PastJob) => void;
  onDelete: (job: PastJob) => void;
  onJobAction?: (job: PastJob, action: 'cancel' | 'retry') => Promise<void>;
}

const statusLabels = {
  queued: 'Queued',
  running: 'Running',
  done: 'Completed',
  error: 'Failed',
  cancelled: 'Cancelled',
};

function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function JobProgress({ job }: { job: PastJob }) {
  const { percent, etaSec, detail } = job.progress ?? {};
  const indeterminate = !percent && (job.status === 'queued' || detail?.phase === 'downloading');
  const value = percent == null || indeterminate ? null : Math.min(100, Math.max(0, Math.round(percent)));
  return (
    <div className="recent-progress">
      <div
        className={`progress-track${value == null ? ' is-indeterminate' : ''}`}
        role="progressbar"
        aria-label={`Progress for ${job.sourceName}`}
        aria-valuenow={value ?? undefined}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div className="progress-fill" style={value == null ? undefined : { width: `${value}%` }} />
      </div>
      {value != null && <strong>{value}%</strong>}
      {etaSec != null && etaSec > 0 && <span>About {Math.ceil(etaSec)}s left</span>}
    </div>
  );
}

type JobRowProps = Omit<RecentJobsProps, 'jobs'> & { job: PastJob };

function JobRow({ job, onOpen, onDelete, onJobAction }: JobRowProps) {
  const [pending, setPending] = useState(false);
  const [actionError, setActionError] = useState('');
  const active = job.status === 'queued' || job.status === 'running';
  const completed = job.status === 'done';
  const downloading = job.status === 'running' && job.progress?.detail?.phase === 'downloading';
  const first = completed ? job.shorts[0] : undefined;
  const when = formatWhen(job.createdAt);
  const action = active ? 'Cancel' : 'Retry';

  async function handleAction() {
    if (!onJobAction) return;
    setPending(true);
    setActionError('');
    try {
      await onJobAction(job, active ? 'cancel' : 'retry');
    } catch (error) {
      setActionError(error instanceof Error ? error.message : `${action} failed. Please try again.`);
    } finally {
      setPending(false);
    }
  }

  return (
    <article className="recent-card" aria-label={job.sourceName}>
      <div className="recent-thumb" aria-hidden="true" style={{ background: first?.gradient }}>
        {first ? <span>{first.captionLines[0]?.text ?? first.title}</span> : <Film size={18} />}
      </div>
      <div className="recent-meta">
        <div className="recent-heading">
          <h3 className="recent-name" title={job.sourceName}>{job.sourceName}</h3>
          <span className={`recent-status is-${job.status}`}>
            {downloading ? 'Downloading' : statusLabels[job.status]}
          </span>
        </div>
        <p className="recent-sub">
          {completed && `${job.shorts.length} ${job.shorts.length === 1 ? 'clip' : 'clips'} · `}
          {job.settings.lengthSec}s{when && ` · ${when}`}
        </p>
        {first && <p className="recent-first">{first.title}</p>}
        {active && <JobProgress job={job} />}
        {job.status === 'error' && job.error && <p className="recent-error">{job.error}</p>}
        {actionError && <p className="recent-error" role="alert">{actionError}</p>}
      </div>
      <div className="recent-actions">
        {first && (
          <button
            type="button"
            className="btn btn-sm btn-ghost recent-open"
            aria-label={`Open ${job.sourceName}`}
            onClick={() => onOpen(job)}
          >
            Open <ArrowRight size={14} aria-hidden="true" />
          </button>
        )}
        {!completed && onJobAction && (
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            aria-label={`${action} job ${job.sourceName}`}
            disabled={pending}
            onClick={handleAction}
          >
            {active ? <X size={14} aria-hidden="true" /> : <RotateCcw size={14} aria-hidden="true" />}
            {pending ? (active ? 'Cancelling…' : 'Retrying…') : action}
          </button>
        )}
        {!active && (
          <button
            type="button"
            className="icon-btn icon-btn-danger"
            aria-label={`Delete job ${job.sourceName}`}
            disabled={pending}
            onClick={() => onDelete(job)}
          >
            <Trash2 size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </article>
  );
}

export function RecentJobs({ jobs, ...actions }: RecentJobsProps) {
  return (
    <section className="panel import-panel recent-panel" aria-label="Jobs">
      <div className="section-head">
        <h2 className="section-title">Jobs</h2>
        <span className="section-hint">You can close this tab and come back later.</span>
      </div>
      {jobs.length === 0 ? (
        <p className="recent-empty">
          <Film size={18} aria-hidden="true" />
          No jobs yet. Start a video below to track its progress here.
        </p>
      ) : (
        <div className="recent-list">
          {jobs.map((job) => (
            <JobRow key={job.id} job={job} {...actions} />
          ))}
        </div>
      )}
    </section>
  );
}
