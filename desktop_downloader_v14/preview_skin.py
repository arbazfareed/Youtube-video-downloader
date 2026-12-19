"""Look of the dashboard "Smart VLC Player" preview card.

Everything visual is drawn with Pillow (anti-aliased, scaled for the screen's DPI)
instead of font symbols such as "▶" or "Ⅱ", which many Windows fonts cannot draw
(that is why the buttons used to show empty boxes). The widgets keep the
``configure(text=...)`` / ``configure(image=...)`` behaviour of the plain widgets they
replace, so the player logic in ``app_media`` does not need to know about the skin.
"""

from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

SS = 4  # supersampling factor for smooth edges


# --------------------------------------------------------------------------- palette
def make_palette(high_contrast: bool = False) -> dict[str, str]:
    if high_contrast:
        return {
            "fill": "#000000", "border": "#ffff00", "glow": "#000000", "glow_alpha": "0",
            "stage": "#000000", "stage_border": "#ffff00", "text": "#ffffff",
            "muted": "#e6e6e6", "pill": "#000000", "pill_border": "#ffffff",
            "accent": "#ffff00", "accent_dark": "#ffff00", "good": "#7fff00",
            "track": "#555555", "icon": "#ffffff", "icon_hover": "#ffff00",
            "glyph_on_accent": "#000000", "hover_bg": "#333333",
        }
    return {
        "fill": "#0a1731", "border": "#2f80ff", "glow": "#2a7bff", "glow_alpha": "120",
        "stage": "#050d1f", "stage_border": "#16315c", "text": "#ffffff",
        "muted": "#8ea7d3", "pill": "#0f2449", "pill_border": "#27487f",
        "accent": "#3a9bff", "accent_dark": "#1462e6", "good": "#22d36a",
        "track": "#1b3057", "icon": "#c7d7f4", "icon_hover": "#ffffff",
        "glyph_on_accent": "#ffffff", "hover_bg": "#16305c",
    }


def ui_scale(widget: tk.Misc) -> float:
    try:
        return max(1.0, min(3.0, float(widget.winfo_fpixels("1i")) / 96.0))
    except (tk.TclError, ValueError):
        return 1.0


def _rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def _mix(a: str, b: str, t: float) -> tuple[int, int, int]:
    ra, rb = _rgb(a), _rgb(b)
    return tuple(round(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))  # type: ignore[return-value]


# ------------------------------------------------------------------- glyph masks (24 grid)
def _mask(size: int) -> tuple[Image.Image, ImageDraw.ImageDraw, float]:
    big = size * SS
    image = Image.new("L", (big, big), 0)
    return image, ImageDraw.Draw(image), big / 24.0


