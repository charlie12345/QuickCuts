"""Import one public YouTube video; never pass a submitted URL to the downloader."""

import json
import math
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .errors import CancelledError
from .proc import run_command

_VIDEO_ID = re.compile(r'[a-zA-Z0-9_-]{11}')
_INVALID = 'Enter a YouTube video link, not a channel or playlist.'
_LIMIT = 4 * 60 * 60
_PREVIEWS = threading.BoundedSemaphore(3)


def parse_video_id(url: str) -> str:
    if len(url) > 2048:
        raise ValueError(_INVALID)
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        raise ValueError(_INVALID) from None
    host = parts.netloc.lower()
    path = parts.path.rstrip('/')
    candidate = ''
    if parts.scheme not in ('http', 'https'):
        raise ValueError(_INVALID)
    if host in ('youtu.be', 'www.youtu.be'):
        candidate = path.removeprefix('/')
    elif host in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'):
        if path == '/watch':
            ids = parse_qs(parts.query).get('v', [])
            if len(ids) == 1:
                candidate = ids[0]
        elif path.startswith(('/shorts/', '/embed/', '/live/')):
            candidate = path.split('/', 2)[2]
    if not _VIDEO_ID.fullmatch(candidate):
        raise ValueError(_INVALID)
    return candidate


def _run(video_id: str, *args: str, timeout: int, cancel: threading.Event | None = None) -> str:
    if not _VIDEO_ID.fullmatch(video_id):
        raise ValueError(_INVALID)
    cmd = [
        'yt-dlp', '--ignore-config', '--no-playlist', '--no-progress', '--no-warnings',
        '--js-runtimes', 'node', '--socket-timeout', '15', '--retries', '2',
        *args, '--', f'https://www.youtube.com/watch?v={video_id}',
    ]
    try:
        result = run_command(cmd, timeout=timeout, cancel=cancel, text=True)
    except FileNotFoundError as exc:
        raise RuntimeError('YouTube import requires yt-dlp on the server.') from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('YouTube timed out. Try again later.') from exc
    if result.returncode:
        if 'No space left' in result.stderr:
            raise RuntimeError('Not enough disk space to download the video.')
        raise RuntimeError('Could not access this YouTube video. Check that it is public and available without signing in, or upload the file instead.')
    return result.stdout


def preview(url: str) -> dict:
    video_id = parse_video_id(url)
    if not _PREVIEWS.acquire(blocking=False):
        raise RuntimeError('YouTube previews are busy. Try again shortly.')
    try:
        output = _run(video_id, '--simulate', '--print', '%(.{title,duration,live_status})j', timeout=60)
    finally:
        _PREVIEWS.release()
    try:
        info = json.loads(output)
    except json.JSONDecodeError as exc:
        raise RuntimeError('YouTube returned no usable video information.') from exc
    duration = info.get('duration')
    if (info.get('live_status') in ('is_live', 'is_upcoming', 'post_live')
            or not isinstance(duration, (int, float)) or not math.isfinite(duration)
            or not 0 < duration <= _LIMIT):
        raise ValueError('Choose a recorded YouTube video up to four hours long.')
    return {'id': video_id, 'title': info.get('title') or video_id, 'durationSec': duration}


def download(video_id: str, destination: Path, cancel_event: threading.Event) -> None:
    # Stage the separate streams and merge on the same filesystem. Only a
    # complete source may be reused after cancellation or a server restart.
    with tempfile.TemporaryDirectory(dir=destination.parent.parent, prefix='.youtube-') as tmp:
        target = Path(tmp) / 'video.mkv'
        _run(
            video_id, '--match-filters', f'!is_live & duration > 0 & duration <= {_LIMIT}',
            '--format', 'bv[height<=1080]+ba/b[height<=1080]',
            '--merge-output-format', 'mkv', '--remux-video', 'mkv',
            '--output', str(target.with_suffix('.%(ext)s')), timeout=7200, cancel=cancel_event,
        )
        if cancel_event.is_set():
            raise CancelledError('Cancelled')
        if not target.is_file() or not target.stat().st_size:
            raise RuntimeError('No downloadable recording found. Choose a video up to four hours long.')
        target.replace(destination)
