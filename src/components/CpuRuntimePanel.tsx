import { useEffect, useState } from 'react';
import { AlertTriangle, Check, Cpu, Download, ExternalLink, Loader2, RefreshCw } from 'lucide-react';
import { useCpuRuntime, type CpuRuntimeController } from '../hooks/useCpuRuntime';
import { defaultCpuRuntimeMessage } from '../services/cpuRuntimeService';
import { cancelYunet, fetchYunet, installYunet, type YunetInfo } from '../services/yunetService';

export function LicenseNotice() {
  return (
    <section className="license-notice" aria-label="About and licenses">
      <h3 className="hardware-title">About &amp; licenses</h3>
      <p>
        QuickCuts is free software licensed under the GNU Affero General Public License v3 only
        (AGPL-3.0-only). Optional CPU runtime components are installed from PyPI
        (faster-whisper and OpenCV). FFmpeg is provided by the third-party FFmpeg-Builds project
        (GPL-3.0-or-later, including x264/x265 codecs). Whisper model weights are published by
        SYSTRAN on Hugging Face (MIT). YuNet face tracking uses the optional opt-in OpenCV Zoo
        YuNet model (MIT); OpenCV's bundled Haar cascade works offline without YuNet and YuNet is
        never downloaded automatically during jobs.
      </p>
      <div className="license-links">
        <a href="/licenses/index.html" target="_blank" rel="noreferrer">
          License information <ExternalLink size={12} aria-hidden="true" />
        </a>
        <a href="/licenses/quickcuts-source.tar.gz" download>
          Matching QuickCuts source download <ExternalLink size={12} aria-hidden="true" />
        </a>
      </div>
    </section>
  );
}

export function YuNetPanel() {
  const [info, setInfo] = useState<YunetInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = async () => {
    try {
      setInfo(await fetchYunet());
    } catch {
      // YuNet is optional; Haar cascade remains available offline.
    }
  };

  useEffect(() => {
    void load();
  }, []);

  useEffect(() => {
    if (info?.status !== 'downloading') return;
    const timer = setInterval(() => {
      void load();
    }, 500);
    return () => clearInterval(timer);
  }, [info?.status]);

  const install = async () => {
    setBusy(true);
    setMessage(null);
    try {
      setInfo(await installYunet());
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not start YuNet install.');
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    setBusy(true);
    setMessage(null);
    try {
      setInfo(await cancelYunet());
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not cancel YuNet install.');
    } finally {
      setBusy(false);
    }
  };

  const status = info?.status ?? 'missing';
  const downloading = status === 'downloading';
  const installed = status === 'installed';
  const progress = Math.round(info?.progress ?? 0);

  return (
    <section className="yunet-panel" aria-label="YuNet face tracking (optional)">
      <h4 className="hardware-title">YuNet face tracking (optional opt-in)</h4>
      <p className="engine-download-meta">
        ~227 KB (233 KB) · OpenCV Zoo · MIT · SHA-256 verified. OpenCV&apos;s bundled Haar cascade
        works offline without YuNet; YuNet is never downloaded automatically during jobs.
      </p>
      <p className="cpu-runtime-message" role="status">
        {installed
          ? 'YuNet installed'
          : downloading
            ? `Downloading YuNet… ${progress}%`
            : status === 'error'
              ? `YuNet error: ${info?.error ?? 'install failed'}`
              : status === 'cancelled'
                ? 'YuNet install cancelled'
                : 'YuNet not installed (using offline Haar cascade)'}
      </p>
      {downloading ? (
        <div className="engine-progress">
          <div
            className="progress-track"
            role="progressbar"
            aria-label="YuNet install progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progress}
          >
            <div className="progress-fill" style={{ width: `${progress}%` }} />
          </div>
          <span className="engine-progress-text">{progress}%</span>
        </div>
      ) : null}
      <div className="hardware-actions">
        {!installed && !downloading ? (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => void install()} disabled={busy}>
            {status === 'error' || status === 'cancelled' ? (
              <RefreshCw size={14} aria-hidden="true" />
            ) : (
              <Download size={14} aria-hidden="true" />
            )}
            {status === 'error' || status === 'cancelled' ? 'Retry YuNet install' : 'Install YuNet (optional)'}
          </button>
        ) : null}
        {downloading ? (
          <button
            type="button"
            className="btn btn-ghost btn-sm btn-amber"
            onClick={() => void cancel()}
            disabled={busy}
            aria-label="Cancel YuNet install"
          >
            Cancel
          </button>
        ) : null}
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => void load()} disabled={busy}>
          <RefreshCw size={14} aria-hidden="true" /> Refresh YuNet
        </button>
        {message ? <span className="hardware-message" role="alert">{message}</span> : null}
      </div>
    </section>
  );
}

