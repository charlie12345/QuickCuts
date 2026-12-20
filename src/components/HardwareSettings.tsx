import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, Cpu, Download, HardDrive, Loader2, RefreshCw, Save, Sparkles } from 'lucide-react';
import { apiFetch } from '../services/api';
import { HttpEngineService } from '../services/httpEngineService';
import { useCpuRuntime, type CpuRuntimeController } from '../hooks/useCpuRuntime';
import { CpuRuntimePanel, LicenseNotice, YuNetPanel } from './CpuRuntimePanel';
import type { EngineId, EngineInfo } from '../types';

export interface UserSettings {
  videoEncoder: string;
  transcriptionBackend: string;
  whisperModel: string;
  allowCpuFallback: boolean;
  allowTranscriptionFallback: boolean;
  setupCompleted: boolean;
}

export const DEFAULT_USER_SETTINGS: UserSettings = {
  videoEncoder: 'auto',
  transcriptionBackend: 'auto',
  whisperModel: 'base.en',
  allowCpuFallback: true,
  allowTranscriptionFallback: true,
  setupCompleted: false,
};

interface HardwareGpu {
  id: string;
  name: string;
  render_device?: string;
  renderDevice?: string;
  vaapi_encode?: boolean;
  vaapiEncode?: boolean;
  vaapi_error?: string | null;
  permissions?: string;
}

interface HardwareStatus {
  gpus?: HardwareGpu[];
  encoders?: { id: string; label: string; available: boolean; error?: string }[];
  selected?: { kind?: string; encoder?: string; device?: string; label?: string; error?: string };
}

interface TranscriptionStatus {
  selected?: { backend?: string; device?: string; fallbackReason?: string };
  backends?: { name: string; device: string; available: boolean; error?: string }[];
}

interface GpuSetupStatus {
  status?: string;
  ready?: boolean;
  phase?: string;
  progress?: number;
  progressKind?: string;
  progressNote?: string;
  totalIsEstimate?: boolean;
  downloadedBytes?: number;
  totalBytes?: number;
  error?: string | null;
  cancellable?: boolean;
  gpu?: { detected?: boolean; count?: number; names?: string[] };
  runtime?: {
    present?: boolean;
    ok?: boolean;
    path?: string;
    kind?: string;
    external?: boolean;
    torch?: string | null;
    hip?: string | null;
    downloadBytes?: number;
    diskBytes?: number;
    error?: string | null;
  };
  model?: {
    name?: string;
    path?: string;
    present?: boolean;
    integrity?: boolean;
    verified?: boolean;
    downloadBytes?: number;
  };
  requirements?: {
    downloadBytes?: number;
    diskBytes?: number;
    freeDiskBytes?: number;
    enoughDisk?: boolean;
    error?: string | null;
  };
  canInstall?: boolean;
  needsRepair?: boolean;
}

const GPU_PHASE_LABELS: Record<string, string> = {
  preparing: 'Preparing…',
  'preparing-runtime': 'Preparing runtime…',
  'downloading-runtime': 'Downloading ROCm runtime…',
  'installing-runtime': 'Installing ROCm runtime…',
  'verifying-runtime': 'Verifying ROCm runtime…',
  'activating-runtime': 'Activating ROCm runtime…',
  'downloading-model': 'Downloading GPU Whisper model…',
  'verifying-model': 'Verifying GPU Whisper model…',
  'verifying-inference': 'Verifying real GPU inference…',
  done: 'Ready',
};

const USER_SETTING_KEYS: (keyof UserSettings)[] = [
  'videoEncoder',
  'transcriptionBackend',
  'whisperModel',
  'allowCpuFallback',
  'allowTranscriptionFallback',
  'setupCompleted',
];

function normalizeUserSettings(data: Partial<UserSettings>): UserSettings {
  return {
    videoEncoder: data.videoEncoder ?? DEFAULT_USER_SETTINGS.videoEncoder,
    transcriptionBackend: data.transcriptionBackend ?? DEFAULT_USER_SETTINGS.transcriptionBackend,
    whisperModel: data.whisperModel ?? DEFAULT_USER_SETTINGS.whisperModel,
    allowCpuFallback: data.allowCpuFallback ?? DEFAULT_USER_SETTINGS.allowCpuFallback,
    allowTranscriptionFallback:
      data.allowTranscriptionFallback ?? DEFAULT_USER_SETTINGS.allowTranscriptionFallback,
    setupCompleted: data.setupCompleted ?? DEFAULT_USER_SETTINGS.setupCompleted,
  };
}

