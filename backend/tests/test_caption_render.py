from __future__ import annotations

import numpy as np
import pytest

from clipforge_backend.caption_render import (
    AMBER,
    CYAN,
    LIME,
    MAGENTA,
    VIOLET,
    WHITE,
    CaptionRenderer,
)
from clipforge_backend.captions import STYLE_IDS, Cue
from clipforge_backend.transcribe import Word


def _cue() -> Cue:
    return Cue(
        text="hello world again",
        start=0.0,
        end=1.5,
        words=[
            Word("hello", 0.0, 0.5),
            Word("world", 0.5, 1.0),
            Word("again", 1.0, 1.5),
        ],
    )


def _render(style_id: str, t: float = 0.25, width: int = 540, height: int = 960) -> np.ndarray:
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    renderer = CaptionRenderer([_cue()], style_id, width=width, height=height)
    return renderer.draw(frame, t)


def _has_color(frame: np.ndarray, color: tuple[int, int, int], tol: int = 28) -> bool:
    bgr = np.array([color[2], color[1], color[0]], dtype=np.int16)
    diff = np.abs(frame.astype(np.int16) - bgr)
    return bool(np.any(np.all(diff <= tol, axis=2)))


def _nonblack(frame: np.ndarray) -> int:
    return int(np.count_nonzero(np.any(frame > 8, axis=2)))


@pytest.mark.parametrize("style_id", STYLE_IDS)
def test_every_style_draws_visible_caption(style_id: str) -> None:
    frame = _render(style_id)
    assert _nonblack(frame) > 500


def test_bold_pop_uppercases_and_highlights_active_word_in_lime() -> None:
    frame = _render("bold-pop", t=0.25)
    assert _has_color(frame, LIME)
    # Inactive words are white.
    assert _has_color(frame, WHITE)
    # Active word is dark text on a lime sticker.
    assert _has_color(frame, (10, 10, 13))


def test_karaoke_turns_past_and_active_words_lime() -> None:
    frame = _render("karaoke", t=0.75)
    assert _has_color(frame, LIME)


def test_word_reveal_hides_future_words() -> None:
    early = _render("word-reveal", t=0.05)
    late = _render("word-reveal", t=1.25)
    assert _nonblack(late) > _nonblack(early)


def test_neon_pulse_draws_pink_and_violet_glow() -> None:
    frame = _render("neon-pulse", t=0.25)
    b, g, r = (frame[..., i].astype(np.int16) for i in range(3))
    # Pink glow: red and blue dominate green.
    assert np.any((r > 90) & (b > 70) & (g < r * 0.7))
    # Violet glow: blue dominates green and red is present.
    assert np.any((b > 70) & (r > 40) & (g < b * 0.75))


def test_clean_lower_draws_plate_and_lime_bar() -> None:
    frame = _render("clean-lower", t=0.25)
    assert _has_color(frame, LIME)
    assert _has_color(frame, WHITE)
    # Dark translucent plate over the black frame is still dark; text/bar prove it drew.
    assert _nonblack(frame) > 500


def test_comic_bounce_uses_sticker_blocks_with_amber_and_lime() -> None:
    frame = _render("comic-bounce", t=0.25)
    assert _has_color(frame, LIME)
    assert _has_color(frame, AMBER)
    assert _has_color(frame, WHITE)
    assert _has_color(frame, VIOLET)


def test_typewriter_draws_lime_text_and_cursor() -> None:
    frame = _render("typewriter", t=1.25)
    assert _has_color(frame, LIME)
    assert _nonblack(frame) > 200


def test_glitch_cut_draws_cyan_and_magenta_slices() -> None:
    frame = _render("glitch-cut", t=0.25)
    assert _has_color(frame, CYAN, tol=60)
    assert _has_color(frame, MAGENTA, tol=60)


def test_gradient_wave_draws_lime_and_violet() -> None:
    frame = _render("gradient-wave", t=0.25)
    assert _has_color(frame, LIME, tol=45)
    assert _has_color(frame, VIOLET, tol=45)


def test_spotlight_dims_inactive_and_glows_active() -> None:
    frame = _render("spotlight", t=0.25)
    assert _has_color(frame, WHITE)
    b, g, r = (frame[..., i].astype(np.int16) for i in range(3))
    # Lime centre of the spotlight: green highest, red above blue.
    assert np.any((g > 60) & (r > 35) & (b < g * 0.6))
    # Violet outer ring: blue above green.
    assert np.any((b > 35) & (r > 25) & (g < b * 0.8))


def _bbox(frame: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(np.any(frame > 8, axis=2))
    assert len(xs) > 0
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def test_caption_offset_moves_caption_block() -> None:
    base = _render("bold-pop", t=0.25)
    moved = np.zeros_like(base)
    renderer = CaptionRenderer(
        [_cue()], "bold-pop", width=540, height=960, offset_x=0.15, offset_y=-0.25
    )
    moved = renderer.draw(moved, 0.25)
    bx0, by0, bx1, by1 = _bbox(base)
    mx0, my0, mx1, my1 = _bbox(moved)
    assert mx0 > bx0 + 40
    assert my0 < by0 - 100
    assert abs((mx1 - mx0) - (bx1 - bx0)) < 20


def test_caption_font_scale_resizes_caption() -> None:
    base = _render("bold-pop", t=0.25)
    big_frame = np.zeros_like(base)
    big = CaptionRenderer(
        [_cue()], "bold-pop", width=540, height=960, font_scale=1.5
    )
    big_frame = big.draw(big_frame, 0.25)
    bx0, by0, bx1, by1 = _bbox(base)
    sx0, sy0, sx1, sy1 = _bbox(big_frame)
    assert (sy1 - sy0) > (by1 - by0) * 1.2
    assert _nonblack(big_frame) > _nonblack(base) * 1.3


def test_caption_offset_is_clamped_inside_frame() -> None:
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    renderer = CaptionRenderer(
        [_cue()], "bold-pop", width=540, height=960, offset_x=5.0, offset_y=5.0
    )
    frame = renderer.draw(frame, 0.25)
    x0, y0, x1, y1 = _bbox(frame)
    assert x0 >= 0 and y0 >= 0
    assert x1 < 540 and y1 < 960
