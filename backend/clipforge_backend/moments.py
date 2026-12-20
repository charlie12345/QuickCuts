"""Moment selection and short count rules."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .transcribe import Segment

MIN_CAP = 1
MAX_CAP = 12
MAX_AUTO = 10
MAX_TITLE_LEN = 48

HOOK_WORDS = (
    "secret",
    "mistake",
    "why",
    "how to",
    "nobody tells you",
    "never",
    "stop",
    "biggest",
    "changed",
)
_LIST_MARKERS = re.compile(r"(?:^|\s)(?:\d+[.)]|[-*•])\s")
_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")
_TRAILING_PUNCT = ".,;:!?-—– "


@dataclass
class Moment:
    start: float
    end: float
    title: str
    hook_score: int
    segments: list[Segment] = field(default_factory=list)


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _js_round(value: float) -> int:
    """Match JS Math.round for positive values (half rounds up)."""
    return int(math.floor(value + 0.5))


def short_count_bounds(duration_sec: float, length_sec: int) -> tuple[int, int]:
    if length_sec <= 0 or not math.isfinite(duration_sec) or duration_sec < length_sec:
        return (0, 0)
    cap = int(_clamp(math.floor(duration_sec / (length_sec * 1.5)), MIN_CAP, MAX_CAP))
    auto = int(
        _clamp(
            _js_round(duration_sec / (length_sec * 7)),
            MIN_CAP,
            min(MAX_AUTO, cap),
        )
    )
    return (cap, auto)


def _clamp_custom_count(value: float, cap: int) -> int:
    if cap <= 0:
        return 0
    if not math.isfinite(value):
        return MIN_CAP
    return int(_clamp(_js_round(value), MIN_CAP, cap))


def resolve_count(
    duration_sec: float,
    length_sec: int,
    count_mode: str,
    custom_count: int,
) -> int:
    cap, auto = short_count_bounds(duration_sec, length_sec)
    if cap <= 0:
        return 0
    if count_mode == "auto":
        return auto
    return _clamp_custom_count(custom_count, cap)


def _window_segments(segments: list[Segment], start: float, end: float) -> list[Segment]:
    return [
        seg
        for seg in segments
        if seg.end > start and seg.start < end and seg.text.strip()
    ]


def _raw_score(
    window_segs: list[Segment],
    start: float,
    length_sec: int,
    picked: list[tuple[float, float]],
) -> float:
    text = " ".join(seg.text.strip() for seg in window_segs).strip()
    lower = text.lower()
    score = 0.0

    for word in HOOK_WORDS:
        score += 2.0 * lower.count(word)
    score += 3.0 * text.count("?")
    score += 1.5 * len(_NUMBER_RE.findall(text))
    score += 2.0 * len(_LIST_MARKERS.findall(text))

    words = text.split()
    density = len(words) / max(1, length_sec)
    score += density * 5.0

    # Sentence-boundary start bonus.
    if window_segs and abs(window_segs[0].start - start) < 1e-6:
        first_text = window_segs[0].text.strip()
        if start == 0 or first_text[:1].isupper():
            score += 1.0

    # Small penalty for overlap with already-picked windows.
    end = start + length_sec
    for p_start, p_end in picked:
        overlap = max(0.0, min(end, p_end) - max(start, p_start))
        if overlap > 0:
            score -= 4.0 * (overlap / max(1, length_sec))

    return score


def _evenly_spaced_starts(duration_sec: float, length_sec: int, count: int) -> list[float]:
    if count <= 0 or length_sec <= 0 or not math.isfinite(duration_sec):
        return []
    if duration_sec < length_sec:
        return []
    max_start = max(0.0, duration_sec - length_sec)
    # Never return more windows than can fit without overlapping.
    feasible = max(1, int(math.floor(duration_sec / length_sec)))
    count = min(count, feasible)
    if count == 1 or max_start == 0:
        return [0.0]
    starts: list[float] = []
    for i in range(count):
        raw = (i * max_start) / (count - 1)
        start = min(max(0.0, float(_js_round(raw))), max_start)
        if starts and start - starts[-1] < length_sec - 1e-9:
            continue
        starts.append(start)
    return starts


def _overlap_fraction(
    start: float, end: float, picked: list[tuple[float, float]]
) -> float:
    if not picked:
        return 0.0
    length = max(1e-9, end - start)
    return max(
        max(0.0, min(end, p_end) - max(start, p_start)) / length
        for p_start, p_end in picked
    )


def _clean_title(text: str, fallback: str) -> str:
    title = " ".join(text.split()).strip()
    if not title:
        return fallback
    if len(title) > MAX_TITLE_LEN:
        cut = title[:MAX_TITLE_LEN]
        if title[MAX_TITLE_LEN] != " ":
            space = cut.rfind(" ")
            if space > 0:
                cut = cut[:space]
        title = cut
    title = title.rstrip(_TRAILING_PUNCT)
    return title or fallback


def select_moments(
    segments: list[Segment],
    duration_sec: float,
    length_sec: int,
    count: int,
) -> list[Moment]:
    if count <= 0 or length_sec <= 0:
        return []
    if not math.isfinite(duration_sec) or duration_sec < length_sec:
        return []

    max_start = max(0.0, duration_sec - length_sec)
    if not segments:
        starts = _evenly_spaced_starts(duration_sec, length_sec, count)
        return [
            Moment(
                start=float(start),
                end=float(start + length_sec),
                title=f"Short {i + 1}",
                hook_score=0,
                segments=[],
            )
            for i, start in enumerate(starts)
        ]

    # Candidate windows start at segment boundaries within [0, duration - L].
    candidate_starts: list[float] = []
    for seg in segments:
        if 0.0 <= seg.start <= max_start:
            if not candidate_starts or abs(seg.start - candidate_starts[-1]) > 1e-6:
                candidate_starts.append(seg.start)
    if not candidate_starts:
        candidate_starts = [0.0]

    picked: list[tuple[float, float]] = []
    picked_raw: list[tuple[float, float, list[Segment]]] = []

    while len(picked) < count:
        best: tuple[float, float, list[Segment]] | None = None
        for start in candidate_starts:
            end = start + length_sec
            if _overlap_fraction(start, end, picked) >= 0.25:
                continue
            window_segs = _window_segments(segments, start, end)
            score = _raw_score(window_segs, start, length_sec, picked)
            if best is None or score > best[0]:
                best = (score, start, window_segs)
        if best is None:
            break
        score, start, window_segs = best
        picked.append((start, start + length_sec))
        picked_raw.append((score, start, window_segs))

    # Fill remaining slots with evenly spaced non-overlapping windows.
    if len(picked) < count:
        for start in _evenly_spaced_starts(duration_sec, length_sec, count):
            if len(picked) >= count:
                break
            end = start + length_sec
            if _overlap_fraction(start, end, picked) >= 0.25:
                continue
            window_segs = _window_segments(segments, start, end)
            score = _raw_score(window_segs, start, length_sec, picked)
            picked.append((start, end))
            picked_raw.append((score, start, window_segs))

    max_raw = max((score for score, _, _ in picked_raw), default=0.0)
    moments: list[Moment] = []
    for i, (score, start, window_segs) in enumerate(picked_raw):
        if max_raw > 0:
            hook_score = _js_round(_clamp(100.0 * score / max_raw, 0.0, 100.0))
        else:
            hook_score = 0
        opening = window_segs[0].text if window_segs else ""
        moments.append(
            Moment(
                start=float(start),
                end=float(start + length_sec),
                title=_clean_title(opening, f"Short {i + 1}"),
                hook_score=hook_score,
                segments=window_segs,
            )
        )
    return moments