def _glyph(name: str, size: int) -> Image.Image:
    """White-on-black mask of a 24x24 icon, drawn at ``size`` pixels."""
    image, d, u = _mask(size)

    def pts(*coords):
        return [(x * u, y * u) for x, y in coords]

    if name == "play":
        d.polygon(pts((8.2, 5.2), (19.2, 12), (8.2, 18.8)), fill=255)
        d.line(pts((8.2, 5.2), (19.2, 12), (8.2, 18.8), (8.2, 5.2)), fill=255, width=round(1.6 * u), joint="curve")
    elif name == "pause":
        d.rounded_rectangle([6.6 * u, 5 * u, 10.4 * u, 19 * u], radius=1.3 * u, fill=255)
        d.rounded_rectangle([13.6 * u, 5 * u, 17.4 * u, 19 * u], radius=1.3 * u, fill=255)
    elif name in ("volume", "mute"):
        d.polygon(pts((3.5, 9.4), (7.6, 9.4), (12.6, 5), (12.6, 19), (7.6, 14.6), (3.5, 14.6)), fill=255)
        if name == "volume":
            d.arc([7.4 * u, 7.2 * u, 17.8 * u, 16.8 * u], -52, 52, fill=255, width=round(1.9 * u))
            d.arc([4.6 * u, 3.6 * u, 22.2 * u, 20.4 * u], -48, 48, fill=255, width=round(1.9 * u))
        else:
            d.line(pts((15.6, 9.2), (20.8, 14.8)), fill=255, width=round(2 * u))
            d.line(pts((20.8, 9.2), (15.6, 14.8)), fill=255, width=round(2 * u))
    elif name == "gear":
        for i in range(8):
            angle = math.radians(i * 45)
            cx, cy = 12, 12
            half_w, r0, r1 = 1.7, 7.0, 10.4
            ux, uy = math.cos(angle), math.sin(angle)
            px, py = -uy, ux
            quad = [
                (cx + ux * r0 + px * half_w, cy + uy * r0 + py * half_w),
                (cx + ux * r1 + px * (half_w - 0.35), cy + uy * r1 + py * (half_w - 0.35)),
                (cx + ux * r1 - px * (half_w - 0.35), cy + uy * r1 - py * (half_w - 0.35)),
                (cx + ux * r0 - px * half_w, cy + uy * r0 - py * half_w),
            ]
            d.polygon(pts(*quad), fill=255)
        d.ellipse([5.2 * u, 5.2 * u, 18.8 * u, 18.8 * u], fill=255)
        d.ellipse([9.2 * u, 9.2 * u, 14.8 * u, 14.8 * u], fill=0)
    elif name == "fullscreen":
        w = round(2.1 * u)
        for a, b, c in (
            ((4, 9.5), (4, 4), (9.5, 4)), ((14.5, 4), (20, 4), (20, 9.5)),
            ((20, 14.5), (20, 20), (14.5, 20)), ((9.5, 20), (4, 20), (4, 14.5)),
        ):
            d.line(pts(a, b, c), fill=255, width=w, joint="curve")
            for x, y in (a, c):
                d.ellipse([x * u - w / 2, y * u - w / 2, x * u + w / 2, y * u + w / 2], fill=255)
    elif name == "back":
        # Left-pointing "go back" arrow, used by the video preview's "Choose another
        # video" button so leaving a playing video to pick a different one has an
        # obvious control on the player bar itself, not just a job-list click.
        w = round(2.2 * u)
        d.line(pts((10.2, 5), (4.6, 12), (10.2, 19)), fill=255, width=w, joint="curve")
        d.line(pts((4.6, 12), (20, 12)), fill=255, width=w)
    elif name == "film":
        d.rounded_rectangle([3 * u, 4.5 * u, 21 * u, 19.5 * u], radius=2.2 * u, outline=255, width=round(1.9 * u))
        d.line(pts((8, 5), (8, 19)), fill=255, width=round(1.6 * u))
        d.line(pts((16, 5), (16, 19)), fill=255, width=round(1.6 * u))
        for y in (7.4, 11.1, 14.8):
            d.rectangle([4.6 * u, y * u, 6.3 * u, (y + 1.7) * u], fill=255)
            d.rectangle([17.7 * u, y * u, 19.4 * u, (y + 1.7) * u], fill=255)
    elif name in ("chevron_down", "chevron_up"):
        ys = (9.2, 15.2) if name == "chevron_down" else (15.2, 9.2)
        w = round(2.4 * u)
        d.line(pts((6, ys[0]), (12, ys[1]), (18, ys[0])), fill=255, width=w, joint="curve")
        for x, y in ((6, ys[0]), (18, ys[0])):
            d.ellipse([x * u - w / 2, y * u - w / 2, x * u + w / 2, y * u + w / 2], fill=255)
    else:
        raise ValueError(f"unknown icon {name}")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _colorize(mask: Image.Image, color: str, alpha: float = 1.0) -> Image.Image:
    image = Image.new("RGBA", mask.size, _rgb(color) + (255,))
    if alpha < 1.0:
        mask = mask.point(lambda v: int(v * alpha))
    image.putalpha(mask)
    return image


# ------------------------------------------------------------------------- big pictures
def _vertical_gradient(size: tuple[int, int], top: str, bottom: str) -> Image.Image:
    width, height = size
    column = Image.new("RGB", (1, height))
    for y in range(height):
        column.putpixel((0, y), _mix(top, bottom, y / max(1, height - 1)))
    return column.resize((width, height))


