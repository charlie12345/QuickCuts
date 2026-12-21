import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipforge_backend import youtube
from clipforge_backend.errors import CancelledError
from clipforge_backend.main import create_app
from clipforge_backend.proc import CommandResult


@pytest.mark.parametrize('url', [
    'https://www.youtube.com/watch?v=ofBfiYsz9VU&t=10&list=other',
    'https://youtu.be/ofBfiYsz9VU?si=abc',
    'https://m.youtube.com/shorts/ofBfiYsz9VU',
    'https://youtube.com/embed/ofBfiYsz9VU',
])
def test_preview_only_contacts_canonical_video(monkeypatch, settings, url):
    def command(args, **kwargs):
        assert args[-1] == 'https://www.youtube.com/watch?v=ofBfiYsz9VU'
        assert '--no-playlist' in args
        return CommandResult(0, json.dumps({'title': 'Un día', 'duration': 14400}), '')

    monkeypatch.setattr(youtube, 'run_command', command)
    response = TestClient(create_app(settings)).post('/api/youtube/preview', json={'url': url})
    assert response.json() == {'id': 'ofBfiYsz9VU', 'title': 'Un día', 'durationSec': 14400}


@pytest.mark.parametrize('url', [
    'http://127.0.0.1/watch?v=ofBfiYsz9VU', 'file:///tmp/movie.mp4',
    'https://youtube.com@localhost/watch?v=ofBfiYsz9VU',
    'https://youtube.com.example/watch?v=ofBfiYsz9VU',
    'https://youtube.com/playlist?list=ofBfiYsz9VU',
    'https://youtu.be/../../file', 'https://youtube.com/watch?v=ofBfiYsz9VU%26',
])
def test_rejects_non_video_sources(settings, url):
    client = TestClient(create_app(settings))
    assert client.post('/api/youtube/preview', json={'url': url}).status_code == 400
    assert client.post('/api/jobs', data={'youtubeUrl': url, 'settings': '{}'}).status_code == 400
    assert client.get('/api/jobs').json()['jobs'] == []


@pytest.mark.parametrize('metadata', [{'duration': 14401}, {'duration': 50, 'live_status': 'is_live'}, {'duration': None}])
def test_rejects_live_or_unsupported_length(monkeypatch, metadata):
    monkeypatch.setattr(youtube, '_run', lambda *a, **kw: json.dumps(metadata))
    with pytest.raises(ValueError, match='recorded'):
        youtube.preview('https://youtu.be/ofBfiYsz9VU')


def test_cancellation_never_publishes_partial_video(tmp_path, monkeypatch):
    job = tmp_path / 'job'
    job.mkdir()
    cancel = threading.Event()

    def interrupted(*args, **kwargs):
        target = args[args.index('--output') + 1]
        Path(target.replace('%(ext)s', 'mkv')).write_bytes(b'partial')
        cancel.set()
        return ''

    monkeypatch.setattr(youtube, '_run', interrupted)
    with pytest.raises(CancelledError):
        youtube.download('ofBfiYsz9VU', job / 'source.mkv', cancel)
    assert list(tmp_path.rglob('*')) == [job]
