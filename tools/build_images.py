#!/usr/bin/env python3
"""Build the homepage's web images from the originals in images/.

    python3 tools/build_images.py

Needs ffmpeg and cwebp on the PATH (Homebrew: `brew install ffmpeg webp`).
Run it after adding or replacing a publication image or a seal.

What it writes:

  images/publications/plates/<name>-<width>.webp
      One 4:3 "plate" per publication image, at the widths listed in PLATES.
      Transparent originals are flattened on white before scaling, so the
      edges keep no dark fringe. index.htm shows the plates; each links to
      its full-size original.

  images/seals/mask/<style>.webp
      Each seal GIF as an alpha mask, cropped to the seal. The page colours
      the mask with the --seal colour in css/site.css.

  images/favicon.png, images/apple-touch-icon.png
      Site icons, made from the seal named in ICON_SEAL, centred on a square.
      Inside the seal's outline the icon is opaque, red on white, so it looks
      the same on light and dark browser tabs.

To add a publication: put the original in images/publications/, add a line to
PLATES, run this script, then add the entry to index.htm.
"""
import json
import statistics
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PUBS = REPO / "images/publications"
SEALS = REPO / "images/seals"

# name, original, widths, how to place the original on the 4:3 plate:
#   mode="cover"    fill the plate, cropping what overflows (crop=(x, y, w, h) picks the area first)
#   mode="contain"  fit inside the plate on white; fill_w / fill_h is the share of the plate's
#                   width / height the image takes; anchor is "center", "top" or "bottom"
PLATES = [
    *[(f"unified-flow-7{pose}", f"unified-flow-sa2026-7{pose}-4k.png", (640, 1280), dict(mode="cover"))
      for pose in "ABCDE"],
    # A 16:9 render on transparency: keep the bowl and the conference logo, fill the plate.
    ("m-abd", "m-abd-siggraph2026-logo.png", (640, 960), dict(mode="cover", crop=(250, 0, 961, 721))),
    ("habitat2", "habitat2-neurips2021-logo.png", (640, 1280), dict(mode="cover")),
    ("habitat", "habitat-iccv2019-logo.png", (640, 1280), dict(mode="contain", fill_w=0.84)),
    ("botanical-materials", "schefflera-logo.png", (640, 960), dict(mode="contain", fill_h=0.94)),
    # The falling column touches the top edge, so the image sits flush with the plate's top.
    ("implicit-contact", "implicitContact-logo.png", (640, 800),
     dict(mode="contain", fill_w=0.94, anchor="top")),
    # Fallen fruit runs off the bottom edge: full height, flush with top and bottom.
    ("simulation-ready-plants", "peachTree-fracture-logo.png", (640, 960),
     dict(mode="contain", fill_h=1.0)),
    ("substructuring", "spaceStation-domains-logo.png", (640,), dict(mode="contain", fill_w=0.94)),
]

# x, y, width, height of the seal inside its 200x150 GIF (the same for all styles), with a 2 px margin.
SEAL_BOX = (18, 0, 158, 150)
ICON_SEAL = "maoStyle-2"  # the Mao-style seal in relief: red characters and a red frame on white
ICON_COLOUR = (214, 51, 40)  # the light-theme --seal colour
ICON_FILL = 0.94  # share of the icon's side taken by the seal's longer dimension


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, **kw)


def size_of(path):
    out = run("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream=width,height", "-of", "json", path, text=True).stdout
    stream = json.loads(out)["streams"][0]
    return stream["width"], stream["height"]


