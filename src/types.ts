export type CaptionStyleId =
  | 'bold-pop'
  | 'karaoke'
  | 'word-reveal'
  | 'neon-pulse'
  | 'clean-lower'
  | 'comic-bounce'
  | 'typewriter'
  | 'glitch-cut'
  | 'gradient-wave'
  | 'spotlight';

export type ShortLength = 30 | 60 | 90;
export type CountMode = 'auto' | 'custom';
export type Step = 'import' | 'processing' | 'results';

export type SourceVideo = {
  id: string;
  name: string;
  durationSec: number;
} & (
  | { sizeBytes: number; file?: File; youtubeUrl?: never }
  | { youtubeUrl: string; file?: never; sizeBytes?: never }
);

export interface EditorSettings {
  styleId: CaptionStyleId;
  lengthSec: ShortLength;
  countMode: CountMode;
  customCount: number;
  smartFraming: boolean;
}

export interface CaptionLine {
  text: string;
  startSec: number;
  endSec: number;
}

export interface CaptionStyleSettings {
  offsetX: number;
  offsetY: number;
  scale: number;
}

export interface Short {
  id: string;
  title: string;
  hookScore: number;
  durationSec: number;
  startAtSec: number;
  captionLines: CaptionLine[];
  gradient: string;
  fileName: string;
  videoUrl?: string;
  downloadUrl?: string;
  captionsBaked?: boolean;
  source?: 'demo' | 'real';
  jobId?: string;
  captionOffsetX?: number;
  captionOffsetY?: number;
  captionScale?: number;
}

export type EngineId = 'ffmpeg' | 'whisper';

export type EngineStatus =
  | 'unknown'
  | 'checking'
  | 'installed'
  | 'missing'
  | 'downloading'
  | 'installing'
  | 'error';

export interface EngineInfo {
  id: EngineId;
  status: EngineStatus;
  version?: string;
  path?: string;
  modelPath?: string;
  progress?: number;
  phase?: string;
  downloadedBytes?: number;
  totalBytes?: number;
  error?: string;
}

export interface CaptionStyle {
  id: CaptionStyleId;
  name: string;
  tag: string;
  description: string;
  sampleLines: string[];
}

export interface PastJob {
  id: string;
  status: 'queued' | 'running' | 'done' | 'error' | 'cancelled';
  progress?: { percent?: number; etaSec?: number | null; detail?: ProcessProgressDetail };
  error?: string;
  sourceName: string;
  createdAt: string;
  settings: EditorSettings;
  shorts: Short[];
}

export interface ProcessRequest {
  source: SourceVideo;
  settings: EditorSettings;
  count: number;
  sourceKind?: 'demo' | 'real';
  onUploaded?: () => void;
}

export interface BackendStatus {
  reachable: boolean;
  version?: string;
  gpu?: { available: boolean; devices: string[] };
}

export interface ProcessProgressDetail {
  phase?: 'preparing' | 'queued' | 'downloading';
  transcriptionBackend?: string;
  transcriptionDevice?: string;
  transcriptionFallback?: string | null;
  encoder?: string;
  encoderDevice?: string | null;
  encoderFallback?: string | null;
}

export interface ProcessProgress {
  percent: number;
  stageIndex: number;
  foundCount: number;
  etaSec: number;
  detail?: ProcessProgressDetail;
}

export interface DemoTrack {
  title: string;
  hookScore: number;
  lines: string[];
  gradient: string;
}
