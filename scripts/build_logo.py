"""Build the Thaum logo files (orbit mark, red arc). Usage: python scripts/build_logo.py <SpaceGrotesk-Bold.woff> docs"""
import sys
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen

FONT, OUT = sys.argv[1], sys.argv[2]
RED, WHITE = "#E5121B", "#FFFFFF"
GRAD = ('<linearGradient id="thaum-silver" x1="24" y1="10" x2="24" y2="38" '
        'gradientUnits="userSpaceOnUse"><stop stop-color="#F4F4F5"/>'
        '<stop offset="1" stop-color="#8A8A94"/></linearGradient>')
TILE = ('<rect width="48" height="48" rx="13" fill="#0B0B0D"/>'
        '<rect x="0.5" y="0.5" width="47" height="47" rx="12.5" stroke="#FFFFFF" stroke-opacity="0.14"/>')
ARC = "M12.74 17.5 A13 13 0 0 1 35.26 17.5"

def mark(mono=False, small=False):
    silver = "url(#thaum-silver)"
    accent = "#F4F4F5" if mono else RED
    if small:  # favicon / 16-32 px cut: thicker, no helper dots
        return (f'<circle cx="24" cy="24" r="13" stroke="{silver}" stroke-width="3" stroke-opacity="0.4"/>'
                f'<path d="{ARC}" stroke="{accent}" stroke-width="3.5" stroke-linecap="round"/>'
                f'<circle cx="24" cy="24" r="5" fill="{WHITE}"/>'
                f'<circle cx="24" cy="11" r="4.4" fill="{accent}"/>')
    return (f'<circle cx="24" cy="24" r="13" stroke="{silver}" stroke-width="1.5" stroke-opacity="0.3"/>'
            f'<path d="{ARC}" stroke="{accent}" stroke-width="2" stroke-linecap="round"/>'
            f'<circle cx="17.5" cy="35.26" r="2.2" fill="{silver}"/>'
            f'<circle cx="24" cy="37" r="2.2" fill="{silver}"/>'
            f'<circle cx="30.5" cy="35.26" r="2.2" fill="{silver}"/>'
            f'<circle cx="24" cy="24" r="4" fill="{WHITE}"/>'
            f'<circle cx="24" cy="11" r="3.6" fill="{accent}"/>')

def svg(w, h, body, label):
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none" '
            f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{label}">'
            f'<defs>{GRAD}</defs>{body}</svg>\n')

def wordmark_path(text="THAUM", size=22, tracking=3, x0=64, baseline=32):
    """'THAUM' in Space Grotesk Bold as outlines, so it renders without the font."""
    f = TTFont(FONT)
    gs, cmap = f.getGlyphSet(), f.getBestCmap()
    scale = size / f["head"].unitsPerEm
    hmtx = f["hmtx"]
    x, parts = x0, []
    for ch in text:
        g = cmap[ord(ch)]
        pen = SVGPathPen(gs)
        gs[g].draw(TransformPen(pen, (scale, 0, 0, -scale, x, baseline)))
        parts.append(pen.getCommands())
        x += hmtx[g][0] * scale + tracking
    return " ".join(parts), x - tracking

files = {
    "logo.svg": svg(48, 48, TILE + mark(), "Thaum"),
    "logo-mono.svg": svg(48, 48, TILE + mark(mono=True), "Thaum"),
    "favicon.svg": svg(48, 48, TILE + mark(small=True), "Thaum"),
}
d, end = wordmark_path()
w = int(end + 4)
files["logo-wordmark.svg"] = svg(w, 48, TILE + mark() + f'<path d="{d}" fill="currentColor"/>', "Thaum")
files["logo-wordmark-on-dark.svg"] = svg(w, 48, TILE + mark() + f'<path d="{d}" fill="#F4F4F5"/>', "Thaum")
files["logo-wordmark-on-light.svg"] = svg(w, 48, TILE + mark() + f'<path d="{d}" fill="#0B0B0D"/>', "Thaum")
for name, body in files.items():
    open(f"{OUT}/{name}", "w").write(body)
print("wordmark width", w)
