#!/usr/bin/env python3
"""Score art against its style sheet: measured numbers, their rubric bands and a side-by-side page.

  python art_score.py CONCEPT.png RENDER.png --palette STYLE.md|#RRGGBB,... --out DIR
                      [--name STEM] [--threshold N] [--framing centred]
  python art_score.py --sheet IMAGE.png ... --palette STYLE.md|#RRGGBB,... --out DIR --name STEM
                      [--threshold N] [--framing centred]

The first form scores a render against its concept; --sheet scores each image alone (a Step 0
sheet, or a concept with no render yet).

Numbers of one image (both forms; in the first, of the render):
- palette_de: the mean CIEDE2000 colour difference between the dominant colours (the foreground,
  quantised to 16 levels per channel, the biggest bins, as many as the palette has entries) and
  the nearest palette entry, weighted by how much of the foreground each covers. 0 is a perfect
  match; about 2 is just noticeable, above 10 a clearly different colour.
- off_palette_share: the share of foreground pixels (a sample of at most 16384) farther than the
  rubric's off_palette_cutoff from every palette entry, by hue and chroma only: CIEDE2000 with
  both colours' L* set to their mean, so a shaded or lit tone of an entry is on the palette.
- fg_bg_dl: the L* gap between the mean of the foreground cells and of the background cells.
- value_range: foreground L*, 95th less 5th percentile.
- edge_touch: the share of the grid's border cells in the foreground (a cut-off subject).
- components: foreground blobs (4-connected cells) of 1% of the frame or more.
- fg_share: the foreground's share of the frame.
- centroid_offset: the foreground centroid's distance from the frame centre, in frame widths and
  heights (0 centred; 0.71 when there is no foreground).
Numbers of a pair (first form only):
- value_diff: the mean absolute difference of relative luminance (0 black to 1 white, from
  linear sRGB) between the two images, each averaged onto the grid. 0 is identical.
- silhouette_iou: the intersection over union of the two foreground masks on the grid, 0 to 1.

The grid is 64x64; L* and the masks are taken per cell. A pixel is foreground when its alpha is
under 128 nowhere in the image and it differs from the image's background (the per-channel
median of its border pixels) by more than --threshold (default 32 of 255) in some channel; in an
image with transparency, when its alpha is 128 or more. A cell is foreground when half its
pixels are. Both images of a pair are stretched onto the grid, so render from the concept's
camera at its aspect ratio. --palette is a file (every #RRGGBB in it is an entry: the style
sheet) or a comma-separated list.

Bands: rubric.json, beside this file (it travels with it), maps each banded number to 0-4 for its
axis (palette; value; shape; materials; composition). A score number sets its axis's band, the
lowest of them; a ceiling number checks framing only, is banded only under the --framing it
names, and caps the axis instead. An axis with no score number is "looked". Each banded number
has a `where`, a place in the frame's 3x3 regions (top-left ... bottom-right): off_palette_share,
the region with the most off-palette pixels, and of those the biggest group sharing one nearest
entry, its mean colour and that entry; value_diff,
the region of the largest luminance difference; silhouette_iou, the region where the masks
disagree most; edge_touch, the sides touched; components, the regions of the blobs beyond the
largest; centroid_offset, its direction from the frame centre (top ... top-left, or `centre`
within one grid cell); fg_share, `foreground`. A missing or bad
rubric.json is refused.

DIR must be inside a git checkout (blender_run.py's --out rule). The first form writes
<STEM>_diff.png (the luminance difference, doubled, at the render's size up to 512 px),
<STEM>_score.json and <STEM>_compare.html: concept, render and difference side by side, built by
compare_sheet.py; STEM defaults to the render's file name. --sheet writes <STEM>_score.json
(one result per image) and <STEM>_sheet.html, each tile labelled with its bands. A score file
names each image relative to DIR, with its sha256, so the names hold when DIR is copied whole;
each of its dominant colours carries `de` (palette_de's full ΔE) and the verdict of
off_palette_share's hue-chroma test, `in` or `off`, with that test written out. Reads 8- and
16-bit PNG of any colour type, not interlaced.

Exit codes: 0 written, 2 refused.
"""
import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
# The kit library, when this file runs from the kit (its import installs the kit's CreateProcess
# hook; this tool starts nothing itself). Copied out of the kit, it is left out.
KIT_ROOT = os.path.dirname(os.path.dirname(HERE))
if KIT_ROOT not in sys.path:
    sys.path.insert(0, KIT_ROOT)
try:
    import kitlib  # noqa: F401,E402
except ImportError:
    pass
