# Clipforge Front-End Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the complete local front-end for Clipforge: import a video, pick an animated caption style, length, and short count, watch simulated processing, then preview, download, or delete vertical shorts in a Pulse-styled theater + queue.

**Architecture:** A single-page Vite + React + TypeScript app with a three-step state machine (`import | processing | results`) owned by `App`. Pure logic lives in `src/lib`, mock services behind interfaces live in `src/services`, and presentational components live in `src/components`. No backend, router, or state library.

**Tech Stack:** Vite, React 19, TypeScript, plain CSS with custom properties, `lucide-react`, `@fontsource-variable/inter`, Vitest, React Testing Library, jsdom.

**Spec:** `docs/superpowers/specs/2026-12-14-clipforge-frontend-design.md`

## Global Constraints

- Project root is `<repo>`; all paths below are relative to it.
- Front-end only: no backend, server, native shell, or real clipping/engine installation.
- Pulse tokens: background `#0A0A0D`, panel `#111116`, card `#17171C`, border `#26262E`, strong border `#3A3A46`, text `#F7F7F8`, muted `#8A8A96`, faint `#5F5F6B`, lime `#C8FF3D`, violet `#7C5CFF`, amber `#F5B544`, danger `#FF6B6B`.
- Short lengths are exactly `30 | 60 | 90`; vertical format is locked 9:16.
- Count rules: if `D < L` then cap 0 and auto 0; otherwise `cap = clamp(floor(D / (L * 1.5)), 1, 12)` and `auto = clamp(round(D / (L * 7)), 1, min(10, cap))`.
- Ten caption style ids: `bold-pop`, `karaoke`, `word-reveal`, `neon-pulse`, `clean-lower`, `comic-bounce`, `typewriter`, `glitch-cut`, `gradient-wave`, `spotlight`.
- Demo clip is 90 seconds at 9:16; demo short offsets are constrained to `0..(90 - L)` and playback stops at `startAtSec + L`.
- Default engine state on first run: FFmpeg installed (`v7.1.1`), Whisper missing.
- Every icon-only control needs an `aria-label`; respect `prefers-reduced-motion`.
- Commit after every task. Use Conventional Commit messages as given.

## Review Focus

1. **Undecodable video file** — importing an MKV/HEVC/corrupt file must show an inline error, keep any previous source, and never produce `NaN` duration or counts.
2. **Short source + length changes** — a 70s video with 60s selected must allow 1 short; a 50s video with 60s selected must disable the CTA and explain why; custom counts clamp on every length change.
3. **Deleting the active short, then Undo** — playback must stop, selection moves to the next/previous short, empty state appears when none remain, and Undo restores the short at its original index and makes it active.
4. **Cancelling an engine install mid-download** — timers must stop, status returns to `missing`, and no late progress/completion event may overwrite it.
5. **Download picker cancelled or unavailable** — cancelling the folder picker must do nothing; a missing File System Access API must fall back to an anchor download; a failed fetch must show an error toast, never success.

---

### Task 1: Scaffold the Vite + React + TypeScript project and Pulse tokens

**Files:**
- Create: `package.json`, `index.html`, `vite.config.ts`, `tsconfig.json`, `tsconfig.node.json`, `.gitignore`
- Create: `src/main.tsx`, `src/App.tsx`, `src/styles/global.css`, `src/test/setup.ts`, `src/test/smoke.test.tsx`

**Interfaces:**
- Consumes: nothing.
- Produces: runnable app shell, `npm run dev`, `npm run build`, `npm run test`; CSS variables `--bg`, `--panel`, `--card`, `--border`, `--border-strong`, `--text`, `--muted`, `--faint`, `--lime`, `--violet`, `--amber`, `--danger`, `--radius-sm`, `--radius-md`, `--radius-lg`.

- [ ] **Step 1: Create the project files**

`package.json` scripts: `"dev": "vite"`, `"build": "tsc -b && vite build"`, `"preview": "vite preview"`, `"test": "vitest run"`, `"test:watch": "vitest"`. Dependencies: `react`, `react-dom`, `lucide-react`, `@fontsource-variable/inter`. Dev dependencies: `vite`, `@vitejs/plugin-react`, `typescript`, `@types/react`, `@types/react-dom`, `vitest`, `jsdom`, `@testing-library/react`, `@testing-library/jest-dom`, `@testing-library/user-event`.

`vite.config.ts` uses `defineConfig` from `vitest/config`, the React plugin, and `test: { environment: 'jsdom', setupFiles: './src/test/setup.ts' }`.

`src/test/setup.ts` imports `@testing-library/jest-dom/vitest` and calls `afterEach(cleanup)` from `@testing-library/react`.

`src/styles/global.css` defines the Pulse tokens from Global Constraints, resets box-sizing/margins, sets the Inter font stack, body background/color, focus-visible lime outline, and a `.sr-only` utility.

`src/App.tsx` for this task renders only `<main className="app-shell"><h1>Clipforge</h1></main>`.

- [ ] **Step 2: Install dependencies and initialize git**

Run: `cd <repo> && git init && npm install`
Expected: `node_modules/` and `package-lock.json` exist; git repo initialized.

- [ ] **Step 3: Write the smoke test**

```tsx
// src/test/smoke.test.tsx
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import App from '../App';

describe('App', () => {
  it('renders the Clipforge shell', () => {
    render(<App />);
    expect(screen.getByRole('heading', { name: 'Clipforge' })).toBeInTheDocument();
  });
});
```

- [ ] **Step 4: Run tests and build**

Run: `npm test && npm run build`
Expected: 1 test passes; build completes with no TypeScript errors.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "chore: scaffold Vite React TypeScript app with Pulse tokens"
```

---

### Task 2: Domain types, short-count rules, and formatting helpers

**Files:**
- Create: `src/types.ts`, `src/lib/shorts.ts`, `src/test/shorts.test.ts`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `CaptionStyleId`, `ShortLength`, `CountMode`, `SourceVideo`, `EditorSettings`, `CaptionLine`, `Short`, `EngineId`, `EngineStatus`, `EngineInfo`, `Step`, `CaptionStyle`, `ProcessRequest`, `ProcessProgress`, `DemoTrack` in `src/types.ts`.
  - `getShortCountBounds(durationSec: number, lengthSec: ShortLength): { cap: number; auto: number; canMake: boolean }`
  - `resolveShortCount(durationSec: number, lengthSec: ShortLength, mode: CountMode, customCount: number): number`
  - `clampCustomCount(value: number, cap: number): number`
  - `formatDuration(totalSec: number): string` (`0:58`, `42:00`, `1:02:03`)
  - `formatFileSize(bytes: number): string` (`1.4 GB`, `240 MB`)
  - `slugifyTitle(title: string): string`
  - `shortFileName(title: string, lengthSec: ShortLength, index: number): string` → `clipforge-<slug>-<length>s-<index+1>.mp4`

- [ ] **Step 1: Write the failing tests**

```ts
// src/test/shorts.test.ts
import { describe, expect, it } from 'vitest';
import { clampCustomCount, formatDuration, formatFileSize, getShortCountBounds, resolveShortCount, shortFileName, slugifyTitle } from '../lib/shorts';

describe('short count rules', () => {
  it('matches the spec examples for a 42 minute video', () => {
    expect(getShortCountBounds(2520, 30)).toEqual({ cap: 12, auto: 10, canMake: true });
    expect(getShortCountBounds(2520, 60)).toEqual({ cap: 12, auto: 6, canMake: true });
    expect(getShortCountBounds(2520, 90)).toEqual({ cap: 12, auto: 4, canMake: true });
  });
  it('allows one short when the source is between L and 1.5L', () => {
    expect(getShortCountBounds(70, 60)).toEqual({ cap: 1, auto: 1, canMake: true });
  });
  it('refuses when the source is shorter than the selected length', () => {
    expect(getShortCountBounds(50, 60)).toEqual({ cap: 0, auto: 0, canMake: false });
    expect(resolveShortCount(50, 60, 'auto', 6)).toBe(0);
    expect(resolveShortCount(50, 60, 'custom', 6)).toBe(0);
  });
  it('resolves auto and clamps custom counts', () => {
    expect(resolveShortCount(2520, 60, 'auto', 99)).toBe(6);
    expect(resolveShortCount(2520, 60, 'custom', 99)).toBe(12);
    expect(resolveShortCount(2520, 60, 'custom', 0)).toBe(1);
    expect(clampCustomCount(7.6, 12)).toBe(8);
    expect(clampCustomCount(5, 0)).toBe(0);
  });
});

