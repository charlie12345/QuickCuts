import { buildCaptionLines } from '../lib/captions';
import { shortFileName } from '../lib/shorts';
import type { CaptionStyleId, DemoTrack, Short, ShortLength, SourceVideo } from '../types';

export const DEMO_CLIP_URL = '/demo/demo-short.mp4';
export const DEMO_CLIP_DURATION_SEC = 90;

export const DEMO_SOURCE: SourceVideo = {
  id: 'demo',
  name: 'podcast-ep-142.mp4',
  durationSec: 2520,
  sizeBytes: 1_400_000_000,
};

export const DEMO_TRACKS: DemoTrack[] = [
  {
    title: 'Starting is messy',
    hookScore: 92,
    lines: [
      'Nobody tells you this about starting',
      'The first version is supposed to be messy',
      'You are not behind, you are early',
      'The only way out is through',
      'So hit publish before you feel ready',
    ],
    gradient: 'linear-gradient(160deg, #2a1b5e 0%, #7c5cff 45%, #ff7a59 100%)',
  },
  {
    title: 'The one habit',
    hookScore: 88,
    lines: [
      'The one habit that changed everything',
      'I stopped waiting to feel motivated',
      'I made the first hour of every day boring',
      'Same desk, same time, same cup',
      'The work started showing up without me',
    ],
    gradient: 'linear-gradient(160deg, #0f3d3e 0%, #1fb6a6 50%, #c8ff3d 100%)',
  },
  {
    title: 'First 100 videos',
    hookScore: 85,
    lines: [
      'Why your first hundred videos matter',
      'They are not for the audience',
      'They are for you to find your voice',
      'Every bad take is a receipt',
      'Keep going until it stops feeling new',
    ],
    gradient: 'linear-gradient(160deg, #4a1d2e 0%, #ff5a7a 55%, #ffc36b 100%)',
  },
  {
    title: 'Stop waiting',
    hookScore: 81,
    lines: [
      'Stop waiting for ready',
      'Ready is a moving target',
      'It moves every time you get close',
      'Start with what is in your hands',
      'Momentum will meet you halfway',
    ],
    gradient: 'linear-gradient(160deg, #14213d 0%, #3a6ea5 55%, #fca311 100%)',
  },
  {
    title: 'The ugly draft',
    hookScore: 78,
    lines: [
      'The ugly draft that went viral',
      'It had a typo in the first line',
      'The lighting was completely wrong',
      'But the idea was honest',
      'People share honesty, not polish',
    ],
    gradient: 'linear-gradient(160deg, #2b2b2b 0%, #6b6b6b 50%, #c8ff3d 100%)',
  },
  {
    title: 'Younger self',
    hookScore: 74,
    lines: [
      'What I would tell my younger self',
      'You are not late to this',
      'The people ahead of you started earlier',
      'That is the whole secret',
      'Start counting from today',
    ],
    gradient: 'linear-gradient(160deg, #3d1f5c 0%, #b14aed 50%, #ffd166 100%)',
  },
  {
    title: 'The 5-second rule',
    hookScore: 72,
    lines: [
      'The five second rule for ideas',
      'If you do not write it down in five seconds',
      'Your brain deletes it',
      'Keep a note open at all times',
      'Your next hit is already in there',
    ],
    gradient: 'linear-gradient(160deg, #0b2a4a 0%, #1f7ae0 50%, #7af0ff 100%)',
  },
  {
    title: 'Why consistency wins',
    hookScore: 70,
    lines: [
      'Consistency beats intensity',
      'One post a week for a year',
      'Beats ten posts in a weekend',
      'The algorithm is not the point',
      'The habit is the point',
    ],
    gradient: 'linear-gradient(160deg, #2a2a12 0%, #8a8a1f 50%, #f5e663 100%)',
  },
  {
    title: 'Your first fan',
    hookScore: 68,
    lines: [
      'Your first fan is not a number',
      'It is one person who shares your thing',
      'Reply to them like a human',
      'Ask what they want to see next',
      'That is your first hundred fans',
    ],
    gradient: 'linear-gradient(160deg, #3a1230 0%, #d9468f 50%, #ffb3d9 100%)',
  },
  {
    title: 'The feedback loop',
    hookScore: 66,
    lines: [
      'Make feedback boring',
      'Ask one question every time',
      'What was the first thing you noticed',
      'Then fix only that',
      'Repeat until it feels easy',
    ],
    gradient: 'linear-gradient(160deg, #0f2e2a 0%, #2f8f7a 50%, #b6ffcf 100%)',
  },
  {
    title: 'Burnout is a signal',
    hookScore: 64,
    lines: [
      'Burnout is a signal, not a flaw',
      'It usually means you stopped choosing',
      'You said yes to too many small things',
      'Cut one thing this week',
      'Protect the work that feels like yours',
    ],
    gradient: 'linear-gradient(160deg, #3a1a1a 0%, #c0392b 50%, #ffb36b 100%)',
  },
  {
    title: 'Ship before ready',
    hookScore: 62,
    lines: [
      'Ship before you feel ready',
      'The version in your head is not real',
      'The version in public is',
      'Let it be rough, let it be useful',
      'You can fix it after it exists',
    ],
    gradient: 'linear-gradient(160deg, #1a1a3a 0%, #4a4ae0 50%, #c8ff3d 100%)',
  },
];

export function buildDemoShorts(count: number, lengthSec: ShortLength, _styleId: CaptionStyleId): Short[] {
  const safeCount = Math.max(0, Math.min(count, DEMO_TRACKS.length));
  const maxStart = DEMO_CLIP_DURATION_SEC - lengthSec;

  return DEMO_TRACKS.slice(0, safeCount).map((track, index) => {
    const startAtSec =
      maxStart === 0 ? 0 : Math.round((index * maxStart) / Math.max(1, safeCount - 1));
    return {
      id: `short-${index + 1}`,
      title: track.title,
      hookScore: track.hookScore,
      durationSec: lengthSec,
      startAtSec,
      captionLines: buildCaptionLines(track.lines, lengthSec),
      gradient: track.gradient,
      fileName: shortFileName(track.title, lengthSec, index),
    };
  });
}
