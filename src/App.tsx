import { useCallback, useEffect, useRef, useState } from 'react';
import './styles/global.css';
import { EngineDrawer } from './components/EngineDrawer';
import { SetupWizard, fetchUserSettings, type UserSettings } from './components/HardwareSettings';
import { ImportScreen } from './components/ImportScreen';
import { ProcessingScreen } from './components/ProcessingScreen';
import { ResultsScreen } from './components/ResultsScreen';
import { Toast, type ToastMessage } from './components/Toast';
import { TopBar } from './components/TopBar';
import { DEMO_CLIP_URL, DEMO_SOURCE } from './data/demoShorts';
import { useEngines } from './hooks/useEngines';
import { useCpuRuntime } from './hooks/useCpuRuntime';
import { saveShortToFolder } from './lib/download';
import { clampCustomCount, getShortCountBounds, resolveShortCount } from './lib/shorts';
import { loadSettings, saveSettings } from './lib/storage';
import { apiFetch, fetchBackendStatus, withAuthToken } from './services/api';
import { MockClipService, type ClipService } from './services/clipService';
import type { EngineService } from './services/engineService';
import { HttpClipService } from './services/httpClipService';
import { HttpEngineService } from './services/httpEngineService';
import type {
  BackendStatus,
  CaptionStyleSettings,
  EditorSettings,
  EngineId,
  PastJob,
  ProcessProgress,
  Short,
  SourceVideo,
  Step,
} from './types';

const ENGINE_NAMES: Record<EngineId, string> = { ffmpeg: 'FFmpeg', whisper: 'Whisper' };

interface DeletedShort {
  short: Short;
  index: number;
}

export interface AppProps {
  engineService?: EngineService;
  clipService?: ClipService;
  backendStatus?: BackendStatus;
}

