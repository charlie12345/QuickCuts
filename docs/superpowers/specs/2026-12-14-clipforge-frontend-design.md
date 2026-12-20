# Clipforge — Local Shorts Editor Front-End Design

Date: 2026-12-14
Status: Draft for approval
Project root: `<repo>`

## 1. Intent

Clipforge is a local web app interface for creators who have long videos (podcasts, streams, interviews, talks) and want short vertical clips without editing by hand. The creator drops in a video, picks an animated caption style, a short length, and how many shorts they want. Clipforge then shows a processing screen and lands them on a theater-style results page where they can preview each short, download it to a local folder, or delete it.

This build is **front-end only**. It must feel like a real, working product, not a landing page or a static mockup. Processing, clip generation, and engine installation are simulated behind clean service interfaces so a real backend can be plugged in later without redesigning the UI.

## 2. What the Creator Gets

### 2.1 Core flow

1. **Import** — drag and drop a video file, or use "Open video file…". A "Try the demo video" link lets someone explore without a file.
2. **Configure** — choose one of 10 animated caption styles, choose 30s / 60s / 90s, keep vertical 9:16, and choose Auto or Custom short count.
3. **Engines** — a slide-over panel detects FFmpeg and Whisper, installs missing ones with visible progress, and reports where they live. Accessible from the top bar at all times.
4. **Process** — progress bar with four named stages, clips found so far, time remaining, and Cancel.
5. **Results** — "Theater + queue": one large vertical player on the left, scrollable queue of shorts on the right. Preview, download to a chosen folder, or delete.

### 2.2 Import screen

- Top bar: Clipforge logo, engine status pill, and a small "Prototype" note in the footer.
- Hero: "Drop a video. Get shorts." with supporting line.
- Drop zone:
  - Accepts drag-and-drop anywhere over the zone.
  - "Open video file…" button opens the native file picker.
  - Accepted types: MP4, MOV, MKV, WEBM (browser-playable types are preferred; unsupported files show a clear error).
  - After selection, the drop zone becomes a file card showing name, duration, size, and a "Replace" action.
  - "No video handy? Try the demo video" uses a bundled 42-minute demo source (metadata) and a 90-second 9:16 demo clip for previews.
- Caption style picker: 10 tiles, each with a live looping preview and name. Selecting a tile highlights it in lime.
- Short length: segmented control 30s / 60s / 90s, with helper labels Quick hit / Balanced / Deep cut. 9:16 is shown as a locked vertical format chip.
- Short count:
  - Segmented control: Auto / Custom.
  - Auto shows the computed count as read-only text.
  - Custom shows a stepper (− count +) bounded by the realistic cap.
  - Helper text explains the cap and updates live when length changes.
- Primary CTA: "Find my shorts →". Disabled until a video is loaded. If engines are not ready, clicking it opens the Engines panel with a message naming what is missing.
- If the video is shorter than the selected short length, the CTA is disabled and helper text explains why.

### 2.3 Short count rules

Let `D` = source duration in seconds and `L` = selected short length in seconds.

- If `D < L`: no short can be made. Cap = 0, Auto = 0, CTA disabled.
- Otherwise:
  - `cap = clamp(floor(D / (L * 1.5)), 1, 12)`
  - `auto = clamp(round(D / (L * 7)), 1, min(10, cap))`
- Custom accepts whole numbers from 1 to `cap`. If the creator lowers the length or changes the source and the current custom value exceeds the new cap, it clamps to the new cap and the helper text says so.
- Auto is the default mode.
- Example: 42-minute source, 60s length → cap 12, Auto 6. 42-minute source, 30s → cap 12, Auto 10. 42-minute source, 90s → cap 12, Auto 4. 5-minute source, 90s → cap 2, Auto 1.

### 2.4 Caption styles

Ten styles ship. The first six were previewed and approved; the last four are added to satisfy "all of them + more options". Each style is a real animated preview component reused in the import picker and the results player.