describe('formatting', () => {
  it('formats durations and file sizes', () => {
    expect(formatDuration(58)).toBe('0:58');
    expect(formatDuration(2520)).toBe('42:00');
    expect(formatDuration(3723)).toBe('1:02:03');
    expect(formatFileSize(1_400_000_000)).toBe('1.4 GB');
    expect(formatFileSize(240_000_000)).toBe('240 MB');
  });
  it('builds safe file names', () => {
    expect(slugifyTitle('The 5-second rule!')).toBe('the-5-second-rule');
    expect(shortFileName('Starting is messy', 60, 0)).toBe('clipforge-starting-is-messy-60s-1.mp4');
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/shorts.test.ts`
Expected: FAIL because `src/lib/shorts.ts` does not exist.

- [ ] **Step 3: Implement types and helpers**

`src/types.ts` defines the types listed in Interfaces. `Short.captionLines` is `CaptionLine[]`; `EngineInfo` includes optional `version`, `path`, `modelPath`, `progress`, `error`.

`src/lib/shorts.ts` implements the formulas exactly as in Global Constraints. `formatDuration` pads seconds to two digits and includes hours only when needed. `formatFileSize` uses decimal units (1000-based) with one decimal for GB and whole numbers for MB. `slugifyTitle` lowercases, replaces non-alphanumerics with `-`, trims dashes, and falls back to `short` when empty.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/test/shorts.test.ts`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/types.ts src/lib/shorts.ts src/test/shorts.test.ts
git commit -m "feat: add domain types and short count rules"
```

---

### Task 3: Caption styles, caption timing, demo shorts, and demo clip

**Files:**
- Create: `src/data/captionStyles.ts`, `src/lib/captions.ts`, `src/data/demoShorts.ts`, `src/test/captions.test.ts`, `src/test/demoShorts.test.ts`
- Create: `public/demo/demo-short.mp4`

**Interfaces:**
- Consumes: `CaptionStyle`, `CaptionStyleId`, `CaptionLine`, `Short`, `ShortLength`, `DemoTrack`, `SourceVideo` from `src/types.ts`; `shortFileName` from `src/lib/shorts.ts`.
- Produces:
  - `CAPTION_STYLES: CaptionStyle[]` (exactly 10, in spec table order, each with `sampleLines: string[]` of 3 lines).
  - `buildCaptionLines(lines: string[], durationSec: number): CaptionLine[]`
  - `getActiveCaption(lines: CaptionLine[], currentTimeSec: number): { line: CaptionLine; lineIndex: number; wordIndex: number; words: string[] } | null`
  - `DEMO_SOURCE: SourceVideo`, `DEMO_CLIP_URL = '/demo/demo-short.mp4'`, `DEMO_CLIP_DURATION_SEC = 90`, `DEMO_TRACKS: DemoTrack[]` (12, sorted by score desc), `buildDemoShorts(count: number, lengthSec: ShortLength, styleId: CaptionStyleId): Short[]`.

- [ ] **Step 1: Write the failing tests**

```ts
// src/test/captions.test.ts
import { describe, expect, it } from 'vitest';
import { CAPTION_STYLES } from '../data/captionStyles';
import { buildCaptionLines, getActiveCaption } from '../lib/captions';

describe('caption styles', () => {
  it('ships ten unique styles in spec order', () => {
    expect(CAPTION_STYLES.map(s => s.id)).toEqual([
      'bold-pop', 'karaoke', 'word-reveal', 'neon-pulse', 'clean-lower',
      'comic-bounce', 'typewriter', 'glitch-cut', 'gradient-wave', 'spotlight',
    ]);
    expect(new Set(CAPTION_STYLES.map(s => s.id)).size).toBe(10);
  });
});

describe('caption timing', () => {
  it('fills the duration with ordered, proportional lines', () => {
    const cues = buildCaptionLines(['Short line', 'A much longer caption line here'], 10);
    expect(cues).toHaveLength(2);
    expect(cues[0].startSec).toBe(0);
    expect(cues[1].endSec).toBe(10);
    expect(cues[0].endSec).toBe(cues[1].startSec);
    expect(cues[1].endSec - cues[1].startSec).toBeGreaterThan(cues[0].endSec - cues[0].startSec);
  });
  it('finds the active line and word', () => {
    const cues = buildCaptionLines(['one two three four', 'five six'], 10);
    const active = getActiveCaption(cues, 1);
    expect(active?.lineIndex).toBe(0);
    expect(active?.words).toEqual(['one', 'two', 'three', 'four']);
    expect(active?.wordIndex).toBeGreaterThanOrEqual(0);
    expect(active?.wordIndex).toBeLessThan(4);
    expect(getActiveCaption(cues, 99)?.lineIndex).toBe(1);
    expect(getActiveCaption([], 1)).toBeNull();
  });
});
```

```ts
// src/test/demoShorts.test.ts
import { describe, expect, it } from 'vitest';
import { DEMO_TRACKS, buildDemoShorts } from '../data/demoShorts';

describe('demo shorts', () => {
  it('has twelve tracks sorted by hook score', () => {
    expect(DEMO_TRACKS).toHaveLength(12);
    expect(DEMO_TRACKS[0]).toMatchObject({ title: 'Starting is messy', hookScore: 92 });
    expect(DEMO_TRACKS.map(t => t.hookScore)).toEqual([...DEMO_TRACKS.map(t => t.hookScore)].sort((a, b) => b - a));
  });
  it('builds the requested count with bounded start offsets', () => {
    const shorts = buildDemoShorts(6, 60, 'bold-pop');
    expect(shorts).toHaveLength(6);
    expect(shorts[0].fileName).toBe('clipforge-starting-is-messy-60s-1.mp4');
    for (const s of shorts) {
      expect(s.durationSec).toBe(60);
      expect(s.startAtSec).toBeGreaterThanOrEqual(0);
      expect(s.startAtSec).toBeLessThanOrEqual(30);
      expect(s.captionLines.at(-1)?.endSec).toBe(60);
    }
  });
  it('starts every 90 second short at zero', () => {
    expect(buildDemoShorts(4, 90, 'karaoke').every(s => s.startAtSec === 0)).toBe(true);
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/captions.test.ts src/test/demoShorts.test.ts`
Expected: FAIL because modules do not exist.

- [ ] **Step 3: Implement caption data, timing, and demo shorts**

`src/data/captionStyles.ts` exports the 10 styles with the exact names, tags, and descriptions from spec §2.4. Sample lines should be short enough to fit a 9:16 tile (2–5 words per line).

`src/lib/captions.ts`: `buildCaptionLines` weights each line by `Math.max(1, line.trim().length)`, distributes `durationSec` proportionally, and guarantees the last line ends at `durationSec`. `getActiveCaption` returns the line containing `currentTimeSec` (clamped to the last line at or past the end), splits on whitespace, and computes `wordIndex = Math.min(words.length - 1, Math.floor(((t - start) / (end - start)) * words.length))`.

`src/data/demoShorts.ts`: `DEMO_SOURCE = { id: 'demo', name: 'podcast-ep-142.mp4', durationSec: 2520, sizeBytes: 1_400_000_000 }`. `DEMO_TRACKS` first six titles/scores: Starting is messy 92, The one habit 88, First 100 videos 85, Stop waiting 81, The ugly draft 78, Younger self 74. Additional six: The 5-second rule, Why consistency wins, Your first fan, The feedback loop, Burnout is a signal, Ship before ready (scores 72, 70, 68, 66, 64, 62). Each track has 4–6 caption lines and a distinct CSS `linear-gradient(...)` string. `buildDemoShorts` slices the first `count` tracks, computes `maxStart = DEMO_CLIP_DURATION_SEC - lengthSec`, uses `startAtSec = maxStart === 0 ? 0 : Math.round((index * maxStart) / Math.max(1, count - 1))`, builds caption lines for `lengthSec`, and sets `id: 'short-${index + 1}'`, `fileName: shortFileName(track.title, lengthSec, index)`.

- [ ] **Step 4: Generate the demo clip**

Run:
```bash
mkdir -p public/demo
ffmpeg -hide_banner -loglevel error -y \
  -f lavfi -i "gradients=s=540x960:c0=0x2a1b5e:c1=0x7c5cff:c2=0xff7a59:c3=0x0a0a0d:n=4:speed=0.02:duration=90:rate=24" \
  -vf "format=yuv420p" -c:v libx264 -preset veryfast -crf 28 -movflags +faststart -an \
  public/demo/demo-short.mp4
ffprobe -v error -show_entries format=duration -of csv=p=0 public/demo/demo-short.mp4
```
Expected: duration prints `90.000000`; file size is roughly 1–2 MB.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/test/captions.test.ts src/test/demoShorts.test.ts`
Expected: all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add src/data src/lib/captions.ts src/test/captions.test.ts src/test/demoShorts.test.ts public/demo/demo-short.mp4
git commit -m "feat: add caption styles, timing, demo shorts, and demo clip"
```

---

### Task 4: Engine service, default state, and persistence

**Files:**
- Create: `src/lib/storage.ts`, `src/services/engineService.ts`, `src/test/engineService.test.ts`

**Interfaces:**
- Consumes: `EngineId`, `EngineInfo`, `EditorSettings` from `src/types.ts`.
- Produces:
  - `DEFAULT_SETTINGS: EditorSettings` (`bold-pop`, 60, `auto`, custom 6).
  - `DEFAULT_ENGINES: Record<EngineId, EngineInfo>` (FFmpeg installed v7.1.1 at `~/.clipforge/engines/ffmpeg/ffmpeg`; Whisper missing at `~/.clipforge/engines/whisper/whisper-cli`, model `~/.clipforge/engines/whisper/models/ggml-base.en.bin`).
  - `loadSettings()`, `saveSettings(settings)`, `loadEngines()`, `saveEngines(engines)`.
  - `interface EngineService { detect(id, signal?): Promise<EngineInfo>; install(id, onProgress, signal?): Promise<EngineInfo>; cancel(id): void }`
  - `class MockEngineService implements EngineService` with constructor `(timings?: { detectMs?: number; downloadMs?: number; installMs?: number })`; defaults 500 / 3000 / 400 ms.

- [ ] **Step 1: Write the failing tests**

```ts
// src/test/engineService.test.ts
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_ENGINES, MockEngineService } from '../services/engineService';
import { loadEngines, loadSettings, saveEngines, saveSettings } from '../lib/storage';

beforeEach(() => { localStorage.clear(); vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe('engine defaults and storage', () => {
  it('starts with ffmpeg installed and whisper missing', () => {
    expect(DEFAULT_ENGINES.ffmpeg.status).toBe('installed');
    expect(DEFAULT_ENGINES.whisper.status).toBe('missing');
    expect(loadEngines()).toBeNull();
    expect(loadSettings().styleId).toBe('bold-pop');
  });
  it('round-trips settings and engines', () => {
    saveSettings({ ...loadSettings(), lengthSec: 90, countMode: 'custom', customCount: 4 });
    saveEngines({ ...DEFAULT_ENGINES, whisper: { ...DEFAULT_ENGINES.whisper, status: 'installed' } });
    expect(loadSettings().lengthSec).toBe(90);
    expect(loadEngines()?.whisper.status).toBe('installed');
  });
});

describe('MockEngineService', () => {
  it('detects the default state', async () => {
    const svc = new MockEngineService({ detectMs: 10 });
    const promise = svc.detect('whisper');
    await vi.advanceTimersByTimeAsync(10);
    await expect(promise).resolves.toMatchObject({ id: 'whisper', status: 'missing' });
  });
  it('installs whisper with progress and completes', async () => {
    const svc = new MockEngineService({ downloadMs: 100, installMs: 20 });
    const progress: number[] = [];
    const promise = svc.install('whisper', p => progress.push(p));
    await vi.advanceTimersByTimeAsync(60);
    expect(progress.at(-1)).toBeGreaterThan(0);
    expect(progress.at(-1)).toBeLessThan(100);
    await vi.advanceTimersByTimeAsync(80);
    await expect(promise).resolves.toMatchObject({ id: 'whisper', status: 'installed', progress: 100 });
  });
  it('cancels an in-flight install without completing later', async () => {
    const svc = new MockEngineService({ downloadMs: 100, installMs: 20 });
    const progress: number[] = [];
    const promise = svc.install('whisper', p => progress.push(p));
    await vi.advanceTimersByTimeAsync(40);
    svc.cancel('whisper');
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
    const count = progress.length;
    await vi.advanceTimersByTimeAsync(200);
    expect(progress.length).toBe(count);
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/engineService.test.ts`
Expected: FAIL because modules do not exist.

- [ ] **Step 3: Implement storage and MockEngineService**

`storage.ts` wraps `localStorage` in try/catch, validates parsed shapes loosely, and falls back to defaults/null. Keys: `clipforge.settings.v1`, `clipforge.engines.v1`.

`MockEngineService` keeps an `AbortController` per engine. `detect` waits `detectMs` then returns the stored engine state if installed, otherwise the default. `install` rejects immediately if already installed; otherwise emits progress on a tick of `Math.max(10, Math.min(100, downloadMs / 20))` ms from 0 to 100 over `downloadMs`, waits `installMs`, and resolves with `status: 'installed', progress: 100`. On abort, clear timers and reject with `new DOMException('Install cancelled', 'AbortError')`. `cancel(id)` aborts that engine's controller. `install` should not write to localStorage itself; the hook owns persistence.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/test/engineService.test.ts`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/lib/storage.ts src/services/engineService.ts src/test/engineService.test.ts
git commit -m "feat: add engine service and local persistence"
```

---

### Task 5: Clip service and download helper

**Files:**
- Create: `src/services/clipService.ts`, `src/lib/download.ts`, `src/test/clipService.test.ts`, `src/test/download.test.ts`

**Interfaces:**
- Consumes: `ProcessRequest`, `ProcessProgress`, `Short` from `src/types.ts`; `buildDemoShorts` from `src/data/demoShorts.ts`.
- Produces:
  - `interface ClipService { process(request: ProcessRequest, onProgress: (p: ProcessProgress) => void, signal?: AbortSignal): Promise<Short[]> }`
  - `class MockClipService implements ClipService` with constructor `(timings?: { totalMs?: number })`, default 9000ms.
  - `interface DownloadDeps { picker?: () => Promise<FileSystemDirectoryHandle>; fetcher?: (url: string) => Promise<Blob>; triggerBrowserDownload?: (fileName: string, blobUrl: string) => void }`
  - `interface SaveResult { location: string; method: 'folder' | 'browser' }`
  - `saveShortToFolder(fileName: string, blobUrl: string, deps?: DownloadDeps): Promise<SaveResult | null>`

- [ ] **Step 1: Write the failing tests**

```ts
// src/test/clipService.test.ts
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MockClipService } from '../services/clipService';
import { DEMO_SOURCE } from '../data/demoShorts';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const request = { source: DEMO_SOURCE, settings: { styleId: 'bold-pop' as const, lengthSec: 60 as const, countMode: 'auto' as const, customCount: 6 }, count: 6 };

describe('MockClipService', () => {
  it('emits staged progress and resolves the requested shorts', async () => {
    const svc = new MockClipService({ totalMs: 900 });
    const events: number[] = [];
    const promise = svc.process(request, p => events.push(p.stageIndex));
    await vi.advanceTimersByTimeAsync(950);
    const shorts = await promise;
    expect(shorts).toHaveLength(6);
    expect(new Set(events)).toEqual(new Set([0, 1, 2, 3]));
    expect(events.at(-1)).toBe(3);
  });
  it('rejects with AbortError when cancelled', async () => {
    const svc = new MockClipService({ totalMs: 900 });
    const controller = new AbortController();
    const promise = svc.process(request, () => {}, controller.signal);
    await vi.advanceTimersByTimeAsync(100);
    controller.abort();
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
  });
});
```

```ts
// src/test/download.test.ts
import { describe, expect, it, vi } from 'vitest';
import { saveShortToFolder } from '../lib/download';

describe('saveShortToFolder', () => {
  it('writes the file into the chosen folder', async () => {
    const writes: Blob[] = [];
    const dir = {
      name: 'Shorts',
      getFileHandle: vi.fn(async () => ({ createWritable: async () => ({ write: async (b: Blob) => writes.push(b), close: async () => {} }) })),
    } as unknown as FileSystemDirectoryHandle;
    const result = await saveShortToFolder('clipforge-test.mp4', '/demo/demo-short.mp4', {
      picker: async () => dir,
      fetcher: async () => new Blob(['video'], { type: 'video/mp4' }),
    });
    expect(result).toEqual({ location: 'Shorts/clipforge-test.mp4', method: 'folder' });
    expect(writes).toHaveLength(1);
  });
  it('returns null when the picker is cancelled', async () => {
    const result = await saveShortToFolder('a.mp4', '/demo/demo-short.mp4', {
      picker: async () => { throw new DOMException('cancelled', 'AbortError'); },
      fetcher: async () => new Blob(['x']),
    });
    expect(result).toBeNull();
  });
  it('falls back to a browser download when no picker exists', async () => {
    const trigger = vi.fn();
    const result = await saveShortToFolder('a.mp4', '/demo/demo-short.mp4', { triggerBrowserDownload: trigger });
    expect(result).toEqual({ location: 'Downloads', method: 'browser' });
    expect(trigger).toHaveBeenCalledWith('a.mp4', '/demo/demo-short.mp4');
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/clipService.test.ts src/test/download.test.ts`
Expected: FAIL because modules do not exist.

- [ ] **Step 3: Implement MockClipService and download helper**

`MockClipService.process` ticks every 50ms. Stage boundaries at 0–2.5s (0), 2.5–4.5s (1), 4.5–7.5s (2), 7.5–9s (3), scaled by `totalMs`. `percent = round(elapsed / totalMs * 100)`, `etaSec = ceil((totalMs - elapsed) / 1000)`, `foundCount` climbs from 0 to `request.count` during stage 1 and stays at `request.count` afterward. On completion resolve `buildDemoShorts(request.count, request.settings.lengthSec, request.settings.styleId)`. Abort clears the interval and rejects with `DOMException('Processing cancelled', 'AbortError')`.

`download.ts`: resolve `picker` from deps or `window.showDirectoryPicker` when present. If a picker exists, fetch the blob (deps.fetcher or `fetch`), write via `getFileHandle(fileName, { create: true })` + `createWritable()`, return `{ location: `${handle.name}/${fileName}`, method: 'folder' }`. AbortError from the picker returns `null`. If no picker exists, call deps.triggerBrowserDownload or create an `<a href={blobUrl} download={fileName}>`, click it, remove it, and return `{ location: 'Downloads', method: 'browser' }`. Fetch/write errors propagate.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/test/clipService.test.ts src/test/download.test.ts`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/services/clipService.ts src/lib/download.ts src/test/clipService.test.ts src/test/download.test.ts
git commit -m "feat: add mock clip processing and local download helper"
```

---

### Task 6: CaptionPreview and StylePicker

**Files:**
- Create: `src/components/CaptionPreview.tsx`, `src/components/StylePicker.tsx`, `src/styles/captions.css`, `src/test/captionUi.test.tsx`

**Interfaces:**
- Consumes: `CaptionStyleId`, `CaptionLine` from `src/types.ts`; `CAPTION_STYLES`; `buildCaptionLines`, `getActiveCaption`.
- Produces:
  - `CaptionPreview({ styleId, lines, currentTimeSec, durationSec, playing = true, className }: CaptionPreviewProps)`
  - `StylePicker({ value, onChange }: { value: CaptionStyleId; onChange: (id: CaptionStyleId) => void })`

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/captionUi.test.tsx
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CaptionPreview } from '../components/CaptionPreview';
import { StylePicker } from '../components/StylePicker';

describe('CaptionPreview', () => {
  it('marks the active word and hides future words for word-reveal', () => {
    const { container } = render(
      <CaptionPreview styleId="word-reveal" lines={['one two three four']} currentTimeSec={0.1} durationSec={4} />,
    );
    expect(container.querySelector('.word.is-active')).toHaveTextContent('one');
    expect(container.querySelectorAll('.word.is-future')).toHaveLength(3);
  });
});

describe('StylePicker', () => {
  it('shows all ten styles and reports a selection', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<StylePicker value="bold-pop" onChange={onChange} />);
    expect(screen.getAllByRole('button')).toHaveLength(10);
    expect(screen.getByRole('button', { name: /Bold Pop/ })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: /Glitch Cut/ }));
    expect(onChange).toHaveBeenCalledWith('glitch-cut');
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/captionUi.test.tsx`
Expected: FAIL because components do not exist.

- [ ] **Step 3: Implement CaptionPreview and its CSS**

`CaptionPreview` computes cues with `useMemo` and active line/word with `getActiveCaption`. It renders `aria-hidden="true"` and class `caption-preview caption-${styleId}` plus `is-paused` when `playing` is false. The active line renders as `<div className="caption-line" key={lineIndex}>`; each word is `<span className={`word ${state}`}>` where state is `is-past`, `is-active`, or `is-future`. For `clean-lower`, wrap the line in `.caption-plate`. For `glitch-cut`, add `data-text={active.line.text}` on the line. For `comic-bounce`, each word is a block. For `typewriter`, add a `.caption-cursor` element after the active word.

`src/styles/captions.css` gives each style a distinct look using the Pulse palette:
- `bold-pop`: heavy uppercase white text with dark shadow; `.is-active` gets lime background, near-black text, slight scale/rotate.
- `karaoke`: words dim white; `.is-past` and `.is-active` lime.
- `word-reveal`: `.is-future` hidden; `.is-active` slides up.
- `neon-pulse`: uppercase white with violet/pink glow; `.is-active` brighter.
- `clean-lower`: left-aligned dark translucent plate with lime top bar, sentence case.
- `comic-bounce`: words as bordered sticker blocks with offset shadow; `.is-active` hops/tilts.
- `typewriter`: monospace, future hidden, active word reveals with `clip-path` steps and a blinking lime cursor.
- `glitch-cut`: active line jitters with cyan/magenta `text-shadow` and a `::before`/`::after` using `data-text`.
- `gradient-wave`: text filled with a moving lime-to-violet gradient via `background-clip: text`.
- `spotlight`: all words dim; `.is-active` bright white with a radial glow behind it.

Add `@media (prefers-reduced-motion: reduce)` rules that disable transform/clip animations and keep only color/opacity changes.

- [ ] **Step 4: Implement StylePicker**

`StylePicker` holds `const [t, setT] = useState(0)` and a 100ms interval that sets `t` to `(prev + 0.1) % 4`. It renders a `<div className="style-grid" role="group" aria-label="Caption style">` of `<button type="button" className="style-tile" aria-pressed={style.id === value} onClick={() => onChange(style.id)}>` tiles. Each tile contains a 16:10 preview stage with `<CaptionPreview styleId={style.id} lines={style.sampleLines} currentTimeSec={t} durationSec={4} />`, plus name, tag, and description. Import `src/styles/captions.css` from `CaptionPreview.tsx`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/test/captionUi.test.tsx`
Expected: all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add src/components/CaptionPreview.tsx src/components/StylePicker.tsx src/styles/captions.css src/test/captionUi.test.tsx
git commit -m "feat: add animated caption previews and style picker"
```

---

### Task 7: TopBar, EngineDrawer, and useEngines

**Files:**
- Create: `src/components/TopBar.tsx`, `src/components/EngineDrawer.tsx`, `src/hooks/useEngines.ts`, `src/styles/engines.css`, `src/test/enginesUi.test.tsx`

**Interfaces:**
- Consumes: `EngineId`, `EngineInfo` from `src/types.ts`; `DEFAULT_ENGINES`, `MockEngineService`; `loadEngines`, `saveEngines`.
- Produces:
  - `EngineSummary { ready: boolean; label: string; tone: 'lime' | 'amber' | 'checking'; missing: EngineId[] }`
  - `useEngines(service?: EngineService): { engines: Record<EngineId, EngineInfo>; summary: EngineSummary; drawerOpen: boolean; setDrawerOpen: (open: boolean) => void; detect: (id: EngineId) => Promise<void>; install: (id: EngineId) => Promise<void>; cancel: (id: EngineId) => void; installAll: () => Promise<void> }`
  - `TopBar({ engineSummary, onOpenEngines, sourceName, onNewClip })`
  - `EngineDrawer({ open, engines, onClose, onDetect, onInstall, onCancel, onInstallAll })`

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/enginesUi.test.tsx
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { useEngines } from '../hooks/useEngines';
import { EngineDrawer } from '../components/EngineDrawer';
import { MockEngineService } from '../services/engineService';

beforeEach(() => localStorage.clear());

describe('useEngines', () => {
  it('starts with whisper missing and installs it', async () => {
    const { result } = renderHook(() => useEngines(new MockEngineService({ detectMs: 1, downloadMs: 10, installMs: 1 })));
    expect(result.current.summary).toMatchObject({ ready: false, label: 'Set up Whisper', tone: 'amber' });
    await act(async () => { await result.current.install('whisper'); });
    expect(result.current.engines.whisper.status).toBe('installed');
    expect(result.current.summary).toMatchObject({ ready: true, label: 'Engines ready', tone: 'lime' });
  });
});

describe('EngineDrawer', () => {
  it('closes on Escape and shows engine actions', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<EngineDrawer open engines={{ ffmpeg: { id: 'ffmpeg', status: 'installed', version: 'v7.1.1' }, whisper: { id: 'whisper', status: 'missing' } }} onClose={onClose} onDetect={() => {}} onInstall={() => {}} onCancel={() => {}} onInstallAll={() => {}} />);
    expect(screen.getByRole('dialog', { name: /engines/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /install whisper/i })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/enginesUi.test.tsx`
Expected: FAIL because modules do not exist.

- [ ] **Step 3: Implement useEngines**

Initialize from `loadEngines() ?? DEFAULT_ENGINES`. Keep a `MockEngineService` in a ref. `summary`: if any engine is `checking`, return `{ ready: false, label: 'Checking engines…', tone: 'checking', missing: [] }`; if both installed, `{ ready: true, label: 'Engines ready', tone: 'lime', missing: [] }`; otherwise missing ids, label `Set up ${name}` for one or `Set up engines` for both, tone `amber`. `install(id)` sets status `downloading` with progress 0, calls `service.install` with an `onProgress` that updates `progress`, then sets `installing`, then `installed` with progress 100; saves to localStorage on every terminal state. On `AbortError`, set status back to `missing`, progress undefined, save. `cancel(id)` calls `service.cancel(id)`. `installAll()` installs each currently missing engine sequentially. `detect(id)` sets `checking`, awaits `service.detect`, updates and saves. Clean up on unmount by cancelling all.

- [ ] **Step 4: Implement TopBar and EngineDrawer**

`TopBar` renders the lime play logo + `CLIPFORGE`, optional source pill, optional `New clip` button, and an engine pill `<button className={`engine-pill tone-${tone}`} onClick={onOpenEngines}>` with a status dot and `engineSummary.label`. The pill has `aria-label={`Engines: ${engineSummary.label}`}`.

`EngineDrawer` returns `null` when `!open`. Otherwise render an overlay and `<aside role="dialog" aria-modal="true" aria-label="Engines">`. On open, focus the close button; Escape calls `onClose`; Tab cycles within the drawer. Render header "Engines" with close X, two engine cards from `engines`, and footer with "Install all" (disabled when no missing engines) and the note from spec §2.5. Card actions by status: missing → `Install`; installed → `Re-check`; downloading/installing → `Cancel`; error → `Retry`; checking → disabled "Checking…". Downloading shows a progress bar with `role="progressbar"` and percent text. Button accessible names include the engine name, e.g. `Install Whisper`, `Cancel Whisper install`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/test/enginesUi.test.tsx`
Expected: all tests PASS. If the real 3s install makes the test slow, pass a fast service via an optional `service` argument to `useEngines(service = new MockEngineService())`; the test passes `new MockEngineService({ detectMs: 1, downloadMs: 10, installMs: 1 })`.

- [ ] **Step 6: Commit**

```bash
git add src/components/TopBar.tsx src/components/EngineDrawer.tsx src/hooks/useEngines.ts src/styles/engines.css src/test/enginesUi.test.tsx
git commit -m "feat: add engine status bar, drawer, and install flow"
```

---

### Task 8: Import screen components

**Files:**
- Create: `src/components/DropZone.tsx`, `src/components/LengthPicker.tsx`, `src/components/CountControl.tsx`, `src/components/ImportScreen.tsx`, `src/styles/import.css`, `src/test/importUi.test.tsx`

**Interfaces:**
- Consumes: `SourceVideo`, `EditorSettings`, `ShortLength`, `CountMode` from `src/types.ts`; `getShortCountBounds`, `clampCustomCount`, `formatDuration`, `formatFileSize`; `StylePicker`.
- Produces:
  - `DropZone({ source, error, onFile, onDemo, onClear })`
  - `LengthPicker({ value, onChange })`
  - `CountControl({ durationSec, lengthSec, mode, customCount, onModeChange, onCustomCountChange })`
  - `ImportScreen({ source, fileError, settings, enginesReady, missingEngineNames, onFile, onDemo, onClearSource, onSettingsChange, onStart, onOpenEngines })`

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/importUi.test.tsx
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CountControl } from '../components/CountControl';
import { DropZone } from '../components/DropZone';

describe('CountControl', () => {
  it('shows auto count and updates when length changes', () => {
    const { rerender } = render(<CountControl durationSec={2520} lengthSec={60} mode="auto" customCount={6} onModeChange={() => {}} onCustomCountChange={() => {}} />);
    expect(screen.getByText(/Auto picked 6 shorts/)).toBeInTheDocument();
    rerender(<CountControl durationSec={2520} lengthSec={90} mode="auto" customCount={6} onModeChange={() => {}} onCustomCountChange={() => {}} />);
    expect(screen.getByText(/Auto picked 4 shorts/)).toBeInTheDocument();
  });
  it('explains when the video is too short', () => {
    render(<CountControl durationSec={50} lengthSec={60} mode="auto" customCount={6} onModeChange={() => {}} onCustomCountChange={() => {}} />);
    expect(screen.getByText(/shorter than the selected short length/i)).toBeInTheDocument();
  });
  it('clamps custom counts at the cap', async () => {
    const user = userEvent.setup();
    const onCustomCountChange = vi.fn();
    render(<CountControl durationSec={300} lengthSec={90} mode="custom" customCount={2} onModeChange={() => {}} onCustomCountChange={onCustomCountChange} />);
    expect(screen.getByRole('button', { name: /increase/i })).toBeDisabled();
  });
});

describe('DropZone', () => {
  it('accepts a dropped file and offers the demo', async () => {
    const user = userEvent.setup();
    const onFile = vi.fn();
    const onDemo = vi.fn();
    render(<DropZone source={null} error={null} onFile={onFile} onDemo={onDemo} onClear={() => {}} />);
    const file = new File(['x'], 'clip.mp4', { type: 'video/mp4' });
    await user.upload(screen.getByLabelText(/choose a video file/i), file);
    expect(onFile).toHaveBeenCalledWith(file);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(onDemo).toHaveBeenCalled();
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/importUi.test.tsx`
Expected: FAIL because components do not exist.

- [ ] **Step 3: Implement DropZone, LengthPicker, and CountControl**

`DropZone`: hidden `<input type="file" accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.mkv,.webm" aria-label="Choose a video file">`; a visible drop area with `onDragOver`/`onDragLeave`/`onDrop` (prevent default, call `onFile` with first file), click opens the picker, Enter/Space opens the picker. When `source` is null, show icon, "Drag & drop your video", "MP4, MOV, MKV, WEBM · up to 4 hours", "or", "Open video file…" button, and "No video handy? Try the demo video" button. When `source` exists, show a file card with name, `formatDuration(durationSec)`, `formatFileSize(sizeBytes)`, and a "Replace" button (`onClear`). Show `error` in a `role="alert"` paragraph.

`LengthPicker`: three buttons 30s / 60s / 90s with sublabels Quick hit / Balanced / Deep cut, each with `aria-label={`${n}s`}` and `aria-pressed`, plus a locked `9:16 Vertical` chip.

`CountControl`: compute `bounds = durationSec == null ? null : getShortCountBounds(durationSec, lengthSec)`. Render Auto/Custom segmented buttons. In Auto, show the computed count as text. In Custom, render a stepper with accessible names "Decrease short count" / "Increase short count", disabled at 1 and `cap`. Helper copy:
- no source: "Load a video to see how many shorts fit."
- `bounds && !bounds.canMake`: "This video is shorter than the selected short length. Pick a shorter length or use a longer video."
- Auto: `Auto picked ${bounds.auto} shorts for this ${formatDuration(durationSec)} video. Custom lets you ask for 1–${bounds.cap}; we'll cap it at what the footage can realistically fill.`
- Custom: `You asked for ${clamped}. This ${formatDuration(durationSec)} video can realistically fill up to ${bounds.cap} shorts at ${lengthSec}s.`

- [ ] **Step 4: Implement ImportScreen**

Compose the hero ("Drop a video. Get shorts." / "We find the moments worth clipping."), optional amber engine banner when `!enginesReady` with text naming missing engines and an "Open Engines" button, DropZone, "Caption style" + StylePicker, "Short length" + LengthPicker, "How many shorts?" + CountControl, and the primary CTA `Find my shorts →`. CTA disabled when `!source` or (source and `!getShortCountBounds(source.durationSec, settings.lengthSec).canMake`). If `!enginesReady`, CTA stays enabled and `onStart` is still called so App can open the drawer with a message. Import `src/styles/import.css`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `npx vitest run src/test/importUi.test.tsx`
Expected: all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add src/components/DropZone.tsx src/components/LengthPicker.tsx src/components/CountControl.tsx src/components/ImportScreen.tsx src/styles/import.css src/test/importUi.test.tsx
git commit -m "feat: add import screen with drop zone and short settings"
```

---

### Task 9: App shell, file handling, engine gating, and settings persistence

**Files:**
- Modify: `src/App.tsx`
- Create: `src/lib/video.ts`, `src/test/appImport.test.tsx`

**Interfaces:**
- Consumes: `useEngines`, `ImportScreen`, `TopBar`, `EngineDrawer`, `loadSettings`, `saveSettings`, `DEFAULT_SETTINGS`, `DEMO_SOURCE`, `getShortCountBounds`, `clampCustomCount`, `resolveShortCount`.
- Produces: `readVideoDuration(objectUrl: string, timeoutMs = 8000): Promise<number>` in `src/lib/video.ts`; `App` renders the import step with real state; `handleFile(file: File): Promise<void>`, `handleDemo()`, `handleClearSource()`, `updateSettings(patch)`, `startProcessing()`.

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/appImport.test.tsx
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { readVideoDuration } from '../lib/video';

vi.mock('../lib/video', () => ({ readVideoDuration: vi.fn(async () => 2520) }));

beforeEach(() => { localStorage.clear(); vi.mocked(readVideoDuration).mockReset(); vi.mocked(readVideoDuration).mockResolvedValue(2520); });

describe('App import flow', () => {
  it('loads the demo video and computes auto counts', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    expect(await screen.findByText('podcast-ep-142.mp4')).toBeInTheDocument();
    expect(screen.getByText(/Auto picked 6 shorts/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '90s' }));
    expect(screen.getByText(/Auto picked 4 shorts/)).toBeInTheDocument();
  });
  it('opens the engine drawer when starting without whisper', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByRole('dialog', { name: /engines/i })).toBeInTheDocument();
    expect(screen.getByText(/install whisper to start clipping/i)).toBeInTheDocument();
  });
  it('rejects an unreadable file and keeps the previous source', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    vi.mocked(readVideoDuration).mockRejectedValueOnce(new Error('unreadable'));
    const bad = new File(['not a video'], 'broken.mkv', { type: 'video/x-matroska' });
    await user.upload(screen.getByLabelText(/choose a video file/i), bad);
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/couldn't read this video/i));
    expect(screen.getByText('podcast-ep-142.mp4')).toBeInTheDocument();
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/appImport.test.tsx`
Expected: FAIL because `App` is still the placeholder.

- [ ] **Step 3: Implement App import state and handlers**

`App` owns `step`, `source`, `fileError`, `settings` (initialized from `loadSettings()`), `shorts`, `activeShortId`, `progress`, `toast`, and `engines = useEngines()`. Render `<TopBar engineSummary={engines.summary} onOpenEngines={() => engines.setDrawerOpen(true)} sourceName={step === 'results' ? source?.name : undefined} onNewClip={step === 'results' ? handleNewClip : undefined} />`, the current step screen, `<EngineDrawer ... />`, and a toast region.

`src/lib/video.ts` exports `readVideoDuration(objectUrl, timeoutMs = 8000)`: create a detached `<video preload="metadata">`, set `src`, resolve `video.duration` on `loadedmetadata`, reject on `error` or timeout, and always clean up listeners and the element. This is the seam tests mock.

`handleFile(file)`: validate extension/type against mp4/mov/mkv/webm and `file.type.startsWith('video/') || file.type === ''`; on failure set `fileError` and return without changing `source`. Create an object URL and call `readVideoDuration(url)`. If it rejects or the duration is not finite or <= 0, revoke the URL, set `fileError = "Couldn't read this video in the browser. Try MP4, MOV, or WEBM."`, and keep the previous source. On success, revoke the previous `source.objectUrl`, set the new source with rounded duration, clamp `customCount` to the new cap, clear `fileError`.

`handleDemo()` revokes any previous URL, sets `source = DEMO_SOURCE`, clamps custom count, clears error. `handleClearSource()` revokes and sets `source = null`.

`updateSettings(patch)` merges into settings; if `lengthSec` changes, clamps `customCount` to `getShortCountBounds(source?.durationSec ?? 0, next.lengthSec).cap` (when source exists); saves via `saveSettings`.

`startProcessing()`: if no source return; if `!engines.summary.ready`, set `engines.setDrawerOpen(true)` and show toast `Install ${missing names} to start clipping.` and return; otherwise set step to `processing` and start the clip service (wired fully in Task 10; for this task, a temporary `setStep('processing')` is acceptable, replaced in Task 10).

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/test/appImport.test.tsx`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/App.tsx src/test/appImport.test.tsx
git commit -m "feat: wire import flow, file validation, and engine gating"
```

---

### Task 10: ProcessingScreen and processing integration

**Files:**
- Create: `src/components/ProcessingScreen.tsx`, `src/styles/processing.css`, `src/test/processing.test.tsx`
- Modify: `src/App.tsx`

**Interfaces:**
- Consumes: `ProcessProgress`, `EditorSettings`; `MockClipService`; `resolveShortCount`.
- Produces: `ProcessingScreen({ sourceName, settings, count, progress, onCancel })`; App handles start, progress updates, cancel, completion, and error.

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/processing.test.tsx
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ProcessingScreen } from '../components/ProcessingScreen';

const settings = { styleId: 'bold-pop' as const, lengthSec: 60 as const, countMode: 'auto' as const, customCount: 6 };

describe('ProcessingScreen', () => {
  it('shows stages, progress, and cancel', async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    render(<ProcessingScreen sourceName="podcast-ep-142.mp4" settings={settings} count={6} progress={{ percent: 64, stageIndex: 2, foundCount: 6, etaSec: 12 }} onCancel={onCancel} />);
    expect(screen.getByText(/Finding your best moments/)).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '64');
    expect(screen.getByText('Cut & caption')).toBeInTheDocument();
    expect(screen.getByText(/6 shorts/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /cancel/i }));
    expect(onCancel).toHaveBeenCalled();
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/processing.test.tsx`
Expected: FAIL because `ProcessingScreen` does not exist.

- [ ] **Step 3: Implement ProcessingScreen**

Stages: `['Transcribe', 'Find moments', 'Cut & caption', 'Render 9:16']` with sublabels `['Whisper', 'scored', 'captions', 'vertical']`. Render source pill, headline, ETA (`about ${etaSec}s left`), large progress bar with `role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}`, four stage cards (done check for index < stageIndex, pulsing current for ===, dim future), found/target line (`${foundCount} of ${count} shorts found` or `${count} shorts on the way`), settings summary (`${lengthSec}s each · ${styleName} captions`), and Cancel button. Import `processing.css`.

- [ ] **Step 4: Wire processing in App**

Create a `MockClipService` in a ref and an `AbortController` ref. `startProcessing` (when engines ready) sets `step = 'processing'`, `progress = { percent: 0, stageIndex: 0, foundCount: 0, etaSec: 9 }`, and calls `clipService.process({ source, settings, count: resolveShortCount(source.durationSec, settings.lengthSec, settings.countMode, settings.customCount) }, setProgress, controller.signal)`. On resolve: set `shorts`, `activeShortId = shorts[0]?.id ?? null`, `step = 'results'`, `progress = null`. On `AbortError`: set `step = 'import'`, `progress = null`. On other errors: toast "Something went wrong while finding shorts. Try again." and return to import. `cancelProcessing` aborts the controller. Render `<ProcessingScreen ... onCancel={cancelProcessing} />` when `step === 'processing'` and `progress` exists.

- [ ] **Step 5: Add an integration test**

In `src/test/processing.test.tsx`, add a test that renders `<App />`, loads the demo, clicks "Find my shorts" to open the engine drawer, clicks "Install Whisper", waits for "Engines ready" (real timers, `{ timeout: 6000 }`), closes the drawer (Escape or close button), clicks "Find my shorts" again, and waits for "Your shorts are ready." (`{ timeout: 12000 }`). Give the test a 20000ms timeout. Keep it as a single happy-path test.

- [ ] **Step 6: Run tests to verify they pass**

Run: `npx vitest run src/test/processing.test.tsx`
Expected: all tests PASS.

- [ ] **Step 7: Commit**

```bash
git add src/components/ProcessingScreen.tsx src/styles/processing.css src/App.tsx src/test/processing.test.tsx
git commit -m "feat: add processing screen and simulated clip pipeline"
```

---

### Task 11: Results screen — TheaterPlayer, ShortQueue, Toast

**Files:**
- Create: `src/components/TheaterPlayer.tsx`, `src/components/ShortQueue.tsx`, `src/components/Toast.tsx`, `src/components/ResultsScreen.tsx`, `src/styles/results.css`, `src/test/resultsUi.test.tsx`

**Interfaces:**
- Consumes: `Short`, `CaptionStyleId`; `DEMO_CLIP_URL`, `DEMO_CLIP_DURATION_SEC`; `CaptionPreview`; `formatDuration`.
- Produces:
  - `TheaterPlayer({ short, styleId, onDownload, onDelete })`
  - `ShortQueue({ shorts, activeShortId, onSelect, onDownload, onDelete })`
  - `ToastMessage { id: number; message: string; actionLabel?: string; onAction?: () => void }`
  - `Toast({ toast, onDismiss })`
  - `ResultsScreen({ sourceName, settings, shorts, activeShortId, onSelect, onDelete, onDownload, onNewClip, onUndoDelete })`

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/resultsUi.test.tsx
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ShortQueue } from '../components/ShortQueue';
import { buildDemoShorts } from '../data/demoShorts';
import { ResultsScreen } from '../components/ResultsScreen';

const shorts = buildDemoShorts(3, 60, 'bold-pop');
const settings = { styleId: 'bold-pop' as const, lengthSec: 60 as const, countMode: 'auto' as const, customCount: 6 };

describe('ShortQueue', () => {
  it('selects a row and triggers download and delete', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn(); const onDownload = vi.fn(); const onDelete = vi.fn();
    render(<ShortQueue shorts={shorts} activeShortId={shorts[0].id} onSelect={onSelect} onDownload={onDownload} onDelete={onDelete} />);
    await user.click(screen.getByRole('button', { name: /Play The one habit/ }));
    expect(onSelect).toHaveBeenCalledWith(shorts[1].id);
    await user.click(screen.getAllByRole('button', { name: /Download The one habit/ })[0]);
    expect(onDownload).toHaveBeenCalledWith(shorts[1]);
    await user.click(screen.getAllByRole('button', { name: /Delete The one habit/ })[0]);
    expect(onDelete).toHaveBeenCalledWith(shorts[1]);
  });
});

describe('ResultsScreen empty state', () => {
  it('offers new clip and undo when no shorts remain', async () => {
    const user = userEvent.setup();
    const onNewClip = vi.fn(); const onUndoDelete = vi.fn();
    render(<ResultsScreen sourceName="podcast-ep-142.mp4" settings={settings} shorts={[]} activeShortId={null} onSelect={() => {}} onDelete={() => {}} onDownload={() => {}} onNewClip={onNewClip} onUndoDelete={onUndoDelete} />);
    expect(screen.getByText(/No shorts left/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Undo/ }));
    expect(onUndoDelete).toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: /Start a new clip/ }));
    expect(onNewClip).toHaveBeenCalled();
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/resultsUi.test.tsx`
Expected: FAIL because components do not exist.

- [ ] **Step 3: Implement ShortQueue and ResultsScreen**

`ShortQueue` renders `<div className="short-queue" aria-label="Shorts queue">` with one row per short. Each row has a select button with `aria-label={`Play ${short.title}`}`, thumbnail with gradient and caption snippet, title, `Hook ${hookScore}`, `formatDuration(durationSec)`, and two icon buttons with `aria-label={`Download ${short.title}`}` and `aria-label={`Delete ${short.title}`}`. Active row gets `aria-current="true"` and `.active`.

`ResultsScreen` renders header "Your shorts are ready." plus meta `${lengthSec}s · 9:16 · ${styleName} captions · ${shorts.length} clip(s) found`. If `shorts.length === 0`, render empty state "No shorts left." with "Start a new clip" and "Undo" buttons. Otherwise render `<TheaterPlayer short={activeShort} ... />` on the left and `<ShortQueue ... />` on the right. Import `results.css`.

- [ ] **Step 4: Implement TheaterPlayer**

Render `<h2 className="theater-title">{short.title}</h2>` above the phone frame so the active short is identifiable by heading. Use a `<video ref={videoRef} src={DEMO_CLIP_URL} playsInline preload="metadata" />`. On `short.id` change: pause, set `video.currentTime = short.startAtSec`, set local `currentTime = 0`, `playing = false`. `togglePlay`: if playing, pause; else set `video.currentTime = short.startAtSec + currentTime` if at end, call `video.play()` (catch and ignore autoplay rejection), set playing true. On `timeupdate`: `const rel = video.currentTime - short.startAtSec`; if `rel >= short.durationSec`, pause, set `rel = short.durationSec`, `video.currentTime = short.startAtSec + short.durationSec`; set `currentTime = clamp(rel, 0, short.durationSec)`. Scrubber `<input type="range" min={0} max={short.durationSec} step={0.1} value={currentTime} aria-label="Seek within short">` sets `video.currentTime = short.startAtSec + value`. Render `<CaptionPreview styleId={styleId} lines={short.captionLines.map(l => l.text)} currentTimeSec={currentTime} durationSec={short.durationSec} playing={playing} />` over the video. Controls: center play/pause button (`aria-label={playing ? 'Pause preview' : 'Play preview'}`), mute button (`aria-label={muted ? 'Unmute preview' : 'Mute preview'}`), time labels `${formatDuration(Math.floor(currentTime))} / ${formatDuration(short.durationSec)}`, and below the player primary "Download" and ghost/danger "Delete" buttons. Pause video on unmount.

- [ ] **Step 5: Implement Toast**

`Toast` returns `null` when `toast` is null. Otherwise render `<div role="status" className="toast">` with message, optional action button (`toast.actionLabel` calling `toast.onAction` then `onDismiss`), and close X. `useEffect` sets a timeout: 6000ms when `actionLabel` exists, 3500ms otherwise; clear on change/unmount.

- [ ] **Step 6: Run tests to verify they pass**

Run: `npx vitest run src/test/resultsUi.test.tsx`
Expected: all tests PASS. jsdom does not implement `HTMLMediaElement.play`; mock it in `src/test/setup.ts` with `vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)` or define it if missing.

- [ ] **Step 7: Commit**

```bash
git add src/components/TheaterPlayer.tsx src/components/ShortQueue.tsx src/components/Toast.tsx src/components/ResultsScreen.tsx src/styles/results.css src/test/resultsUi.test.tsx
git commit -m "feat: add theater results screen with queue, preview, and toast"
```

---

### Task 12: Wire results actions, delete/undo, download, new clip, and empty state

**Files:**
- Modify: `src/App.tsx`
- Create: `src/test/appResults.test.tsx`

**Interfaces:**
- Consumes: `ResultsScreen`, `Toast`, `saveShortToFolder`, `DEMO_CLIP_URL`, `buildDemoShorts`.
- Produces: complete App flow: results rendering, `handleSelectShort`, `handleDeleteShort`, `handleUndoDelete`, `handleDownloadShort`, `handleNewClip`.

- [ ] **Step 1: Write the failing tests**

```tsx
// src/test/appResults.test.tsx
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('clipforge.engines.v1', JSON.stringify({
    ffmpeg: { id: 'ffmpeg', status: 'installed', version: 'v7.1.1', path: '~/.clipforge/engines/ffmpeg/ffmpeg' },
    whisper: { id: 'whisper', status: 'installed', version: 'v1.7.4', path: '~/.clipforge/engines/whisper/whisper-cli', modelPath: '~/.clipforge/engines/whisper/models/ggml-base.en.bin' },
  }));
});

describe('App results flow', () => {
  it('reaches results, deletes the active short, and undoes', async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    expect(await screen.findByText('Your shorts are ready.', {}, { timeout: 12000 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Starting is messy' })).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: /Delete Starting is messy/ })[0]);
    expect(screen.queryByRole('heading', { name: 'Starting is messy' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'The one habit' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Undo/ }));
    expect(await screen.findByRole('heading', { name: 'Starting is messy' })).toBeInTheDocument();
  }, 20000);

  it('downloads via the browser fallback and shows a toast', async () => {
    const user = userEvent.setup();
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    render(<App />);
    await user.click(screen.getByRole('button', { name: /try the demo video/i }));
    await user.click(screen.getByRole('button', { name: /find my shorts/i }));
    await screen.findByText('Your shorts are ready.', {}, { timeout: 12000 });
    await user.click(screen.getAllByRole('button', { name: /Download Starting is messy/ })[0]);
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(/Downloads/));
    expect(clickSpy).toHaveBeenCalled();
  }, 20000);
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/test/appResults.test.tsx`
Expected: FAIL because App still renders the processing/import state without results actions.

- [ ] **Step 3: Implement results handlers in App**

`handleSelectShort(id)` sets `activeShortId`. `handleDeleteShort(id)`: find index; if not found return; set `lastDeleted = { short, index }`; remove from `shorts`; if `id === activeShortId`, choose `remaining[index] ?? remaining[index - 1] ?? null` as the new active id; show toast `Short deleted` with action `Undo` calling `handleUndoDelete`. `handleUndoDelete`: if `lastDeleted`, insert the short at `Math.min(index, shorts.length)`, set active id to the restored short's id, clear `lastDeleted`, dismiss toast. `handleDownloadShort(short)`: try `saveShortToFolder(short.fileName, DEMO_CLIP_URL)`; if result is null return; toast `Saved to ${result.location}` for folder or `Downloaded to your browser's Downloads folder` for browser; on error toast `Download failed. Check the demo clip and try again.` `handleNewClip`: abort processing if any, revoke source URL, clear source/shorts/active/progress/lastDeleted, set step `import`, keep settings and engines.

Render `<ResultsScreen ... onUndoDelete={lastDeleted ? handleUndoDelete : undefined} />` when `step === 'results'`. Render `<Toast toast={toast} onDismiss={() => setToast(null)} />` always.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/test/appResults.test.tsx`
Expected: all tests PASS. The processing simulation is 9s; tests use the 12s timeout. If this is too slow, allow `App` to accept an optional `clipService` prop defaulting to `new MockClipService()` and pass a fast one in tests.

- [ ] **Step 5: Commit**

```bash
git add src/App.tsx src/test/appResults.test.tsx
git commit -m "feat: wire results actions, delete undo, download, and new clip"
```

---

### Task 13: Final polish, responsive/reduced-motion pass, README, and verification

**Files:**
- Modify: `src/styles/global.css`, `src/styles/import.css`, `src/styles/results.css`, `src/styles/engines.css`, `src/styles/processing.css` as needed
- Create: `README.md`
- Create: `src/test/accessibility.test.tsx` (optional smoke for labels)

**Interfaces:**
- Consumes: everything above.
- Produces: production-ready front-end build, documented run instructions, verified UI.

- [ ] **Step 1: Add responsive and reduced-motion polish**

Ensure:
- At 1280×800 and 1440×900 there is no horizontal scroll; import content max-width ~1040px; results theater uses `grid-template-columns: minmax(280px, 360px) 1fr` and collapses to one column below 980px.
- Style grid is 5 columns at ≥1200px, 3 at ≥800px, 2 below.
- Engine drawer is 420px wide, full-width below 520px.
- All interactive elements have hover, active, and focus-visible states.
- `@media (prefers-reduced-motion: reduce)` disables shimmer/pulse/hover transforms and caption motion loops.
- Add the subtle footer note: "Front-end preview — clipping and engine installs are simulated."

- [ ] **Step 2: Write README.md**

Include: what Clipforge is, screenshot-free quick start (`npm install`, `npm run dev`, open the printed localhost URL), scripts (`dev`, `build`, `test`), what is real vs simulated, demo video note, project structure, and the future backend seam (`EngineService`, `ClipService`). State clearly that real FFmpeg/Whisper install and clipping require a local backend.

- [ ] **Step 3: Run the full test suite and build**

Run: `npm test && npm run build`
Expected: all tests pass; `dist/` builds with no TypeScript errors.

- [ ] **Step 4: Run the app and visually verify**

Run: `npm run dev -- --host 127.0.0.1` in the background, open the printed URL, and check:
- Import screen at 1440×900 and 1280×800: Pulse look, drop zone, 10 caption tiles animating, length/count controls, engine banner.
- Engine drawer: install Whisper, progress, completion, top-bar pill updates.
- Processing: stages advance, cancel returns to import, completion reaches results.
- Results: theater plays the demo clip, captions animate, queue selection switches shorts, scrubber works, download triggers fallback or folder picker, delete shows Undo, empty state works after deleting all.
- No console errors.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "docs: add README and polish responsive reduced-motion styles"
```

---

## Self-Review Notes

- **Spec coverage:** import, 10 caption styles, length, count rules, engine detect/install, processing, theater + queue, preview, download, delete/undo, empty state, Pulse tokens, reduced motion, README, and prototype disclosure are each covered by a task.
- **Type consistency:** `Short.captionLines` is `CaptionLine[]` throughout; `CaptionPreview` takes `lines: string[]` and results maps `short.captionLines.map(l => l.text)`; `EngineSummary` is shared by `useEngines`, `TopBar`, and `App`; `ProcessProgress` fields match `ProcessingScreen` tests.
- **Review Focus tests:** undecodable file (Task 9), short source/length changes (Tasks 2, 8, 9), delete active + undo (Task 12), cancel engine install (Task 4), download cancel/fallback (Task 5).
- **Proportion:** tasks are grouped by deliverable; test snippets pin the non-obvious behavior while CSS and component bodies are left to the implementer.