export default function App({ engineService, clipService, backendStatus: backendStatusProp }: AppProps = {}) {
  const [fetchedBackendStatus, setFetchedBackendStatus] = useState<BackendStatus | null>(null);
  const backendStatus = backendStatusProp !== undefined ? backendStatusProp : fetchedBackendStatus;
  const backendReachableRef = useRef(false);
  backendReachableRef.current = Boolean(backendStatus?.reachable);
  const httpEngineServiceRef = useRef(new HttpEngineService());
  const engineServiceRef = useRef<EngineService>(
    engineService ?? {
      detect: async (id, signal) => {
        if (!backendReachableRef.current) return { id, status: 'missing' };
        return httpEngineServiceRef.current.detect(id, signal);
      },
      install: async (id, onProgress, signal) => {
        if (!backendReachableRef.current) {
          throw new Error('QuickCuts backend is unreachable.');
        }
        return httpEngineServiceRef.current.install(id, onProgress, signal);
      },
      cancel: (id) => httpEngineServiceRef.current.cancel(id),
    },
  );
  const engines = useEngines(engineServiceRef.current, backendStatus);
  const cpuRuntime = useCpuRuntime(Boolean(backendStatus?.reachable));
  const cpuRuntimeMissing = Boolean(
    cpuRuntime.runtime?.confirmed && !cpuRuntime.runtime.ready,
  );
  const enginesReady = engines.summary.ready && !cpuRuntimeMissing;
  const combinedSummary = cpuRuntimeMissing && engines.summary.ready
    ? { ready: false, label: 'Set up CPU runtime', tone: 'amber' as const, missing: [] as EngineId[] }
    : engines.summary;
  const [step, setStep] = useState<Step>('import');
  const [source, setSource] = useState<SourceVideo | null>(null);
  const [settings, setSettings] = useState<EditorSettings>(() => loadSettings());
  const [shorts, setShorts] = useState<Short[]>([]);
  const [activeShortId, setActiveShortId] = useState<string | null>(null);
  const [progress, setProgress] = useState<ProcessProgress | null>(null);
  const [toast, setToast] = useState<ToastMessage | null>(null);
  const [recentJobs, setRecentJobs] = useState<PastJob[]>([]);
  const [lastDeleted, setLastDeleted] = useState<DeletedShort | null>(null);
  const lastDeletedRef = useRef<(DeletedShort & { pending?: Promise<unknown> }) | null>(null);
  const [userSettings, setUserSettings] = useState<UserSettings | null>(null);
  const [hardwareRefreshKey, setHardwareRefreshKey] = useState(0);
  const toastCounter = useRef(0);
  const demoClipServiceRef = useRef(new MockClipService());
  const realClipServiceRef = useRef<ClipService>(clipService ?? new HttpClipService());
  const abortRef = useRef<AbortController | null>(null);
  const detectedRef = useRef(false);
  const currentJobIdRef = useRef<string | null>(null);
  const [canBackground, setCanBackground] = useState(false);
  const historyVersion = useRef(0);

  const refreshHistory = useCallback(async () => {
    const service = realClipServiceRef.current;
    if (!service.listJobs) return;
    const version = ++historyVersion.current;
    try {
      const jobs = await service.listJobs();
      if (version === historyVersion.current) setRecentJobs(jobs);
    } catch {
      // History is optional; keep the current list if the backend is unavailable.
    }
  }, []);

  const handleJobAction = useCallback(async (job: PastJob, action: 'cancel' | 'retry') => {
    const response = await apiFetch(`/jobs/${encodeURIComponent(job.id)}/${action}`, { method: 'POST' });
    await refreshHistory();
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new Error(body?.detail || `Could not ${action} job (${response.status})`);
    }
  }, [refreshHistory]);

  const refreshBackendStatus = useCallback(async () => {
    if (backendStatusProp !== undefined) return;
    const status = await fetchBackendStatus();
    setFetchedBackendStatus(status);
  }, [backendStatusProp]);

  useEffect(() => {
    void refreshBackendStatus();
  }, [refreshBackendStatus]);

  const hasActiveJobs = recentJobs.some(job => job.status === 'queued' || job.status === 'running');
  useEffect(() => {
    if (!backendStatus?.reachable || step !== 'import') return;
    void refreshHistory();
    window.addEventListener('focus', refreshHistory);
    return () => window.removeEventListener('focus', refreshHistory);
  }, [backendStatus?.reachable, refreshHistory, step]);

  useEffect(() => {
    if (!backendStatus?.reachable || step !== 'import') return;
    let stopped = false;
    let timer: number;
    const schedule = () => {
      timer = window.setTimeout(async () => {
        if (!document.hidden) await refreshHistory();
        if (!stopped) schedule();
      }, hasActiveJobs ? 2000 : 15000);
    };
    schedule();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [backendStatus?.reachable, hasActiveJobs, refreshHistory, step]);

  useEffect(() => {
    if (!engines.drawerOpen) return;
    void refreshBackendStatus();
  }, [engines.drawerOpen, refreshBackendStatus]);

  useEffect(() => {
    if (backendStatusProp !== undefined || !backendStatus?.reachable) return;
    let active = true;
    void fetchUserSettings().then((loaded) => {
      if (active && loaded) setUserSettings(loaded);
    });
    return () => {
      active = false;
    };
  }, [backendStatus?.reachable, backendStatusProp]);

  useEffect(() => {
    if (!backendStatus?.reachable) {
      detectedRef.current = false;
      return;
    }
    if (detectedRef.current) return;
    detectedRef.current = true;
    void engines.detect('ffmpeg');
    void engines.detect('whisper');
  }, [backendStatus?.reachable, engines.detect]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort('detach');
    };
  }, []);

  const showToast = useCallback((message: string, actionLabel?: string, onAction?: () => void) => {
    toastCounter.current += 1;
    setToast({ id: toastCounter.current, message, actionLabel, onAction });
  }, []);

  const dismissToast = useCallback(() => setToast(null), []);
  const closeEngines = useCallback(() => engines.setDrawerOpen(false), [engines.setDrawerOpen]);

  const handleSourceChange = useCallback((next: SourceVideo | null) => {
    setSource(next);
    if (!next) return;
    setSettings((current) => {
      const { cap } = getShortCountBounds(next.durationSec, current.lengthSec);
      const updated = { ...current, customCount: clampCustomCount(current.customCount, cap) };
      saveSettings(updated);
      return updated;
    });
  }, []);

  const updateSettings = useCallback(
    (patch: Partial<EditorSettings>) => {
      setSettings((prev) => {
        const next: EditorSettings = { ...prev, ...patch };
        if (patch.lengthSec !== undefined && patch.lengthSec !== prev.lengthSec && source) {
          const cap = getShortCountBounds(source.durationSec, next.lengthSec).cap;
          next.customCount = clampCustomCount(next.customCount, cap);
        }
        saveSettings(next);
        return next;
      });
    },
    [source],
  );

  const startProcessing = useCallback(() => {
    if (!source) return;
    const isDemo = source.id === DEMO_SOURCE.id;
    if (!isDemo && !backendStatus?.reachable) {
      showToast('Start the QuickCuts backend to clip your video.');
      return;
    }
    if (!isDemo && !enginesReady) {
      engines.setDrawerOpen(true);
      const names = engines.summary.missing.map((id) => ENGINE_NAMES[id]);
      if (cpuRuntimeMissing) names.push('CPU runtime');
      showToast(`Install ${names.join(' and ')} to start clipping.`);
      return;
    }

    const count = resolveShortCount(
      source.durationSec,
      settings.lengthSec,
      settings.countMode,
      settings.customCount,
    );
    if (count <= 0) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setStep('processing');
    setCanBackground(false);
    setProgress({
      percent: 0,
      stageIndex: 0,
      foundCount: 0,
      etaSec: 0,
      detail: source.youtubeUrl ? { phase: 'preparing' } : undefined,
    });

    const service = isDemo ? demoClipServiceRef.current : realClipServiceRef.current;
    const request = isDemo
      ? { source, settings, count, sourceKind: 'demo' as const }
      : { source, settings, count, sourceKind: 'real' as const,
          onUploaded: () => setCanBackground(true) };

    service
      .process(request, setProgress, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        currentJobIdRef.current =
          result.find((short) => short.jobId)?.jobId ??
          (service as { lastJobId?: string | null }).lastJobId ??
          null;
        setShorts(result);
        setActiveShortId(result[0]?.id ?? null);
        setProgress(null);
        setStep('results');
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof DOMException && error.name === 'AbortError') {
          setProgress(null);
          setStep('import');
          return;
        }
        setProgress(null);
        setStep('import');
        const message =
          error instanceof Error && error.message
            ? error.message
            : 'Something went wrong while finding shorts. Try again.';
        showToast(message);
      });
  }, [backendStatus?.reachable, engines, enginesReady, cpuRuntimeMissing, settings, showToast, source]);

  const cancelProcessing = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setProgress(null);
    setStep('import');
  }, []);

  const handleSelectShort = useCallback((id: string) => {
    setActiveShortId(id);
  }, []);

  const handleUndoDelete = useCallback(async () => {
    const deleted = lastDeletedRef.current;
    if (!deleted) return;
    const short = deleted.short;
    if (short.source === 'real' && short.jobId) {
      try {
        if (deleted.pending) await deleted.pending;
        const response = await apiFetch(
          `/jobs/${encodeURIComponent(short.jobId)}/shorts/${encodeURIComponent(short.id)}/restore`,
          { method: 'POST' },
        );
        if (!response.ok) throw new Error('restore failed');
      } catch {
        showToast('Could not restore that short. Refresh and try again.');
        return;
      }
    }
    if (lastDeletedRef.current !== deleted) return;
    lastDeletedRef.current = null;
    setLastDeleted(null);
    setShorts((prev) => {
      if (prev.some((item) => item.id === short.id)) return prev;
      const next = [...prev];
      next.splice(Math.min(deleted.index, next.length), 0, short);
      return next;
    });
    setActiveShortId(short.id);
    setToast(null);
  }, [showToast]);

  const handleDeleteShort = useCallback(
    (id: string) => {
      const index = shorts.findIndex((short) => short.id === id);
      if (index === -1) return;
      const short = shorts[index];
      let pending: Promise<unknown> | undefined;
      if (short.source === 'real' && short.jobId) {
        pending = apiFetch(
          `/jobs/${encodeURIComponent(short.jobId)}/shorts/${encodeURIComponent(short.id)}`,
          { method: 'DELETE' },
        ).catch(() => {});
      }
      const remaining = shorts.filter((item) => item.id !== id);
      const deleted = { short, index, pending };
      lastDeletedRef.current = deleted;
      setLastDeleted(deleted);
      setShorts(remaining);
      if (id === activeShortId) {
        const nextActive = remaining[index] ?? remaining[index - 1] ?? null;
        setActiveShortId(nextActive?.id ?? null);
      }
      showToast('Short deleted', 'Undo', handleUndoDelete);
    },
    [activeShortId, handleUndoDelete, shorts, showToast],
  );

  const handleDownloadShort = useCallback(
    async (short: Short) => {
      try {
        const downloadUrl =
          short.source === 'real' && short.jobId
            ? short.downloadUrl ??
              withAuthToken(`/api/jobs/${encodeURIComponent(short.jobId)}/shorts/${encodeURIComponent(short.id)}/download`)
            : short.videoUrl ?? DEMO_CLIP_URL;
        const result = await saveShortToFolder(short.fileName, downloadUrl);
        if (!result) return;
        const message =
          result.method === 'folder'
            ? `Saved to ${result.location}`
            : "Downloaded to your browser's Downloads folder";
        showToast(message);
      } catch {
        showToast('Download failed. Try again.');
      }
    },
    [showToast],
  );

  const handleCaptionStyleChange = useCallback(
    async (short: Short, style: CaptionStyleSettings) => {
      if (short.source === 'real' && short.jobId) {
        const service = realClipServiceRef.current;
        let updated: Partial<Short> | undefined;
        if (service.updateCaptionStyle) {
          updated = await service.updateCaptionStyle(short.jobId, short.id, style);
        } else {
          const response = await apiFetch(
            `/jobs/${encodeURIComponent(short.jobId)}/shorts/${encodeURIComponent(short.id)}/caption-style`,
            {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(style),
            },
          );
          if (!response.ok) {
            let detail: string | undefined;
            try {
              const body = (await response.json()) as { detail?: unknown };
              if (typeof body?.detail === 'string') detail = body.detail;
            } catch {
              // Ignore non-JSON error bodies.
            }
            throw new Error(detail ?? `Failed to update captions (${response.status})`);
          }
          const data = (await response.json()) as { short?: Partial<Short> };
          updated = data.short;
        }
        const needsVideoReload =
          updated?.captionsBaked !== false && short.captionsBaked !== false;
        setShorts((prev) =>
          prev.map((item) => {
            if (item.id !== short.id) return item;
            const baseUrl = (item.videoUrl ?? '').split('?')[0];
            return {
              ...item,
              ...updated,
              captionOffsetX: style.offsetX,
              captionOffsetY: style.offsetY,
              captionScale: style.scale,
              videoUrl:
                needsVideoReload && baseUrl ? `${baseUrl}?v=${Date.now()}` : item.videoUrl,
            };
          }),
        );
        return;
      }
      setShorts((prev) =>
        prev.map((item) =>
          item.id === short.id
            ? {
                ...item,
                captionOffsetX: style.offsetX,
                captionOffsetY: style.offsetY,
                captionScale: style.scale,
              }
            : item,
        ),
      );
    },
    [],
  );

  const handleOpenJob = useCallback((job: PastJob) => {
    abortRef.current?.abort();
    abortRef.current = null;
    currentJobIdRef.current = job.id;
    setSource({
      id: `job-${job.id}`,
      name: job.sourceName,
      durationSec: Math.max(0, ...job.shorts.map((short) => short.durationSec)),
      sizeBytes: 0,
    });
    setSettings(job.settings);
    saveSettings(job.settings);
    setShorts(job.shorts);
    setActiveShortId(job.shorts[0]?.id ?? null);
    setProgress(null);
    lastDeletedRef.current = null;
    setLastDeleted(null);
    setToast(null);
    setStep('results');
  }, []);

  const handleDeleteJob = useCallback(
    (job: PastJob) => {
      const service = realClipServiceRef.current;
      const remove = () => {
        historyVersion.current++;
        setRecentJobs((prev) => prev.filter((item) => item.id !== job.id));
      };
      if (service.deleteJob) {
        void service.deleteJob(job.id).then(remove).catch(() => {
          showToast('Could not delete that job. Try again.');
        });
      } else {
        void apiFetch(`/jobs/${encodeURIComponent(job.id)}`, { method: 'DELETE' })
          .then((response) => {
            if (!response.ok) throw new Error('delete failed');
            remove();
          })
          .catch(() => showToast('Could not delete that job. Try again.'));
      }
    },
    [showToast],
  );

  const handleStorageChanged = useCallback(() => {
    setHardwareRefreshKey((value) => value + 1);
    void refreshBackendStatus();
    void engines.detect('ffmpeg');
    void engines.detect('whisper');
    void fetchUserSettings().then((loaded) => {
      if (loaded) setUserSettings(loaded);
    });
  }, [engines, refreshBackendStatus]);

  const handleNewClip = useCallback(() => {
    abortRef.current?.abort('detach');
    abortRef.current = null;
    currentJobIdRef.current = null;
    setSource(null);
    setShorts([]);
    setActiveShortId(null);
    setProgress(null);
    lastDeletedRef.current = null;
    setLastDeleted(null);
    setToast(null);
    setStep('import');
  }, []);

  const missingEngineNames = engines.summary.missing.map((id) => ENGINE_NAMES[id]);
  if (cpuRuntimeMissing) missingEngineNames.push('CPU runtime');

  return (
    <div className="app-shell">
      <TopBar
        engineSummary={combinedSummary}
        onOpenEngines={() => engines.setDrawerOpen(true)}
        sourceName={step === 'results' ? source?.name : undefined}
        onNewClip={step === 'results' ? handleNewClip : undefined}
      />

      <main className="app-main">
        {backendStatusProp === undefined && backendStatus?.reachable && userSettings && !userSettings.setupCompleted ? (
          <SetupWizard
            settings={userSettings}
            onChange={setUserSettings}
            onComplete={(next) => {
              setUserSettings(next);
              setHardwareRefreshKey((key) => key + 1);
              void engines.detect('ffmpeg');
              void engines.detect('whisper');
              void cpuRuntime.refresh();
              void refreshBackendStatus();
            }}
            cpuRuntime={cpuRuntime}
            engines={engines.engines}
            onInstallAll={() => engines.installAll()}
            onCancel={engines.cancel}
          />
        ) : null}
        {step === 'import' ? (
          <ImportScreen
            source={source}
            onSourceChange={handleSourceChange}
            settings={settings}
            enginesReady={enginesReady}
            missingEngineNames={missingEngineNames}
            smartFraming={settings.smartFraming}
            onSmartFramingChange={(smartFraming) => updateSettings({ smartFraming })}
            backendReachable={backendStatus?.reachable}
            onSettingsChange={updateSettings}
            onStart={startProcessing}
            onOpenEngines={() => engines.setDrawerOpen(true)}
            recentJobs={recentJobs}
            onOpenJob={handleOpenJob}
            onJobAction={handleJobAction}
            onDeleteJob={handleDeleteJob}
          />
        ) : null}

        {step === 'processing' && progress && source ? (
          <ProcessingScreen
            sourceName={source.name}
            settings={settings}
            count={resolveShortCount(
              source.durationSec,
              settings.lengthSec,
              settings.countMode,
              settings.customCount,
            )}
            progress={progress}
            onCancel={cancelProcessing}
            onBackground={canBackground ? handleNewClip : undefined}
          />
        ) : null}

        {step === 'results' && source ? (
          <ResultsScreen
            sourceName={source.name}
            settings={settings}
            shorts={shorts}
            activeShortId={activeShortId}
            onSelect={handleSelectShort}
            onDelete={(short) => handleDeleteShort(short.id)}
            onDownload={(short) => void handleDownloadShort(short)}
            onCaptionStyleChange={handleCaptionStyleChange}
            onNewClip={handleNewClip}
            onUndoDelete={lastDeleted ? handleUndoDelete : undefined}
          />
        ) : null}
      </main>

      <footer className="app-footer">
        Imported videos are processed locally by the QuickCuts backend. The demo uses preview shorts.
      </footer>

      <EngineDrawer
        open={engines.drawerOpen}
        engines={engines.engines}
        backendStatus={backendStatus}
        onClose={closeEngines}
        onDetect={(id) => void engines.detect(id)}
        onInstall={(id) => void engines.install(id)}
        onCancel={engines.cancel}
        onInstallAll={() => void engines.installAll()}
        userSettings={userSettings}
        onUserSettingsChange={setUserSettings}
        onStorageChanged={handleStorageChanged}
        hardwareRefreshKey={hardwareRefreshKey}
        cpuRuntime={cpuRuntime}
      />

      <div className="toast-region" aria-live="polite">
        <Toast toast={toast} onDismiss={dismissToast} />
      </div>
    </div>
  );
}