def build_plate(tmp, name, src, width, mode, crop=None, fill_w=None, fill_h=None, anchor="center"):
    sw, sh = size_of(src)
    w, h = width, width * 3 // 4
    cx, cy, cw, ch = crop if crop else (0, 0, sw, sh)
    steps = [f"crop={cw}:{ch}:{cx}:{cy}"]
    if mode == "cover":
        scale = max(w / cw, h / ch)
        steps += [f"scale={round(cw * scale)}:{round(ch * scale)}:flags=lanczos", f"crop={w}:{h}"]
    else:
        if fill_w:
            iw = round(w * fill_w)
            ih = round(iw * ch / cw)
        else:
            ih = round(h * fill_h)
            iw = round(ih * cw / ch)
        px = (w - iw) // 2
        py = {"center": (h - ih) // 2, "top": 0, "bottom": h - ih}[anchor]
        steps += [f"scale={iw}:{ih}:flags=lanczos", f"pad={w}:{h}:{px}:{py}:color=white"]
    graph = (f"color=c=white:s={sw}x{sh}[bg];[bg][0:v]overlay=format=rgb:shortest=1,"
             + ",".join(steps) + ",format=rgb24")
    png = tmp / f"{name}-{w}.png"
    out = PUBS / "plates" / f"{name}-{w}.webp"
    run("ffmpeg", "-v", "error", "-y", "-i", src, "-filter_complex", graph, "-frames:v", "1", png)
    run("cwebp", "-quiet", "-q", "84", "-m", "6", "-sharp_yuv", png, "-o", out)
    return out


def seal_alpha(gif):
    """Opacity of each pixel inside SEAL_BOX: 255 where the seal is full red, 0 on white."""
    w, _ = size_of(gif)
    raw = run("ffmpeg", "-v", "error", "-i", gif, "-frames:v", "1", "-f", "rawvideo",
              "-pix_fmt", "rgb24", "-").stdout
    greens = raw[1::3]
    full_red = statistics.median(g for g in greens if g < 90)
    x0, y0, bw, bh = SEAL_BOX
    alpha = bytearray()
    for y in range(y0, y0 + bh):
        for x in range(x0, x0 + bw):
            a = (255 - greens[y * w + x]) / (255 - full_red)
            alpha.append(max(0, min(255, round(a * 255))))
    return alpha


def seal_interior(alpha, w, h):
    """1 for each pixel inside the seal's outline, characters and ground included.

    A pixel is inside when the seal's body lies on both sides of it in its row and in
    its column. The result is drawn in one pixel from the outline, so the body keeps
    its own soft edge.
    """
    solid = [a >= 128 for a in alpha]
    spans = bytearray(w * h)
    for y in range(h):
        xs = [x for x in range(w) if solid[y * w + x]]
        if xs:
            for x in range(xs[0], xs[-1] + 1):
                spans[y * w + x] = 1
    for x in range(w):
        ys = [y for y in range(h) if solid[y * w + x]]
        for y in range(h):
            if not ys or not ys[0] <= y <= ys[-1]:
                spans[y * w + x] = 0
    inside = bytearray(w * h)
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            i = y * w + x
            if spans[i] and spans[i - 1] and spans[i + 1] and spans[i - w] and spans[i + w]:
                inside[i] = 1
    return inside


def write_png(tmp, name, width, height, rgba):
    png = tmp / name
    run("ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{width}x{height}",
        "-i", "-", "-frames:v", "1", png, input=bytes(rgba))
    return png


def main():
    (PUBS / "plates").mkdir(exist_ok=True)
    (SEALS / "mask").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)

        for name, original, widths, placement in PLATES:
            for width in widths:
                out = build_plate(tmp, name, PUBS / original, width, **placement)
                print(f"{out.relative_to(REPO)}  {out.stat().st_size / 1024:.0f} KB")

        _, _, bw, bh = SEAL_BOX
        for gif in sorted(SEALS.glob("*.gif")):
            rgba = bytearray()
            for a in seal_alpha(gif):
                rgba += bytes((255, 255, 255, a))
            png = write_png(tmp, f"seal-{gif.stem}.png", bw, bh, rgba)
            run("cwebp", "-quiet", "-lossless", "-z", "9", "-exact", png, "-o",
                SEALS / "mask" / f"{gif.stem}.webp")
        print(f"{len(list((SEALS / 'mask').glob('*.webp')))} seal masks in images/seals/mask/")

        # Site icons. The seal's body sits off-centre in SEAL_BOX and differs from style to
        # style, so the icon is cut to the body itself and centred on a square. Inside the
        # outline the icon is opaque (the seal's red on white), so it reads the same on
        # light and dark browser tabs; outside it is transparent.
        alpha = seal_alpha(SEALS / f"{ICON_SEAL}.gif")
        inside = seal_interior(alpha, bw, bh)
        body = [(x, y) for y in range(bh) for x in range(bw) if alpha[y * bw + x] >= 128]
        x0, x1 = min(x for x, _ in body), max(x for x, _ in body) + 1
        y0, y1 = min(y for _, y in body), max(y for _, y in body) + 1
        side = round(max(x1 - x0, y1 - y0) / ICON_FILL)
        ox, oy = (side - (x1 - x0)) // 2 - x0, (side - (y1 - y0)) // 2 - y0
        canvas = bytearray(side * side * 4)
        rim = 2  # keeps the soft edge of the body, leaves out stray specks further away
        for y in range(max(0, y0 - rim), min(bh, y1 + rim)):
            for x in range(max(0, x0 - rim), min(bw, x1 + rim)):
                i = ((oy + y) * side + ox + x) * 4
                a = alpha[y * bw + x]
                if inside[y * bw + x]:
                    red_over_white = bytes(round(255 + (c - 255) * a / 255) for c in ICON_COLOUR)
                    canvas[i:i + 4] = red_over_white + b"\xff"
                else:
                    canvas[i:i + 4] = bytes(ICON_COLOUR) + bytes([a])
        icon = write_png(tmp, "icon.png", side, side, canvas)
        run("ffmpeg", "-v", "error", "-y", "-i", icon, "-vf", "scale=96:96:flags=lanczos",
            "-frames:v", "1", REPO / "images/favicon.png")
        run("ffmpeg", "-v", "error", "-y", "-i", icon, "-filter_complex",
            f"color=c=white:s={side}x{side}[bg];[bg][0:v]overlay=format=rgb:shortest=1,"
            "scale=148:148:flags=lanczos,pad=180:180:16:16:color=white,format=rgb24",
            "-frames:v", "1", REPO / "images/apple-touch-icon.png")
        print("images/favicon.png, images/apple-touch-icon.png")


if __name__ == "__main__":
    main()