def render_round_button(kind: str, size: int, palette: dict[str, str], hover: bool, pressed: bool = False) -> Image.Image:
    """Round, glowing play/pause button."""
    pad = max(6, size // 5)
    total = size + 2 * pad
    big = total * SS
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    # glow
    glow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([pad * SS, pad * SS, (pad + size) * SS, (pad + size) * SS], fill=_rgb(palette["accent"]) + (190 if hover else 130,))
    glow = glow.filter(ImageFilter.GaussianBlur(pad * SS * 0.55))
    canvas = Image.alpha_composite(canvas, glow)
    # disc
    top = palette["accent"] if not pressed else palette["accent_dark"]
    bottom = palette["accent_dark"]
    if hover and not pressed:
        top = "#6cb4ff" if palette["accent"] != "#ffff00" else "#ffff66"
    disc = _vertical_gradient((size * SS, size * SS), top, bottom).convert("RGBA")
    mask = Image.new("L", (size * SS, size * SS), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size * SS - 1, size * SS - 1], fill=255)
    disc.putalpha(mask)
    rim = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    ImageDraw.Draw(rim).ellipse([1, 1, size * SS - 2, size * SS - 2], outline=(255, 255, 255, 90), width=max(2, SS))
    disc = Image.alpha_composite(disc, rim)
    canvas.alpha_composite(disc, (pad * SS, pad * SS))
    result = canvas.resize((total, total), Image.Resampling.LANCZOS)
    glyph_size = round(size * 0.54)
    glyph = _colorize(_glyph(kind, glyph_size), palette["glyph_on_accent"])
    offset = (total - glyph_size) // 2 + (1 if kind == "play" else 0)
    result.alpha_composite(glyph, (offset, (total - glyph_size) // 2))
    return result


def render_logo(size: int, palette: dict[str, str]) -> Image.Image:
    big = size * SS
    tile = _vertical_gradient((big, big), palette["accent"], palette["accent_dark"]).convert("RGBA")
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=big * 0.27, fill=255)
    tile.putalpha(mask)
    result = tile.resize((size, size), Image.Resampling.LANCZOS)
    glyph_size = round(size * 0.66)
    glyph = _colorize(_glyph("play", glyph_size), palette["glyph_on_accent"])
    offset = (size - glyph_size) // 2
    result.alpha_composite(glyph, (offset + 1, offset))
    return result


def render_illustration(width: int, height: int, palette: dict[str, str]) -> Image.Image:
    """Glowing film frame with a play triangle: the empty-state picture."""
    W, H = width * SS, height * SS
    accent, dark = palette["accent"], palette["accent_dark"]
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    def box(x0, y0, x1, y1):
        return [x0 * W, y0 * H, x1 * W, y1 * H]

    # soft floor glow
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse(box(0.14, 0.80, 0.86, 0.97), fill=_rgb(accent) + (200,))
    gd.rounded_rectangle(box(0.22, 0.16, 0.78, 0.80), radius=H * 0.08, fill=_rgb(accent) + (120,))
    canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(H * 0.06)))

    # faint film strip behind, to the right
    strip = Image.new("RGBA", (round(W * 0.42), round(H * 0.26)), (0, 0, 0, 0))
    sd = ImageDraw.Draw(strip)
    sd.rounded_rectangle([0, 0, strip.width - 1, strip.height - 1], radius=H * 0.03, fill=_rgb(accent) + (46,), outline=_rgb(accent) + (90,), width=SS)
    holes = 9
    for i in range(holes):
        x = strip.width * (0.05 + 0.9 * i / holes)
        for y in (0.10, 0.74):
            sd.rounded_rectangle([x, strip.height * y, x + strip.width * 0.05, strip.height * (y + 0.16)], radius=2, fill=_rgb(accent) + (120,))
    strip = strip.rotate(18, expand=True, resample=Image.Resampling.BICUBIC)
    canvas.alpha_composite(strip, (int(W * 0.50), int(H * 0.04)))

    # main frame
    frame = box(0.20, 0.12, 0.80, 0.80)
    fw, fh = round(frame[2] - frame[0]), round(frame[3] - frame[1])
    body = _vertical_gradient((fw, fh), "#4aa6ff", dark).convert("RGBA")
    bmask = Image.new("L", (fw, fh), 0)
    ImageDraw.Draw(bmask).rounded_rectangle([0, 0, fw - 1, fh - 1], radius=H * 0.07, fill=255)
    body.putalpha(bmask)
    canvas.alpha_composite(body, (round(frame[0]), round(frame[1])))
    fd = ImageDraw.Draw(canvas)
    fd.rounded_rectangle(frame, radius=H * 0.07, outline=(190, 225, 255, 200), width=SS)
    # screen
    screen = [frame[0] + fw * 0.17, frame[1] + fh * 0.14, frame[2] - fw * 0.17, frame[3] - fh * 0.14]
    fd.rounded_rectangle(screen, radius=H * 0.035, fill=_rgb("#0a2c66") + (255,), outline=(120, 190, 255, 170), width=SS)
    # perforations on both side strips
    for i in range(5):
        y = frame[1] + fh * (0.12 + 0.17 * i)
        for x0 in (frame[0] + fw * 0.045, frame[2] - fw * 0.125):
            fd.rounded_rectangle([x0, y, x0 + fw * 0.08, y + fh * 0.10], radius=3, fill=(205, 232, 255, 235))
    # play triangle
    cx, cy = (screen[0] + screen[2]) / 2, (screen[1] + screen[3]) / 2
    r = (screen[3] - screen[1]) * 0.30
    tri = [(cx - r * 0.55, cy - r), (cx - r * 0.55, cy + r), (cx + r * 0.95, cy)]
    tri_glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(tri_glow).polygon(tri, fill=(255, 255, 255, 190))
    canvas = Image.alpha_composite(canvas, tri_glow.filter(ImageFilter.GaussianBlur(H * 0.02)))
    ImageDraw.Draw(canvas).polygon(tri, fill=(255, 255, 255, 255))
    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def render_card(width: int, height: int, palette: dict[str, str], outer: str, margin: int, radius: int) -> Image.Image:
    """Rounded dark card with a glowing blue border, on the page's own background colour."""
    W, H = width * SS, height * SS
    base = Image.new("RGBA", (W, H), _rgb(outer) + (255,))
    inset = margin * SS * 0.5
    shape = [inset, inset, W - inset - 1, H - inset - 1]
    alpha = int(palette.get("glow_alpha", "0"))
    if alpha:
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(shape, radius=radius * SS, outline=_rgb(palette["glow"]) + (alpha,), width=SS * 4)
        base = Image.alpha_composite(base, glow.filter(ImageFilter.GaussianBlur(margin * SS * 0.45)))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        shape, radius=radius * SS, fill=_rgb(palette["fill"]) + (255,),
        outline=_rgb(palette["border"]) + (255,), width=max(2, round(SS * 1.6)),
    )
    base = Image.alpha_composite(base, layer)
    return base.resize((width, height), Image.Resampling.LANCZOS).convert("RGB")


