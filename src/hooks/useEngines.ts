import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { loadEngines, saveEngines } from '../lib/storage';
import { DEFAULT_ENGINES, MockEngineService, type EngineService } from '../services/engineService';
import type { BackendStatus, EngineId, EngineInfo } from '../types';

export interface EngineSummary {
  ready: boolean;
  label: string;
  tone: 'lime' | 'amber' | 'checking';
  missing: EngineId[];
}

const ENGINE_NAMES: Record<EngineId, string> = {
  ffmpeg: 'FFmpeg',
  whisper: 'Whisper',
};

const ENGINE_IDS: EngineId[] = ['ffmpeg', 'whisper'];

function initialEngines(): Record<EngineId, EngineInfo> {
  const stored = loadEngines();
  if (stored) return stored;
  return {
    ffmpeg: { ...DEFAULT_ENGINES.ffmpeg },
    whisper: { ...DEFAULT_ENGINES.whisper },
  };
}

export function useEngines(service?: EngineService, backendStatus?: BackendStatus | null) {
  const serviceRef = useRef<EngineService>(service ?? new MockEngineService());
  const cancelledRef = useRef<Set<EngineId>>(new Set());
  const activeInstallsRef = useRef<Set<EngineId>>(new Set());
  const [engines, setEngines] = useState<Record<EngineId, EngineInfo>>(initialEngines);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const persist = useCallback((next: Record<EngineId, EngineInfo>) => {
    saveEngines(next);
  }, []);

  const update = useCallback(
    (id: EngineId, patch: Partial<EngineInfo>, save = false) => {
      setEngines((prev) => {
        const next = { ...prev, [id]: { ...prev[id], ...patch } };
        if (save) {
          // Never persist transient states for engines that are still being
          // checked or installed; keep their last settled status instead.
          const stored = loadEngines();
          const persisted = { ...next };
          for (const engineId of ENGINE_IDS) {
            const status = persisted[engineId].status;
            if (status === 'checking' || status === 'downloading' || status === 'installing') {
              persisted[engineId] = stored?.[engineId] ?? { ...DEFAULT_ENGINES[engineId] };
            }
          }
          persist(persisted);
        }
        return next;
      });
    },
    [persist],
  );

  const detect = useCallback(
    async (id: EngineId) => {
      update(id, { status: 'checking', error: undefined });
      try {
        const info = await serviceRef.current.detect(id);
        update(id, { ...info }, true);
      } catch (error) {
        update(
          id,
          {
            status: 'error',
            error:
              error instanceof Error && error.message
                ? error.message
                : 'Engine detection failed',
          },
          true,
        );
      }
    },
    [update],
  );

  const install = useCallback(
    async (id: EngineId) => {
      cancelledRef.current.delete(id);
      activeInstallsRef.current.add(id);
      update(id, { status: 'downloading', progress: 0, error: undefined });
      try {
        const info = await serviceRef.current.install(id, (percent) => {
          if (percent >= 100) {
            update(id, { status: 'installing', progress: 100 });
          } else {
            update(id, { status: 'downloading', progress: percent });
          }
        });
        if (info.status === 'installed') {
          update(id, { ...info, status: 'installed', progress: 100 }, true);
        } else if (info.status === 'missing') {
          update(
            id,
            {
              ...info,
              status: 'missing',
              progress: undefined,
              error: info.error ?? `${ENGINE_NAMES[id]} is not installed.`,
            },
            true,
          );
        } else {
          update(
            id,
            {
              ...info,
              status: 'error',
              progress: undefined,
              error: info.error ?? `${ENGINE_NAMES[id]} install did not complete.`,
            },
            true,
          );
        }
      } catch (error) {
        const aborted = error instanceof DOMException && error.name === 'AbortError';
        update(
          id,
          aborted
            ? { status: 'missing', progress: undefined }
            : {
                status: 'error',
                progress: undefined,
                error:
                  error instanceof Error && error.message
                    ? error.message
                    : 'Install failed. Check your connection and retry.',
              },
          true,
        );
      } finally {
        activeInstallsRef.current.delete(id);
      }
    },
    [update],
  );

  const cancel = useCallback((id: EngineId) => {
    cancelledRef.current.add(id);
    serviceRef.current.cancel(id);
  }, []);

  const installAll = useCallback(async () => {
    const missing = ENGINE_IDS.filter((id) => {
      const status = engines[id].status;
      return (
        status === 'missing' ||
        status === 'error' ||
        status === 'unknown' ||
        status === 'checking'
      );
    });
    for (const id of missing) {
      await install(id);
      if (cancelledRef.current.has(id)) break;
    }
  }, [engines, install]);

  useEffect(() => {
    const svc = serviceRef.current;
    if (typeof svc.watch !== 'function') return;
    if (backendStatus && !backendStatus.reachable) return;
    let disposed = false;
    const controller = new AbortController();
    const resume = async () => {
      for (const id of ENGINE_IDS) {
        if (activeInstallsRef.current.has(id)) continue;
        try {
          const info = await svc.detect(id, controller.signal);
          if (disposed) return;
          update(id, { ...info }, true);
          if (
            (info.status === 'downloading' || info.status === 'installing') &&
            typeof svc.watch === 'function'
          ) {
            activeInstallsRef.current.add(id);
            void svc
              .watch(id, (percent) => {
                update(id, { status: percent >= 100 ? 'installing' : 'downloading', progress: percent });
              }, controller.signal)
              .then((final) => {
                if (!disposed) update(id, { ...final, status: final.status === 'installed' ? 'installed' : final.status, progress: final.progress ?? 100 }, true);
              })
              .catch(() => {})
              .finally(() => activeInstallsRef.current.delete(id));
          }
        } catch {
          // Detection failure is surfaced by explicit detect actions.
        }
      }
    };
    void resume();
    return () => {
      disposed = true;
      controller.abort();
    };
  }, [update, backendStatus]);

  const summary = useMemo<EngineSummary>(() => {
    const checking = ENGINE_IDS.some((id) => engines[id].status === 'checking');
    if (checking) return { ready: false, label: 'Checking engines…', tone: 'checking', missing: [] };

    const missing = ENGINE_IDS.filter((id) => engines[id].status !== 'installed');
    if (missing.length === 0) return { ready: true, label: 'Engines ready', tone: 'lime', missing: [] };

    const label =
      missing.length === 1 ? `Set up ${ENGINE_NAMES[missing[0]]}` : 'Set up engines';
    return { ready: false, label, tone: 'amber', missing };
  }, [engines]);

  return {
    engines,
    summary,
    drawerOpen,
    setDrawerOpen,
    detect,
    install,
    cancel,
    installAll,
    backendStatus: backendStatus ?? null,
  };
}
