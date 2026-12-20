"""Render caption styles directly onto output frames.

The front-end caption picker is the visual source of truth.  ASS/libass can
only approximate its sticker blocks, per-word highlights, gradients and glows,
so the renderer draws the active caption with Pillow using the same layout,
colours, weights and animations as the CSS previews.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .captions import Cue
from .transcribe import Word

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
INTER_FONT_PATH = ASSETS_DIR / "InterVariable.ttf"
MONO_FONT_PATH = ASSETS_DIR / "DejaVuSansMono.ttf"

LIME = (200, 255, 61)
VIOLET = (124, 92, 255)
AMBER = (245, 181, 68)
WHITE = (255, 255, 255)
BLACK = (10, 10, 13)
CYAN = (0, 240, 255)
MAGENTA = (255, 43, 214)
PINK = (255, 79, 216)

# CSS previews are authored in a 300px-wide phone frame.  Fixed pixel values
# (borders, shadows, blur radii) scale with the output width.
REFERENCE_WIDTH = 300.0


@dataclass(frozen=True)
class _StyleSpec:
    cqw: float
    weight: int
    uppercase: bool
    mono: bool
    gap_em: float
    line_height_em: float
    align: str = "center"
    bottom_margin_frac: float = 0.14
    max_width_frac: float = 0.84


_STYLE_SPECS: dict[str, _StyleSpec] = {
    "bold-pop": _StyleSpec(11.0, 900, True, False, 0.28, 1.08),
    "karaoke": _StyleSpec(10.5, 800, True, False, 0.28, 1.08),
    "word-reveal": _StyleSpec(10.0, 700, True, False, 0.28, 1.08),
    "neon-pulse": _StyleSpec(11.0, 900, True, False, 0.28, 1.08),
    "clean-lower": _StyleSpec(6.5, 600, False, False, 0.28, 1.25, align="left", bottom_margin_frac=0.08),
    "comic-bounce": _StyleSpec(9.5, 900, True, False, 0.22, 1.08),
    "typewriter": _StyleSpec(7.5, 600, False, True, 0.28, 1.08, align="left"),
    "glitch-cut": _StyleSpec(11.0, 900, True, False, 0.28, 1.08),
    "gradient-wave": _StyleSpec(11.0, 900, True, False, 0.28, 1.08),
    "spotlight": _StyleSpec(10.5, 800, True, False, 0.28, 1.08),
}


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_color(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(round(_lerp(a[0], b[0], t))),
        int(round(_lerp(a[1], b[1], t))),
        int(round(_lerp(a[2], b[2], t))),
    )


def _ease_out_cubic(t: float) -> float:
    t = _clamp(t, 0.0, 1.0)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out(t: float) -> float:
    t = _clamp(t, 0.0, 1.0)
    return 0.5 - 0.5 * math.cos(math.pi * t)


_FONT_CACHE: dict[tuple[int, int, bool], ImageFont.FreeTypeFont] = {}


def _get_font(size: int, weight: int, mono: bool) -> ImageFont.FreeTypeFont:
    key = (size, weight, mono)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    if mono and MONO_FONT_PATH.is_file():
        font = ImageFont.truetype(str(MONO_FONT_PATH), size)
    else:
        font = ImageFont.truetype(str(INTER_FONT_PATH), size)
        try:
            font.set_variation_by_axes([weight])
        except Exception:
            pass
    _FONT_CACHE[key] = font
    return font


@dataclass
class _WordBox:
    index: int
    word: Word
    text: str
    x: float
    y: float
    width: float
    height: float
    sticker_w: float
    sticker_h: float
    line_index: int


@dataclass
class _CueLayout:
    cue: Cue
    words: list[_WordBox]
    lines: list[list[int]]
    block_x: float
    block_y: float
    block_w: float
    block_h: float
    line_height: float
    font_size: float
    plate: tuple[float, float, float, float] | None = None


def _cue_words(cue: Cue) -> list[Word]:
    if cue.words:
        return [w for w in cue.words if w.text.strip()]
    tokens = cue.text.split()
    if not tokens:
        return []
    span = max(cue.end - cue.start, 0.0)
    step = span / len(tokens) if span > 0 else 0.0
    return [
        Word(text=tok, start=cue.start + i * step, end=cue.start + (i + 1) * step)
        for i, tok in enumerate(tokens)
    ]


class CaptionRenderer:
    """Draws the active caption cue onto a BGR frame for a given style."""

    def __init__(
        self,
        cues: list[Cue],
        style_id: str,
        width: int = 1080,
        height: int = 1920,
        *,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        font_scale: float = 1.0,
    ) -> None:
        self.cues = list(cues)
        self.style_id = style_id if style_id in _STYLE_SPECS else "bold-pop"
        self.spec = _STYLE_SPECS[self.style_id]
        self.width = width
        self.height = height
        self.scale = width / REFERENCE_WIDTH
        self.offset_x = _clamp(float(offset_x), -0.5, 0.5)
        self.offset_y = _clamp(float(offset_y), -0.5, 0.5)
        self.font_scale = _clamp(float(font_scale), 0.5, 2.0)
        self.font_size = max(
            12, int(round(width * self.spec.cqw / 100.0 * self.font_scale))
        )
        self.font = _get_font(self.font_size, self.spec.weight, self.spec.mono)
        self._layouts = [self._layout_cue(cue) for cue in self.cues]
        # Static caption styles render identical overlay layers for every frame
        # within a cue/active-word span.  Cache those layers so the expensive
        # text drawing and Gaussian glow are done once per word, not per frame.
        self._static_layer_cache: dict[
            tuple[int, int], tuple[int, tuple[int, int, int, int], list[Image.Image]]
        ] = {}

    # ------------------------------------------------------------------ layout
    def _layout_cue(self, cue: Cue) -> _CueLayout:
        words = _cue_words(cue)
        if not words:
            return _CueLayout(cue, [], [], 0.0, 0.0, 0.0, 0.0, 0.0, self.font_size)

        spec = self.spec
        font = self.font
        fs = float(self.font_size)
        max_width = self.width * spec.max_width_frac
        gap = spec.gap_em * fs
        is_comic = self.style_id == "comic-bounce"

        if is_comic:
            border = 2.0 * self.scale
            pad_x = 0.22 * fs
            pad_y = 0.08 * fs
            gap = spec.gap_em * fs
        else:
            border = 0.0
            pad_x = 0.0
            pad_y = 0.0

        if self.style_id == "clean-lower":
            # The plate has 1em left and 0.9em right padding inside the 84%
            # content width, so the text itself must wrap earlier.
            max_width -= 1.9 * fs

        display_texts: list[str] = []
        widths: list[float] = []
        heights: list[float] = []
        sticker_ws: list[float] = []
        sticker_hs: list[float] = []
        for w in words:
            text = w.text.strip()
            if spec.uppercase:
                text = text.upper()
            display_texts.append(text)
            bbox = font.getbbox(text, anchor="lt")
            tw = max(1.0, float(bbox[2] - bbox[0]))
            th = max(1.0, float(bbox[3] - bbox[1]))
            widths.append(tw)
            heights.append(th)
            if is_comic:
                sticker_ws.append(tw + 2.0 * (pad_x + border))
                sticker_hs.append(th + 2.0 * (pad_y + border))
            else:
                sticker_ws.append(tw)
                sticker_hs.append(th)

        # Wrap words into lines.
        lines: list[list[int]] = []
        current: list[int] = []
        current_w = 0.0
        for i in range(len(words)):
            w = sticker_ws[i]
            extra = gap if current else 0.0
            if current and current_w + extra + w > max_width:
                lines.append(current)
                current = []
                current_w = 0.0
                extra = 0.0
            current.append(i)
            current_w += extra + w
        if current:
            lines.append(current)

        if is_comic:
            max_sticker_h = max(sticker_hs)
            line_height = max_sticker_h + 0.32 * fs
        else:
            line_height = fs * spec.line_height_em

        total_height = line_height * len(lines)
        bottom = self.height * (1.0 - spec.bottom_margin_frac)
        block_y = bottom - total_height

        # Clean Lower gets a plate with padding around the text block.
        plate: tuple[float, float, float, float] | None = None
        if self.style_id == "clean-lower":
            pad_top = 0.7 * fs
            pad_bottom = 0.7 * fs
            pad_left = 1.0 * fs
            pad_right = 0.9 * fs
            max_line_w = 0.0
            for line in lines:
                lw = sum(sticker_ws[i] for i in line) + gap * max(0, len(line) - 1)
                max_line_w = max(max_line_w, lw)
            plate_x = self.width * 0.08
            plate_w = max_line_w + pad_left + pad_right
            plate_y = block_y - pad_top
            plate_h = total_height + pad_top + pad_bottom
            plate = (plate_x, plate_y, plate_w, plate_h)
            block_x = plate_x + pad_left
            block_y = block_y
        elif spec.align == "left":
            block_x = self.width * 0.08
        else:
            block_x = 0.0

        boxes: list[_WordBox] = []
        block_w = 0.0
        for line_index, line in enumerate(lines):
            line_w = sum(sticker_ws[i] for i in line) + gap * max(0, len(line) - 1)
            block_w = max(block_w, line_w)
            if spec.align == "center":
                x = (self.width - line_w) / 2.0
            else:
                x = block_x
            y = block_y + line_index * line_height
            for i in line:
                sw = sticker_ws[i]
                sh = sticker_hs[i]
                if is_comic:
                    # Center the sticker vertically within the line box.
                    sy = y + (line_height - sh) / 2.0
                else:
                    sy = y
                boxes.append(
                    _WordBox(
                        index=i,
                        word=words[i],
                        text=display_texts[i],
                        x=x,
                        y=sy,
                        width=widths[i],
                        height=heights[i],
                        sticker_w=sw,
                        sticker_h=sh,
                        line_index=line_index,
                    )
                )
                x += sw + gap

        boxes.sort(key=lambda b: b.index)

        # Apply the user's manual offset, clamped so the caption block stays
        # inside the frame even when dragged to an edge.
        if boxes:
            min_x = min(b.x for b in boxes)
            max_x = max(b.x + b.sticker_w for b in boxes)
            min_y = min(b.y for b in boxes)
            max_y = max(b.y + b.sticker_h for b in boxes)
            if plate is not None:
                min_x = min(min_x, plate[0])
                max_x = max(max_x, plate[0] + plate[2])
                min_y = min(min_y, plate[1])
                max_y = max(max_y, plate[1] + plate[3])
            dx = self.offset_x * self.width
            dy = self.offset_y * self.height
            if max_x - min_x <= self.width:
                dx = _clamp(dx, -min_x, self.width - max_x)
            else:
                dx = -min_x
            if max_y - min_y <= self.height:
                dy = _clamp(dy, -min_y, self.height - max_y)
            else:
                dy = -min_y
            for box in boxes:
                box.x += dx
                box.y += dy
            block_x += dx
            block_y += dy
            if plate is not None:
                plate = (plate[0] + dx, plate[1] + dy, plate[2], plate[3])

        return _CueLayout(
            cue=cue,
            words=boxes,
            lines=lines,
            block_x=block_x,
            block_y=block_y,
            block_w=block_w,
            block_h=total_height,
            line_height=line_height,
            font_size=fs,
            plate=plate,
        )

    # ------------------------------------------------------------------ timing
    def _active_cue_entry(self, t: float) -> tuple[int, _CueLayout] | None:
        for index, layout in enumerate(self._layouts):
            if layout.cue.start - 1e-6 <= t <= layout.cue.end + 1e-6:
                return index, layout
        return None

    def _active_cue(self, t: float) -> _CueLayout | None:
        entry = self._active_cue_entry(t)
        return entry[1] if entry is not None else None

    @staticmethod
    def _active_index(layout: _CueLayout, t: float) -> int:
        if not layout.words:
            return 0
        idx = 0
        for i, box in enumerate(layout.words):
            if box.word.start <= t + 1e-6:
                idx = i
            else:
                break
        return idx

    # ------------------------------------------------------------------ drawing
    def draw(self, frame_bgr: np.ndarray, t: float) -> np.ndarray:
        entry = self._active_cue_entry(t)
        if entry is None:
            return frame_bgr
        cue_index, layout = entry
        if not layout.words:
            return frame_bgr

        # Only convert the caption region to keep per-frame cost low.
        margin = int(round(180 * self.scale))
        top = max(0, int(math.floor(layout.block_y)) - margin)
        if layout.plate is not None:
            top = min(top, max(0, int(math.floor(layout.plate[1])) - margin))
        bottom = self.height
        region = frame_bgr[top:bottom]
        rgb = np.ascontiguousarray(region[..., ::-1])
        base = Image.fromarray(rgb).convert("RGBA")

        if self.style_id == "clean-lower":
            base = self._draw_clean_lower(base, layout, t, top)
            out_rgb = np.array(base.convert("RGB"))
            frame_bgr[top:bottom] = out_rgb[..., ::-1]
            return frame_bgr
        if self.style_id in ("bold-pop", "karaoke"):
            active = self._active_index(layout, t)
            key = (cue_index, active)
            cached = self._static_layer_cache.get(key)
            if cached is None or cached[0] != top:
                layers = self._build_static_layers(layout, active, top, base.size)
                boxes = [layer.getbbox() for layer in layers]
                boxes = [box for box in boxes if box is not None]
                if not boxes:
                    return frame_bgr
                bbox = (
                    min(box[0] for box in boxes),
                    min(box[1] for box in boxes),
                    max(box[2] for box in boxes),
                    max(box[3] for box in boxes),
                )
                cropped = [layer.crop(bbox) for layer in layers]
                self._static_layer_cache[key] = (top, bbox, cropped)
            else:
                _, bbox, cropped = cached
            x0, y0, x1, y1 = bbox
            sub = frame_bgr[top + y0:top + y1, x0:x1]
            sub_rgb = np.ascontiguousarray(sub[..., ::-1])
            sub_base = Image.fromarray(sub_rgb).convert("RGBA")
            for layer in cropped:
                sub_base = Image.alpha_composite(sub_base, layer)
            out_rgb = np.array(sub_base.convert("RGB"))
            frame_bgr[top + y0:top + y1, x0:x1] = out_rgb[..., ::-1]
            return frame_bgr
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        method = getattr(self, f"_draw_{self.style_id.replace('-', '_')}")
        extra = method(base, overlay, draw, layout, t, top)
        if extra is not None:
            base = extra
        base = Image.alpha_composite(base, overlay)
        out_rgb = np.array(base.convert("RGB"))
        frame_bgr[top:bottom] = out_rgb[..., ::-1]
        return frame_bgr

    def _word_xy(self, box: _WordBox, top: int) -> tuple[float, float]:
        return box.x, box.y - top

    def _draw_word_text(
        self,
        draw: ImageDraw.ImageDraw,
        box: _WordBox,
        top: int,
        fill: tuple[int, int, int, int],
        *,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
    ) -> None:
        x, y = self._word_xy(box, top)
        draw.text((x + offset_x, y + offset_y), box.text, font=self.font, fill=fill, anchor="lt")

    def _draw_all_text(
        self,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        top: int,
        fill: tuple[int, int, int, int],
        *,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
    ) -> None:
        for box in layout.words:
            self._draw_word_text(draw, box, top, fill, offset_x=offset_x, offset_y=offset_y)

    def _glow_overlay(
        self,
        size: tuple[int, int],
        layout: _CueLayout,
        top: int,
        color: tuple[int, int, int],
        alpha: int,
        radius: float,
        *,
        only_index: int | None = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
    ) -> Image.Image:
        mask = Image.new("L", size, 0)
        mdraw = ImageDraw.Draw(mask)
        for box in layout.words:
            if only_index is not None and box.index != only_index:
                continue
            self._draw_word_text(
                mdraw, box, top, 255, offset_x=offset_x, offset_y=offset_y
            )
        if radius > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(radius))
        if alpha < 255:
            factor = max(0.0, alpha / 255.0)
            mask = mask.point(lambda v: int(round(v * factor)))
        layer = Image.new("RGBA", size, (*color, 0))
        layer.putalpha(mask)
        return layer

    def _glow_layer(
        self,
        base: Image.Image,
        layout: _CueLayout,
        top: int,
        color: tuple[int, int, int],
        alpha: int,
        radius: float,
        *,
        only_index: int | None = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
    ) -> Image.Image:
        layer = self._glow_overlay(
            base.size, layout, top, color, alpha, radius,
            only_index=only_index, offset_x=offset_x, offset_y=offset_y,
        )
        return Image.alpha_composite(base, layer)

    # ---------------------------------------------------------------- styles
    def _build_static_layers(
        self,
        layout: _CueLayout,
        active: int,
        top: int,
        size: tuple[int, int],
    ) -> list[Image.Image]:
        """Build the exact overlay layers for a static style/active word."""
        if self.style_id == "bold-pop":
            fs = layout.font_size
            shadow_offset = 3.0 * self.scale
            glow = self._glow_overlay(
                size, layout, top, (0, 0, 0), 90, 18.0 * self.scale,
                offset_y=shadow_offset,
            )
            shadow = Image.new("RGBA", size, (0, 0, 0, 0))
            sdraw = ImageDraw.Draw(shadow)
            self._draw_all_text(
                sdraw, layout, top, (0, 0, 0, 140), offset_y=shadow_offset
            )
            overlay = Image.new("RGBA", size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            for box in layout.words:
                if box.index == active:
                    continue
                self._draw_word_text(draw, box, top, (*WHITE, 255))
            active_box = next((b for b in layout.words if b.index == active), None)
            if active_box is not None:
                pad_x = 0.18 * fs
                pad_y = 0.02 * fs
                radius = 0.12 * fs
                box_w = active_box.width + 2 * pad_x
                box_h = active_box.height + 2 * pad_y
                margin = int(round(fs * 0.25))
                sticker = Image.new(
                    "RGBA",
                    (int(math.ceil(box_w)) + 2 * margin, int(math.ceil(box_h)) + 2 * margin),
                    (0, 0, 0, 0),
                )
                sdraw = ImageDraw.Draw(sticker)
                sdraw.rounded_rectangle(
                    (margin, margin, margin + box_w, margin + box_h),
                    radius=radius,
                    fill=(*LIME, 255),
                )
                sdraw.text(
                    (margin + box_w / 2.0, margin + box_h / 2.0),
                    active_box.text,
                    font=self.font,
                    fill=(*BLACK, 255),
                    anchor="mm",
                )
                scale = 1.08
                if scale != 1.0:
                    sticker = sticker.resize(
                        (int(sticker.width * scale), int(sticker.height * scale)),
                        Image.Resampling.LANCZOS,
                    )
                sticker = sticker.rotate(-(-2.0), expand=True, resample=Image.Resampling.BICUBIC)
                cx = active_box.x + active_box.sticker_w / 2.0
                cy = active_box.y - top + active_box.sticker_h / 2.0
                overlay.alpha_composite(
                    sticker,
                    (int(round(cx - sticker.width / 2.0)), int(round(cy - sticker.height / 2.0))),
                )
            return [glow, shadow, overlay]
        if self.style_id == "karaoke":
            glow = self._glow_overlay(
                size, layout, top, LIME, 150, 16.0 * self.scale,
                only_index=active,
            )
            overlay = Image.new("RGBA", size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            for box in layout.words:
                if box.index <= active:
                    fill = (*LIME, 255)
                else:
                    fill = (255, 255, 255, 107)
                self._draw_word_text(draw, box, top, fill)
            return [glow, overlay]
        raise ValueError(f"Style {self.style_id} is not static")

    def _draw_bold_pop(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        fs = layout.font_size
        shadow_offset = 3.0 * self.scale

        # Soft dark shadow behind every word.
        base = self._glow_layer(
            base, layout, top, (0, 0, 0), 90, 18.0 * self.scale, offset_y=shadow_offset
        )
        shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        self._draw_all_text(sdraw, layout, top, (0, 0, 0, 140), offset_y=shadow_offset)
        base = Image.alpha_composite(base, shadow)

        for box in layout.words:
            if box.index == active:
                continue
            self._draw_word_text(draw, box, top, (*WHITE, 255))

        active_box = next((b for b in layout.words if b.index == active), None)
        if active_box is not None:
            pad_x = 0.18 * fs
            pad_y = 0.02 * fs
            radius = 0.12 * fs
            box_w = active_box.width + 2 * pad_x
            box_h = active_box.height + 2 * pad_y
            margin = int(round(fs * 0.25))
            sticker = Image.new(
                "RGBA",
                (int(math.ceil(box_w)) + 2 * margin, int(math.ceil(box_h)) + 2 * margin),
                (0, 0, 0, 0),
            )
            sdraw = ImageDraw.Draw(sticker)
            sdraw.rounded_rectangle(
                (margin, margin, margin + box_w, margin + box_h),
                radius=radius,
                fill=(*LIME, 255),
            )
            sdraw.text(
                (margin + box_w / 2.0, margin + box_h / 2.0),
                active_box.text,
                font=self.font,
                fill=(*BLACK, 255),
                anchor="mm",
            )
            scale = 1.08
            if scale != 1.0:
                sticker = sticker.resize(
                    (int(sticker.width * scale), int(sticker.height * scale)),
                    Image.Resampling.LANCZOS,
                )
            sticker = sticker.rotate(-(-2.0), expand=True, resample=Image.Resampling.BICUBIC)
            cx = active_box.x + active_box.sticker_w / 2.0
            cy = active_box.y - top + active_box.sticker_h / 2.0
            overlay.alpha_composite(
                sticker,
                (int(round(cx - sticker.width / 2.0)), int(round(cy - sticker.height / 2.0))),
            )
        return base

    def _draw_karaoke(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        # Active word glow.
        active_box = next((b for b in layout.words if b.index == active), None)
        if active_box is not None:
            base = self._glow_layer(
                base,
                layout,
                top,
                LIME,
                150,
                16.0 * self.scale,
                only_index=active,
            )
        for box in layout.words:
            if box.index <= active:
                fill = (*LIME, 255)
            else:
                fill = (255, 255, 255, 107)
            self._draw_word_text(draw, box, top, fill)
        return base

    def _draw_word_reveal(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        fs = layout.font_size
        for box in layout.words:
            if box.index < active:
                self._draw_word_text(draw, box, top, (255, 255, 255, 140))
            elif box.index == active:
                progress = _clamp((t - box.word.start) / 0.26, 0.0, 1.0)
                eased = _ease_out_cubic(progress)
                offset_y = (1.0 - eased) * 0.5 * fs
                alpha = int(round(255 * eased))
                self._draw_word_text(draw, box, top, (255, 255, 255, alpha), offset_y=offset_y)
        return base

    def _draw_neon_pulse(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        breath = 0.92 + 0.23 * (0.5 - 0.5 * math.cos(2.0 * math.pi * t / 1.6))
        s = self.scale
        base = self._glow_layer(base, layout, top, PINK, int(150 * breath), 34.0 * s)
        base = self._glow_layer(base, layout, top, VIOLET, int(190 * breath), 18.0 * s)
        base = self._glow_layer(base, layout, top, WHITE, int(130 * breath), 6.0 * s)
        active_box = next((b for b in layout.words if b.index == active), None)
        if active_box is not None:
            base = self._glow_layer(
                base, layout, top, VIOLET, int(150 * breath), 60.0 * s, only_index=active
            )
            base = self._glow_layer(
                base, layout, top, PINK, int(170 * breath), 44.0 * s, only_index=active
            )
            base = self._glow_layer(
                base, layout, top, WHITE, int(210 * breath), 8.0 * s, only_index=active
            )
        self._draw_all_text(draw, layout, top, (*WHITE, 255))
        return base

    def _draw_clean_lower(
        self,
        base: Image.Image,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image:
        if layout.plate is None:
            return base
        px, py, pw, ph = layout.plate
        x0 = int(round(px))
        y0 = int(round(py - top))
        x1 = int(round(px + pw))
        y1 = int(round(py + ph - top))
        x0 = max(0, min(base.width - 1, x0))
        y0 = max(0, min(base.height - 1, y0))
        x1 = max(x0 + 1, min(base.width, x1))
        y1 = max(y0 + 1, min(base.height, y1))
        radius = int(round(8.0 * self.scale))

        # Backdrop blur + dark translucent plate.
        plate_region = base.crop((x0, y0, x1, y1))
        blurred = plate_region.filter(ImageFilter.GaussianBlur(6.0 * self.scale))
        dark = Image.new("RGBA", blurred.size, (*BLACK, 255))
        plate_img = Image.blend(blurred, dark, 0.72)
        mask = Image.new("L", plate_img.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, plate_img.width - 1, plate_img.height - 1), radius=radius, fill=255
        )
        base.paste(plate_img, (x0, y0), mask)

        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        fs = layout.font_size
        bar_w = max(2, int(round(3.0 * self.scale)))
        bar_top = py + 0.55 * fs - top
        bar_bottom = py + ph - 0.55 * fs - top
        draw.rounded_rectangle(
            (px, bar_top, px + bar_w, bar_bottom),
            radius=max(1, bar_w // 2),
            fill=(*LIME, 255),
        )
        for box in layout.words:
            self._draw_word_text(draw, box, top, (*WHITE, 255))
        return Image.alpha_composite(base, overlay)

    def _draw_comic_bounce(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        fs = layout.font_size
        border = max(2, int(round(2.0 * self.scale)))
        shadow_offset = max(2, int(round(3.0 * self.scale)))
        radius = int(round(0.18 * fs))
        pad_x = 0.22 * fs
        pad_y = 0.08 * fs

        # Draw non-active stickers first so the hopping active sticker sits on top.
        ordered = [b for b in layout.words if b.index != active] + [
            b for b in layout.words if b.index == active
        ]
        for box in ordered:
            is_active = box.index == active
            is_even = box.index % 2 == 1
            if is_active:
                fill = LIME
            elif is_even:
                fill = AMBER
            else:
                fill = WHITE
            shadow_color = BLACK if is_even else VIOLET
            base_angle = 2.0 if is_even else -2.0
            angle = base_angle
            scale = 1.0
            translate_y = 0.0
            if is_active:
                progress = _clamp((t - box.word.start) / 0.32, 0.0, 1.0)
                if progress < 1.0:
                    if progress < 0.45:
                        q = progress / 0.45
                        translate_y = -0.35 * fs * q
                        angle = -6.0 * q
                        scale = 1.0 + 0.08 * q
                    else:
                        q = (progress - 0.45) / 0.55
                        translate_y = -0.35 * fs * (1.0 - q)
                        angle = -6.0 + 8.0 * q
                        scale = 1.08 - 0.08 * q

            margin = int(round(fs * 0.35))
            w = int(math.ceil(box.sticker_w)) + 2 * margin
            h = int(math.ceil(box.sticker_h)) + 2 * margin
            sticker = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            sdraw = ImageDraw.Draw(sticker)
            sx0 = margin
            sy0 = margin
            sx1 = margin + box.sticker_w
            sy1 = margin + box.sticker_h
            # Box shadow.
            sdraw.rounded_rectangle(
                (sx0 + shadow_offset, sy0 + shadow_offset, sx1 + shadow_offset, sy1 + shadow_offset),
                radius=radius,
                fill=(*shadow_color, 255),
            )
            # Sticker body with black border.
            sdraw.rounded_rectangle(
                (sx0, sy0, sx1, sy1),
                radius=radius,
                fill=(*fill, 255),
                outline=(*BLACK, 255),
                width=border,
            )
            sdraw.text(
                (sx0 + box.sticker_w / 2.0, sy0 + box.sticker_h / 2.0),
                box.text,
                font=self.font,
                fill=(*BLACK, 255),
                anchor="mm",
            )
            if scale != 1.0:
                sticker = sticker.resize(
                    (int(sticker.width * scale), int(sticker.height * scale)),
                    Image.Resampling.LANCZOS,
                )
            # CSS positive angles are clockwise; PIL is counter-clockwise.
            sticker = sticker.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
            cx = box.x + box.sticker_w / 2.0
            cy = box.y - top + box.sticker_h / 2.0 + translate_y
            overlay.alpha_composite(
                sticker,
                (int(round(cx - sticker.width / 2.0)), int(round(cy - sticker.height / 2.0))),
            )
        return base

    def _draw_typewriter(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        fs = layout.font_size
        for box in layout.words:
            if box.index < active:
                self._draw_word_text(draw, box, top, (*LIME, 255))
            elif box.index == active:
                progress = _clamp((t - box.word.start) / 0.22, 0.0, 1.0)
                steps = 6
                revealed = math.floor(progress * steps) / steps if progress < 1.0 else 1.0
                if revealed > 0:
                    x, y = self._word_xy(box, top)
                    word_img = Image.new(
                        "RGBA",
                        (int(math.ceil(box.width)) + 4, int(math.ceil(box.height)) + 4),
                        (0, 0, 0, 0),
                    )
                    wdraw = ImageDraw.Draw(word_img)
                    wdraw.text((0, 0), box.text, font=self.font, fill=(*LIME, 255), anchor="lt")
                    if revealed < 1.0:
                        cut = max(1, int(round(word_img.width * revealed)))
                        word_img = word_img.crop((0, 0, cut, word_img.height))
                    overlay.alpha_composite(word_img, (int(round(x)), int(round(y))))
                blink_on = (t % 0.8) < 0.4
                if blink_on:
                    cursor_w = 0.5 * fs
                    cursor_h = 1.0 * fs
                    cx = box.x + box.width + 0.12 * fs
                    cy = box.y - top + 0.05 * fs
                    draw.rectangle(
                        (cx, cy, cx + cursor_w, cy + cursor_h),
                        fill=(*LIME, 255),
                    )
        return base

    def _draw_glitch_cut(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        s = self.scale
        # Quantized jitter (steps(2, end) in the CSS).
        step = int(t / 0.21) % 4
        jitter = [(0.0, 0.0), (-1.0, 1.0), (1.0, -1.0), (-1.0, 0.0)][step]
        jx = jitter[0] * s
        jy = jitter[1] * s

        block_top = layout.block_y - top
        block_h = max(1.0, layout.block_h)

        def band_layer(color: tuple[int, int, int], ox: float, oy: float, top_frac: float, bottom_frac: float) -> Image.Image:
            layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
            ldraw = ImageDraw.Draw(layer)
            self._draw_all_text(ldraw, layout, top, (*color, 190), offset_x=ox, offset_y=oy)
            mask = Image.new("L", base.size, 0)
            mdraw = ImageDraw.Draw(mask)
            mdraw.rectangle(
                (
                    0,
                    block_top + block_h * top_frac,
                    base.width,
                    block_top + block_h * bottom_frac,
                ),
                fill=255,
            )
            layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
            return layer

        cyan = band_layer(CYAN, -3.0 * s + jx, -1.0 * s + jy, 0.0, 0.55)
        magenta = band_layer(MAGENTA, 3.0 * s + jx, 1.0 * s + jy, 0.55, 1.0)
        base = Image.alpha_composite(base, cyan)
        base = Image.alpha_composite(base, magenta)
        self._draw_all_text(draw, layout, top, (*WHITE, 255), offset_x=jx, offset_y=jy)
        return base

    def _draw_gradient_wave(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        # Build a text mask for the whole block.
        mask = Image.new("L", base.size, 0)
        mdraw = ImageDraw.Draw(mask)
        for box in layout.words:
            x, y = self._word_xy(box, top)
            mdraw.text((x, y), box.text, font=self.font, fill=255, anchor="lt")

        bbox = mask.getbbox()
        if bbox is None:
            return base
        x0, y0, x1, y1 = bbox
        w = max(1, x1 - x0)
        h = max(1, y1 - y0)
        phase = (t / 2.4) % 1.0
        xs = np.arange(w, dtype=np.float32) / float(w)
        u = (xs + phase * 2.0) % 2.0
        # u in [0,1]: lime -> violet; u in [1,2]: violet -> lime.
        t1 = np.clip(u, 0.0, 1.0)
        t2 = np.clip(u - 1.0, 0.0, 1.0)
        lime = np.array(LIME, dtype=np.float32)
        violet = np.array(VIOLET, dtype=np.float32)
        colors = np.where(
            (u <= 1.0)[:, None],
            lime[None, :] + (violet - lime)[None, :] * t1[:, None],
            violet[None, :] + (lime - violet)[None, :] * t2[:, None],
        )
        grad = np.broadcast_to(colors[None, :, :], (h, w, 3)).astype(np.uint8)
        grad_img = Image.fromarray(grad, mode="RGB").convert("RGBA")
        grad_img.putalpha(mask.crop((x0, y0, x1, y1)))
        base.alpha_composite(grad_img, (x0, y0))
        return base

    def _draw_spotlight(
        self,
        base: Image.Image,
        overlay: Image.Image,
        draw: ImageDraw.ImageDraw,
        layout: _CueLayout,
        t: float,
        top: int,
    ) -> Image.Image | None:
        active = self._active_index(layout, t)
        fs = layout.font_size
        active_box = next((b for b in layout.words if b.index == active), None)
        if active_box is not None:
            # Sweep animation: 1.4s ease-in-out infinite alternate.
            cycle = (t / 1.4) % 2.0
            p = cycle if cycle <= 1.0 else 2.0 - cycle
            eased = _ease_in_out(p)
            translate_x = _lerp(-0.12, 0.12, eased) * active_box.width
            scale = _lerp(0.92, 1.08, eased)
            opacity = _lerp(0.7, 1.0, eased)

            spot_w = max(8, int(round(active_box.width * 1.5 * scale)))
            spot_h = max(8, int(round(active_box.height * 1.9 * scale)))
            # Radial gradient: lime centre -> violet 45% -> transparent 72%.
            yy, xx = np.mgrid[0:spot_h, 0:spot_w].astype(np.float32)
            nx = (xx - spot_w / 2.0) / (spot_w / 2.0)
            ny = (yy - spot_h / 2.0) / (spot_h / 2.0)
            dist = np.sqrt(nx * nx + ny * ny)
            alpha = np.zeros_like(dist)
            lime_a = 0.4
            violet_a = 0.22
            # 0..0.45: lime->violet; 0.45..0.72: violet->0; beyond: 0.
            m1 = dist <= 0.45
            m2 = (dist > 0.45) & (dist <= 0.72)
            alpha[m1] = lime_a + (violet_a - lime_a) * (dist[m1] / 0.45)
            alpha[m2] = violet_a * (1.0 - (dist[m2] - 0.45) / (0.72 - 0.45))
            alpha = np.clip(alpha * opacity, 0.0, 1.0)
            spot = np.zeros((spot_h, spot_w, 4), dtype=np.uint8)
            lime = np.array(LIME, dtype=np.float32)
            violet = np.array(VIOLET, dtype=np.float32)
            mix = np.clip(dist / 0.45, 0.0, 1.0)[..., None]
            rgb = lime[None, None, :] * (1.0 - mix) + violet[None, None, :] * mix
            spot[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
            spot[..., 3] = (alpha * 255).astype(np.uint8)
            spot_img = Image.fromarray(spot, mode="RGBA")
            cx = active_box.x + active_box.sticker_w / 2.0 + translate_x
            cy = active_box.y - top + active_box.sticker_h / 2.0
            overlay.alpha_composite(
                spot_img,
                (int(round(cx - spot_w / 2.0)), int(round(cy - spot_h / 2.0))),
            )

        # Dim non-active words.
        for box in layout.words:
            if box.index != active:
                self._draw_word_text(draw, box, top, (255, 255, 255, 71))

        if active_box is not None:
            base = self._glow_layer(
                base,
                layout,
                top,
                WHITE,
                220,
                22.0 * self.scale,
                only_index=active,
            )
            self._draw_word_text(draw, active_box, top, (*WHITE, 255))
        return base