export async function fetchUserSettings(): Promise<UserSettings | null> {
  try {
    const response = await apiFetch('/settings');
    if (!response.ok) return null;
    const data = (await response.json()) as Partial<UserSettings>;
    return normalizeUserSettings(data);
  } catch {
    return null;
  }
}

export async function saveUserSettings(patch: Partial<UserSettings>): Promise<UserSettings | null> {
  try {
    // Only send the six hardware/setup fields. Never round-trip storageLocation
    // or other backend-only fields from a stale UI snapshot.
    const body: Partial<UserSettings> = {};
    for (const key of USER_SETTING_KEYS) {
      if (key in patch && patch[key] !== undefined) {
        (body as Record<string, unknown>)[key] = patch[key];
      }
    }
    const response = await apiFetch('/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!response.ok) return null;
    const data = (await response.json()) as Partial<UserSettings>;
    return normalizeUserSettings(data);
  } catch {
    return null;
  }
}

export function GpuSetupPanel({ whisperModel }: { whisperModel: string }) {
  const [status, setStatus] = useState<GpuSetupStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      const response = await apiFetch('/gpu-setup');
      if (response.ok) setStatus((await response.json()) as GpuSetupStatus);
    } catch {
      // GPU setup status is optional; CPU transcription still works.
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus, whisperModel]);

  useEffect(() => {
    if (!status?.cancellable) return;
    const timer = setInterval(() => {
      void loadStatus();
    }, 700);
    return () => clearInterval(timer);
  }, [status?.cancellable, loadStatus]);

  const install = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/gpu-setup/install', { method: 'POST' });
      if (!response.ok) throw new Error(`GPU setup failed (${response.status})`);
      setStatus((await response.json()) as GpuSetupStatus);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not start AMD GPU setup.');
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/gpu-setup/cancel', { method: 'POST' });
      if (response.ok) setStatus((await response.json()) as GpuSetupStatus);
    } catch {
      setMessage('Could not cancel AMD GPU setup.');
    } finally {
      setBusy(false);
    }
  };

  const gpuDetected = status?.gpu?.detected ?? false;
  const ready = status?.ready ?? false;
  const running = status?.cancellable ?? false;
  const phase = status?.phase ?? status?.status ?? '';
  const progress = Math.round(status?.progress ?? 0);
  const requirements = status?.requirements;
  const runtime = status?.runtime;
  const model = status?.model;
  const gpuNames = status?.gpu?.names ?? [];
  const statusCode = status?.status ?? '';

  let actionLabel = 'Install AMD GPU Support';
  if (statusCode === 'error' || status?.needsRepair) actionLabel = 'Repair AMD GPU Support';
  else if (statusCode === 'missing-model') actionLabel = 'Download GPU Whisper model';
  else if (statusCode === 'needs-verification') actionLabel = 'Verify AMD GPU Support';
  else if (statusCode === 'unsupported') actionLabel = 'Install AMD GPU Support';

  const canInstall = Boolean(status?.canInstall) && !running && !busy;
  const showInstall = !ready && gpuDetected && statusCode !== 'unsupported';

  return (
    <section className="gpu-setup-panel" aria-label="AMD GPU support">
      <h3 className="hardware-title">
        <Sparkles size={14} aria-hidden="true" /> AMD GPU support (ROCm Whisper)
      </h3>
      {!status ? (
        <p className="gpu-setup-note">Checking AMD GPU support…</p>
      ) : !gpuDetected ? (
        <p className="gpu-setup-note">
          No AMD GPU detected on this computer. CPU transcription remains available.
        </p>
      ) : (
        <>
          <p className="gpu-setup-note">
            {gpuNames.length > 0 ? gpuNames.join(' · ') : 'AMD GPU detected'}
          </p>
          {ready ? (
            <p className="gpu-setup-ready" role="status">
              <Check size={14} aria-hidden="true" /> Ready · ROCm Whisper verified with real GPU inference
              {runtime?.torch ? ` · torch ${runtime.torch}` : ''}
              {model?.name ? ` · model ${model.name}` : ''}
            </p>
          ) : null}
          {requirements ? (
            <p className="gpu-setup-requirements">
              Download: <strong>{formatBytes(requirements.downloadBytes ?? 0)}</strong>
              {' · '}Disk space needed: <strong>{formatBytes(requirements.diskBytes ?? 0)}</strong>
              {requirements.freeDiskBytes ? (
                <> · Free: {formatBytes(requirements.freeDiskBytes)}</>
              ) : null}
            </p>
          ) : null}
          {runtime && model ? (
            <p className="gpu-setup-breakdown">
              ROCm runtime download: {formatBytes(runtime.downloadBytes ?? 0)} (needs{' '}
              {formatBytes(runtime.diskBytes ?? 0)} on disk) · GPU model ({model.name}):{' '}
              {formatBytes(model.downloadBytes ?? 0)}
            </p>
          ) : null}
          <p className="engine-download-meta">
            ~5.2 GB runtime + model · PyTorch ROCm (BSD-3-Clause) · OpenAI Whisper (MIT) · SHA-256
            verified model download.
          </p>
          {requirements && requirements.enoughDisk === false ? (
            <p className="gpu-setup-warning" role="alert">
              <AlertTriangle size={14} aria-hidden="true" />{' '}
              {requirements.error ?? 'Not enough free disk space for AMD GPU support.'}{' '}
              Free space or choose another storage location in Storage, then retry.
            </p>
          ) : null}
          {running ? (
            <div className="engine-progress">
              <div
                className="progress-track"
                role="progressbar"
                aria-label="AMD GPU setup progress"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress}
              >
                <div className="progress-fill" style={{ width: `${progress}%` }} />
              </div>
              <span className="engine-progress-text">
                {GPU_PHASE_LABELS[phase] ?? phase} {progress}%
                {status?.totalBytes &&
                (phase === 'downloading-runtime' || phase === 'downloading-model')
                  ? ` · ${formatBytes(Math.min(status.downloadedBytes ?? 0, status.totalBytes))} / ${formatBytes(status.totalBytes)}${status.totalIsEstimate ? ' (estimated total)' : ''}`
                  : ''}
                {status?.progressKind === 'indeterminate' && !status?.totalBytes ? ' · indeterminate' : ''}
              </span>
            </div>
          ) : null}
          {status?.error ? (
            <p className="gpu-setup-error" role="alert">
              <AlertTriangle size={14} aria-hidden="true" /> {status.error}
            </p>
          ) : null}
          {statusCode === 'needs-verification' && !running ? (
            <p className="gpu-setup-note">
              Runtime and model are present. Run verification to confirm real GPU inference before using GPU transcription.
            </p>
          ) : null}
          {statusCode === 'missing-model' && !running ? (
            <p className="gpu-setup-note">
              ROCm runtime is ready. Download the GPU Whisper model ({model?.name}) to finish setup.
            </p>
          ) : null}
          <div className="hardware-actions">
            {showInstall ? (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void install()}
                disabled={!canInstall}
              >
                {running ? <Loader2 size={14} className="spin" aria-hidden="true" /> : <Download size={14} aria-hidden="true" />}
                {actionLabel}
              </button>
            ) : null}
            {running ? (
              <button
                type="button"
                className="btn btn-ghost btn-sm btn-amber"
                onClick={() => void cancel()}
                disabled={busy}
              >
                Cancel
              </button>
            ) : null}
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => void loadStatus()} disabled={busy}>
              <RefreshCw size={14} aria-hidden="true" /> Check GPU support
            </button>
            {message ? <span className="hardware-message">{message}</span> : null}
          </div>
        </>
      )}
    </section>
  );
}

