import type { CaptionStyle } from '../types';

export const CAPTION_STYLES: CaptionStyle[] = [
  {
    id: 'bold-pop',
    name: 'Bold Pop',
    tag: 'Signature',
    description: 'Chunky uppercase words that punch in one at a time. The default.',
    sampleLines: ['NOBODY TELLS YOU', 'THIS ABOUT STARTING', 'AND WHY IT MATTERS'],
  },
  {
    id: 'karaoke',
    name: 'Karaoke',
    tag: 'Sync',
    description: 'Words light up in sync with the voice, like a sing-along.',
    sampleLines: ['THE ONE HABIT', 'THAT ACTUALLY STUCK', 'AND CHANGED EVERYTHING'],
  },
  {
    id: 'word-reveal',
    name: 'Word Reveal',
    tag: 'Clean',
    description: 'Each word rises into place as it is spoken. Calm and legible.',
    sampleLines: ['STOP WAITING', 'FOR THE MOMENT', 'YOU FEEL READY'],
  },
  {
    id: 'neon-pulse',
    name: 'Neon Pulse',
    tag: 'Loud',
    description: 'Glowing text that shifts color on the beat. Built for high-energy clips.',
    sampleLines: ['MAKE IT LOUD', 'TURN IT UP', 'OWN THE ROOM'],
  },
  {
    id: 'clean-lower',
    name: 'Clean Lower',
    tag: 'Minimal',
    description: 'Subtle lower-third captions on a soft dark plate. Lets the footage lead.',
    sampleLines: ['The ugly draft that went viral', 'Nobody saw the first version', 'That was the whole point'],
  },
  {
    id: 'comic-bounce',
    name: 'Comic Bounce',
    tag: 'Fun',
    description: 'Sticker-style blocks that hop and tilt. Playful and very shareable.',
    sampleLines: ['FIRST 100 VIDEOS', 'ARE ALLOWED TO', 'BE A LITTLE WEIRD'],
  },
  {
    id: 'typewriter',
    name: 'Typewriter',
    tag: 'Retro',
    description: 'Characters type on with a blinking cursor. Great for punchlines and lists.',
    sampleLines: ['3 things I wish', 'I knew sooner', 'before hitting publish'],
  },
  {
    id: 'glitch-cut',
    name: 'Glitch Cut',
    tag: 'Edgy',
    description: 'RGB-split jitter and quick cuts for sharp, high-contrast moments.',
    sampleLines: ['THIS CHANGED', 'EVERYTHING', 'OVERNIGHT'],
  },
  {
    id: 'gradient-wave',
    name: 'Gradient Wave',
    tag: 'Vibrant',
    description: 'A moving lime-to-violet gradient fills the letters.',
    sampleLines: ['CREATE FIRST', 'POLISH LATER', 'SHIP IT TODAY'],
  },
  {
    id: 'spotlight',
    name: 'Spotlight',
    tag: 'Dramatic',
    description: 'Words sit dim until a moving highlight sweeps across them.',
    sampleLines: ['ONE SENTENCE', 'CHANGED THE', 'WHOLE CONVERSATION'],
  },
];