| # | Name | Behavior | Tag |
|---|------|----------|-----|
| 1 | Bold Pop | Chunky uppercase words punch in one at a time; lime highlight on the key phrase. Default. | Signature |
| 2 | Karaoke | Words light up in sync with the voice. | Sync |
| 3 | Word Reveal | Each word rises into place as it is spoken. | Clean |
| 4 | Neon Pulse | Glowing text shifts color on the beat. | Loud |
| 5 | Clean Lower | Subtle lower-third caption on a soft dark plate. | Minimal |
| 6 | Comic Bounce | Sticker-style blocks that hop and tilt. | Fun |
| 7 | Typewriter | Characters type on with a blinking cursor. | Retro |
| 8 | Glitch Cut | RGB-split jitter and quick clip-path cuts. | Edgy |
| 9 | Gradient Wave | A moving lime-to-violet gradient fills the letters. | Vibrant |
| 10 | Spotlight | Words sit dim until a moving highlight sweeps across them. | Dramatic |

- Style picker shows all 10 in a responsive grid (5×2 on wide screens, fewer columns on narrow).
- Animations loop while the tile is visible and pause when the preview is paused in the results player.
- `prefers-reduced-motion` reduces looping motion to opacity/color changes only.

### 2.5 Engines panel

- Opened from the top-bar status pill. On first visit, if Whisper is missing, a compact amber banner on the import screen also points to it.
- Slide-over from the right, with overlay; closes via X, overlay click, or Escape.
- Two engine cards:
  - **FFmpeg** — icon "FF", status, version, install path, action button.
  - **Whisper** — icon "W", status, engine/model info (`whisper.cpp`, model `base.en`), install path, action button.
- Statuses: `unknown`, `checking`, `installed`, `missing`, `downloading` (with percent and progress bar), `installing`, `error` (with Retry).
- Actions:
  - Missing: "Install" (lime).
  - Installed: "Re-check" (ghost) and "Update" if an update is available in the mock; at minimum Re-check.
  - Downloading/installing: "Cancel" (amber/ghost).
  - Error: "Retry".
- Footer: "Install all" installs every missing engine sequentially, plus a short note that Clipforge downloads latest stable builds, verifies they run, and stores them in its own app folder.
- Default first-run state: FFmpeg installed (v7.1.1), Whisper missing. This makes both states visible and gives the install flow a purpose.
- Installing Whisper simulates download progress (about 3 seconds) then flips to installed. State persists in `localStorage`.
- Display paths (mock): `~/.clipforge/engines/ffmpeg/ffmpeg` and `~/.clipforge/engines/whisper/whisper-cli` with model `~/.clipforge/engines/whisper/models/ggml-base.en.bin`.
- Top-bar pill text: "Engines ready" (lime) when both installed; "Set up Whisper" or "Set up engines" (amber) when missing; "Checking engines…" while detecting.
- **Important constraint:** a browser page cannot download and execute native binaries. In this front-end build, detection/install is a realistic simulation behind an `EngineService` interface. Real installation and execution require a local backend (e.g., Tauri/Electron sidecar or a local server) later.

### 2.6 Processing screen

- Replaces the import screen; top bar remains.
- Shows source file name, headline "Finding your best moments…", estimated time remaining, and a large progress bar with a moving shimmer.
- Four stages: Transcribe (Whisper), Find moments (scored), Cut & caption, Render 9:16. Completed stages show a lime check, current stage pulses violet, future stages are dim.
- Shows clips found so far and the target count/length/style.
- Cancel stops the simulation and returns to Import with all settings and the selected file preserved.
- Simulation runs about 9 seconds total; stage timings: Transcribe 0–2.5s, Find moments 2.5–4.5s, Cut & caption 4.5–7.5s, Render 7.5–9s. Progress and found count update smoothly.
- On completion, automatically transitions to Results.

### 2.7 Results screen — Theater + queue

- Top bar: logo, source file pill, "New clip" button (returns to Import, clears current results, keeps engine state and last-used settings).
- Header: "Your shorts are ready." plus meta line: length, 9:16, caption style, count.
- **Theater (left)**:
  - 9:16 phone-style player with rounded frame.
  - Plays the bundled demo clip via `<video>`; each short starts at its own offset and stops at the selected length (30/60/90s).
  - Caption overlay uses the selected style and the short's caption lines; animation runs while playing and pauses when paused.
  - Center play/pause control; bottom timeline scrubber with current/total time; mute/unmute control (demo clip is silent by default).
  - Primary "Download" button and ghost/danger "Delete" button below the player.
