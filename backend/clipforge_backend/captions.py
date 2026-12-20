"""Caption cue building and ASS subtitle generation for all caption styles."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .transcribe import Segment, Word

STYLE_IDS: tuple[str, ...] = (
    "bold-pop",
    "karaoke",
    "word-reveal",
    "neon-pulse",
    "clean-lower",
    "comic-bounce",
    "typewriter",
    "glitch-cut",
    "gradient-wave",
    "spotlight",
)

MAX_WORDS_PER_CUE = 5
MAX_CUE_SECONDS = 2.0
SENTENCE_END = (".", "!", "?")

# Fonts: libass-safe DejaVu Sans (Inter may not be installed on the render host).
FONT_SANS = "DejaVu Sans"
FONT_MONO = "DejaVu Sans Mono"

# ASS colour format is &HAABBGGRR (BGR).
LIME = "&H3DFFC8&"
VIOLET = "&HFF5C7C&"
AMBER = "&H3DB8FF&"
RED = "&H3D3DFF&"
CYAN = "&HFFFF3D&"
WHITE = "&HFFFFFF&"
BLACK = "&H000000&"


@dataclass
class Cue:
    text: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)


def _segment_words(seg: Segment) -> list[Word]:
    if seg.words:
        return [w for w in seg.words if w.text.strip()]
    tokens = seg.text.split()
    if not tokens:
        return []
    span = max(seg.end - seg.start, 0.0)
    step = span / len(tokens) if span > 0 else 0.0
    return [
        Word(text=tok, start=seg.start + i * step, end=seg.start + (i + 1) * step)
        for i, tok in enumerate(tokens)
    ]


def build_cues(segments: list[Segment], start: float, end: float) -> list[Cue]:
    """Clip transcript to [start, end] and group words into short caption lines."""
    if end <= start:
        return []

    clipped: list[Word] = []
    for seg in segments:
        for w in _segment_words(seg):
            if w.end <= start or w.start >= end:
                continue
            ws = max(w.start, start) - start
            we = min(w.end, end) - start
            if we <= ws:
                continue
            clipped.append(Word(text=w.text.strip(), start=ws, end=we))

    cues: list[Cue] = []
    current: list[Word] = []

    def flush() -> None:
        nonlocal current
        if not current:
            return
        cues.append(
            Cue(
                text=" ".join(w.text for w in current),
                start=current[0].start,
                end=current[-1].end,
                words=list(current),
            )
        )
        current = []

    for w in clipped:
        if current:
            prev = current[-1]
            too_many = len(current) >= MAX_WORDS_PER_CUE
            too_long = (w.end - current[0].start) > MAX_CUE_SECONDS
            sentence_break = prev.text.endswith(SENTENCE_END)
            if too_many or too_long or sentence_break:
                flush()
        current.append(w)
        if w.text.endswith(SENTENCE_END):
            flush()
    flush()
    return cues


def _sanitize(text: str) -> str:
    text = text.replace("\\", "")
    text = text.replace("{", "").replace("}", "")
    text = text.replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", text).strip()


def _ass_time(seconds: float) -> str:
    seconds = max(seconds, 0.0)
    cs_total = int(round(seconds * 100))
    cs = cs_total % 100
    s_total = cs_total // 100
    s = s_total % 60
    m_total = s_total // 60
    m = m_total % 60
    h = m_total // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _style_lines() -> list[str]:
    fmt = (
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding"
    )
    margin_v = 260
    margin_lr = 60

    def style(
        name: str,
        font: str,
        size: int,
        primary: str,
        secondary: str,
        outline_colour: str,
        back_colour: str,
        bold: int,
        border_style: int,
        outline: int,
        shadow: int,
    ) -> str:
        return (
            f"Style: {name},{font},{size},{primary},{secondary},{outline_colour},"
            f"{back_colour},{bold},0,0,0,100,100,0,0,{border_style},{outline},"
            f"{shadow},2,{margin_lr},{margin_lr},{margin_v},1"
        )

    return [
        fmt,
        style("BoldPop", FONT_SANS, 92, WHITE, LIME, BLACK, "&H80000000&", -1, 1, 8, 2),
        # \k starts in SecondaryColour and fills to PrimaryColour: white -> lime.
        style("Karaoke", FONT_SANS, 84, LIME, WHITE, BLACK, "&H80000000&", -1, 1, 6, 2),
        style("WordReveal", FONT_SANS, 84, WHITE, WHITE, BLACK, "&H80000000&", -1, 1, 6, 2),
        style("NeonPulse", FONT_SANS, 84, WHITE, WHITE, VIOLET, "&H80000000&", -1, 1, 6, 2),
        # BorderStyle=3 draws the box with OutlineColour, so the translucent
        # colour must live there (not in BackColour, which only affects shadow).
        style("CleanLower", FONT_SANS, 64, WHITE, WHITE, "&H99000000&", "&H00000000&", 0, 3, 4, 0),
        style("ComicBounce", FONT_SANS, 88, AMBER, AMBER, BLACK, "&H80000000&", -1, 1, 7, 2),
        style("Typewriter", FONT_MONO, 72, WHITE, WHITE, BLACK, "&H80000000&", 0, 1, 5, 1),
        style("GlitchCut", FONT_SANS, 84, WHITE, WHITE, RED, "&H80000000&", -1, 1, 6, 2),
        style("GradientWave", FONT_SANS, 84, LIME, VIOLET, BLACK, "&H80000000&", -1, 1, 6, 2),
        style("Spotlight", FONT_SANS, 84, WHITE, WHITE, AMBER, "&H80000000&", -1, 1, 6, 2),
    ]


_STYLE_NAME = {
    "bold-pop": "BoldPop",
    "karaoke": "Karaoke",
    "word-reveal": "WordReveal",
    "neon-pulse": "NeonPulse",
    "clean-lower": "CleanLower",
    "comic-bounce": "ComicBounce",
    "typewriter": "Typewriter",
    "glitch-cut": "GlitchCut",
    "gradient-wave": "GradientWave",
    "spotlight": "Spotlight",
}


def _karaoke_text(cue: Cue, *, mode: str = "fill") -> str:
    """Build per-word \\k text.

    mode="fill": normal karaoke colour fill (no alpha change).
    mode="reveal": each word starts hidden and fades in at its own offset.
    mode="typewriter": each word starts hidden and appears instantly at its own
        offset, with no fill colour change.
    """
    words = cue.words or [Word(cue.text, cue.start, cue.end)]
    parts: list[str] = []
    cursor = cue.start
    for i, w in enumerate(words):
        text = _sanitize(w.text)
        if not text:
            continue
        gap = max(w.start - cursor, 0.0)
        dur = max(w.end - w.start, 0.0)
        if gap > 0.001:
            parts.append(f"{{\\k{int(round(gap * 100))}}}")
        k = max(int(round(dur * 100)), 1)
        if mode in ("reveal", "typewriter"):
            # \t times are relative to the start of the Dialogue event, so use
            # the word's offset within the cue rather than 0.
            offset_ms = max(int(round((w.start - cue.start) * 1000)), 0)
            fade_ms = 80 if mode == "reveal" else 1
            parts.append(
                f"{{\\k{k}\\alpha&HFF&"
                f"\\t({offset_ms},{offset_ms + fade_ms},\\alpha&H00&)}}{text}"
            )
        else:
            parts.append(f"{{\\k{k}}}{text}")
        parts.append(" " if i < len(words) - 1 else "")
        cursor = w.end
    return "".join(parts).strip()


def _dialogue_text(cue: Cue, style_id: str) -> str:
    words = cue.words or [Word(cue.text, cue.start, cue.end)]
    clean_words = [_sanitize(w.text) for w in words]
    clean_words = [w for w in clean_words if w]
    if not clean_words:
        return ""
    plain = " ".join(clean_words)

    if style_id == "karaoke":
        return _karaoke_text(cue, mode="fill")
    if style_id == "word-reveal":
        return _karaoke_text(cue, mode="reveal")
    if style_id == "typewriter":
        return _karaoke_text(cue, mode="typewriter")
    if style_id == "bold-pop":
        first, *rest = clean_words
        tail = (" " + " ".join(rest)) if rest else ""
        return f"{{\\c{LIME}}}{first}{{\\c{WHITE}}}{tail}"
    if style_id == "neon-pulse":
        return f"{{\\blur4\\fad(80,80)}}{plain}"
    if style_id == "clean-lower":
        return plain
    if style_id == "comic-bounce":
        return f"{{\\fscx100\\fscy100\\t(0,120,\\fscx112\\fscy112)\\t(120,240,\\fscx100\\fscy100)}}{plain}"
    if style_id == "glitch-cut":
        return (
            f"{{\\fscx100\\fscy100\\t(0,60,\\fscx106\\fscy94)"
            f"\\t(60,120,\\fscx94\\fscy106)\\t(120,180,\\fscx100\\fscy100)}}{plain}"
        )
    if style_id == "gradient-wave":
        return f"{{\\c{LIME}\\t(0,{int(max(cue.end - cue.start, 0.1) * 1000)},\\c{VIOLET})}}{plain}"
    if style_id == "spotlight":
        return f"{{\\blur6\\fad(120,120)}}{plain}"
    return plain


def build_ass(
    cues: list[Cue],
    style_id: str,
    width: int = 1080,
    height: int = 1920,
) -> str:
    """Build a complete ASS subtitle document for the given cues and style."""
    if style_id not in _STYLE_NAME:
        style_id = "bold-pop"
    style_name = _STYLE_NAME[style_id]

    lines: list[str] = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        *_style_lines(),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        text = _dialogue_text(cue, style_id)
        if not text:
            continue
        lines.append(
            f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},"
            f"{style_name},,0,0,0,,{text}"
        )
    return "\n".join(lines) + "\n"