def render_pill(width: int, height: int, fill: str, border: str, outer: str) -> Image.Image:
    W, H = width * SS, height * SS
    image = Image.new("RGBA", (W, H), _rgb(outer) + (255,))
    ImageDraw.Draw(image).rounded_rectangle(
        [0, 0, W - 1, H - 1], radius=H // 2, fill=_rgb(fill) + (255,), outline=_rgb(border) + (255,), width=SS,
    )
    return image.resize((width, height), Image.Resampling.LANCZOS).convert("RGB")


def render_dot(size: int, color: str) -> Image.Image:
    pad = max(2, size // 3)
    total = size + 2 * pad
    big = total * SS
    glow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([pad * SS, pad * SS, (pad + size) * SS, (pad + size) * SS], fill=_rgb(color) + (170,))
    glow = glow.filter(ImageFilter.GaussianBlur(pad * SS * 0.5))
    ImageDraw.Draw(glow).ellipse([pad * SS, pad * SS, (pad + size) * SS, (pad + size) * SS], fill=_rgb(color) + (255,))
    return glow.resize((total, total), Image.Resampling.LANCZOS)


def render_knob(size: int, palette: dict[str, str]) -> Image.Image:
    pad = 3
    total = size + 2 * pad
    big = total * SS
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    glow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([pad * SS, pad * SS, (pad + size) * SS, (pad + size) * SS], fill=_rgb(palette["accent"]) + (170,))
    image = Image.alpha_composite(image, glow.filter(ImageFilter.GaussianBlur(pad * SS * 0.6)))
    d = ImageDraw.Draw(image)
    d.ellipse([pad * SS, pad * SS, (pad + size) * SS, (pad + size) * SS], fill=(255, 255, 255, 255))
    ring = SS * 2
    d.ellipse([pad * SS + ring, pad * SS + ring, (pad + size) * SS - ring, (pad + size) * SS - ring],
              fill=_rgb(palette["accent"]) + (255,))
    inner = SS * 5
    d.ellipse([pad * SS + inner, pad * SS + inner, (pad + size) * SS - inner, (pad + size) * SS - inner],
              fill=(255, 255, 255, 255))
    return image.resize((total, total), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------- image cache
class Art:
    """Creates and keeps the PhotoImages (Tk drops images that are not referenced)."""

    def __init__(self, root: tk.Misc) -> None:
        self.root = root
        self.scale = ui_scale(root)
        self.palette = make_palette(False)
        self._cache: dict[tuple, ImageTk.PhotoImage] = {}
        self._generation = 0

    def set_palette(self, palette: dict[str, str]) -> None:
        # New palette = new cache keys. Old images stay alive: widgets that still show
        # them would otherwise fail with 'image "pyimageN" doesn't exist' when restyled.
        if palette != self.palette:
            self.palette = palette
            self._generation += 1

    def px(self, value: float) -> int:
        return max(1, round(value * self.scale))

    def _photo(self, key: tuple, build) -> ImageTk.PhotoImage:
        key = (self._generation,) + key
        photo = self._cache.get(key)
        if photo is None:
            photo = ImageTk.PhotoImage(build(), master=self.root)
            self._cache[key] = photo
        return photo

    def icon(self, name: str, size: int, color: str) -> ImageTk.PhotoImage:
        px = self.px(size)
        return self._photo(("icon", name, px, color), lambda: _colorize(_glyph(name, px), color))

    def round_button(self, kind: str, size: int, hover: bool = False, pressed: bool = False) -> ImageTk.PhotoImage:
        px = self.px(size)
        return self._photo(("round", kind, px, hover, pressed), lambda: render_round_button(kind, px, self.palette, hover, pressed))

    def logo(self, size: int) -> ImageTk.PhotoImage:
        px = self.px(size)
        return self._photo(("logo", px), lambda: render_logo(px, self.palette))

    def illustration(self, width: int, height: int) -> ImageTk.PhotoImage:
        w, h = self.px(width), self.px(height)
        return self._photo(("art", w, h), lambda: render_illustration(w, h, self.palette))

    def card(self, width: int, height: int, outer: str, margin: int, radius: int) -> ImageTk.PhotoImage:
        return self._photo(("card", width, height, outer, margin, radius),
                           lambda: render_card(width, height, self.palette, outer, margin, radius))

    def pill(self, width: int, height: int, outer: str) -> ImageTk.PhotoImage:
        return self._photo(("pill", width, height, outer, self.palette["pill"]),
                           lambda: render_pill(width, height, self.palette["pill"], self.palette["pill_border"], outer))

    def dot(self, size: int, color: str) -> ImageTk.PhotoImage:
        px = self.px(size)
        return self._photo(("dot", px, color), lambda: render_dot(px, color))

    def knob(self, size: int) -> ImageTk.PhotoImage:
        px = self.px(size)
        return self._photo(("knob", px), lambda: render_knob(px, self.palette))

    def trim(self) -> None:
        """Forget the (resolution-specific) card backgrounds so resizing does not pile them up."""
        for key in [k for k in self._cache if k[1] == "card"]:
            del self._cache[key]


# ------------------------------------------------------------------------------ widgets
class GlowCard(tk.Frame):
    """A rounded dark card with a glowing border. Put children in ``self.body``."""

    MARGIN = 12
    RADIUS = 16

    def __init__(self, master, art: Art, outer: str, **kw) -> None:
        super().__init__(master, background=outer, highlightthickness=0, borderwidth=0, **kw)
        self.art = art
        self.outer = outer
        self._size = (0, 0)
        self._after = None
        self._bg = tk.Label(self, background=outer, borderwidth=0, highlightthickness=0)
        self._bg.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, background=art.palette["fill"], borderwidth=0, highlightthickness=0)
        m = art.px(self.MARGIN)
        self.body.grid(row=0, column=0, sticky="nsew", padx=m, pady=m)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._bg.lower()
        self.bind("<Configure>", self._on_configure, add="+")

    def destroy(self) -> None:
        if self._after is not None:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        super().destroy()

    def restyle(self, outer: str | None = None) -> None:
        if outer:
            # Windows reports theme colours by name ("SystemButtonFace"); the
            # card renderer needs hex, so resolve through Tk.
            if not (len(outer) == 7 and outer.startswith("#")):
                try:
                    r, g, b = self.winfo_rgb(outer)
                    outer = "#%02x%02x%02x" % (r >> 8, g >> 8, b >> 8)
                except tk.TclError:
                    outer = "#ffffff"
            self.outer = outer
        self.configure(background=self.outer)
        self._bg.configure(background=self.outer)
        self.body.configure(background=self.art.palette["fill"])
        self._size = (0, 0)
        self._draw()

    def _on_configure(self, event) -> None:
        if (event.width, event.height) == self._size:
            return
        if self._after is not None:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
        self._after = self.after(30, self._draw)

    def _draw(self) -> None:
        self._after = None
        try:
            width, height = self.winfo_width(), self.winfo_height()
        except tk.TclError:
            return
        if width < 60 or height < 60 or (width, height) == self._size:
            return
        self._size = (width, height)
        self.art.trim()
        photo = self.art.card(width, height, self.outer, self.art.px(self.MARGIN), self.art.px(self.RADIUS))
        self._bg.configure(image=photo)
        self._bg.image = photo
        self._bg.lower()


class IconButton(tk.Label):
    """Flat icon button. ``configure(text="Play"/"▶")`` / ``"Pause"/"Ⅱ"`` swap the icon, so
    the player logic can keep using the old text values."""

    PLAY_TEXT = {"play", "▶", "⏵", "►"}
    PAUSE_TEXT = {"pause", "ⅱ", "⏸", "||", "ii"}

    def __init__(self, master, art: Art, kind: str, size: int = 22, *, round_button: bool = False,
                 command=None, background: str | None = None, label: str = "") -> None:
        bg = background or art.palette["fill"]
        super().__init__(master, background=bg, borderwidth=0, takefocus=True, cursor="hand2",
                         highlightthickness=2, highlightbackground=bg,
                         highlightcolor=art.palette["accent"])
        self.art, self.kind, self.size, self.round_button = art, kind, size, round_button
        self._command, self._state, self._hover, self._pressed = command, "normal", False, False
        self._bg = bg
        self.accessible_name = label
        self._render()
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<ButtonPress-1>", self._press, add="+")
        self.bind("<ButtonRelease-1>", self._release, add="+")
        self.bind("<space>", lambda _e: self.invoke(), add="+")
        self.bind("<Return>", lambda _e: self.invoke(), add="+")

    # --- appearance
    def _render(self) -> None:
        palette = self.art.palette
        if self.round_button:
            image = self.art.round_button(self.kind, self.size, self._hover and self._state != "disabled", self._pressed)
        else:
            color = palette["muted"] if self._state == "disabled" else (
                palette["icon_hover"] if self._hover else palette["icon"])
            image = self.art.icon(self.kind, self.size, color)
        tk.Label.configure(self, image=image, background=self._bg)
        self.image = image

    def _set_hover(self, value: bool) -> None:
        self._hover = value
        self._render()

    def _press(self, _event) -> None:
        if self._state != "disabled":
            self._pressed = True
            self._render()

    def _release(self, event) -> None:
        was = self._pressed
        self._pressed = False
        self._render()
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        if was and inside:
            self.invoke()

    def invoke(self) -> None:
        if self._state != "disabled" and self._command is not None:
            self._command()

    def restyle(self, background: str) -> None:
        self._bg = background
        tk.Label.configure(self, highlightbackground=background, highlightcolor=self.art.palette["accent"])
        self._render()

    # --- tk.Label-compatible configuration
    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        if "text" in kw:
            text = str(kw.pop("text")).strip().casefold()
            if self.kind in ("play", "pause"):
                if text in self.PLAY_TEXT:
                    self.kind = "play"
                elif text in self.PAUSE_TEXT:
                    self.kind = "pause"
        if "command" in kw:
            self._command = kw.pop("command")
        if "state" in kw:
            self._state = "disabled" if str(kw.pop("state")) == "disabled" else "normal"
            tk.Label.configure(self, cursor="arrow" if self._state == "disabled" else "hand2")
        if kw:
            super().configure(**kw)
        self._render()

    config = configure

    def cget(self, key):
        if key == "state":
            return self._state
        if key == "text":
            return self.kind
        return super().cget(key)


class Pill(tk.Canvas):
    """Rounded label with an optional status dot. Behaves like a Label for ``configure(text=)``."""

    def __init__(self, master, art: Art, *, text: str = "", textvariable: tk.Variable | None = None,
                 dot: bool = False, font=("Segoe UI", 9, "bold"), min_width: int = 0, max_text: int = 0,
                 background: str | None = None) -> None:
        self.art = art
        bg = background or art.palette["fill"]
        super().__init__(master, background=bg, highlightthickness=0, borderwidth=0)
        self._bg, self._text, self._dot, self._max = bg, text, dot, max_text
        self._font = tkfont.Font(root=master, font=font)
        self._min_width = min_width
        self._var = textvariable
        if textvariable is not None:
            self._text = str(textvariable.get())
            textvariable.trace_add("write", lambda *_: self._on_var())
        self._draw()

    def _on_var(self) -> None:
        try:
            self._text = str(self._var.get())  # type: ignore[union-attr]
            self._draw()
        except tk.TclError:
            pass

    def restyle(self, background: str) -> None:
        self._bg = background
        tk.Canvas.configure(self, background=background)
        self._draw()

    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        redraw = False
        if "text" in kw:
            self._text = str(kw.pop("text"))
            redraw = True
        kw.pop("wraplength", None)
        if kw:
            super().configure(**kw)
        if redraw:
            self._draw()

    config = configure

    def cget(self, key):
        return self._text if key == "text" else super().cget(key)

    def _draw(self) -> None:
        art = self.art
        text = self._text
        if self._max and len(text) > self._max:
            text = text[: self._max - 1].rstrip() + "…"
        pad_x, gap = art.px(9), art.px(6)
        height = max(art.px(24), self._font.metrics("linespace") + art.px(10))
        dot_px = art.px(8)
        dot_extent = (dot_px + 2 * max(2, dot_px // 3)) if self._dot else 0
        text_w = self._font.measure(text)
        width = max(self._min_width and art.px(self._min_width), pad_x * 2 + text_w + (dot_extent + gap if self._dot else 0))
        self.delete("all")
        tk.Canvas.configure(self, width=width, height=height, background=self._bg)
        self.create_image(0, 0, anchor="nw", image=art.pill(width, height, self._bg))
        x = pad_x
        if self._dot:
            self.create_image(x + dot_extent / 2 - 2, height / 2, image=art.dot(8, art.palette["good"]))
            x += dot_extent + gap - 2
        self.create_text(x if self._dot else width / 2, height / 2, text=text, fill=art.palette["text"],
                         font=self._font, anchor="w" if self._dot else "center")
        self._keep = art.pill(width, height, self._bg)


class GlowSlider(tk.Canvas):
    """Volume slider: blue fill and a round knob. API: ``variable`` (IntVar) + ``command(value_str)``."""

    def __init__(self, master, art: Art, variable: tk.IntVar, command=None, background: str | None = None) -> None:
        self.art = art
        bg = background or art.palette["fill"]
        super().__init__(master, background=bg, height=art.px(26), highlightthickness=0, borderwidth=0,
                         cursor="hand2", width=art.px(40))
        self._bg, self._var, self._command = bg, variable, command
        variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Configure>", lambda _e: self._draw(), add="+")
        self.bind("<ButtonPress-1>", self._drag, add="+")
        self.bind("<B1-Motion>", self._drag, add="+")
        self.bind("<MouseWheel>", self._wheel, add="+")
        self.bind("<Button-4>", lambda e: self._step(5), add="+")
        self.bind("<Button-5>", lambda e: self._step(-5), add="+")

    def restyle(self, background: str) -> None:
        self._bg = background
        tk.Canvas.configure(self, background=background)
        self._draw()

    def _geometry(self) -> tuple[float, float, float]:
        margin = self.art.px(10)
        return margin, max(margin + 1, self.winfo_width() - margin), self.winfo_height() / 2

    def _draw(self) -> None:
        if self.winfo_width() <= 1:
            return
        art = self.art
        left, right, mid = self._geometry()
        try:
            value = max(0, min(100, float(self._var.get())))
        except (tk.TclError, ValueError):
            value = 0
        x = left + (right - left) * value / 100
        thickness = art.px(5)
        self.delete("all")
        self.create_line(left, mid, right, mid, fill=art.palette["track"], width=thickness, capstyle="round")
        if value > 0:
            self.create_line(left, mid, x, mid, fill=art.palette["accent"], width=thickness, capstyle="round")
        self.create_image(x, mid, image=art.knob(14))

    def _set_from_x(self, x: float) -> None:
        left, right, _ = self._geometry()
        value = round(max(0, min(100, (x - left) * 100 / (right - left))))
        self._apply(value)

    def _apply(self, value: int) -> None:
        self._var.set(value)
        if self._command is not None:
            self._command(str(value))

    def _drag(self, event) -> None:
        self._set_from_x(event.x)

    def _wheel(self, event) -> None:
        self._step(5 if event.delta > 0 else -5)

    def _step(self, delta: int) -> None:
        self._apply(max(0, min(100, round(float(self._var.get())) + delta)))


class StageView(tk.Frame):
    """The empty-state / thumbnail / message area. Replaces the old Label: ``configure(image=,
    text=, wraplength=)`` work as before. With no picture it shows the illustration + text."""

    EMPTY = (
        "Select a video to preview",
        "Select a video task or choose Browse local media to preview a video.",
        "Select a file to preview",
    )

    def __init__(self, master, art: Art, translate=lambda s: s, font_scale: int = 0) -> None:
        palette = art.palette
        super().__init__(master, background=palette["stage"], width=1, height=1, highlightthickness=1,
                         highlightbackground=palette["stage_border"], highlightcolor=palette["stage_border"],
                         borderwidth=0)
        self.art, self._t = art, translate
        self._font_scale = font_scale
        self._text, self._image, self._wrap = "", "", 260
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._inner = tk.Frame(self, background=palette["stage"])
        self._inner.place(relx=0.5, rely=0.5, anchor="center")
        self._picture = tk.Label(self._inner, background=palette["stage"], borderwidth=0)
        self._title = tk.Label(self._inner, background=palette["stage"], foreground=palette["text"],
                               font=("Segoe UI", 12 + font_scale, "bold"), justify="center")
        self._subtitle = tk.Label(self._inner, background=palette["stage"], foreground=palette["muted"],
                                  font=("Segoe UI", 9 + font_scale), justify="center")
        self.configure(text=translate("Select a video to preview"))
        self.bind("<Configure>", lambda _e: self._fit(), add="+")

    def restyle(self, font_scale: int = 0) -> None:
        palette = self.art.palette
        self._font_scale = font_scale
        for widget in (self, self._inner, self._picture, self._title, self._subtitle):
            widget.configure(background=palette["stage"])
        tk.Frame.configure(self, highlightbackground=palette["stage_border"], highlightcolor=palette["stage_border"])
        self._title.configure(foreground=palette["text"], font=("Segoe UI", 12 + font_scale, "bold"))
        self._subtitle.configure(foreground=palette["muted"], font=("Segoe UI", 9 + font_scale))
        self._refresh()

    def _fit(self) -> None:
        self._refresh()

    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        if "wraplength" in kw:
            try:
                self._wrap = max(120, int(kw.pop("wraplength")))
            except (TypeError, ValueError):
                kw.pop("wraplength", None)
        if "image" in kw:
            self._image = kw.pop("image")
        if "text" in kw:
            self._text = str(kw.pop("text"))
        if kw:
            super().configure(**kw)
        self._refresh()

    config = configure

    def cget(self, key):
        return self._text if key == "text" else self._image if key == "image" else super().cget(key)

    def _refresh(self) -> None:
        art = self.art
        wrap = max(120, min(self._wrap, (self.winfo_width() or 400) - 16))
        for widget in (self._picture, self._title, self._subtitle):
            widget.pack_forget()
        if self._image:                           # a real thumbnail
            self._picture.configure(image=self._image)
            self._picture.pack()
            return
        empty = {self._t(text) for text in self.EMPTY} | set(self.EMPTY)
        text = self._text.strip()
        if text in empty or not text:
            title, subtitle = self._t("Select a file to preview"), self._t("Choose a video from the list to start preview")
        else:
            first, _, rest = text.partition("\n")
            title, subtitle = first, rest
        height = self.winfo_height() or 200
        if height >= art.px(150):
            width = art.px(min(210, max(120, int(height * 1.35))))
            picture = art.illustration(min(210, max(110, int((height - 70) * 1.45))),
                                       min(150, max(76, int(height - 70))))
            self._picture.configure(image=picture)
            self._picture.image = picture
            self._picture.pack(pady=(0, 4))
        self._title.configure(text=title, wraplength=wrap)
        self._title.pack()
        if subtitle:
            self._subtitle.configure(text=subtitle, wraplength=wrap)
            self._subtitle.pack(pady=(2, 0))
        # Short stage (small window / large text): drop the second line rather than clip it.
        self.update_idletasks()
        if subtitle and self._inner.winfo_reqheight() > max(1, self.winfo_height() - 4):
            self._subtitle.pack_forget()


class Collapsible:
    """"Available videos" header (film icon, title, count, chevron) that shows/hides ``body``."""

    def __init__(self, parent, art: Art, title: str, count_var: tk.StringVar, background: str, font_scale: int = 0) -> None:
        palette = art.palette
        self.art, self.expanded, self._bg = art, False, background
        self.header = tk.Frame(parent, background=background, cursor="hand2", takefocus=True,
                               highlightthickness=1, highlightbackground=palette["stage_border"],
                               highlightcolor=palette["accent"])
        self.header.columnconfigure(1, weight=1)
        self._film = tk.Label(self.header, background=background, image=art.icon("film", 20, palette["accent"]))
        self._film.grid(row=0, column=0, padx=(10, 8), pady=7)
        self._title = tk.Label(self.header, text=title, background=background, foreground=palette["text"],
                               font=("Segoe UI", 10 + font_scale, "bold"), anchor="w")
        self._title.grid(row=0, column=1, sticky="w")
        self.count = Pill(self.header, art, textvariable=count_var, font=("Segoe UI", 9 + font_scale, "bold"), background=background)
        self.count.grid(row=0, column=2, padx=(6, 6))
        self._chevron = tk.Label(self.header, background=background, image=art.icon("chevron_down", 18, palette["icon"]))
        self._chevron.grid(row=0, column=3, padx=(0, 10))
        self.body = tk.Frame(parent, background=background)
        for widget in (self.header, self._film, self._title, self._chevron):
            widget.bind("<Button-1>", lambda _e: self.toggle(), add="+")
        self.header.bind("<Return>", lambda _e: self.toggle(), add="+")
        self.header.bind("<space>", lambda _e: self.toggle(), add="+")
        self._place_body = None

    def toggle(self, expand: bool | None = None) -> None:
        self.expanded = (not self.expanded) if expand is None else expand
        palette = self.art.palette
        self._chevron.configure(image=self.art.icon("chevron_up" if self.expanded else "chevron_down", 18, palette["icon"]))
        if self._place_body is not None:
            (self._show_body if self.expanded else self.body.grid_remove)()

    def attach_body(self, row: int, **grid) -> None:
        self._grid = dict(row=row, column=0, sticky="ew", **grid)
        self._place_body = True
        self.body.grid(**self._grid)
        if not self.expanded:
            self.body.grid_remove()

    def _show_body(self) -> None:
        self.body.grid(**self._grid)

    def restyle(self, background: str, font_scale: int = 0) -> None:
        palette = self.art.palette
        self._bg = background
        self.header.configure(background=background, highlightbackground=palette["stage_border"], highlightcolor=palette["accent"])
        for widget in (self._film, self._title, self._chevron, self.body):
            widget.configure(background=background)
        self._film.configure(image=self.art.icon("film", 20, palette["accent"]))
        self._title.configure(foreground=palette["text"], font=("Segoe UI", 10 + font_scale, "bold"))
        self._chevron.configure(image=self.art.icon("chevron_up" if self.expanded else "chevron_down", 18, palette["icon"]))
        self.count.restyle(background)


def style_player_widgets(style: ttk.Style, palette: dict[str, str], font_scale: int = 0) -> None:
    """ttk styles for the combo boxes that live inside the dark card."""
    style.configure(
        "Player.TCombobox", fieldbackground=palette["pill"], background=palette["pill"],
        foreground=palette["text"], arrowcolor=palette["icon"], bordercolor=palette["pill_border"],
        lightcolor=palette["pill_border"], darkcolor=palette["pill_border"], padding=5,
        selectbackground=palette["pill"], selectforeground=palette["text"],
    )
    style.map(
        "Player.TCombobox",
        fieldbackground=[("readonly", palette["pill"]), ("disabled", palette["fill"])],
        foreground=[("disabled", palette["muted"]), ("readonly", palette["text"])],
        background=[("active", palette["hover_bg"])],
        arrowcolor=[("disabled", palette["muted"]), ("active", palette["icon_hover"])],
        bordercolor=[("focus", palette["accent"])],
    )
