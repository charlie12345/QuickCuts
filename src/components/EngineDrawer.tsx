import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, Download, Loader2, RefreshCw, X } from 'lucide-react';
import { BACKEND_START_COMMAND } from '../services/api';
import type { BackendStatus, EngineId, EngineInfo } from '../types';
import { HardwareSettingsPanel, StoragePanel, type UserSettings } from './HardwareSettings';
import { CpuRuntimePanel, LicenseNotice, YuNetPanel } from './CpuRuntimePanel';
import { useCpuRuntime, type CpuRuntimeController } from '../hooks/useCpuRuntime';
import '../styles/engines.css';

export interface EngineDrawerProps {
  open: boolean;
  engines: Record<EngineId, EngineInfo>;
  backendStatus?: BackendStatus | null;
  onClose: () => void;
  onDetect: (id: EngineId) => void;
  onInstall: (id: EngineId) => void;
  onCancel: (id: EngineId) => void;
  onInstallAll: () => void;
  userSettings?: UserSettings | null;
  onUserSettingsChange?: (next: UserSettings) => void;
  onStorageChanged?: () => void;
  hardwareRefreshKey?: number;
  cpuRuntime?: CpuRuntimeController;
}

const ENGINE_META: Record<EngineId, { name: string; role: string; detail: string; download: string }> = {
  ffmpeg: {
    name: 'FFmpeg',
    role: 'Cuts and renders video',
    detail: 'Trims clips, reframes to 9:16, and burns captions into the final file. QuickCuts can install a verified build into your user data folder.',
    download:
      '~61.5 MB (64.5 MB decimal / 61.5 MiB) · third-party FFmpeg-Builds · GPL-3.0-or-later (includes x264/x265 codecs) · SHA-256 verified.',
  },
  whisper: {
    name: 'Whisper',
    role: 'Transcribes speech',
    detail: 'Turns audio into word-level timestamps so captions land on the beat.',
    download:
      '~145 MB for base.en · Hugging Face (SYSTRAN / OpenAI Whisper) · MIT · SHA-256 verified.',
  },
};

const WHISPER_MODEL_SIZES: Record<string, string> = {
  'tiny.en': '~75 MB',
  tiny: '~75 MB',
  'base.en': '~145 MB',
  base: '~145 MB',
  'small.en': '~484 MB',
  small: '~484 MB',
  'medium.en': '~1.53 GB',
  medium: '~1.53 GB',
  'large-v3': '~3.1 GB',
  large: '~3.1 GB',
};

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function statusLabel(info: EngineInfo): string {
  switch (info.status) {
    case 'installed':
      return info.version ? `Installed · ${info.version}` : 'Installed';
    case 'missing':
      return info.error ?? 'Not installed';
    case 'checking':
      return 'Checking…';
    case 'downloading':
      return `${info.phase === 'verifying' ? 'Verifying' : info.phase === 'extracting' ? 'Extracting' : info.phase === 'activating' ? 'Activating' : 'Downloading'}… ${info.progress ?? 0}%`;
    case 'installing':
      return 'Installing…';
    case 'error':
      return info.error ?? 'Something went wrong';
    default:
      return 'Unknown';
  }
}

function EngineCard({
  id,
  info,
  whisperModel,
  onDetect,
  onInstall,
  onCancel,
}: {
  id: EngineId;
  info: EngineInfo;
  whisperModel?: string;
  onDetect: (id: EngineId) => void;
  onInstall: (id: EngineId) => void;
  onCancel: (id: EngineId) => void;
}) {
  const meta = ENGINE_META[id];
  const busy = info.status === 'downloading' || info.status === 'installing';
  const installed = info.status === 'installed';
  const installable = true;

  return (
    <article className={`engine-card status-${info.status}`} aria-label={meta.name}>
      <div className="engine-card-head">
        <div>
          <h3 className="engine-name">{meta.name}</h3>
          <p className="engine-role">{meta.role}</p>
        </div>
        <span className="engine-status">
          {installed ? <Check size={13} aria-hidden="true" /> : null}
          {info.status === 'error' ? <AlertTriangle size={13} aria-hidden="true" /> : null}
          {info.status === 'checking' ? <Loader2 size={13} className="spin" aria-hidden="true" /> : null}
          {statusLabel(info)}
        </span>
      </div>

      <p className="engine-detail">{meta.detail}</p>
      <p className="engine-download-meta">
        {id === 'whisper' && whisperModel
          ? `~${(WHISPER_MODEL_SIZES[whisperModel] ?? '145 MB').replace(/^~/, '')} for ${whisperModel} · Hugging Face (SYSTRAN / OpenAI Whisper) · MIT · SHA-256 verified.`
          : meta.download}
      </p>

      {info.path ? <code className="engine-path">{info.path}</code> : null}
      {info.modelPath ? <code className="engine-path">{info.modelPath}</code> : null}

      {busy ? (
        <div className="engine-progress">
          <div
            className="progress-track"
            role="progressbar"
            aria-label={`${meta.name} install progress`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={info.progress ?? 0}
          >
            <div className="progress-fill" style={{ width: `${info.progress ?? 0}%` }} />
          </div>
          <span className="engine-progress-text">{info.progress ?? 0}%</span>
        </div>
      ) : null}

      <div className="engine-actions">
        {installable && info.status === 'missing' ? (
          <button type="button" className="btn btn-primary btn-sm" onClick={() => onInstall(id)}>
            <Download size={14} aria-hidden="true" />
            Install {meta.name}
          </button>
        ) : null}
        {installable && info.status === 'error' ? (
          <button type="button" className="btn btn-primary btn-sm" onClick={() => onInstall(id)}>
            <RefreshCw size={14} aria-hidden="true" />
            Retry {meta.name}
          </button>
        ) : null}
        {info.status === 'installed' || info.status === 'missing' || info.status === 'error' ? (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDetect(id)}>
            <RefreshCw size={14} aria-hidden="true" />
            Re-check {meta.name}
          </button>
        ) : null}
        {info.status === 'checking' ? (
          <button type="button" className="btn btn-ghost btn-sm" disabled>
            Checking…
          </button>
        ) : null}
        {busy ? (
          <button
            type="button"
            className="btn btn-ghost btn-sm btn-amber"
            onClick={() => onCancel(id)}
            aria-label={`Cancel ${meta.name} install`}
          >
            Cancel
          </button>
        ) : null}
      </div>
    </article>
  );
}