- **Queue (right)**:
  - Scrollable list of all shorts, sorted by hook score descending.
  - Each row: 9:16 thumbnail (gradient + caption snippet), title, hook score, duration, download icon, delete icon.
  - Active row has a lime border and tinted background.
  - Clicking a row selects it and loads it into the theater.
  - Download icon saves that short; delete icon removes it.
- **Download behavior**:
  - If the browser supports the File System Access API (`window.showDirectoryPicker`), clicking Download opens a directory picker, writes the short's MP4 into that folder, and shows a toast "Saved to <folder>/<file>".
  - If the picker is cancelled, nothing changes.
  - If the API is unavailable, fall back to a normal browser download (anchor with `download` attribute) and toast "Downloaded to your browser's Downloads folder".
  - File name pattern: `clipforge-<slug>-<length>s-<n>.mp4`.
  - In this front-end build the file written is the bundled demo clip (renamed per short), not a real render.
- **Delete behavior**:
  - Removes the short immediately and shows an undo toast for ~6 seconds.
  - If the deleted short was active, select the next remaining short (or previous if it was last).
  - If no shorts remain, show an empty state in the theater area: "No shorts left." with "Start a new clip" and "Undo" actions.
- **New clip** returns to Import with settings preserved but source cleared, ready for another file.

### 2.8 Visual direction — Pulse

Approved from the mockups.

- Mood: near-black creator studio, acid-lime accent, punchy tight typography, rounded panels, subtle violet glow. Serious tool that is still fun to open.
- Tokens:
  - Background: `#0A0A0D`; elevated panel: `#111116`; card: `#17171C`; border: `#26262E`; border strong: `#3A3A46`.
  - Text: `#F7F7F8`; muted: `#8A8A96`; faint: `#5F5F6B`.
  - Accent lime: `#C8FF3D` (primary buttons, selection, success); violet: `#7C5CFF` (glow, active stage); amber: `#F5B544` (warnings, install); danger: `#FF6B6B`.
  - Radii: 8px controls, 12px inner cards, 18px panels, 99px pills.
  - Type: Inter-style sans stack (`Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif`); headings weight 800 with `-0.03em` tracking; labels 10–11px uppercase with wide tracking.
  - Buttons: lime fill with near-black bold text for primary; dark ghost with border for secondary; amber for install/cancel-download.
- Motion: 150–200ms hover/press transitions; shimmer on progress; pulsing current stage; caption loops. Respect reduced motion.
- Layout: desktop-first, max content width ~1240px; usable at 1280×800 and 1440×900; stacks gracefully below 980px.

## 3. Scope

### In scope (this build)

- Complete front-end app in Vite + React + TypeScript, runnable locally with `npm install` and `npm run dev`.
- All screens and states described above.
- 10 animated caption styles.
- Short-count logic with unit tests.
- Simulated engine detect/install with persistence.
- Simulated processing with cancel and completion.
- Results theater + queue with real video playback of a bundled demo clip, caption overlays, download-to-folder/fallback, delete with undo, empty state.
- Responsive layout and reduced-motion support.
- README with run instructions and a clear note on what is simulated.

### Out of scope (non-goals)

- Real video decoding, clipping, caption burning, or rendering.
- Real downloading, installing, or executing FFmpeg/Whisper.
- Real transcription, AI moment detection, or hook scoring.
- Backend/server code, native shell, or packaging.
- Manual timeline editing, trimming, caption text editing, style customization beyond choosing a preset.
- Accounts, cloud sync, social uploads, payments, analytics.
- Persisting the short library across reloads (engine state and last-used settings may persist; results do not).

### Anti-goals

- A marketing landing page or static screenshot gallery.
- A generic admin dashboard with sidebars and tables.
- Requiring a backend or network connection to demo the UI.
- Hiding the fact that processing/installs are simulated in this front-end build.

## 4. Technical Plan

### 4.1 Stack (builder's call)

- Vite + React 19 + TypeScript.
- Plain CSS with custom properties and component-scoped class names; no Tailwind or UI kit.
- `lucide-react` for icons.
- `@fontsource-variable/inter` for consistent Inter typography offline.
- Vitest + React Testing Library + jsdom for logic and flow tests.
- No router; a single `App` state machine drives `import | processing | results`.
- Package manager: npm.

### 4.2 Project shape

