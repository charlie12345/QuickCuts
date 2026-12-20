from clipforge_backend.moments import (
    Moment,
    resolve_count,
    select_moments,
    short_count_bounds,
)
from clipforge_backend.transcribe import Segment


def test_count_bounds_match_frontend():
    assert short_count_bounds(600, 30) == (12, 3)
    assert short_count_bounds(60, 30) == (1, 1)
    assert short_count_bounds(20, 30) == (0, 0)
    assert short_count_bounds(2520, 60) == (12, 6)


def test_count_bounds_non_positive_length_is_safe():
    assert short_count_bounds(600, 0) == (0, 0)
    assert short_count_bounds(600, -30) == (0, 0)
    assert resolve_count(600, 0, "auto", 1) == 0
    assert resolve_count(600, -30, "custom", 3) == 0


def test_resolve_count_custom_capped():
    assert short_count_bounds(150, 30) == (3, 1)
    assert resolve_count(150, 30, "custom", 20) == 3
    assert resolve_count(2520, 60, "auto", 6) == 6
    assert resolve_count(20, 30, "auto", 6) == 0


def test_selects_requested_count_non_overlapping():
    segments = [
        Segment("First group starts here with a clear point.", 0, 30),
        Segment("Second group explains the next idea.", 30, 60),
        Segment("Third group gives another example.", 60, 90),
        Segment("Fourth group closes the topic.", 90, 120),
    ]
    moments = select_moments(segments, duration_sec=120, length_sec=30, count=3)
    assert len(moments) == 3
    for moment in moments:
        assert isinstance(moment, Moment)
        assert moment.end - moment.start == 30
        assert 0 <= moment.start <= 90
    starts = sorted(m.start for m in moments)
    for a, b in zip(starts, starts[1:]):
        assert b - a >= 30


def test_hook_phrase_scores_higher():
    segments = [
        Segment("Plain chatter about the weather today.", 0, 30),
        Segment("The secret mistake nobody tells you? Why how to stop.", 30, 60),
    ]
    moments = select_moments(segments, duration_sec=60, length_sec=30, count=2)
    assert len(moments) == 2
    assert moments[0].start == 30
    assert moments[0].hook_score > moments[1].hook_score


def test_empty_transcript_evenly_spaced():
    moments = select_moments([], duration_sec=120, length_sec=30, count=3)
    assert [m.start for m in moments] == [0, 45, 90]
    assert [m.title for m in moments] == ["Short 1", "Short 2", "Short 3"]
    assert all(m.end - m.start == 30 for m in moments)


def test_evenly_spaced_starts_clamped_to_max_start():
    moments = select_moments([], duration_sec=120.7, length_sec=30, count=2)
    assert len(moments) == 2
    assert moments[0].start == 0
    assert moments[1].start <= 90.7
    assert all(m.end <= 120.7 + 1e-9 for m in moments)

    # Fill path with a single candidate must also stay inside the video.
    segments = [Segment("Only one boundary here.", 0, 10)]
    filled = select_moments(segments, duration_sec=120.7, length_sec=30, count=2)
    assert len(filled) == 2
    assert all(m.start <= 90.7 for m in filled)
    assert all(m.end <= 120.7 + 1e-9 for m in filled)


def test_empty_transcript_caps_overlapping_windows():
    moments = select_moments([], duration_sec=40, length_sec=30, count=3)
    assert len(moments) == 1
    assert moments[0].start == 0
    assert moments[0].end == 30

    exact = select_moments([], duration_sec=30, length_sec=30, count=3)
    assert len(exact) == 1
    assert exact[0].start == 0
    assert exact[0].end == 30


def test_duration_shorter_than_length_returns_empty():
    segments = [Segment("Too short for a window.", 0, 10)]
    assert select_moments(segments, duration_sec=20, length_sec=30, count=3) == []
    assert select_moments([], duration_sec=20, length_sec=30, count=3) == []


def test_title_from_opening_line_truncated():
    long_line = (
        "This is a very long opening line that should be truncated cleanly at a word boundary, right?"
    )
    segments = [Segment(long_line, 0, 30)]
    moments = select_moments(segments, duration_sec=30, length_sec=30, count=1)
    assert len(moments) == 1
    title = moments[0].title
    assert len(title) <= 48
    assert not title.endswith((",", ".", "?", "!", ";", ":", "-"))
    assert not title.endswith(" ")
