import { useCallback, useEffect, useRef, useState } from 'react';
import {
  cancelCpuRuntime,
  defaultCpuRuntimeMessage,
  fetchCpuRuntime,
  installCpuRuntime,
  type CpuRuntimeInfo,
} from '../services/cpuRuntimeService';

const POLL_MS = 300;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export interface CpuRuntimeController {
  runtime: CpuRuntimeInfo | null;
  loading: boolean;
  busy: boolean;
  error: string | null;
  loadFailed: boolean;
  refresh: () => Promise<CpuRuntimeInfo | null>;
  install: () => Promise<CpuRuntimeInfo | null>;
  cancel: () => Promise<CpuRuntimeInfo | null>;
  installAndWait: () => Promise<CpuRuntimeInfo | null>;
}

export function useCpuRuntime(enabled = true): CpuRuntimeController {
  const [runtime, setRuntime] = useState<CpuRuntimeInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const mountedRef = useRef(true);
  const runtimeRef = useRef<CpuRuntimeInfo | null>(null);
  const cancelRequestedRef = useRef(false);

  const apply = useCallback((info: CpuRuntimeInfo) => {
    runtimeRef.current = info;
    if (mountedRef.current) {
      setRuntime(info);
      setLoadFailed(false);
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const refresh = useCallback(async (): Promise<CpuRuntimeInfo | null> => {
    if (!enabled) return null;
    setLoading(true);
    try {
      const info = await fetchCpuRuntime();
      apply(info);
      if (mountedRef.current) setError(null);
      return info;
    } catch (err) {
      const message = errorMessage(err, 'Could not check CPU runtime. Check that the backend is running.');
      if (mountedRef.current) {
        setLoadFailed(true);
        setError(message);
        const failed: CpuRuntimeInfo = {
          status: 'error',
          ready: false,
          message,
        };
        runtimeRef.current = failed;
        setRuntime(failed);
      }
      return null;
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [apply, enabled]);

  useEffect(() => {
    if (!enabled) return;
    void refresh();
  }, [enabled, refresh]);

  const install = useCallback(async (): Promise<CpuRuntimeInfo | null> => {
    cancelRequestedRef.current = false;
    setBusy(true);
    setError(null);
    try {
      const info = await installCpuRuntime();
      apply(info);
      return info;
    } catch (err) {
      const message = errorMessage(err, 'Could not start CPU runtime install. Check your connection and retry.');
      if (mountedRef.current) {
        setError(message);
        const failed: CpuRuntimeInfo = { status: 'error', ready: false, message };
        runtimeRef.current = failed;
        setRuntime(failed);
      }
      return null;
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }, [apply]);

  const cancel = useCallback(async (): Promise<CpuRuntimeInfo | null> => {
    cancelRequestedRef.current = true;
    setBusy(true);
    setError(null);
    try {
      const info = await cancelCpuRuntime();
      apply(info);
      return info;
    } catch (err) {
      const message = errorMessage(err, 'Could not cancel CPU runtime install. Try again.');
      if (mountedRef.current) setError(message);
      return null;
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }, [apply]);

  const waitForSettled = useCallback(async (): Promise<CpuRuntimeInfo | null> => {
    let current = runtimeRef.current;
    while (
      current?.status === 'installing' &&
      mountedRef.current &&
      !cancelRequestedRef.current
    ) {
      await sleep(POLL_MS);
      if (!mountedRef.current || cancelRequestedRef.current) break;
      try {
        const info = await fetchCpuRuntime();
        apply(info);
        current = info;
      } catch (err) {
        const message = errorMessage(err, 'Lost connection while installing CPU runtime. Refresh and retry.');
        if (mountedRef.current) {
          setError(message);
          const failed: CpuRuntimeInfo = { status: 'error', ready: false, message };
          runtimeRef.current = failed;
          setRuntime(failed);
        }
        return runtimeRef.current;
      }
    }
    return runtimeRef.current ?? current;
  }, [apply]);

  const installAndWait = useCallback(async (): Promise<CpuRuntimeInfo | null> => {
    const current = runtimeRef.current;
    if (current?.ready) return current;
    if (current?.status === 'installing') return waitForSettled();
    const started = await install();
    if (!started) return runtimeRef.current;
    if (started.status === 'installing') return waitForSettled();
    return started;
  }, [install, waitForSettled]);

  useEffect(() => {
    if (!enabled || runtime?.status !== 'installing') return;
    let disposed = false;
    const timer = setInterval(() => {
      void fetchCpuRuntime()
        .then((info) => {
          if (!disposed && mountedRef.current) apply(info);
        })
        .catch((err) => {
          if (disposed || !mountedRef.current) return;
          const message = errorMessage(err, 'Lost connection while installing CPU runtime. Refresh and retry.');
          setError(message);
          const failed: CpuRuntimeInfo = { status: 'error', ready: false, message };
          runtimeRef.current = failed;
          setRuntime(failed);
        });
    }, POLL_MS);
    return () => {
      disposed = true;
      clearInterval(timer);
    };
  }, [apply, enabled, runtime?.status]);

  return {
    runtime,
    loading,
    busy,
    error,
    loadFailed,
    refresh,
    install,
    cancel,
    installAndWait,
  };
}

export function cpuRuntimeStatusMessage(runtime: CpuRuntimeInfo | null): string {
  if (!runtime) return 'Checking CPU runtime…';
  return runtime.message || defaultCpuRuntimeMessage(runtime.status);
}