```
clipforge/
  docs/superpowers/specs/2026-12-14-clipforge-frontend-design.md
  public/demo/demo-short.mp4
  src/
    main.tsx
    App.tsx
    types.ts
    styles/global.css
    components/
      TopBar.tsx
      ImportScreen.tsx
      DropZone.tsx
      StylePicker.tsx
      CaptionPreview.tsx
      LengthPicker.tsx
      CountControl.tsx
      EngineDrawer.tsx
      ProcessingScreen.tsx
      ResultsScreen.tsx
      TheaterPlayer.tsx
      ShortQueue.tsx
      Toast.tsx
    data/
      captionStyles.ts
      demoShorts.ts
    lib/
      shorts.ts        // count rules, formatting, slug/file naming
      download.ts      // File System Access API + fallback
    services/
      engineService.ts // EngineService interface + mock implementation
      clipService.ts   // ClipService interface + mock processing
    test/
      shorts.test.ts
      flow.test.tsx
  README.md
```

### 4.3 Key types

- `SourceVideo { id, name, durationSec, sizeBytes, objectUrl? }`
- `CaptionStyleId` — union of the 10 ids.
- `ShortLength = 30 | 60 | 90`
- `CountMode = 'auto' | 'custom'`
- `EditorSettings { styleId, lengthSec, countMode, customCount }`
- `CaptionLine { text, startSec, endSec }` — timings relative to the start of the short.
- `Short { id, title, hookScore, durationSec, startAtSec, captionLines: CaptionLine[], gradient, fileName }`
- `EngineId = 'ffmpeg' | 'whisper'`
- `EngineStatus = 'unknown' | 'checking' | 'installed' | 'missing' | 'downloading' | 'installing' | 'error'`
- `EngineInfo { id, status, version?, path?, progress?, error? }`

### 4.4 Services and seams

- `EngineService`:
  - `detect(id): Promise<EngineInfo>`
  - `install(id, onProgress): Promise<EngineInfo>` (cancellable via AbortSignal)
  - `cancel(id): void`
  - Mock implementation uses timers and localStorage. A future backend adapter implements the same interface.
- `ClipService`:
  - `process(request, onProgress, signal): Promise<Short[]>`
  - Mock implementation runs the 9-second staged simulation and returns demo shorts sized to the requested count/length/style.
- `download.ts`:
  - `saveShort(short, blobUrl): Promise<{ location: string, method: 'folder' | 'browser' }>`
  - Uses `showDirectoryPicker` when available; otherwise anchor download.

### 4.5 Demo assets and data

- `public/demo/demo-short.mp4`: a bundled 90-second, 9:16 (e.g., 540×960 or 720×1280), silent demo clip with an animated gradient/abstract background, generated during implementation with local ffmpeg if available. If local ffmpeg is unavailable, use a small CSS/canvas-driven preview fallback and document it. Target file size under ~5 MB.
- Demo source metadata: `podcast-ep-142.mp4`, duration 2520s (42:00), size shown as 1.4 GB.
- 12 demo shorts with titles, hook scores, caption lines, gradients, and start offsets. The first 6 match the approved mockup: Starting is messy (92), The one habit (88), First 100 videos (85), Stop waiting (81), The ugly draft (78), Younger self (74). Additional six: The 5-second rule, Why consistency wins, Your first fan, The feedback loop, Burnout is a signal, Ship before ready.
- **Caption timing (builder call):** the demo clip is silent, so caption cues use synthetic timing derived from the short's length and caption lines. Each short has 4–6 lines; line durations are proportional to character count and fill the short's duration, and words inside a line are evenly distributed. `CaptionPreview` takes `lines`, `currentTimeSec`, and `playing`, so the style picker and results player share one timing engine. The picker loops a fixed demo cue set; the player computes the active line and word from `video.currentTime - startAtSec`.
- **Demo start offsets (builder call):** `startAtSec` is constrained to `0..(90 - L)`, and playback stops at `startAtSec + L` (never past the 90s clip). For 30s shorts offsets span 0–60s; for 60s shorts 0–30s; for 90s shorts every short starts at 0 and distinctness comes from captions, titles, and gradient art. The scrubber range is always `0..L`.
- For imported real videos, duration is read from an object URL via a hidden `<video>` element. Processing still returns demo shorts; the UI shows a subtle "Prototype" note so this is not misrepresented.

### 4.6 State and persistence