export function EngineDrawer({
  open,
  engines,
  backendStatus,
  onClose,
  onDetect,
  onInstall,
  onCancel,
  onInstallAll,
  userSettings,
  onUserSettingsChange,
  onStorageChanged,
  hardwareRefreshKey = 0,
  cpuRuntime,
}: EngineDrawerProps) {
  const internalCpuRuntime = useCpuRuntime(!cpuRuntime);
  const cpu = cpuRuntime ?? internalCpuRuntime;
  const [installingRecommended, setInstallingRecommended] = useState(false);
  const asideRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== 'Tab') return;
      const root = asideRef.current;
      if (!root) return;
      const focusables = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;
      if (event.shiftKey) {
        if (active === first || !root.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !root.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const isInstallable = (_id: EngineId, info: EngineInfo) =>
    info.status === 'missing' || info.status === 'error';
  const runtimeNeedsInstall =
    cpu.runtime?.status === 'missing' ||
    cpu.runtime?.status === 'error' ||
    cpu.runtime?.status === 'cancelled';
  const hasMissing =
    isInstallable('ffmpeg', engines.ffmpeg) ||
    isInstallable('whisper', engines.whisper) ||
    runtimeNeedsInstall;
  const engineBusy =
    engines.ffmpeg.status === 'downloading' ||
    engines.ffmpeg.status === 'installing' ||
    engines.whisper.status === 'downloading' ||
    engines.whisper.status === 'installing';
  const busy = engineBusy || cpu.runtime?.status === 'installing' || installingRecommended;

  const installRecommended = async () => {
    if (busy) return;
    setInstallingRecommended(true);
    try {
      if (!cpu.runtime?.ready) {
        const result = await cpu.installAndWait();
        if (!result?.ready) return;
      }
      onInstallAll();
    } finally {
      setInstallingRecommended(false);
    }
  };

  return (
    <div className="drawer-root">
      <div className="drawer-overlay" onClick={onClose} aria-hidden="true" />
      <aside ref={asideRef} className="engine-drawer" role="dialog" aria-modal="true" aria-label="Engines">
        <header className="drawer-head">
          <div>
            <h2 className="drawer-title">Engines</h2>
            <p className="drawer-sub">QuickCuts runs these locally on your machine.</p>
          </div>
          <button ref={closeRef} type="button" className="icon-btn" onClick={onClose} aria-label="Close engines">
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <div className="drawer-body">
          {backendStatus ? (
            <div
              className={`backend-status ${backendStatus.reachable ? 'is-reachable' : 'is-unreachable'}`}
              role="status"
            >
              {backendStatus.reachable ? (
                <p>
                  Backend connected
                  {backendStatus.version ? ` · ${backendStatus.version}` : ''}
                </p>
              ) : (
                <>
                  <p>Backend unreachable. Start it with:</p>
                  <code>{BACKEND_START_COMMAND}</code>
                </>
              )}
            </div>
          ) : (
            <div className="backend-status is-checking" role="status">
              <p>Checking backend…</p>
            </div>
          )}
          <CpuRuntimePanel controller={cpu} compact />
          {(['ffmpeg', 'whisper'] as EngineId[]).map((id) => (
            <EngineCard
              key={id}
              id={id}
              info={engines[id]}
              whisperModel={userSettings?.whisperModel}
              onDetect={onDetect}
              onInstall={onInstall}
              onCancel={onCancel}
            />
          ))}
          <YuNetPanel />
          {userSettings && onUserSettingsChange ? (
            <HardwareSettingsPanel
              settings={userSettings}
              onChange={onUserSettingsChange}
              refreshKey={hardwareRefreshKey}
            />
          ) : null}
          {backendStatus?.reachable ? <StoragePanel onStorageChanged={onStorageChanged} /> : null}
          <LicenseNotice />
        </div>

        <footer className="drawer-foot">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void installRecommended()}
            disabled={!hasMissing || busy}
          >
            {busy ? (
              <Loader2 size={15} className="spin" aria-hidden="true" />
            ) : (
              <Download size={15} aria-hidden="true" />
            )}
            Install all (recommended)
          </button>
          <p className="drawer-note">
            Installs the CPU runtime first, then FFmpeg and the Whisper model. The CPU runtime is
            required for vision (OpenCV) even when an AMD GPU handles transcription.
          </p>
        </footer>
      </aside>
    </div>
  );
}
