import type { EditorSettings, EngineId, EngineInfo } from '../types';

export const SETTINGS_KEY = 'clipforge.settings.v1';
export const ENGINES_KEY = 'clipforge.engines.v1';

export const DEFAULT_SETTINGS: EditorSettings = {
  styleId: 'bold-pop',
  lengthSec: 60,
  countMode: 'auto',
  customCount: 6,
  smartFraming: true,
};

const STYLE_IDS = new Set([
  'bold-pop',
  'karaoke',
  'word-reveal',
  'neon-pulse',
  'clean-lower',
  'comic-bounce',
  'typewriter',
  'glitch-cut',
  'gradient-wave',
  'spotlight',
]);

function readJson(key: string): unknown {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeJson(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage can be unavailable (private mode, quota); the app still works in memory.
  }
}

export function loadSettings(): EditorSettings {
  const parsed = readJson(SETTINGS_KEY);
  if (!parsed || typeof parsed !== 'object') return { ...DEFAULT_SETTINGS };
  const value = parsed as Partial<EditorSettings>;
  return {
    styleId: typeof value.styleId === 'string' && STYLE_IDS.has(value.styleId) ? value.styleId : DEFAULT_SETTINGS.styleId,
    lengthSec: value.lengthSec === 30 || value.lengthSec === 60 || value.lengthSec === 90 ? value.lengthSec : DEFAULT_SETTINGS.lengthSec,
    countMode: value.countMode === 'custom' ? 'custom' : 'auto',
    customCount: typeof value.customCount === 'number' && Number.isFinite(value.customCount) ? Math.max(1, Math.round(value.customCount)) : DEFAULT_SETTINGS.customCount,
    smartFraming: typeof value.smartFraming === 'boolean' ? value.smartFraming : DEFAULT_SETTINGS.smartFraming,
  };
}

export function saveSettings(settings: EditorSettings): void {
  writeJson(SETTINGS_KEY, settings);
}

function isEngineInfo(value: unknown, id: EngineId): value is EngineInfo {
  if (!value || typeof value !== 'object') return false;
  const info = value as Partial<EngineInfo>;
  return info.id === id && typeof info.status === 'string';
}

export function loadEngines(): Record<EngineId, EngineInfo> | null {
  const parsed = readJson(ENGINES_KEY);
  if (!parsed || typeof parsed !== 'object') return null;
  const value = parsed as Record<string, unknown>;
  if (!isEngineInfo(value.ffmpeg, 'ffmpeg') || !isEngineInfo(value.whisper, 'whisper')) return null;
  return { ffmpeg: value.ffmpeg, whisper: value.whisper };
}

export function saveEngines(engines: Record<EngineId, EngineInfo>): void {
  writeJson(ENGINES_KEY, engines);
}
