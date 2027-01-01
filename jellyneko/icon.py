"""Zeichnet das Katzen-Icon (=◕ᆽ◕=) mit Pillow – kein Bild-Asset nötig."""

from PIL import Image, ImageDraw

BG = (124, 92, 255)        # Lila
FACE = (255, 255, 255)
DARK = (40, 30, 70)
DOTS = {"ok": (35, 165, 90), "idle": (128, 132, 142), "error": (237, 66, 69)}


def draw_icon(size: int = 256, dot: str | None = None) -> Image.Image:
    s = 256  # immer groß zeichnen, dann runterskalieren -> glatte Kanten
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    d.rounded_rectangle((8, 8, s - 8, s - 8), radius=56, fill=BG)
    # Ohren + Kopf
    d.polygon([(52, 112), (70, 34), (122, 84)], fill=FACE)
    d.polygon([(204, 112), (186, 34), (134, 84)], fill=FACE)
    d.ellipse((40, 66, 216, 222), fill=FACE)
    # Augen ◕ ◕
    for x in (80, 140):
        d.ellipse((x, 118, x + 36, 154), fill=DARK)
        d.ellipse((x + 18, 122, x + 30, 134), fill=FACE)
    # Näschen + Mund
    d.polygon([(120, 166), (136, 166), (128, 176)], fill=(255, 130, 160))
    d.arc((104, 168, 128, 190), 20, 160, fill=DARK, width=4)
    d.arc((128, 168, 152, 190), 20, 160, fill=DARK, width=4)

    if dot:
        d.ellipse((168, 168, 248, 248), fill=BG)
        d.ellipse((178, 178, 238, 238), fill=DOTS[dot])

    return img.resize((size, size), Image.LANCZOS)


def save_ico(path: str) -> None:
    draw_icon(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
