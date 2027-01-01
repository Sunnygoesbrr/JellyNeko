"""Small drawn symbols for the window: service states and the round help mark."""

import tkinter as tk

from PIL import Image, ImageDraw, ImageFont, ImageTk

from .theme import C

OK, ERROR, STANDBY, OFF, UPDATE = "ok", "error", "standby", "off", "update"
_COLORS = {OK: "green", ERROR: "red", STANDBY: "accent", OFF: "raised", UPDATE: "amber"}
_BIG = 128   # drawn large, then scaled down for smooth edges


def draw_state(state: str, size: int) -> Image.Image:
    """Filled circle with a shape inside, so the state does not depend on colour alone."""
    image = Image.new("RGBA", (_BIG, _BIG), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((2, 2, _BIG - 3, _BIG - 3), fill=C[_COLORS[state]])
    if state == OK:            # check mark
        draw.line([(34, 66), (55, 87), (94, 44)], fill="white", width=14, joint="curve")
    elif state in (ERROR, UPDATE):   # exclamation mark; dark on yellow, so it stays readable
        color = "white" if state == ERROR else C["bg"]
        draw.rounded_rectangle((56, 28, 72, 76), 8, fill=color)
        draw.ellipse((55, 86, 73, 104), fill=color)
    elif state == STANDBY:     # crescent moon: resting until needed
        moon = Image.new("L", (_BIG, _BIG), 0)
        shape = ImageDraw.Draw(moon)
        shape.ellipse((32, 30, 98, 96), fill=255)
        shape.ellipse((54, 20, 112, 78), fill=0)
        image.paste("white", (0, 0), moon)
    else:                      # dash: switched off
        draw.rounded_rectangle((36, 57, 92, 71), 7, fill=C["muted"])
    return image.resize((size, size), Image.LANCZOS)


def draw_help(size: int, active: bool) -> Image.Image:
    image = Image.new("RGBA", (_BIG, _BIG), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((5, 5, _BIG - 6, _BIG - 6), fill=C["accent"] if active else None,
                 outline=C["accent"] if active else C["dim"], width=7)
    try:
        font = ImageFont.truetype("seguisb.ttf", 82)
    except OSError:
        font = ImageFont.load_default(82)
    draw.text((_BIG / 2, _BIG / 2), "?", font=font, anchor="mm", fill="white" if active else C["muted"])
    return image.resize((size, size), Image.LANCZOS)


def photo(widget: tk.Misc, kind: str, size: int) -> ImageTk.PhotoImage:
    """Cached image; `size` is in pixels at 100 % Windows scaling."""
    root = widget.winfo_toplevel() if widget.master is None else widget._root()
    cache = root.__dict__.setdefault("_jellyneko_icons", {})
    pixels = max(8, round(size * widget.winfo_fpixels("1i") / 96))
    if (kind, pixels) not in cache:
        image = draw_help(pixels, kind == "help_active") if kind.startswith("help") else draw_state(kind, pixels)
        cache[kind, pixels] = ImageTk.PhotoImage(image, master=root)
    return cache[kind, pixels]