export function CpuRuntimePanel({
  controller,
  compact = false,
}: {
  controller?: CpuRuntimeController;
  compact?: boolean;
}) {
  const internal = useCpuRuntime(!controller);
  const cpu = controller ?? internal;
  const runtime = cpu.runtime;
  const status = runtime?.status ?? 'missing';
  const installing = status === 'installing';
  const ready = Boolean(runtime?.ready && status === 'ready');
  const message = runtime?.message || defaultCpuRuntimeMessage(status);
  const showAction = !ready && !installing;

  return (
    <section
      className={`cpu-runtime-panel${compact ? ' is-compact' : ''}`}
      aria-label="CPU runtime"
    >
      <div className="cpu-runtime-head">
        <div>
          <h3 className="hardware-title">
            <Cpu size={14} aria-hidden="true" /> CPU runtime (faster-whisper + OpenCV)
          </h3>
          <p className="cpu-runtime-note">
            Required for vision (OpenCV) even when an AMD GPU handles transcription. Installs the
            optional CPU runtime from PyPI.
          </p>
          <p className="engine-download-meta">
            ~350 MB download (~900 MB disk) · PyPI · faster-whisper MIT, OpenCV Apache-2.0,
            CTranslate2 MIT, PyAV BSD-3-Clause, onnxruntime MIT.
          </p>
        </div>
        <span className={`cpu-runtime-status status-${status}`} role="status">
          {ready ? <Check size={13} aria-hidden="true" /> : null}
          {status === 'error' ? <AlertTriangle size={13} aria-hidden="true" /> : null}
          {installing || cpu.loading ? (
            <Loader2 size={13} className="spin" aria-hidden="true" />
          ) : null}
          {ready
            ? 'CPU runtime ready'
            : installing
              ? 'Installing CPU runtime…'
              : status === 'error'
                ? 'CPU runtime error'
                : status === 'cancelled'
                  ? 'Install cancelled'
                  : cpu.loading && !runtime
                    ? 'Checking CPU runtime…'
                    : 'CPU runtime not installed'}
        </span>
      </div>

      {runtime || cpu.loading ? (
        <p className={`cpu-runtime-message${status === 'error' ? ' is-error' : ''}`} role={status === 'error' ? 'alert' : undefined}>
          {message}
        </p>
      ) : (
        <p className="cpu-runtime-message">Checking CPU runtime…</p>
      )}

      {status === 'error' ? (
        <p className="cpu-runtime-hint">
          Check your internet connection and free disk space, then retry. You can also refresh the
          status after fixing the problem.
        </p>
      ) : null}

      {installing ? (
        <div className="engine-progress">
          <div
            className="progress-track is-indeterminate"
            role="progressbar"
            aria-label="CPU runtime install progress"
            aria-valuetext={message}
          >
            <div className="progress-fill" />
          </div>
          <span className="engine-progress-text">{message}</span>
        </div>
      ) : null}

      <div className="hardware-actions">
        {showAction ? (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => void cpu.install()}
            disabled={cpu.busy}
          >
            {status === 'error' || status === 'cancelled' ? (
              <RefreshCw size={14} aria-hidden="true" />
            ) : (
              <Download size={14} aria-hidden="true" />
            )}
            {status === 'error' || status === 'cancelled'
              ? 'Retry CPU runtime'
              : 'Install CPU runtime'}
          </button>
        ) : null}
        {installing ? (
          <button
            type="button"
            className="btn btn-ghost btn-sm btn-amber"
            onClick={() => void cpu.cancel()}
            disabled={cpu.busy}
            aria-label="Cancel CPU runtime install"
          >
            Cancel
          </button>
        ) : null}
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => void cpu.refresh()}
          disabled={cpu.loading || cpu.busy}
        >
          <RefreshCw size={14} aria-hidden="true" /> Refresh CPU runtime
        </button>
        {cpu.error && runtime?.status !== 'error' ? (
          <span className="hardware-message" role="alert">{cpu.error}</span>
        ) : null}
      </div>
    </section>
  );
}