export function HardwareSettingsPanel({
  settings,
  onChange,
  onSaved,
  refreshKey = 0,
}: {
  settings: UserSettings;
  onChange: (next: UserSettings) => void;
  onSaved?: (next: UserSettings) => void;
  refreshKey?: number;
}) {
  const [hardware, setHardware] = useState<HardwareStatus | null>(null);
  const [transcription, setTranscription] = useState<TranscriptionStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const loadStatus = async () => {
    try {
      const [hwResp, trResp] = await Promise.all([
        apiFetch('/hardware'),
        apiFetch('/transcription/status'),
      ]);
      if (hwResp.ok) setHardware((await hwResp.json()) as HardwareStatus);
      if (trResp.ok) setTranscription((await trResp.json()) as TranscriptionStatus);
    } catch {
      // Status is informational; settings still save independently.
    }
  };

  useEffect(() => {
    void loadStatus();
  }, [refreshKey]);

  const save = async () => {
    setSaving(true);
    setMessage(null);
    const saved = await saveUserSettings(settings);
    setSaving(false);
    if (!saved) {
      setMessage('Could not save settings. Check that the backend is running.');
      return;
    }
    onChange(saved);
    onSaved?.(saved);
    setMessage('Saved.');
    void loadStatus();
  };

  const gpus = hardware?.gpus ?? [];
  const encoders = hardware?.encoders ?? [];
  const gpuOptions = gpus.filter((gpu) => gpu.vaapi_encode ?? gpu.vaapiEncode ?? true);

  return (
    <section className="hardware-settings" aria-label="Hardware and model settings">
      <h3 className="hardware-title">
        <Cpu size={14} aria-hidden="true" /> Hardware &amp; models
      </h3>
      <div className="hardware-grid">
        <label>
          <span>Transcription</span>
          <select
            aria-label="Transcription backend"
            value={settings.transcriptionBackend}
            onChange={(event) => onChange({ ...settings, transcriptionBackend: event.target.value })}
          >
            <option value="auto">Automatic (GPU when available)</option>
            <option value="rocm">AMD GPU (ROCm Whisper)</option>
            <option value="cpu">CPU (faster-whisper)</option>
          </select>
        </label>
        <label>
          <span>Whisper model</span>
          <select
            aria-label="Whisper model"
            value={settings.whisperModel}
            onChange={(event) => onChange({ ...settings, whisperModel: event.target.value })}
          >
            <option value="tiny.en">Tiny English (fastest)</option>
            <option value="base.en">Base English (balanced)</option>
            <option value="small.en">Small English (more accurate)</option>
            <option value="medium.en">Medium English (slowest)</option>
          </select>
        </label>
        <label>
          <span>Video encoding</span>
          <select
            aria-label="Video encoder"
            value={settings.videoEncoder}
            onChange={(event) => onChange({ ...settings, videoEncoder: event.target.value })}
          >
            <option value="auto">Automatic (GPU when available)</option>
            {gpuOptions.map((gpu) => (
              <option key={gpu.id} value={gpu.render_device ?? gpu.renderDevice ?? gpu.id}>
                {gpu.name} ({gpu.render_device ?? gpu.renderDevice})
              </option>
            ))}
            <option value="libx264">CPU (libx264)</option>
          </select>
        </label>
      </div>

      <div className="hardware-checks">
        <label>
          <input
            type="checkbox"
            checked={settings.allowCpuFallback}
            onChange={(event) => onChange({ ...settings, allowCpuFallback: event.target.checked })}
          />
          Fall back to CPU encoding if GPU encoding fails
        </label>
        <label>
          <input
            type="checkbox"
            checked={settings.allowTranscriptionFallback}
            onChange={(event) => onChange({ ...settings, allowTranscriptionFallback: event.target.checked })}
          />
          Fall back to CPU transcription if GPU transcription fails
        </label>
      </div>

      <div className="hardware-status" role="status">
        {gpus.length === 0 ? (
          <p>No AMD GPU render devices detected. CPU encoding will be used.</p>
        ) : (
          <ul>
            {gpus.map((gpu) => (
              <li key={gpu.id}>
                {gpu.name} · {gpu.render_device ?? gpu.renderDevice} ·{' '}
                {(gpu.vaapi_encode ?? gpu.vaapiEncode) ? 'VAAPI verified' : gpu.vaapi_error ?? 'VAAPI unavailable'}
              </li>
            ))}
          </ul>
        )}
        {encoders.length > 0 ? (
          <p>
            Encoders: {encoders.filter((e) => e.available).map((e) => e.label).join(', ')}
          </p>
        ) : null}
        {transcription?.backends ? (
          <p>
            Transcription: {transcription.backends.map((b) => `${b.name} (${b.available ? 'ready' : 'unavailable'})`).join(' · ')}
          </p>
        ) : null}
      </div>

      <GpuSetupPanel whisperModel={settings.whisperModel} />

      <div className="hardware-actions">
        <button type="button" className="btn btn-primary btn-sm" onClick={() => void save()} disabled={saving}>
          <Save size={14} aria-hidden="true" /> {saving ? 'Saving…' : 'Save settings'}
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => void loadStatus()}>
          <RefreshCw size={14} aria-hidden="true" /> Refresh hardware
        </button>
        {message ? <span className="hardware-message">{message}</span> : null}
      </div>
    </section>
  );
}