- `App` owns: step, source video, settings, engine state, processing progress, shorts list, active short id, toast.
- Persisted in localStorage: engine installed states and last-used editor settings (style, length, count mode, custom count). Source video and results are session-only.
- Object URLs are revoked when replaced or on unmount.

### 4.7 Accessibility

- Drop zone is keyboard-focusable and opens the file picker on Enter/Space; has an accessible label.
- All icon-only buttons (download, delete, close, play/pause, mute) have `aria-label`s.
- Engine drawer traps focus while open and closes on Escape.
- Progress bars use `role="progressbar"` with `aria-valuenow`/`aria-valuemin`/`aria-valuemax`.
- Color is never the only status signal: statuses include text and icons.
- Focus-visible outlines in lime.
- Reduced-motion media query.

### 4.8 Error and edge states

- Unsupported/unreadable video file → inline error in drop zone, file not accepted.
- Video shorter than selected length → CTA disabled with explanation.
- Custom count above cap → clamped with note.
- Engine install error (mock can simulate only via code path; UI supports Retry).
- Download cancelled → no toast/error, state unchanged.
- Download failure → error toast with retry hint.
- All shorts deleted → empty state with Undo and New clip.
- Processing cancelled → back to Import, settings and file intact.
- Refresh mid-flow → returns to Import; engine/settings persist.

## 5. Acceptance Criteria

1. `npm run dev` serves the app locally; `npm run build` and `npm run test` pass.
2. Import screen matches Pulse direction and supports drag-and-drop, file picker, and demo video.
3. All 10 caption styles render distinct looping animated previews and can be selected.
4. Length 30/60/90 and Auto/Custom count work; count logic matches the formulas and edge cases above and is covered by tests.
5. Engine panel shows FFmpeg installed and Whisper missing on first run; installing Whisper shows progress, completes, persists across reload, and updates the top-bar pill. "Install all", Cancel, and Re-check work.
6. Clicking "Find my shorts" with engines ready runs the staged processing screen; Cancel returns to Import; completion opens Results.
7. Results uses Theater + queue: selecting queue rows changes the player; play/pause and scrubber control the demo video; captions overlay in the selected style.
8. Download attempts to save to a chosen folder via the File System Access API and falls back to a browser download; a toast confirms the result.
9. Delete removes a short, selects the next one, offers Undo, and shows the empty state when none remain.
10. Layout is usable at 1280×800 and 1440×900 with no horizontal scroll; reduced-motion mode is respected.
11. README clearly states what is real (UI, playback, download mechanics) and what is simulated (processing, clipping, engine installs).

## 6. Calls Made by the Builder (so the creator can check them)

- **App name:** Clipforge, taken from the approved mockups.
- **Stack:** Vite + React + TypeScript + plain CSS, chosen because the creator delegated the stack.
- **Extra caption styles:** Typewriter, Glitch Cut, Gradient Wave, Spotlight — chosen to make "more options" concrete without diluting the six approved looks.
- **Count formulas:** the cap and Auto formulas in §2.3 are builder calls to satisfy "realistic based on the video's length".
- **First-run engine state:** FFmpeg installed, Whisper missing, so both statuses and the install flow are visible immediately.
- **Demo video:** a bundled 90-second 9:16 clip plus 12 demo shorts so preview, download, and delete work without a backend.
- **Download mechanics:** File System Access API with anchor fallback; the saved file is the demo clip in this build.
- **Delete:** immediate with Undo toast rather than a confirmation dialog.
- **Prototype disclosure:** a subtle footer note states that clipping and engine installs are simulated in this front-end build.
- **No "Download all":** per-short download only, matching the request; can be added later.
- **Caption timing:** synthetic per-line/per-word cues derived from the short's length and text, since the demo clip is silent. One timing engine drives both the style picker and the results player.
- **Demo start offsets:** constrained to `0..(90 - L)` so playback never runs past the 90s demo clip; 90s shorts all start at 0 and differ by captions and art.

## 7. What Real Backend Work Would Require Later (not in this build)

- A local runtime (Tauri/Electron sidecar or local server) to download, verify, and execute FFmpeg and whisper.cpp.
- Real transcription, moment scoring, clip cutting, caption rendering, and 9:16 reframing.
- Real file writes to a chosen local folder and real MP4 output.
- The front-end is structured so these replace the mock `EngineService` and `ClipService` without changing screens.
