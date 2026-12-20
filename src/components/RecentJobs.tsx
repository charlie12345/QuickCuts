import { ArrowRight, Film, Trash2 } from 'lucide-react';
import type { PastJob } from '../types';
import '../styles/recent.css';

export interface RecentJobsProps {
  jobs: PastJob[];
  onOpen: (job: PastJob) => void;
  onDelete: (job: PastJob) => void;
}

function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function RecentJobs({ jobs, onOpen, onDelete }: RecentJobsProps) {
  if (jobs.length === 0) return null;

  return (
    <section className="panel recent-panel" aria-label="Recent clips">
      <div className="section-head">
        <h2 className="section-title">Recent clips</h2>
        <span className="section-hint">Pick up where you left off</span>
      </div>
      <div className="recent-grid">
        {jobs.map((job) => {
          const first = job.shorts[0];
          const when = formatWhen(job.createdAt);
          return (
            <article key={job.id} className="recent-card">
              <button
                type="button"
                className="recent-card-open"
                aria-label={`Open ${job.sourceName}`}
                onClick={() => onOpen(job)}
              >
                <span className="recent-thumbs" aria-hidden="true">
                  {job.shorts.slice(0, 3).map((short) => (
                    <span
                      key={short.id}
                      className="recent-thumb"
                      style={{ background: short.gradient }}
                    >
                      <span className="recent-thumb-text">
                        {short.captionLines[0]?.text ?? short.title}
                      </span>
                    </span>
                  ))}
                </span>
                <span className="recent-meta">
                  <span className="recent-name">{job.sourceName}</span>
                  <span className="recent-sub">
                    <Film size={12} aria-hidden="true" />
                    {job.shorts.length} {job.shorts.length === 1 ? 'clip' : 'clips'} ·{' '}
                    {job.settings.lengthSec}s
                    {when ? ` · ${when}` : ''}
                  </span>
                  {first ? <span className="recent-first">{first.title}</span> : null}
                </span>
                <span className="recent-open-icon" aria-hidden="true">
                  <ArrowRight size={16} />
                </span>
              </button>
              <button
                type="button"
                className="icon-btn icon-btn-sm icon-btn-danger recent-delete"
                aria-label={`Delete job ${job.sourceName}`}
                onClick={() => onDelete(job)}
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
            </article>
          );
        })}
      </div>
    </section>
  );
}