export function SetupWizard({
  settings,
  onChange,
  onComplete,
  cpuRuntime,
  engines,
  onInstallAll,
  onCancel,
}: {
  settings: UserSettings;
  onChange: (next: UserSettings) => void;
  onComplete: (next: UserSettings) => void;
  cpuRuntime?: CpuRuntimeController;
  engines?: Record<EngineId, EngineInfo>;
  onInstallAll?: () => void | Promise<void>;
  onCancel?: (id: EngineId) => void;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [installingRecommended, setInstallingRecommended] = useState(false);
  const [recommendedError, setRecommendedError] = useState<string | null>(null);
  const [localEngines, setLocalEngines] = useState<Record<EngineId, EngineInfo> | null>(null);
  const [engineProgress, setEngineProgress] = useState<{ id: EngineId; percent: number } | null>(null);
  const [hardwareRefreshKey, setHardwareRefreshKey] = useState(0);
  const internalCpuRuntime = useCpuRuntime(!cpuRuntime);
  const cpu = cpuRuntime ?? internalCpuRuntime;
  const fallbackServiceRef = useRef(new HttpEngineService());
  const engineState = engines ?? localEngines;

  useEffect(() => {
    if (engines) return;
    let active = true;
    const service = fallbackServiceRef.current;
    void Promise.all([service.detect('ffmpeg'), service.detect('whisper')]).then(([ffmpeg, whisper]) => {
      if (active) setLocalEngines({ ffmpeg, whisper });
    });
    return () => {
      active = false;
    };
  }, [engines]);

  const installRecommended = async () => {
    if (installingRecommended) return;
    setInstallingRecommended(true);
    setRecommendedError(null);
    try {
      const runtime = await cpu.installAndWait();
      if (!runtime?.ready) return;
      if (onInstallAll) {
        await onInstallAll();
        setHardwareRefreshKey((key) => key + 1);
        return;
      }
      const service = fallbackServiceRef.current;
      for (const id of ['ffmpeg', 'whisper'] as EngineId[]) {
        let info = engineState?.[id];
        try {
          info = await service.detect(id);
        } catch {
          // Keep the last known status and try installing.
        }
        if (info?.status === 'installed') continue;
        setEngineProgress({ id, percent: 0 });
        const installed = await service.install(id, (percent) => setEngineProgress({ id, percent }));
        setLocalEngines((prev) => ({
          ffmpeg: prev?.ffmpeg ?? { id: 'ffmpeg', status: 'unknown' },
          whisper: prev?.whisper ?? { id: 'whisper', status: 'unknown' },
          [id]: installed,
        }));
        if (installed.status !== 'installed') {
          setRecommendedError(
            installed.error ?? `${id === 'ffmpeg' ? 'FFmpeg' : 'Whisper'} install did not complete. Retry.`,
          );
          return;
        }
      }
      setHardwareRefreshKey((key) => key + 1);
    } catch (err) {
      setRecommendedError(
        err instanceof Error && err.message
          ? err.message
          : 'Recommended setup did not complete. Check your connection and retry.',
      );
    } finally {
      setInstallingRecommended(false);
      setEngineProgress(null);
    }
  };

  const finish = async () => {
    setSaving(true);
    setError(null);
    const saved = await saveUserSettings({ ...settings, setupCompleted: true });
    setSaving(false);
    if (!saved) {
      setError('Could not save setup. Make sure the QuickCuts backend is running and try again.');
      return;
    }
    onComplete(saved);
  };

  const engineRows: { id: EngineId; label: string }[] = [
    { id: 'ffmpeg', label: 'FFmpeg' },
    { id: 'whisper', label: 'Whisper model' },
  ];

  return (
    <div className="setup-wizard" role="dialog" aria-modal="true" aria-label="QuickCuts setup">
      <div className="setup-card">
        <span className="setup-kicker">
          <Sparkles size={14} aria-hidden="true" /> First-run setup
        </span>
        <h1>Choose how QuickCuts runs on this computer</h1>
        <p>
          QuickCuts tests your GPU with a real encode before using it. You can change these choices later in Engines.
        </p>
        <section className="recommended-setup" aria-label="Recommended setup">
          <h3 className="hardware-title">
            <Download size={14} aria-hidden="true" /> Recommended setup
          </h3>
          <p className="cpu-runtime-note">
            One click installs the CPU runtime first, then FFmpeg and the Whisper model. The CPU
            runtime is required for vision (OpenCV) even when an AMD GPU handles transcription.
          </p>
          <ul className="recommended-list">
            <li>
              <span>
                CPU runtime (faster-whisper + OpenCV)
                <small className="engine-download-meta">
                  ~350 MB download (~900 MB disk) · PyPI · faster-whisper MIT, OpenCV Apache-2.0,
                  CTranslate2 MIT, PyAV BSD-3-Clause, onnxruntime MIT
                </small>
              </span>
              <strong>
                {cpu.runtime?.ready
                  ? 'Ready'
                  : cpu.runtime?.status === 'installing'
                    ? 'Installing…'
                    : cpu.runtime?.status === 'error'
                      ? 'Error'
                      : 'Not installed'}
              </strong>
            </li>
            {engineRows.map(({ id, label }) => {
              const info = engineState?.[id];
              const busy = info?.status === 'downloading' || info?.status === 'installing';
              const sizeLabel =
                id === 'ffmpeg'
                  ? '~61.5 MB (64.5 MB decimal / 61.5 MiB) · third-party FFmpeg-Builds · GPL-3.0-or-later (includes x264/x265 codecs)'
                  : `~145 MB for ${settings.whisperModel} · Hugging Face (SYSTRAN / OpenAI Whisper) · MIT`;
              return (
                <li key={id}>
                  <span>
                    {label}
                    <small className="engine-download-meta">{sizeLabel}</small>
                  </span>
                  <strong>
                    {info?.status === 'installed'
                      ? 'Ready'
                      : busy
                        ? `Installing… ${info?.progress ?? 0}%`
                        : info?.status === 'error'
                          ? 'Error'
                          : info?.status === 'unknown' || !info
                            ? 'Checking…'
                            : 'Not installed'}
                  </strong>
                </li>
              );
            })}
          </ul>
          {engineProgress ? (
            <div className="engine-progress">
              <div
                className="progress-track"
                role="progressbar"
                aria-label={`${engineProgress.id === 'ffmpeg' ? 'FFmpeg' : 'Whisper'} install progress`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={engineProgress.percent}
              >
                <div className="progress-fill" style={{ width: `${engineProgress.percent}%` }} />
              </div>
              <span className="engine-progress-text">{engineProgress.percent}%</span>
            </div>
          ) : null}
          <div className="hardware-actions">
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => void installRecommended()}
              disabled={installingRecommended || cpu.runtime?.status === 'installing'}
            >
              {installingRecommended || cpu.runtime?.status === 'installing' ? (
                <Loader2 size={14} className="spin" aria-hidden="true" />
              ) : (
                <Download size={14} aria-hidden="true" />
              )}
              Install recommended setup
            </button>
            {onCancel &&
            (engineState?.ffmpeg.status === 'downloading' ||
              engineState?.ffmpeg.status === 'installing' ||
              engineState?.whisper.status === 'downloading' ||
              engineState?.whisper.status === 'installing') ? (
              <button
                type="button"
                className="btn btn-ghost btn-sm btn-amber"
                onClick={() => {
                  if (engineState?.ffmpeg.status === 'downloading' || engineState?.ffmpeg.status === 'installing') {
                    onCancel('ffmpeg');
                  } else {
                    onCancel('whisper');
                  }
                }}
              >
                Cancel engine install
              </button>
            ) : null}
            {recommendedError ? (
              <span className="hardware-message" role="alert">{recommendedError}</span>
            ) : null}
          </div>
        </section>
        <CpuRuntimePanel controller={cpu} />
        <YuNetPanel />
        <HardwareSettingsPanel settings={settings} onChange={onChange} refreshKey={hardwareRefreshKey} />
        <LicenseNotice />
        {error ? <p className="setup-error" role="alert">{error}</p> : null}
        <div className="setup-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void finish()}
            disabled={
              saving ||
              installingRecommended ||
              cpu.runtime?.status === 'installing' ||
              engineState?.ffmpeg.status === 'downloading' ||
              engineState?.ffmpeg.status === 'installing' ||
              engineState?.whisper.status === 'downloading' ||
              engineState?.whisper.status === 'installing'
            }
          >
            {saving ? 'Saving…' : 'Save and continue'}
          </button>
        </div>
      </div>
    </div>
  );
}

interface StorageUsage {
  totalBytes: number;
  breakdown: { jobs: number; models: number; engines: number; runtimes: number };
  jobs: { id: string; sourceName: string; bytes: number; shortCount: number }[];
  disk: { freeBytes: number; totalBytes: number };
  storageLocation?: string;
  storageError?: string | null;
  migrationError?: string | null;
  migration?: {
    error?: string | null;
    pending?: boolean;
    completed?: boolean;
    components?: Record<string, { state?: string; error?: string | null }>;
  };
  paths?: { work?: string; models?: string; data?: string; storageRoot?: string };
}

interface StorageLocationInfo {
  location?: string;
  configuredLocation?: string;
  effectiveLocation?: string;
  defaultLocation?: string;
  freeBytes?: number;
  totalBytes?: number;
  available?: boolean;
  storageError?: string | null;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function StoragePanel({ onStorageChanged }: { onStorageChanged?: () => void } = {}) {
  const [usage, setUsage] = useState<StorageUsage | null>(null);
  const [locationInfo, setLocationInfo] = useState<StorageLocationInfo | null>(null);
  const [locationInput, setLocationInput] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const [response, locResponse] = await Promise.all([
        apiFetch('/storage'),
        apiFetch('/storage/location'),
      ]);
      if (response.ok) setUsage((await response.json()) as StorageUsage);
      if (locResponse.ok) {
        const info = (await locResponse.json()) as StorageLocationInfo;
        setLocationInfo(info);
        setLocationInput(info.location || '');
      }
    } catch {
      // Storage panel is optional when the backend is unreachable.
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const saveLocation = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/storage/location', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ location: locationInput.trim() }),
      });
      if (!response.ok) {
        let detail = `Could not save storage location (${response.status}).`;
        try {
          const body = (await response.json()) as { detail?: string };
          if (body.detail) detail = body.detail;
        } catch {
          // Keep generic message.
        }
        setMessage(detail);
        return;
      }
      setMessage('Storage location saved. Existing projects remain where they are.');
      await load();
      onStorageChanged?.();
    } catch {
      setMessage('Could not save storage location. Check that the backend is running.');
    } finally {
      setBusy(false);
    }
  };

  const resetLocation = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/storage/location', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ location: '' }),
      });
      if (!response.ok) {
        let detail = `Could not reset storage location (${response.status}).`;
        try {
          const body = (await response.json()) as { detail?: string };
          if (body.detail) detail = body.detail;
        } catch {
          // Keep generic message.
        }
        setMessage(detail);
        return;
      }
      setLocationInput('');
      setMessage('Storage location reset to default. Existing projects remain where they are.');
      await load();
      onStorageChanged?.();
    } catch {
      setMessage('Could not reset storage location. Check that the backend is running.');
    } finally {
      setBusy(false);
    }
  };

  const installLauncher = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/desktop/install', { method: 'POST' });
      if (!response.ok) {
        let detail = `Could not add launcher (${response.status}).`;
        try {
          const body = (await response.json()) as { detail?: string };
          if (body.detail) detail = body.detail;
        } catch {
          // Keep generic message.
        }
        setMessage(detail);
        return;
      }
      const data = (await response.json()) as { desktopFile?: string };
      setMessage(`Added QuickCuts to your applications menu${data.desktopFile ? ` (${data.desktopFile})` : ''}.`);
    } catch {
      setMessage('Could not add QuickCuts to the applications menu.');
    } finally {
      setBusy(false);
    }
  };

  const retryMigration = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/storage/migrate-legacy', { method: 'POST' });
      if (!response.ok) {
        let detail = `Could not retry legacy migration (${response.status}).`;
        try {
          const body = (await response.json()) as { detail?: string };
          if (body.detail) detail = body.detail;
        } catch {
          // Keep generic message.
        }
        setMessage(detail);
        return;
      }
      const result = (await response.json()) as { error?: string | null };
      setMessage(
        result.error
          ? `Legacy migration still failed: ${result.error}`
          : 'Legacy migration completed. Existing files were preserved.',
      );
      await load();
    } catch {
      setMessage('Could not retry legacy migration. Check that the backend is running.');
    } finally {
      setBusy(false);
    }
  };

  const cleanup = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch('/storage/cleanup', { method: 'POST' });
      if (response.ok) {
        const data = (await response.json()) as { removedBytes?: number; removedFiles?: number };
        setMessage(`Removed ${data.removedFiles ?? 0} cache files (${formatBytes(data.removedBytes ?? 0)}).`);
        await load();
      }
    } catch {
      setMessage('Could not clean caches.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="storage-panel" aria-label="Storage usage">
      <h3 className="hardware-title">
        <HardDrive size={14} aria-hidden="true" /> Storage
      </h3>
      {usage ? (
        <>
          <p className="storage-total">
            QuickCuts uses <strong>{formatBytes(usage.totalBytes)}</strong>
            {usage.disk.totalBytes > 0 ? ` · ${formatBytes(usage.disk.freeBytes)} free on disk` : ''}
          </p>
          <ul className="storage-breakdown">
            <li>Jobs &amp; clips: {formatBytes(usage.breakdown.jobs)}</li>
            <li>Models: {formatBytes(usage.breakdown.models)}</li>
            <li>Engines: {formatBytes(usage.breakdown.engines)}</li>
            <li>Runtimes: {formatBytes(usage.breakdown.runtimes)}</li>
          </ul>
          {usage.jobs.length > 0 ? (
            <ul className="storage-jobs">
              {usage.jobs.slice(0, 5).map((job) => (
                <li key={job.id}>
                  {job.sourceName} · {formatBytes(job.bytes)}
                </li>
              ))}
            </ul>
          ) : null}
          {usage.paths?.work ? (
            <p className="storage-total">Projects: {usage.paths.work}</p>
          ) : null}
        </>
      ) : (
        <p className="storage-total">Storage usage is available when the backend is connected.</p>
      )}
      {usage?.migrationError ? (
        <div className="gpu-setup-warning" role="alert">
          <p>
            <AlertTriangle size={14} aria-hidden="true" /> Legacy project migration failed: {usage.migrationError}
          </p>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => void retryMigration()}
            disabled={busy}
          >
            {busy ? 'Retrying…' : 'Retry legacy migration'}
          </button>
        </div>
      ) : null}
      {usage?.migration?.components ? (
        <p className="storage-total">
          Legacy migration:{' '}
          {Object.entries(usage.migration.components)
            .map(([name, entry]) => `${name} ${entry.state ?? 'never'}`)
            .join(' · ')}
        </p>
      ) : null}
      {locationInfo?.storageError || usage?.storageError ? (
        <div className="gpu-setup-warning" role="alert">
          <p>
            <AlertTriangle size={14} aria-hidden="true" />{' '}
            {locationInfo?.storageError ?? usage?.storageError}
          </p>
        </div>
      ) : null}
      <div className="storage-location">
        <label>
          <span>Models &amp; GPU runtime storage location</span>
          <input
            type="text"
            aria-label="Storage location"
            value={locationInput}
            placeholder={locationInfo?.defaultLocation ?? 'Default QuickCuts data folder'}
            onChange={(event) => setLocationInput(event.target.value)}
          />
        </label>
        <p className="storage-total">
          {locationInfo?.location
            ? `Current: ${locationInfo.location}`
            : `Current: default (${locationInfo?.defaultLocation ?? 'QuickCuts data folder'})`}
          {locationInfo?.totalBytes
            ? ` · ${formatBytes(locationInfo.freeBytes ?? 0)} free of ${formatBytes(locationInfo.totalBytes)}`
            : ''}
        </p>
        <p className="storage-total">
          Existing projects stay in their current folder and remain discoverable. QuickCuts never moves or deletes them automatically.
        </p>
        <div className="hardware-actions">
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => void saveLocation()} disabled={busy || !locationInput.trim()}>
            {busy ? 'Checking…' : 'Use this location'}
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => void resetLocation()}
            disabled={busy || (!locationInfo?.location && !locationInfo?.storageError)}
          >
            Reset to default
          </button>
        </div>
      </div>
      <div className="hardware-actions">
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => void installLauncher()} disabled={busy}>
          Add QuickCuts to applications menu
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => void cleanup()} disabled={busy}>
          {busy ? 'Cleaning…' : 'Clean regenerable caches'}
        </button>
        {message ? <span className="hardware-message">{message}</span> : null}
      </div>
    </section>
  );
}