sys.path.insert(0, HERE)
import blender_run  # noqa: E402
import compare_sheet  # noqa: E402

GRID = 64
THRESHOLD = 32
PNG_SIG = b"\x89PNG\r\n\x1a\n"
RUBRIC = os.path.join(HERE, "rubric.json")
AXES = ("palette", "value", "shape", "materials", "composition")
BANDED = ("off_palette_share", "value_diff", "silhouette_iou", "edge_touch", "components",
          "fg_share", "centroid_offset")
PRINTED = {"palette_de": "palette", "fg_bg_dl": "value", "value_range": "value"}
REGIONS = (("top-left", "top", "top-right"), ("left", "centre", "right"),
           ("bottom-left", "bottom", "bottom-right"))
OFF_SAMPLE = 16384


class ScoreError(Exception):
    """Why the inputs cannot be scored."""


# --- PNG --------------------------------------------------------------------------------------

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(raw, height, stride, bpp):
    """The image bytes from zlib-inflated scanlines, each led by its filter type byte."""
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if len(line) != stride:
            raise ScoreError("PNG data ends early")
        if ftype == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                up_left = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(left, prev[i], up_left)) & 255
        elif ftype != 0:
            raise ScoreError(f"unknown PNG filter {ftype}")
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return out


CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def decode_png(data):
    """(width, height, RGBA bytes, has alpha) from PNG file bytes; ScoreError when it is not one
    this reads (bit depth 8 or 16, or 1-4 for grey and palette images; no interlace)."""
    if not data.startswith(PNG_SIG):
        raise ScoreError("not a PNG file")
    pos, chunks, idat = 8, {}, []
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IDAT":
            idat.append(body)
        elif ctype == b"IEND":
            break
        else:
            chunks.setdefault(ctype, body)
    if b"IHDR" not in chunks:
        raise ScoreError("PNG has no IHDR")
    w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    if ctype not in CHANNELS or interlace:
        raise ScoreError("interlaced PNG" if interlace else f"PNG colour type {ctype}")
    if depth not in (1, 2, 4, 8, 16) or (depth < 8 and ctype not in (0, 3)) or (depth == 16 and ctype == 3):
        raise ScoreError(f"PNG bit depth {depth} with colour type {ctype}")
    n = CHANNELS[ctype]
    bits = n * depth
    stride = (w * bits + 7) // 8
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error as e:
        raise ScoreError(f"PNG data does not inflate: {e}")
    img = _unfilter(raw, h, stride, max(1, bits // 8))
    if depth == 16:
        img = img[0::2]                     # the high byte of each sample
        stride = w * n
    elif depth < 8:
        img, stride = _unpack(img, h, w, stride, depth, ctype == 0), w
    trns = chunks.get(b"tRNS")
    rgba = bytearray(w * h * 4)
    alpha = ctype in (4, 6) or trns is not None
    if ctype == 3:
        plte = chunks.get(b"PLTE") or b""
        table = [tuple(plte[i:i + 3]) + (trns[i // 3] if trns and i // 3 < len(trns) else 255,)
                 for i in range(0, len(plte) - 2, 3)]
        for y in range(h):
            row = img[y * stride:y * stride + w]
            for x, k in enumerate(row):
                rgba[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes(table[k] if k < len(table) else (0, 0, 0, 255))
        return w, h, rgba, alpha
    key = None
    if trns is not None and depth == 8:
        key = tuple(trns[1::2]) if ctype in (0, 2) else None
    for y in range(h):
        row = img[y * stride:y * stride + w * n]
        for x in range(w):
            s = row[x * n:x * n + n]
            if n == 1:
                px = (s[0], s[0], s[0], 255)
            elif n == 2:
                px = (s[0], s[0], s[0], s[1])
            elif n == 3:
                px = (s[0], s[1], s[2], 255)
            else:
                px = tuple(s)
            if key is not None and tuple(s[:n]) == key[:n]:
                px = px[:3] + (0,)
            rgba[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes(px)
    return w, h, rgba, alpha


def _unpack(img, h, w, stride, depth, grey):
    """Sub-byte samples spread to one byte each; grey ones scaled to 0-255."""
    out = bytearray(w * h)
    per, mask = 8 // depth, (1 << depth) - 1
    scale = 255 // mask if grey else 1
    for y in range(h):
        for x in range(w):
            byte = img[y * stride + x // per]
            shift = 8 - depth * (x % per + 1)
            out[y * w + x] = ((byte >> shift) & mask) * scale
    return out


def encode_png(w, h, rgb):
    """PNG file bytes of an 8-bit RGB image (`rgb`: w*h*3 bytes, top row first)."""
    raw = b"".join(b"\x00" + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


class Image:
    def __init__(self, w, h, rgba, alpha):
        self.w, self.h, self.rgba, self.alpha = w, h, rgba, alpha

    def px(self, x, y):
        i = (y * self.w + x) * 4
        return self.rgba[i], self.rgba[i + 1], self.rgba[i + 2], self.rgba[i + 3]


def read_image(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise ScoreError(f"cannot read {path}: {e.strerror or e}")
    try:
        return Image(*decode_png(data))
    except ScoreError as e:
        raise ScoreError(f"{path}: {e}")


# --- colour -----------------------------------------------------------------------------------

def _lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


LINEAR = [_lin(float(i)) for i in range(256)]


def luminance(r, g, b):
    """Relative luminance, 0-1, of an 8-bit sRGB colour."""
    return 0.2126 * LINEAR[r] + 0.7152 * LINEAR[g] + 0.0722 * LINEAR[b]


def _f(t):
    return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116


def lab(rgb):
    """CIE L*a*b* (D65) of an sRGB colour given as 0-255 numbers (not only whole ones)."""
    r, g, b = (_lin(float(c)) for c in rgb)
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883
    fx, fy, fz = _f(x), _f(y), _f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def lstar(y):
    """CIE L* (0-100) of a relative luminance (0-1)."""
    return 116 * _f(y) - 16


def delta_e(lab1, lab2):
    """CIEDE2000 colour difference of two L*a*b* colours."""
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    cm = (c1 + c2) / 2
    g = 0.5 * (1 - math.sqrt(cm ** 7 / (cm ** 7 + 25 ** 7)))
    a1p, a2p = a1 * (1 + g), a2 * (1 + g)
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if c1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if c2p else 0.0
    dl, dc = L2 - L1, c2p - c1p
    if c1p * c2p == 0:
        dh = 0.0
    else:
        dh = h2p - h1p
        if dh > 180:
            dh -= 360
        elif dh < -180:
            dh += 360
    dH = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dh) / 2)
    lm, cmp_ = (L1 + L2) / 2, (c1p + c2p) / 2
    if c1p * c2p == 0:
        hm = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hm = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hm = (h1p + h2p + 360) / 2
    else:
        hm = (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hm - 30)) + 0.24 * math.cos(math.radians(2 * hm))
         + 0.32 * math.cos(math.radians(3 * hm + 6)) - 0.20 * math.cos(math.radians(4 * hm - 63)))
    d_theta = 30 * math.exp(-(((hm - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cmp_ ** 7 / (cmp_ ** 7 + 25 ** 7))
    sl = 1 + 0.015 * (lm - 50) ** 2 / math.sqrt(20 + (lm - 50) ** 2)
    sc = 1 + 0.045 * cmp_
    sh = 1 + 0.015 * cmp_ * t
    rt = -math.sin(math.radians(2 * d_theta)) * rc
    return math.sqrt((dl / sl) ** 2 + (dc / sc) ** 2 + (dH / sh) ** 2 + rt * (dc / sc) * (dH / sh))


HEX = re.compile(r"#([0-9A-Fa-f]{6})\b")


def parse_palette(text):
    """[(r, g, b)] of every #RRGGBB in `text`, first appearance order, repeats left out."""
    out = []
    for m in HEX.finditer(text):
        h = m.group(1)
        rgb = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        if rgb not in out:
            out.append(rgb)
    return out


def load_palette(arg):
    if os.path.isfile(arg):
        with open(arg, encoding="utf-8", errors="replace") as f:
            text = f.read()
    else:
        text = " ".join("#" + p.strip().lstrip("#") for p in arg.split(","))
    pal = parse_palette(text)
    if not pal:
        raise ScoreError(f"no #RRGGBB palette entry in {arg}")
    return pal


def dominant_colours(pixels, k):
    """The `k` biggest colour bins of `pixels` [(r, g, b)], 16 levels per channel:
    [(mean colour, share of pixels)], biggest first."""
    bins = {}
    for r, g, b in pixels:
        key = (r >> 4, g >> 4, b >> 4)
        s = bins.get(key)
        if s is None:
            bins[key] = [r, g, b, 1]
        else:
            s[0] += r
            s[1] += g
            s[2] += b
            s[3] += 1
    total = len(pixels)
    top = sorted(bins.values(), key=lambda s: -s[3])[:k]
    return [((s[0] / s[3], s[1] / s[3], s[2] / s[3]), s[3] / total) for s in top]


def palette_distance(dominant, palette):
    """(weighted mean ΔE, [(colour, share, ΔE to the nearest entry, that entry)]) of the dominant
    colours against the palette; the weights are the shares, renormalised over those given."""
    labs = [(p, lab(p)) for p in palette]
    rows, total, weight = [], 0.0, 0.0
    for colour, share in dominant:
        lc = lab(colour)
        de, entry = min((delta_e(lc, lp), p) for p, lp in labs)
        rows.append((colour, share, de, entry))
        total += de * share
        weight += share
    return (total / weight if weight else 0.0), rows


def hue_chroma_distance(lab1, lab2):
    """CIEDE2000 of two L*a*b* colours with both L* set to their mean: hue and chroma only."""
    mid = (lab1[0] + lab2[0]) / 2
    return delta_e((mid, lab1[1], lab1[2]), (mid, lab2[1], lab2[2]))


def nearest_hue_chroma(colour, labs):
    """(hue-chroma distance, entry) of the entry in `labs` [(entry, its L*a*b*)] nearest `colour`
    by hue and chroma: the test off_palette_share applies to each pixel."""
    lc = lab(colour)
    return min((hue_chroma_distance(lc, lp), p) for p, lp in labs)


def region(fx, fy):
    """The 3x3 region name of a point given as fractions (0-1) of the frame's width and height."""
    return REGIONS[min(2, int(fy * 3))][min(2, int(fx * 3))]


def off_palette(sample, xy, palette, cutoff):
    """(share of `sample` [(r, g, b)] farther than `cutoff` from every palette entry by hue and
    chroma, where): `xy` holds each pixel's place as frame fractions; `where` names the region
    holding the most off-palette pixels, then of those the biggest group sharing one nearest
    entry: its mean colour and that entry (a mean over all of them can be a colour on none and
    name the wrong entry); 'none' when every pixel is on the palette."""
    if not sample:
        return 0.0, "none"
    stride = -(-len(sample) // OFF_SAMPLE)
    labs = [(p, lab(p)) for p in palette]
    near, per, off, seen = {}, {}, 0, 0
    for i in range(0, len(sample), stride):
        px = sample[i]
        seen += 1
        d, entry = near.get(px) or near.setdefault(px, nearest_hue_chroma(px, labs))
        if d > cutoff:
            off += 1
            groups = per.setdefault(region(*xy[i]), {})
            s = groups.setdefault(entry, [0, 0, 0, 0])
            s[0] += 1
            s[1] += px[0]
            s[2] += px[1]
            s[3] += px[2]
    if not off:
        return 0.0, "none"
    name, groups = max(per.items(), key=lambda kv: sum(s[0] for s in kv[1].values()))
    entry, s = max(groups.items(), key=lambda kv: kv[1][0])
    mean = tuple(int(round(c / s[0])) for c in s[1:])
    return off / seen, "%s (mean #%02x%02x%02x, nearest #%02x%02x%02x)" % ((name,) + mean + entry)


# --- masks and maps ---------------------------------------------------------------------------

def _median(values):
    s = sorted(values)
    return s[len(s) // 2]


def background(img):
    """The per-channel median of the border pixels."""
    border = [img.px(x, 0) for x in range(img.w)] + [img.px(x, img.h - 1) for x in range(img.w)]
    border += [img.px(0, y) for y in range(img.h)] + [img.px(img.w - 1, y) for y in range(img.h)]
    return tuple(_median([p[c] for p in border]) for c in range(3))


def is_foreground(px, bg, threshold, use_alpha):
    if use_alpha:
        return px[3] >= 128
    return max(abs(px[0] - bg[0]), abs(px[1] - bg[1]), abs(px[2] - bg[2])) > threshold


def grid_maps(img, n=GRID, threshold=THRESHOLD):
    """(n*n mean luminance, n*n foreground mask as bools, [(r, g, b)] of foreground pixels sampled
    to at most about 65k, [(x, y)] of each sampled pixel as frame fractions), the grid cells
    row-major from the top. A transparent pixel counts as mid-grey for luminance."""
    use_alpha = img.alpha and any(img.rgba[i] < 128 for i in range(3, len(img.rgba), 4))
    bg = background(img)
    lum = [0.0] * (n * n)
    fg = [0] * (n * n)
    count = [0] * (n * n)
    step = max(1, int(math.sqrt(img.w * img.h / 65536)))
    sample, xy = [], []
    grey = luminance(128, 128, 128)
    for y in range(img.h):
        cy = y * n // img.h
        for x in range(img.w):
            i = cy * n + x * n // img.w
            px = img.px(x, y)
            fore = is_foreground(px, bg, threshold, use_alpha)
            a = px[3] / 255.0
            lum[i] += luminance(px[0], px[1], px[2]) * a + grey * (1 - a)
            count[i] += 1
            if fore:
                fg[i] += 1
                if x % step == 0 and y % step == 0:
                    sample.append(px[:3])
                    xy.append(((x + 0.5) / img.w, (y + 0.5) / img.h))
    lum = [lum[i] / count[i] if count[i] else grey for i in range(n * n)]
    mask = [count[i] > 0 and fg[i] * 2 >= count[i] for i in range(n * n)]
    return lum, mask, sample, xy


def value_difference(lum_a, lum_b):
    return sum(abs(a - b) for a, b in zip(lum_a, lum_b)) / len(lum_a)


def iou(mask_a, mask_b):
    """Intersection over union of two masks; 1.0 when both are empty."""
    inter = sum(1 for a, b in zip(mask_a, mask_b) if a and b)
    union = sum(1 for a, b in zip(mask_a, mask_b) if a or b)
    return inter / union if union else 1.0


def cell_region(i, n):
    return region((i % n + 0.5) / n, (i // n + 0.5) / n)


def worst_region(values, n, mean=True):
    """The 3x3 region whose cells' `values` (n*n, row-major) have the highest mean (or sum), or
    'none' when every value is 0."""
    sums, counts = {}, {}
    for i, v in enumerate(values):
        name = cell_region(i, n)
        sums[name] = sums.get(name, 0) + v
        counts[name] = counts.get(name, 0) + 1
    if not any(sums.values()):
        return "none"
    return max(sums, key=lambda k: sums[k] / counts[k] if mean else sums[k])


def blobs(mask, n):
    """The 4-connected foreground blobs of an n*n mask, each a list of cell indices."""
    seen, out = set(), []
    for start in range(n * n):
        if not mask[start] or start in seen:
            continue
        seen.add(start)
        stack, cells = [start], []
        while stack:
            i = stack.pop()
            cells.append(i)
            x, y = i % n, i // n
            for j, ok in ((i - 1, x > 0), (i + 1, x < n - 1), (i - n, y > 0), (i + n, y < n - 1)):
                if ok and mask[j] and j not in seen:
                    seen.add(j)
                    stack.append(j)
        out.append(cells)
    return out


def direction(dx, dy, still):
    """The compass name (top, top-right ... top-left; y grows down) of the offset (dx, dy), or
    'centre' when it is shorter than `still`."""
    if math.hypot(dx, dy) < still:
        return "centre"
    names = ("right", "bottom-right", "bottom", "bottom-left", "left", "top-left", "top", "top-right")
    return names[int(round(math.degrees(math.atan2(dy, dx)) / 45)) % 8]


def _centroid(cells, n):
    return (sum((i % n + 0.5) / n for i in cells) / len(cells),
            sum((i // n + 0.5) / n for i in cells) / len(cells))


def frame_numbers(lum, mask, n=GRID):
    """({name: number}, {name: where}) of one image's grid: fg_bg_dl, value_range, edge_touch,
    components, fg_share and centroid_offset (the module docstring defines each)."""
    cells = n * n
    fg = [i for i in range(cells) if mask[i]]
    ls = [lstar(v) for v in lum]
    fg_l = sorted(ls[i] for i in fg)
    bg_l = [ls[i] for i in range(cells) if not mask[i]]
    nums, where = {}, {}
    nums["fg_bg_dl"] = abs(sum(fg_l) / len(fg_l) - sum(bg_l) / len(bg_l)) if fg_l and bg_l else 0.0
    nums["value_range"] = (fg_l[int(0.95 * (len(fg_l) - 1))] - fg_l[int(0.05 * (len(fg_l) - 1))]
                           if fg_l else 0.0)
    sides = {"top": range(n), "bottom": range(cells - n, cells),
             "left": range(0, cells, n), "right": range(n - 1, cells, n)}
    border = set().union(*sides.values())
    nums["edge_touch"] = sum(1 for i in border if mask[i]) / len(border)
    where["edge_touch"] = ", ".join(s for s, idx in sides.items() if any(mask[i] for i in idx)) or "none"
    big = sorted((b for b in blobs(mask, n) if len(b) * 100 >= cells), key=len, reverse=True)
    nums["components"] = len(big)
    where["components"] = ", ".join(region(*_centroid(b, n)) for b in big[1:]) or "none"
    nums["fg_share"] = len(fg) / cells
    where["fg_share"] = "foreground"
    if fg:
        cx, cy = _centroid(fg, n)
        nums["centroid_offset"] = math.hypot(cx - 0.5, cy - 0.5)
        where["centroid_offset"] = direction(cx - 0.5, cy - 0.5, 1 / n)
    else:
        nums["centroid_offset"] = math.hypot(0.5, 0.5)
        where["centroid_offset"] = "no foreground"
    return nums, where


# --- the rubric -------------------------------------------------------------------------------

def load_rubric(path=None):
    """The rubric (rubric.json beside this file unless `path`), checked; ScoreError when it is
    missing, not JSON, or lacks the cut-off or a well-formed band table for a banded number."""
    path = path or RUBRIC
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise ScoreError(f"cannot read the rubric {path}: {e.strerror or e}")
    except ValueError as e:
        raise ScoreError(f"the rubric {path} is not JSON: {e}")
    cutoff = data.get("off_palette_cutoff") if isinstance(data, dict) else None
    if not isinstance(cutoff, (int, float)) or cutoff <= 0:
        raise ScoreError(f"the rubric {path} has no positive off_palette_cutoff")
    bands = data.get("bands")
    if not isinstance(bands, dict):
        raise ScoreError(f"the rubric {path} has no bands table")
    for name in sorted(set(BANDED) | set(bands)):
        if not _good_spec(bands.get(name)):
            raise ScoreError(f"the rubric {path} has no well-formed band table for {name}")
    return data


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _good_spec(spec):
    """True when `spec` names an axis, a kind (a ceiling with its framing), which way is better,
    and four edges, each 4-to-1 edge no stricter than the one before."""
    if not isinstance(spec, dict) or spec.get("axis") not in AXES:
        return False
    if spec.get("kind") not in ("score", "ceiling") or (
            spec["kind"] == "ceiling" and not isinstance(spec.get("framing"), str)):
        return False
    edges, better = spec.get("edges"), spec.get("better")
    if not isinstance(edges, list) or len(edges) != 4:
        return False
    pairs = list(zip(edges, edges[1:]))
    if better == "within":
        return (all(isinstance(e, list) and len(e) == 2 and all(_num(v) for v in e) and e[0] <= e[1]
                    for e in edges)
                and all(b[0] <= a[0] and a[1] <= b[1] for a, b in pairs))
    if better not in ("lower", "higher") or not all(_num(e) for e in edges):
        return False
    return all(a <= b if better == "lower" else a >= b for a, b in pairs)


def band(value, spec):
    """0-4: the first of the spec's four edges (for 4, 3, 2, 1) that `value` meets."""
    for score_, edge in zip((4, 3, 2, 1), spec["edges"]):
        if spec["better"] == "lower":
            ok = value <= edge
        elif spec["better"] == "higher":
            ok = value >= edge
        else:
            ok = edge[0] <= value <= edge[1]
        if ok:
            return score_
    return 0


def framings(rubric):
    return sorted({s["framing"] for s in rubric["bands"].values() if s.get("kind") == "ceiling"})


def axes(nums, where, rubric, framing=None):
    """{axis: {band, ceiling, numbers, where}}: band is the lowest band of the axis's score
    numbers, else 'looked'; ceiling the lowest band of its ceiling numbers banded under `framing`,
    else None."""
    out = {a: {"band": "looked", "ceiling": None, "numbers": {}, "where": {}} for a in AXES}
    for name, axis in PRINTED.items():
        if name in nums:
            out[axis]["numbers"][name] = nums[name]
    for name, spec in rubric["bands"].items():
        if name not in nums or spec.get("axis") not in out:
            continue
        a = out[spec["axis"]]
        a["numbers"][name] = nums[name]
        if spec["kind"] == "score":
            b = band(nums[name], spec)
            a["band"] = b if a["band"] == "looked" else min(a["band"], b)
        elif framing is not None and spec.get("framing") == framing:
            b = band(nums[name], spec)
            a["ceiling"] = b if a["ceiling"] is None else min(a["ceiling"], b)
        else:
            continue
        if name in where:
            a["where"][name] = where[name]
    return out


def axes_text(ax):
    """One line: each axis's band, or 'looked', with its ceiling when it has one."""
    return "; ".join("%s %s%s" % (a, v["band"], "" if v["ceiling"] is None else " (ceiling %d)" % v["ceiling"])
                     for a, v in ax.items())


def difference_image(concept, render, limit=512):
    """(w, h, RGB bytes): |luminance difference| x2 as grey, at the render's size scaled to fit
    `limit`, each image sampled by nearest pixel."""
    scale = min(1.0, limit / max(render.w, render.h))
    w, h = max(1, int(render.w * scale)), max(1, int(render.h * scale))
    out = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            a = concept.px(x * concept.w // w, y * concept.h // h)
            b = render.px(x * render.w // w, y * render.h // h)
            d = abs(luminance(*a[:3]) - luminance(*b[:3]))
            v = min(255, int(d * 2 * 255 + 0.5))
            out[(y * w + x) * 3:(y * w + x) * 3 + 3] = bytes((v, v, v))
    return w, h, out


def _measure(img, palette, threshold, rubric):
    """(numbers, where, luminance grid, mask, dominant rows) of one image."""
    lum, mask, sample, xy = grid_maps(img, GRID, threshold)
    if not sample:      # no foreground found: score the whole image's colours
        step = max(1, int(math.sqrt(img.w * img.h / 65536)))
        pts = [(x, y) for y in range(0, img.h, step) for x in range(0, img.w, step)]
        sample = [img.px(x, y)[:3] for x, y in pts]
        xy = [((x + 0.5) / img.w, (y + 0.5) / img.h) for x, y in pts]
    de, rows = palette_distance(dominant_colours(sample, len(palette)), palette)
    labs = [(p, lab(p)) for p in palette]
    rows = [row + nearest_hue_chroma(row[0], labs) for row in rows]
    nums, where = frame_numbers(lum, mask)
    nums["palette_de"] = de
    nums["off_palette_share"], where["off_palette_share"] = off_palette(
        sample, xy, palette, rubric["off_palette_cutoff"])
    return nums, where, lum, mask, rows


def _dominant(row, cutoff):
    """One dominant colour as written: palette_de's full ΔE to its nearest entry, and the verdict
    of off_palette_share's own test (hue-chroma to the nearest entry by it, against the cut-off),
    so a near-black whose full ΔE passes the cut-off still reads as on the palette."""
    colour, share, d, entry, hc, hc_entry = row
    off = hc > cutoff
    return {"colour": "#%02x%02x%02x" % tuple(int(round(c)) for c in colour),
            "share": round(share, 4), "de": round(d, 2), "nearest": "#%02x%02x%02x" % entry,
            "hue_chroma": round(hc, 2), "verdict": "off" if off else "in",
            "test": "hue-chroma %.2f to #%02x%02x%02x %s cutoff %g" % (
                (hc,) + hc_entry + (">" if off else "<=", cutoff))}


def _result(nums, where, rubric, framing, threshold, rows):
    out = {k: round(v, 4) if isinstance(v, float) else v for k, v in nums.items()}
    out["palette_de"] = round(nums["palette_de"], 2)
    out.update(
        axes=axes(out, where, rubric, framing), framing=framing,
        off_palette_cutoff=rubric["off_palette_cutoff"], grid=GRID, threshold=threshold,
        dominant=[_dominant(row, rubric["off_palette_cutoff"]) for row in rows])
    return out


def _named(key, path, out):
    """{key: `path` relative to `out`, the score file's folder, with / separators, key_sha256:
    the file's hash}: the name stays good when the run folder is copied whole and deleted, and
    the hash proves which image it was."""
    try:
        name = os.path.relpath(os.path.abspath(path), out)
    except ValueError:      # another drive on Windows: no relative name
        name = os.path.abspath(path)
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    return {key: name.replace(os.sep, "/"), key + "_sha256": digest}


def score_alone(img, palette, threshold=THRESHOLD, rubric=None, framing=None):
    """One image's numbers, their axes and detail, as a dict (the --sheet form)."""
    rubric = rubric or load_rubric()
    nums, where, _, _, rows = _measure(img, palette, threshold, rubric)
    return _result(nums, where, rubric, framing, threshold, rows)


def score(concept, render, palette, threshold=THRESHOLD, rubric=None, framing=None):
    """The render's numbers, the pair's value_diff and silhouette_iou, their axes and detail."""
    rubric = rubric or load_rubric()
    lum_c, mask_c, _, _ = grid_maps(concept, GRID, threshold)
    nums, where, lum_r, mask_r, rows = _measure(render, palette, threshold, rubric)
    nums["value_diff"] = value_difference(lum_c, lum_r)
    where["value_diff"] = worst_region([abs(a - b) for a, b in zip(lum_c, lum_r)], GRID)
    nums["silhouette_iou"] = iou(mask_c, mask_r)
    where["silhouette_iou"] = worst_region([1 if a != b else 0 for a, b in zip(mask_c, mask_r)],
                                           GRID, mean=False)
    return _result(nums, where, rubric, framing, threshold, rows)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="art_score.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("images", nargs="+", help="CONCEPT RENDER, or with --sheet the images to score alone")
    ap.add_argument("--sheet", action="store_true", help="score each image alone onto one sheet")
    ap.add_argument("--palette", required=True, help="a style sheet file, or #RRGGBB,#RRGGBB,...")
    ap.add_argument("--out", required=True, help="the folder to write into, inside the worktree")
    ap.add_argument("--name", help="the stem of the files written (default: the render's name; "
                                   "required with --sheet)")
    ap.add_argument("--threshold", type=int, default=THRESHOLD,
                    help="foreground: a channel this far from the background (default 32)")
    ap.add_argument("--framing", help="the style sheet's framing, which bands the ceiling numbers "
                                      "(rubric.json names the framings it has bands for)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if args.sheet:
        return _sheet(args)
    out = os.path.abspath(args.out)
    try:
        if len(args.images) != 2:
            raise ScoreError("give CONCEPT and RENDER, or --sheet with the images to score alone")
        args.concept, args.render = args.images
        stem = args.name or os.path.splitext(os.path.basename(args.render))[0]
        diff_path = os.path.join(out, stem + "_diff.png")
        html_path = os.path.join(out, stem + "_compare.html")
        _check_stem(stem)
        why = blender_run.out_refusal(out) or compare_sheet.out_refusal(
            html_path, [("concept", args.concept), ("render", args.render)])
        if why:
            raise ScoreError(why)
        palette = load_palette(args.palette)
        rubric = _rubric_for(args.framing)
        concept, render = read_image(args.concept), read_image(args.render)
        result = score(concept, render, palette, args.threshold, rubric, args.framing)
    except ScoreError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    os.makedirs(out, exist_ok=True)
    w, h, rgb = difference_image(concept, render)
    with open(diff_path, "wb") as f:
        f.write(encode_png(w, h, rgb))
    result.update(_named("concept", args.concept, out), **_named("render", args.render, out))
    result["palette"] = ["#%02x%02x%02x" % p for p in palette]
    with open(os.path.join(out, stem + "_score.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    title = "%s: palette dE %.2f, value diff %.3f, silhouette IoU %.3f" % (
        stem, result["palette_de"], result["value_diff"], result["silhouette_iou"])
    tiles = compare_sheet.load([("concept", args.concept), ("render", args.render),
                                ("difference", diff_path)])
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(compare_sheet.render(tiles, 3, title))
    print("SCORE palette_de=%.2f value_diff=%.4f silhouette_iou=%.4f" % (
        result["palette_de"], result["value_diff"], result["silhouette_iou"]))
    print("AXES", axes_text(result["axes"]))
    print("SHEET", html_path)
    return 0


def _check_stem(stem):
    if not stem or ".." in stem or any(c in stem for c in "/\\:"):
        raise ScoreError(f"--name {stem!r} must be a plain file stem: no folder separator, "
                         "drive colon or '..', so every file stays in --out")


def _rubric_for(framing):
    rubric = load_rubric()
    if framing is not None and framing not in framings(rubric):
        raise ScoreError(f"--framing {framing!r}: the rubric has bands for "
                         f"{', '.join(framings(rubric)) or 'no framing'} only")
    return rubric


def _sheet(args):
    """The --sheet form: each image scored alone, one score file and one labelled sheet."""
    out = os.path.abspath(args.out)
    try:
        if not args.name:
            raise ScoreError("--sheet needs --name STEM: the stem of the score file and the sheet")
        _check_stem(args.name)
        html_path = os.path.join(out, args.name + "_sheet.html")
        items = [(os.path.splitext(os.path.basename(p))[0], p) for p in args.images]
        why = blender_run.out_refusal(out) or compare_sheet.out_refusal(html_path, items)
        if why:
            raise ScoreError(why)
        palette = load_palette(args.palette)
        rubric = _rubric_for(args.framing)
        results = []
        for label, path in items:
            r = score_alone(read_image(path), palette, args.threshold, rubric, args.framing)
            r.update(_named("image", path, out), label=label)
            results.append((r, path))
    except ScoreError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, args.name + "_score.json"), "w", encoding="utf-8") as f:
        json.dump({"palette": ["#%02x%02x%02x" % p for p in palette], "framing": args.framing,
                   "images": [r for r, _ in results]}, f, indent=2)
    tiles = compare_sheet.load([("%s: %s" % (r["label"], axes_text(r["axes"])), path)
                                for r, path in results])
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(compare_sheet.render(tiles, compare_sheet.default_cols(len(tiles)),
                                     "%s: each image scored alone" % args.name))
    for r, _ in results:
        print("SCORE %s off_palette_share=%.4f | %s" % (r["label"], r["off_palette_share"],
                                                       axes_text(r["axes"])))
    print("SHEET", html_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
