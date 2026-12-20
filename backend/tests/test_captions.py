from __future__ import annotations

import re

from clipforge_backend.captions import STYLE_IDS, Cue, build_ass, build_cues
from clipforge_backend.transcribe import Segment, Word


def _make_segments() -> list[Segment]:
    # Words every 0.4s from 10s to 50s, with sentence punctuation every 6 words.
    words: list[Word] = []
    t = 10.0
    idx = 0
    while t < 50.0:
        idx += 1
        text = f"w{idx}"
        if idx % 6 == 0:
            text += "."
        words.append(Word(text=text, start=t, end=t + 0.35))
        t += 0.4
    segments: list[Segment] = []
    for i in range(0, len(words), 12):
        chunk = words[i : i + 12]
        segments.append(
            Segment(
                text=" ".join(w.text for w in chunk),
                start=chunk[0].start,
                end=chunk[-1].end,
                words=chunk,
            )
        )
    return segments


def test_build_cues_clips_and_groups() -> None:
    segments = _make_segments()
    cues = build_cues(segments, 20.0, 50.0)
    assert cues
    for cue in cues:
        assert 0.0 <= cue.start < cue.end <= 30.0 + 1e-6
        assert len(cue.words) <= 5
        assert cue.end - cue.start <= 2.0 + 1e-6
        assert len(cue.text.split()) == len(cue.words)
    # Text preserved in order.
    expected = [
        w.text
        for seg in segments
        for w in seg.words
        if w.end > 20.0 and w.start < 50.0
    ]
    got = [w.text for cue in cues for w in cue.words]
    assert got == expected
    # Sentence breaks respected: no cue contains a word after a sentence-ending word.
    for cue in cues:
        for w in cue.words[:-1]:
            assert not w.text.endswith((".", "!", "?"))


def test_build_cues_empty() -> None:
    assert build_cues([], 0.0, 10.0) == []


def test_build_ass_all_styles_valid() -> None:
    cues = build_cues(_make_segments(), 20.0, 50.0)
    assert len(STYLE_IDS) == 10
    for style_id in STYLE_IDS:
        ass = build_ass(cues, style_id)
        assert "[Script Info]" in ass
        assert "PlayResX: 1080" in ass
        assert "PlayResY: 1920" in ass
        assert "[V4+ Styles]" in ass
        assert "[Events]" in ass
        dialogues = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
        assert len(dialogues) == len(cues)
        for line in dialogues:
            assert re.search(r"\d:\d\d:\d\d\.\d\d", line)


def test_build_ass_escapes_braces_and_newlines() -> None:
    cue = Cue(
        text="hello {\\b1}world\nnext",
        start=0.0,
        end=1.0,
        words=[
            Word("hello", 0.0, 0.4),
            Word("{\\b1}world", 0.4, 0.7),
            Word("next", 0.7, 1.0),
        ],
    )
    ass = build_ass([cue], "bold-pop")
    dialogue = next(ln for ln in ass.splitlines() if ln.startswith("Dialogue:"))
    payload = dialogue.split(",", 9)[9]
    # Strip our own override blocks; no user braces may remain.
    stripped = re.sub(r"\{[^}]*\}", "", payload)
    assert "{" not in stripped
    assert "}" not in stripped
    assert "\\n" not in stripped
    assert "{\\b1}" not in dialogue


def test_build_ass_strips_backslash_escapes() -> None:
    cue = Cue(
        text="hello \\Nworld",
        start=0.0,
        end=1.0,
        words=[
            Word("hello", 0.0, 0.4),
            Word("\\Nworld", 0.4, 0.7),
            Word("{\\b1}next", 0.7, 1.0),
        ],
    )
    for style_id in ("bold-pop", "karaoke", "word-reveal", "typewriter", "clean-lower"):
        ass = build_ass([cue], style_id)
        dialogue = next(ln for ln in ass.splitlines() if ln.startswith("Dialogue:"))
        payload = dialogue.split(",", 9)[9]
        stripped = re.sub(r"\{[^}]*\}", "", payload)
        assert "\\" not in stripped
        assert "\\N" not in stripped
        assert "{\\b1}" not in dialogue


def test_karaoke_style_has_k_timings() -> None:
    cues = build_cues(_make_segments(), 20.0, 30.0)
    for style_id in ("karaoke", "word-reveal"):
        ass = build_ass(cues, style_id)
        dialogues = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
        assert dialogues
        for line in dialogues:
            assert "\\k" in line
    clean = build_ass(cues, "clean-lower")
    for line in clean.splitlines():
        if line.startswith("Dialogue:"):
            assert "\\k" not in line


def test_unknown_style_falls_back_to_bold_pop() -> None:
    cues = build_cues(_make_segments(), 20.0, 25.0)
    bold = build_ass(cues, "bold-pop")
    unknown = build_ass(cues, "does-not-exist")
    assert unknown == bold


def _style_fields(ass: str, name: str) -> list[str]:
    for line in ass.splitlines():
        if line.startswith(f"Style: {name},"):
            return line.split(",")
    raise AssertionError(f"style {name} not found")


def _dialogue_payloads(ass: str) -> list[str]:
    return [
        ln.split(",", 9)[9]
        for ln in ass.splitlines()
        if ln.startswith("Dialogue:")
    ]


def test_karaoke_style_fills_white_to_lime() -> None:
    ass = build_ass([], "karaoke")
    fields = _style_fields(ass, "Karaoke")
    # Format: Style: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, ...
    assert fields[3] == "&H3DFFC8&"  # Primary = lime (fill target)
    assert fields[4] == "&HFFFFFF&"  # Secondary = white (start colour)


def test_clean_lower_box_is_translucent() -> None:
    ass = build_ass([], "clean-lower")
    fields = _style_fields(ass, "CleanLower")
    # Format: ..., OutlineColour (idx 5), BackColour (idx 6), ...
    assert fields[5] == "&H99000000&"
    assert fields[15] == "3"  # BorderStyle opaque box


def test_word_reveal_times_each_word_at_its_offset() -> None:
    cue = Cue(
        text="one two three",
        start=0.0,
        end=1.5,
        words=[
            Word("one", 0.0, 0.5),
            Word("two", 0.5, 1.0),
            Word("three", 1.0, 1.5),
        ],
    )
    ass = build_ass([cue], "word-reveal")
    payload = _dialogue_payloads(ass)[0]
    assert "\\t(0,80,\\alpha&H00&)" in payload
    assert "\\t(500,580,\\alpha&H00&)" in payload
    assert "\\t(1000,1080,\\alpha&H00&)" in payload
    assert "\\t(0,1," not in payload


def test_typewriter_reveals_per_word_without_fill() -> None:
    cue = Cue(
        text="one two",
        start=0.0,
        end=1.0,
        words=[Word("one", 0.0, 0.5), Word("two", 0.5, 1.0)],
    )
    karaoke = _dialogue_payloads(build_ass([cue], "karaoke"))[0]
    typewriter = _dialogue_payloads(build_ass([cue], "typewriter"))[0]
    assert typewriter != karaoke
    assert "\\k" in typewriter
    assert "\\alpha&HFF&" in typewriter
    assert "\\t(0,1,\\alpha&H00&)" in typewriter
    assert "\\t(500,501,\\alpha&H00&)" in typewriter
    assert "\\c" not in typewriter
