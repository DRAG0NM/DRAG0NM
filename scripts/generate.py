#!/usr/bin/env python3
"""Generate the single merged hand-drawn profile SVG (light + dark).

Python 3.11, standard library only.
Env: GITHUB_TOKEN (required), PROFILE_USER (default DRAG0NM), INCLUDE_PRIVATE=1 (optional).
"""
import base64
import datetime as dt
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
from montage_path import MONTAGE_PATH  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
W = 840
LEFT, RIGHT = 40, 800

THEMES = {
    "light": dict(bg="#f6f5f2", ink="#171614", ink2="#43423f", ink3="#646360", ink4="#81807d",
                  accent="#c53443", fibre="#171614", fibre_op=0.028,
                  rain="#171614", rain_in_op=0.56, rain_w1_op=0.38, rain_w2_op=0.26, rain_w3_op=0.17),
    "dark": dict(bg="#0c0b08", ink="#d8d7d5", ink2="#9f9e9c", ink3="#727170", ink4="#81807e",
                 accent="#944a4b", fibre="#d8d7d5", fibre_op=0.03,
                 rain="#d8d7d5", rain_in_op=0.42, rain_w1_op=0.32, rain_w2_op=0.21, rain_w3_op=0.14),
}

SERIF = "'STIX','Noto Serif SC','Source Han Serif SC','Songti SC','SimSun',serif"
SERIF_I = "'STIX-Italic','STIX','Noto Serif SC','Source Han Serif SC','Songti SC','SimSun',serif"
FONT_REG = FONT_ITA = ""


def b64(name):
    return base64.b64encode((ASSETS / "fonts" / name).read_bytes()).decode()


# ---------------------------------------------------------------- rough helper
class Rough:
    """Tiny seeded rough.js-alike: wobbly, doubled, variable-width ink strokes."""

    def __init__(self, seed):
        self.r = random.Random(seed)

    def n(self, a):
        return self.r.uniform(-a, a)

    def _nodes(self, pts, wob, step=60):
        out = []
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            k = max(1, int(math.hypot(x2 - x1, y2 - y1) // step))
            for i in range(k):
                t = i / k
                out.append((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
        out.append(pts[-1])
        return [(x + self.n(wob), y + self.n(wob)) for x, y in out]

    def stroke(self, pts, color, w=1.4, op=1.0, wob=1.2, taper=False, passes=2):
        groups = []
        for p in range(passes):
            f, o = (1.0, op) if p == 0 else (0.55, op * 0.5)
            nodes = self._nodes(pts, wob if p == 0 else wob * 1.3)
            n = len(nodes) - 1
            cw = w * f
            segs = []
            for i in range(n):
                (x1, y1), (x2, y2) = nodes[i], nodes[i + 1]
                cw = min(max(cw + self.n(0.12 * w), 0.6 * w * f), 1.4 * w * f)
                width = cw
                if taper:
                    t = (i + 1) / n
                    if t > 1 - taper:
                        width *= max(0.45, 1 - 0.55 * (t - (1 - taper)) / taper)
                dx, dy = x2 - x1, y2 - y1
                ln = math.hypot(dx, dy) or 1
                off = self.n(wob * 0.6)
                cx, cy = (x1 + x2) / 2 - dy / ln * off, (y1 + y2) / 2 + dx / ln * off
                segs.append(f'<path d="M{x1:.1f} {y1:.1f}Q{cx:.1f} {cy:.1f} {x2:.1f} {y2:.1f}" '
                            f'stroke-width="{width:.2f}"/>')
            groups.append(f'<g fill="none" stroke="{color}" stroke-linecap="round" '
                          f'stroke-linejoin="round" opacity="{o:.2f}">{"".join(segs)}</g>')
        return "".join(groups)

    def line(self, x1, y1, x2, y2, color, **kw):
        return self.stroke([(x1, y1), (x2, y2)], color, **kw)

    def ellipse(self, cx, cy, rx, ry, color, **kw):
        a0 = self.r.uniform(0, math.tau)
        pts = []
        steps = 26
        for i in range(steps + 1):
            a = a0 + math.tau * 1.1 * i / steps
            k = 1 + self.n(0.05) + 0.03 * (i / steps)
            pts.append((cx + math.cos(a) * rx * k, cy + math.sin(a) * ry * k))
        return self.stroke(pts, color, **kw)

    def hatch_under(self, pts, base, color, gap=7, op=0.35):
        """45-degree hairlines between a curve and a baseline."""
        xs = [p[0] for p in pts]
        xmin, xmax = min(xs), max(xs)

        def cy(x):
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                if xa <= x <= xb:
                    return ya if xb == xa else ya + (yb - ya) * (x - xa) / (xb - xa)
            return base

        out = []
        x0 = xmin - (base - min(p[1] for p in pts))
        while x0 < xmax:
            t = max(0.0, xmin - x0)
            ts = t
            while x0 + t <= xmax and base - t >= cy(x0 + t) + 1 and t < base:
                t += 1
            if t - ts > 4:
                out.append(self.line(x0 + ts, base - ts, x0 + t, base - t, color,
                                     w=0.7, op=op, wob=0.5, passes=1))
            x0 += gap
        return "".join(out)


def _monotone_slopes(xs, ys):
    n = len(xs)
    d = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [d[0]] + [(d[i - 1] + d[i]) / 2 if d[i - 1] * d[i] > 0 else 0 for i in range(1, n - 1)] + [d[-1]]
    for i in range(n - 1):
        if d[i] == 0:
            m[i] = m[i + 1] = 0
        else:
            a, b = m[i] / d[i], m[i + 1] / d[i]
            r = math.hypot(a, b)
            if r > 3:
                m[i], m[i + 1] = 3 * a / r * d[i], 3 * b / r * d[i]
    return m


def smooth(pts, per=6):
    """Monotone cubic (Fritsch-Carlson) through pts, sampled densely; never overshoots."""
    n = len(pts)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    m = _monotone_slopes(xs, ys)
    out = []
    for i in range(n - 1):
        h = xs[i + 1] - xs[i]
        for j in range(per):
            t = j / per
            h00 = 2 * t ** 3 - 3 * t ** 2 + 1
            h10 = t ** 3 - 2 * t ** 2 + t
            h01 = -2 * t ** 3 + 3 * t ** 2
            h11 = t ** 3 - t ** 2
            out.append((xs[i] + t * h, h00 * ys[i] + h10 * h * m[i] + h01 * ys[i + 1] + h11 * h * m[i + 1]))
    out.append(pts[-1])
    return out


def smooth_bezier(pts):
    """Exact monotone cubic SVG path string: steady, fluid, zero overshoot."""
    n = len(pts)
    if n < 2:
        return ""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    m = _monotone_slopes(xs, ys)
    cmds = [f"M{xs[0]:.1f} {ys[0]:.1f}"]
    for i in range(n - 1):
        dx = xs[i + 1] - xs[i]
        c1x, c1y = xs[i] + dx / 3, ys[i] + m[i] * dx / 3
        c2x, c2y = xs[i + 1] - dx / 3, ys[i + 1] - m[i + 1] * dx / 3
        cmds.append(f"C{c1x:.1f} {c1y:.1f} {c2x:.1f} {c2y:.1f} {xs[i + 1]:.1f} {ys[i + 1]:.1f}")
    return "".join(cmds)


def seed_of(obj):
    return zlib.crc32(json.dumps(obj, sort_keys=True, default=str).encode())


def fmt_stars(n):
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


# ---------------------------------------------------------------- natural ink water-ripple animation
def _organic_ripple_arcs(seed, rx=28.0, ry=25.0, n_arcs=2):
    """Smooth, gently asymmetric open water-ripple arcs (sumi-e broken rings, zero jitter).

    Uses low-frequency 2nd/3rd harmonics so curves stay silky-smooth while escaping
    the rigid geometric look of plain <circle> bullseyes.
    """
    rng = random.Random(seed)
    a2 = rng.uniform(0.045, 0.085)
    p2 = rng.uniform(0, math.tau)
    a3 = rng.uniform(0.025, 0.05)
    p3 = rng.uniform(0, math.tau)
    a4 = rng.uniform(0.01, 0.024)
    p4 = rng.uniform(0, math.tau)
    dx = rng.uniform(-1.4, 1.4)
    dy = rng.uniform(-1.1, 1.1)

    def pt(theta):
        k = 1.0 + a2 * math.cos(2 * theta + p2) + a3 * math.cos(3 * theta + p3) + a4 * math.cos(4 * theta + p4)
        return (dx + math.cos(theta) * rx * k, dy + math.sin(theta) * ry * k)

    def arc_path(t_start, t_end, segs=12):
        pts = [pt(t_start + (t_end - t_start) * i / segs) for i in range(segs + 1)]
        # Catmull-Rom cubic conversion with clamped endpoints
        cmds = [f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"]
        n = len(pts)
        for i in range(n - 1):
            p0 = pts[max(0, i - 1)]
            p1 = pts[i]
            p2_ = pts[i + 1]
            p3_ = pts[min(n - 1, i + 2)]
            c1x, c1y = p1[0] + (p2_[0] - p0[0]) / 6, p1[1] + (p2_[1] - p0[1]) / 6
            c2x, c2y = p2_[0] - (p3_[0] - p1[0]) / 6, p2_[1] - (p3_[1] - p1[1]) / 6
            cmds.append(f"C{c1x:.1f} {c1y:.1f} {c2x:.1f} {c2y:.1f} {p2_[0]:.1f} {p2_[1]:.1f}")
        return "".join(cmds)

    # Split the loop into n_arcs graceful uneven sweeps separated by delicate breathing gaps
    start = rng.uniform(0, math.tau)
    paths = []
    if n_arcs == 2:
        g1 = rng.uniform(0.32, 0.58)
        g2 = rng.uniform(0.26, 0.52)
        s1 = rng.uniform(0.46, 0.58) * (math.tau - g1 - g2)
        s2 = math.tau - g1 - g2 - s1
        paths.append(arc_path(start, start + s1, segs=14))
        paths.append(arc_path(start + s1 + g1, start + s1 + g1 + s2, segs=12))
    else:
        cursor = start
        step = math.tau / n_arcs
        for _ in range(n_arcs):
            gap = rng.uniform(0.28, 0.54)
            span = max(0.55, step - gap + rng.uniform(-0.18, 0.18))
            paths.append(arc_path(cursor, cursor + span, segs=10))
            cursor += span + gap
    return "".join(paths)


def _organic_bead_path(seed, rx=6.2, ry=5.6):
    """Slightly irregular soft droplet silhouette for the incoming overhead drop."""
    rng = random.Random(seed)
    a2, p2 = rng.uniform(0.05, 0.09), rng.uniform(0, math.tau)
    a3, p3 = rng.uniform(0.03, 0.06), rng.uniform(0, math.tau)
    lobes = 10
    pts = []
    for i in range(lobes):
        th = math.tau * i / lobes
        k = 1.0 + a2 * math.cos(2 * th + p2) + a3 * math.cos(3 * th + p3)
        pts.append((math.cos(th) * rx * k, math.sin(th) * ry * k))
    cmds = []
    for i in range(lobes):
        p0, p1, p2_, p3_ = pts[(i - 1) % lobes], pts[i], pts[(i + 1) % lobes], pts[(i + 2) % lobes]
        c1x, c1y = p1[0] + (p2_[0] - p0[0]) / 6, p1[1] + (p2_[1] - p0[1]) / 6
        c2x, c2y = p2_[0] - (p3_[0] - p1[0]) / 6, p2_[1] - (p3_[1] - p1[1]) / 6
        if i == 0:
            cmds.append(f"M{p1[0]:.1f} {p1[1]:.1f}")
        cmds.append(f"C{c1x:.1f} {c1y:.1f} {c2x:.1f} {c2y:.1f} {p2_[0]:.1f} {p2_[1]:.1f}")
    cmds.append("Z")
    return "".join(cmds)


def _build_ink_css():
    """Generate C1-smooth linear-sampled keyframes: zero velocity jumps, zero mid-wave stall."""
    def frames(stops):
        return "".join(f"{pct:.1f}%{{opacity:{op:.3f};transform:{tf}}}" for pct, op, tf in stops)

    # 1) Incoming drop along Z-axis (camera -> surface), melts cleanly into the first ripple
    in_stops = []
    for k in range(13):
        u = k / 12
        pct = u * 11.4
        s = 2.45 * max(0.0, 1 - u / 0.85) ** 1.85 + 0.19
        if u < 0.72:
            op = math.sin((u / 0.72) * (math.pi / 2)) ** 1.5
        else:
            op = 0.5 * (1.0 + math.cos(math.pi * ((u - 0.72) / 0.28))) ** 1.15
        in_stops.append((pct, op, f"scale({s:.3f})"))
    in_stops.append((100.0, 0.0, "scale(0.190)"))

    # 2) Unbroken monotonic expanding water ripple with whisper-gentle rotational drift
    def ripple_stops(t0, t1, s0, s1, power=2.05, peak_u=0.08, rot0=0.0, rot1=0.0):
        stops = [(0.0, 0.0, f"scale({s0:.3f}) rotate({rot0:.1f}deg)")]
        if t0 > 0:
            stops.append((t0, 0.0, f"scale({s0:.3f}) rotate({rot0:.1f}deg)"))
        steps = 20
        for k in range(1, steps + 1):
            u = k / steps
            pct = t0 + (t1 - t0) * u
            e = 1.0 - (1.0 - u) ** power
            s = s0 + (s1 - s0) * e
            rot = rot0 + (rot1 - rot0) * e
            if u <= peak_u:
                op = math.sin((u / peak_u) * (math.pi / 2))
            else:
                v = (u - peak_u) / (1.0 - peak_u)
                op = 0.5 * (1.0 + math.cos(math.pi * v)) ** 1.25
            stops.append((pct, op, f"scale({s:.3f}) rotate({rot:.1f}deg)"))
        stops.append((100.0, 0.0, f"scale({s1:.3f}) rotate({rot1:.1f}deg)"))
        return stops

    w1_stops = ripple_stops(8.2, 53.0, 0.10, 1.44, power=2.0, peak_u=0.07, rot0=-4.0, rot1=5.0)
    w2_stops = ripple_stops(12.6, 59.0, 0.10, 1.12, power=2.12, peak_u=0.09, rot0=6.0, rot1=-3.0)
    w3_stops = ripple_stops(17.4, 63.0, 0.09, 0.78, power=2.25, peak_u=0.11, rot0=-8.0, rot1=2.0)

    return (
        ".r-in{animation:rainIn 10s linear infinite;opacity:0}"
        ".r-w1{animation:rainW1 10s linear infinite;opacity:0}"
        ".r-w2{animation:rainW2 10s linear infinite;opacity:0}"
        ".r-w3{animation:rainW3 10s linear infinite;opacity:0}"
        f"@keyframes rainIn{{{frames(in_stops)}}}"
        f"@keyframes rainW1{{{frames(w1_stops)}}}"
        f"@keyframes rainW2{{{frames(w2_stops)}}}"
        f"@keyframes rainW3{{{frames(w3_stops)}}}"
        "@media (prefers-reduced-motion:reduce){.ink-rain{display:none}}"
    )


INK_CSS = _build_ink_css()


def ink_drop_defs():
    return (
        '<filter id="ink-bead" x="-100%" y="-100%" width="300%" height="300%">'
        '<feGaussianBlur stdDeviation="0.85"/></filter>'
        '<filter id="ink-ripple" x="-30%" y="-30%" width="160%" height="160%">'
        '<feGaussianBlur stdDeviation="0.35"/></filter>'
    )


# (cx, cy, scale, duration_s, delay_s, rotation_deg, seed) — sparse overhead rain across 840x1076
RAIN_DROPS = [
    (524, 118, 1.05, 9.6, -0.6, -12, 41),    # header open sky
    (360, 152, 0.74, 11.4, -4.8, 26, 53),    # header lower-mid
    (808, 266, 0.86, 10.8, -2.4, -22, 67),   # right margin beside Works
    (32,  352, 0.80, 12.2, -7.8, 18, 71),    # left margin between Works & blog
    (412, 418, 0.92, 9.8, -3.5, 34, 83),     # open center above Upstream divider
    (814, 514, 0.76, 11.6, -1.9, -28, 97),   # calm right margin beside Upstream
    (184, 696, 1.00, 10.4, -6.2, 14, 109),   # open sky above Commits Jul–Sep curve
    (526, 796, 0.70, 12.8, -9.2, -16, 127),  # quiet gutter between Commits & Languages
    (266, 942, 0.96, 10.2, -2.9, 22, 139),   # open left sky above Stars curve
    (798, 998, 0.80, 11.8, -0.4, -24, 151),  # calm right margin above footer
    (112, 1030, 0.68, 13.2, -5.2, 38, 163),  # calm left margin near footer
]


def ink_rain_layer(th):
    col = th["rain"]
    parts = ['<g class="ink-rain">']
    for cx, cy, sc, dur, delay, rot, seed in RAIN_DROPS:
        anim = f"animation-duration:{dur:.1f}s;animation-delay:{delay:.1f}s"
        # Each ring has its own gentle harmonic shape, slight ellipticity, and natural arc breaks
        w1_d = _organic_ripple_arcs(seed, rx=29.0, ry=25.5, n_arcs=2)
        w2_d = _organic_ripple_arcs(seed + 19, rx=28.0, ry=26.2, n_arcs=3)
        w3_d = _organic_ripple_arcs(seed + 43, rx=27.5, ry=24.8, n_arcs=2)
        in_d = _organic_bead_path(seed + 7, rx=6.2, ry=5.6)
        parts.append(
            f'<g transform="translate({cx} {cy}) scale({sc:.2f}) rotate({rot})">'
            f'<g opacity="{th["rain_w1_op"]}"><path class="r-w1" style="{anim}" d="{w1_d}" fill="none" stroke="{col}" stroke-width="1.35" stroke-linecap="round" vector-effect="non-scaling-stroke" filter="url(#ink-ripple)"/></g>'
            f'<g opacity="{th["rain_w2_op"]}"><path class="r-w2" style="{anim}" d="{w2_d}" fill="none" stroke="{col}" stroke-width="1.0" stroke-linecap="round" vector-effect="non-scaling-stroke" filter="url(#ink-ripple)"/></g>'
            f'<g opacity="{th["rain_w3_op"]}"><path class="r-w3" style="{anim}" d="{w3_d}" fill="none" stroke="{col}" stroke-width="0.72" stroke-linecap="round" vector-effect="non-scaling-stroke" filter="url(#ink-ripple)"/></g>'
            f'<g opacity="{th["rain_in_op"]}"><path class="r-in" style="{anim}" d="{in_d}" fill="{col}" filter="url(#ink-bead)"/></g>'
            f'</g>'
        )
    parts.append('</g>')
    return "".join(parts)


# ---------------------------------------------------------------- svg document
def paper(th):
    r = random.Random(7)

    def dots(w, h, n):
        s = []
        for _ in range(n):
            s.append(f'<circle cx="{r.uniform(0, w):.1f}" cy="{r.uniform(0, h):.1f}" '
                     f'r="{r.uniform(0.5, 1.2):.2f}" opacity="{r.uniform(0.6, 1):.2f}"/>')
        for _ in range(max(2, n // 4)):
            x, y = r.uniform(0, w - 8), r.uniform(0, h - 8)
            s.append(f'<path d="M{x:.1f} {y:.1f}l{r.uniform(2, 7):.1f} {r.uniform(-3, 3):.1f}" '
                     f'stroke="{th["fibre"]}" stroke-width="0.5" stroke-opacity="{th["fibre_op"] * 1.3:.3f}"/>')
        return "".join(s)

    f = th["fibre"]
    return (
        f'<pattern id="f1" width="137" height="113" patternUnits="userSpaceOnUse">'
        f'<g fill="{f}" fill-opacity="{th["fibre_op"]}">{dots(137, 113, 16)}</g></pattern>'
        f'<pattern id="f2" width="211" height="179" patternUnits="userSpaceOnUse">'
        f'<g fill="{f}" fill-opacity="{th["fibre_op"]}">{dots(211, 179, 22)}</g></pattern>'
        f'<pattern id="hl" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(98)">'
        f'<path d="M0 0V7" stroke="{f}" stroke-opacity="0.012" stroke-width="1"/></pattern>'
    )


def document(w, h, th, label, body):
    font_css = (
        "@font-face{font-family:'STIX';font-style:normal;font-weight:400 700;"
        f"src:url(data:font/woff2;base64,{FONT_REG}) format('woff2')}}"
        "@font-face{font-family:'STIX-Italic';font-style:italic;font-weight:400 700;"
        f"src:url(data:font/woff2;base64,{FONT_ITA}) format('woff2')}}"
        f".s{{font-family:{SERIF}}}.i{{font-family:{SERIF_I};font-style:italic}}"
        ".c{font-variant:small-caps;letter-spacing:.06em}"
        + INK_CSS
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-label="{escape(label)}">'
        f'<title>{escape(label)}</title><style>{font_css}</style>'
        f'<defs>{paper(th)}{ink_drop_defs()}</defs>'
        f'<rect width="{w}" height="{h}" fill="{th["bg"]}"/>'
        f'<rect width="{w}" height="{h}" fill="url(#f1)"/><rect width="{w}" height="{h}" fill="url(#f2)"/>'
        f'<rect width="{w}" height="{h}" fill="url(#hl)"/>{body}</svg>\n'
    )


def text(x, y, s, th, color="ink3", size=14, cls="i", anchor="start", extra=""):
    fill = th.get(color, color)
    return (f'<text x="{x}" y="{y}" class="{cls}" font-size="{size}" fill="{fill}" '
            f'text-anchor="{anchor}" {extra}>{escape(s)}</text>')


def caption(th, s, x=LEFT, y=34):
    return text(x, y, s, th, "ink3", 13.5, "i c")


# ---------------------------------------------------------------- sections
def header_body(th):
    g = Rough(1)
    b = [
        text(LEFT, 78, "Drag0nM", th, "ink", 54, "i"),
        text(LEFT + 2, 112, "偶得津梁，诸公同好", th, "ink2", 16.5, "s", extra='letter-spacing="2"'),
        g.line(LEFT + 2, 134, LEFT + 46, 134, th["ink3"], w=1.2, op=0.8, wob=0.8),
        text(LEFT + 2, 162, "Sobremesa", th, "ink3", 16, "i", extra='letter-spacing="0.4"'),
        f'<path transform="rotate(-4 705 88) translate(612 104)" d="{MONTAGE_PATH}" fill="{th["accent"]}"/>',
    ]
    return "".join(b), 184


RECENT_REPOS = 4
BLOG = ("落纸之间", "notes and essays, drablog.pages.dev")


def short_desc(name, desc, limit=50):
    desc = (desc or "").strip()
    if " — " in desc and desc.split(" — ", 1)[0].lower().startswith(name.lower()):
        desc = desc.split(" — ", 1)[1]
    desc = desc.split(". ", 1)[0].rstrip(".")
    for article in ("A ", "An ", "The "):
        if desc.startswith(article):
            desc = desc[len(article):]
    if desc[1:2].islower():
        desc = desc[:1].lower() + desc[1:]
    if len(desc) > limit:
        head = desc[:limit]
        cut = head.rsplit(", ", 1)[0] if ", " in head else head.rsplit(" ", 1)[0] + "…"
        desc = cut.rstrip(",;:")
    return desc


def recent_works(repos, login):
    pub = [r for r in repos if not r["isPrivate"] and not r["isArchived"] and r["name"].lower() != login.lower()]
    pub.sort(key=lambda r: r["pushedAt"], reverse=True)
    return [(r["name"], short_desc(r["name"], r["description"])) for r in pub[:RECENT_REPOS]] + [BLOG]


def works_body(th, works):
    g = Rough(91)
    b = [
        g.line(LEFT + 2, 10, LEFT + 46, 10, th["ink4"], w=1.1, op=0.75, wob=0.8),
        caption(th, "Works · 近作", LEFT, 34),
    ]
    col_x = (LEFT, 438)
    row_y = (66, 122)
    for idx, (name, desc) in enumerate(works[:RECENT_REPOS]):
        cx = col_x[idx % 2]
        cy = row_y[idx // 2]
        if idx == 0:
            b.append(g.stroke([(24.5, cy - 5.5), (28.5, cy - 6.2), (31.5, cy - 5.4)], th["accent"],
                              w=5.2, op=0.95, wob=0.4, passes=1))
        else:
            b.append(g.stroke([(cx - 12, cy - 5.5), (cx - 9.5, cy - 6.0)], th["ink4"],
                              w=3.2, op=0.65, wob=0.3, passes=1))
        b.append(text(cx, cy, name, th, "ink", 15.5, "s"))
        b.append(text(cx, cy + 20, desc, th, "ink3", 12.5, "i"))

    blog_name, blog_desc = works[RECENT_REPOS]
    b.append(g.line(LEFT + 2, 162, RIGHT, 162, th["ink4"], w=0.6, op=0.22, wob=0.6, passes=1))
    b.append(f'<text x="{LEFT}" y="185">'
             f'<tspan class="s" font-size="14.5" fill="{th["ink"]}">{escape(blog_name)}</tspan>'
             f'<tspan class="s" font-size="13" fill="{th["ink4"]}" dx="10">—</tspan>'
             f'<tspan class="i" font-size="13" fill="{th["ink3"]}" dx="8">{escape(blog_desc)}</tspan>'
             f'</text>')
    return "".join(b), 202


def _repo_parts(nwo, max_chars=33):
    org, repo = nwo.split("/", 1)
    if len(nwo) <= max_chars:
        return f"{org}/", repo
    if len(repo) <= max_chars:
        return "", repo
    return "", repo[:max_chars - 1] + "…"


def upstream_body(th, up):
    g = Rough(seed_of(up) if up else 21)
    b = [
        g.line(LEFT + 2, 10, LEFT + 46, 10, th["ink4"], w=1.1, op=0.75, wob=0.8),
        caption(th, "Upstream · 开源", LEFT, 36),
    ]
    if not up:
        b.append(text(LEFT, 74, "No upstream pull requests yet.", th, "ink3", 14, "i"))
        return "".join(b), 110

    summary = f"{up['merged_prs']} merged · {up['open_prs']} open · {up['total_repos']} repos"
    b.append(text(RIGHT, 36, summary, th, "ink3", 13, "i", "end"))

    merged = sorted(up["merged_repos"], key=lambda r: (-r["stars"], -r["count"], r["name"]))
    opened = sorted(up["open_repos"], key=lambda r: (-r["stars"], -r["count"], r["name"]))

    b.append(g.line(412, 54, 412, 196, th["ink4"], w=0.8, op=0.35, wob=0.7, passes=1))

    def draw_col(x0, x1, heading, count_note, items, is_merged):
        dot_x = x0 + 4
        if is_merged:
            b.append(f'<circle cx="{dot_x}" cy="60" r="3.4" fill="{th["accent"]}"/>')
            b.append(text(x0 + 14, 64, heading, th, "accent", 12, "i c"))
        else:
            b.append(f'<circle cx="{dot_x}" cy="60" r="3.2" fill="none" stroke="{th["ink2"]}" stroke-width="1.3"/>')
            b.append(text(x0 + 14, 64, heading, th, "ink2", 12, "i c"))
        b.append(text(x1, 64, count_note, th, "ink4", 11.5, "i", "end"))

        row_y0, row_step = 88, 21
        for i, it in enumerate(items[:6]):
            y = row_y0 + i * row_step
            if is_merged:
                b.append(f'<circle cx="{dot_x}" cy="{y - 4}" r="2.7" fill="{th["accent"]}" opacity="0.92"/>')
            else:
                b.append(f'<circle cx="{dot_x}" cy="{y - 4}" r="2.6" fill="none" '
                         f'stroke="{th["ink2"]}" stroke-width="1.2" opacity="0.9"/>')
            org, repo = _repo_parts(it["name"], max_chars=33)
            suffix = f" ×{it['count']}" if it["count"] > 1 else ""
            b.append(f'<text x="{x0 + 14}" y="{y}">'
                     f'<tspan class="i" font-size="12.5" fill="{th["ink4"]}">{escape(org)}</tspan>'
                     f'<tspan class="s" font-size="13" fill="{th["ink"]}">{escape(repo)}</tspan>'
                     f'<tspan class="i" font-size="11.5" fill="{th["ink3"]}">{escape(suffix)}</tspan>'
                     f'</text>')
            star_col = "ink2" if it["stars"] >= 1000 else "ink4"
            b.append(text(x1, y, f"{fmt_stars(it['stars'])} ★", th, star_col, 11.5, "i", "end"))

    draw_col(LEFT, 392, "Merged · 已合入", f"{up['merged_prs']} PRs", merged, True)
    draw_col(434, RIGHT, "Open · 审查中", f"top 6 / {len(opened)}", opened, False)

    rest = [r["name"].split("/", 1)[1] for r in opened[6:]]
    if rest:
        shown_parts, used = [], 0
        for rname in rest:
            cost = len(rname) + (2 if shown_parts else 0)
            if shown_parts and used + cost > 82:
                break
            shown_parts.append(rname)
            used += cost
        more = len(rest) - len(shown_parts)
        tail = f", … (+{more} more)" if more > 0 else ""
        b.append(text(LEFT, 222, f"Also open in  {', '.join(shown_parts)}{tail}", th, "ink4", 12, "i"))
        return "".join(b), 240
    return "".join(b), 216


def commits_compact(th, weeks, total, x0=LEFT, x1=500):
    first = next((i for i, (_, c) in enumerate(weeks) if c > 0), 0)
    start = min(max(0, first - 4), len(weeks) - 16)
    trimmed = start > 0
    weeks = weeks[start:]
    if trimmed:
        total = sum(c for _, c in weeks)
    g = Rough(seed_of([[str(d), c] for d, c in weeks]))
    top, base = 76, 162
    vals = [c for _, c in weeks]
    mx = max(max(vals), 1)
    n = len(weeks)
    xs = [x0 + i * (x1 - x0) / (n - 1) for i in range(n)]
    ys = [base - math.sqrt(v / mx) * (base - top) for v in vals]
    pts = smooth(list(zip(xs, ys)))
    pk = list(zip(xs, ys))

    b = [caption(th, "Commits · 手记", x0, 34)]
    sub = f"{total:,} since {weeks[0][0].strftime('%b %Y')}" if trimmed else f"{total:,} in last year"
    b.append(text(x1, 34, sub, th, "ink3", 12, "i", "end"))
    b.append(g.hatch_under(pts, base, th["ink"], gap=7, op=0.28))
    b.append(g.line(x0 - 3, base + 3, x1 + 3, base + 3, th["ink4"], w=1.0, op=0.85, wob=0.9))
    b.append(g.stroke(pts, th["ink"], w=1.8, op=0.92, wob=0.8))

    last_i = -10
    for i, (d, _) in enumerate(weeks):
        prev = weeks[i - 1][0].month if i else None
        if (i == 0 and d.day <= 7) or (i and d.month != prev):
            if i - last_i >= 5:
                b.append(text(round(xs[i], 1), base + 21, d.strftime("%b"), th, "ink3", 11.5, "i", "middle"))
                last_i = i
    if max(vals) > 0:
        pi = vals.index(max(vals))
        px, py = pk[pi]
        b.append(g.ellipse(px, py, 8.5, 7.5, th["accent"], w=1.6, op=0.95, wob=0.5))
        dirn = 1 if px <= x0 + (x1 - x0) * 0.65 else -1
        b.append(g.line(px + dirn * 8, py - 6, px + dirn * 22, py - 14, th["accent"], w=1.1, op=0.9, wob=0.5))
        b.append(text(round(px + dirn * 26, 1), round(py - 14, 1), f"peak · {max(vals)}", th, "accent", 12,
                      "i", "start" if dirn > 0 else "end"))
    return "".join(b)


def languages_compact(th, langs, x0=548, x1=RIGHT):
    top = langs[:6]
    g = Rough(seed_of(top))
    b = [caption(th, "Languages · 语言", x0, 34)]
    if not top:
        b.append(text(x0, 74, "No code yet.", th, "ink3", 13.5))
        return "".join(b)
    total = sum(v for _, v in langs)
    shares = [v / total for _, v in top]
    mx = max(shares)
    bar_x0, max_len, rowh = x0 + 78, 122, 24
    ops = [1.0, 0.85, 0.72, 0.58, 0.48, 0.40]
    for i, ((name, _), s) in enumerate(zip(top, shares)):
        y = 64 + i * rowh
        col = th["accent"] if i == 0 else th["ink"]
        ln = max(14, max_len * s / mx)
        k = max(3, int(ln / 8))
        pts = [(bar_x0 + ln * j / k, y - 4 + g.n(0.7)) for j in range(k + 1)]
        disp = name if len(name) <= 10 else name[:9] + "…"
        b.append(text(x0, y, disp, th, "ink", 13, "s"))
        b.append(g.stroke(pts, col, w=6.8, op=ops[i], wob=0.6, taper=min(0.45, 9 / ln)))
        b.append(text(x1, y, f"{s * 100:.1f}%", th, "ink3", 12, "i", "end"))
    return "".join(b)


def community_ribbon(th, c):
    dash = "—"
    c = c or {}
    pr_m, pr_t = c.get("merged"), c.get("prs")
    pairs = [
        (f"{c['commits']:,}" if "commits" in c else dash, "commits"),
        (f"{pr_m}/{pr_t}" if pr_m is not None else dash, "PRs"),
        (str(c["issues"]) if "issues" in c else dash, "issues"),
        (str(c["reviews"]) if "reviews" in c else dash, "reviews"),
        (str(c["discussions"]) if "discussions" in c else dash, "discussions"),
        (str(c["answers"]) if "answers" in c else dash, "answers"),
        (str(c["comments"]) if "comments" in c else dash, "comments"),
    ]
    spans = []
    for i, (num, lab) in enumerate(pairs):
        if i:
            spans.append(f'<tspan class="i" font-size="12" fill="{th["ink4"]}" dx="12">·</tspan>')
            dx = "12"
        else:
            dx = "0"
        spans.append(f'<tspan class="s" font-size="14.5" fill="{th["ink"]}" dx="{dx}">{escape(num)}</tspan>')
        spans.append(f'<tspan class="i" font-size="12" fill="{th["ink3"]}" dx="4">{escape(lab)}</tspan>')
    return f'<text x="{LEFT}" y="22">{"".join(spans)}</text>'


def stars_compact(th, series, now):
    g = Rough(seed_of([[n, str(c), [str(s) for s in ss]] for n, c, ss in series]))
    b = [caption(th, "Stars · 星迹", LEFT, 30)]
    if not series:
        b.append(text(LEFT, 68, "No stars yet — 暂无星迹。", th, "ink3", 14, "i"))
        return "".join(b), 100
    series = series[:6]
    t0 = min(c for _, c, _ in series)
    end = dt.datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=dt.timezone.utc)
    px0, px1, top, base = LEFT + 6, 586, 52, 126
    cmax = max(len(s) for _, _, s in series)
    span = (end - t0).total_seconds() or 1

    def X(t):
        return px0 + (px1 - px0) * (t - t0).total_seconds() / span

    def Y(c):
        return base - c / cmax * (base - top)

    def curve_knots(created, ss):
        cx = X(created)
        raw = [(X(t), i + 1) for i, t in enumerate(ss)]
        first_x = raw[0][0]
        knots = [(cx, 0.0)]
        if first_x - cx > 18:
            knots.append((first_x - 10.0, 0.0))
        min_dx = 10.0
        for x, cnt in raw:
            if x - knots[-1][0] < min_dx:
                if len(knots) > 1 and knots[-1][1] > 0:
                    knots[-1] = (knots[-1][0], float(cnt))
                else:
                    knots.append((min(px1 - 2.0, knots[-1][0] + min_dx), float(cnt)))
            else:
                knots.append((min(px1 - 1.5, x), float(cnt)))
        if px1 - knots[-1][0] < 3.0:
            knots[-1] = (px1, float(len(ss)))
        else:
            knots.append((px1, float(len(ss))))
        clean = [knots[0]]
        for x, y in knots[1:]:
            if x > clean[-1][0] + 0.5:
                clean.append((x, y))
            else:
                clean[-1] = (clean[-1][0], max(clean[-1][1], y))
        return [(x, Y(y)) for x, y in clean]

    b.append(g.line(LEFT - 4, base + 3, px1 + 6, base + 3, th["ink4"], w=0.95, op=0.8, wob=0.35, passes=1))

    shades = [th["accent"], th["ink"], th["ink2"], th["ink3"], th["ink4"], th["ink3"]]
    curves = []
    for k, (name, created, ss) in enumerate(series):
        knots = curve_knots(created, ss)
        dense = smooth(knots, per=8) if len(knots) >= 2 else knots
        d_path = smooth_bezier(knots)
        curves.append((k, name, ss, knots, dense, d_path, shades[k]))

    if curves:
        b.append(g.hatch_under(curves[0][4], base, th["accent"], gap=8, op=0.14))

    for k, name, ss, knots, dense, d_path, col in reversed(curves):
        w = 2.0 if k == 0 else (1.45 if k == 1 else 1.2)
        op = 0.94 if k == 0 else (0.76 if k == 1 else 0.58)
        b.append(f'<path d="{d_path}" transform="translate(0.5 0.6)" fill="none" stroke="{col}" '
                 f'stroke-width="{w * 0.65:.2f}" stroke-linecap="round" opacity="{op * 0.16:.2f}"/>')
        b.append(f'<path d="{d_path}" fill="none" stroke="{col}" stroke-width="{w:.2f}" '
                 f'stroke-linecap="round" stroke-linejoin="round" opacity="{op:.2f}"/>')
        last_dx = -999.0
        for x, y in knots[1:-1]:
            if y >= base - 1.0 or x - last_dx < 26.0:
                continue
            r = 2.0 if k == 0 else 1.5
            b.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{col}" opacity="{0.9 if k == 0 else 0.65:.2f}"/>')
            last_dx = x
        ey = Y(len(ss))
        b.append(f'<circle cx="{px1:.1f}" cy="{ey:.1f}" r="{2.8 if k == 0 else 2.1:.1f}" fill="{col}" opacity="0.95"/>')

    labels = []
    for k, name, ss, knots, dense, d_path, col in curves:
        ey = Y(len(ss))
        nm = name if len(name) <= 24 else name[:23] + "…"
        labels.append([ey, ey, f"{nm} · {len(ss)}", col, k == 0])

    labels.sort(key=lambda a: a[1])
    min_gap = 15.5
    for i in range(1, len(labels)):
        if labels[i][1] - labels[i - 1][1] < min_gap:
            labels[i][1] = labels[i - 1][1] + min_gap
    if labels and labels[-1][1] > 134:
        shift = labels[-1][1] - 134
        for lab in labels:
            lab[1] -= shift

    for ey, ly, s, col, is_top in labels:
        lx0, lx1 = px1 + 5, px1 + 17
        mx = (lx0 + lx1) / 2
        b.append(f'<path d="M{lx0:.1f} {ey:.1f}C{mx:.1f} {ey:.1f} {mx:.1f} {ly:.1f} {lx1:.1f} {ly:.1f}" '
                 f'fill="none" stroke="{col}" stroke-width="0.8" stroke-linecap="round" '
                 f'opacity="{0.42 if is_top else 0.28:.2f}"/>')
        b.append(text(px1 + 22, round(ly + 3.5, 1), s, th, col, 12.5, "i"))

    ticks = [(px0, t0, "start"), (px1, end - dt.timedelta(days=1), "end")]
    for yr in range(t0.year + 1, end.year + 1):
        t = dt.datetime(yr, 1, 1, tzinfo=dt.timezone.utc)
        if t < end and 70 < X(t) - px0 and px1 - X(t) > 70:
            ticks.append((X(t), t, "middle"))
    for x, t, anchor in ticks:
        lab = t.strftime("%b %Y") if anchor != "middle" else str(t.year)
        b.append(text(round(x, 1), base + 21, lab, th, "ink3", 11.5, "i", anchor))
    return "".join(b), 160


def stats_body(th, langs, weeks, total, comm, series, now):
    g = Rough(5)
    out = [g.line(LEFT + 2, 10, LEFT + 46, 10, th["ink4"], w=1.1, op=0.75, wob=0.8)]
    out.append(commits_compact(th, weeks, total))
    out.append(g.line(524, 24, 524, 186, th["ink4"], w=0.8, op=0.35, wob=0.7, passes=1))
    out.append(languages_compact(th, langs))
    y = 200

    out.append(g.line(LEFT + 2, y, RIGHT, y, th["ink4"], w=0.6, op=0.22, wob=0.5, passes=1))
    out.append(f'<g transform="translate(0,{y + 4})">{community_ribbon(th, comm)}</g>')
    y += 40

    out.append(g.line(LEFT + 2, y, LEFT + 46, y, th["ink4"], w=1.1, op=0.75, wob=0.8))
    sb, sh = stars_compact(th, series, now)
    out.append(f'<g transform="translate(0,{y + 2})">{sb}</g>')
    y += sh + 12

    gf = Rough(3)
    out.append(f'<g transform="translate(0,{y})">'
               f'{gf.line(LEFT + 2, 18, LEFT + 46, 18, th["ink4"], w=1.1, op=0.75, wob=0.8)}'
               f'{text(RIGHT, 22, "© 2026 Drag0nM · Built with ink and GitHub Actions", th, "ink4", 12, "i", "end")}'
               f'</g>')
    y += 38
    return "".join(out), y


PROFILE_LABEL = ("Drag0nM — 偶得津梁，诸公同好 · Sobremesa; recent works, upstream open-source PRs, "
                 "weekly contributions, languages, community counts, and star history")


def build_profile_svg(th, works, up, langs, weeks, total, comm, series, now):
    sections = [
        header_body(th),
        works_body(th, works),
        upstream_body(th, up),
        stats_body(th, langs, weeks, total, comm, series, now),
    ]
    out, y = [ink_rain_layer(th)], 0
    for body, h in sections:
        out.append(f'<g transform="translate(0,{y})">{body}</g>')
        y += h
    return document(W, y, th, PROFILE_LABEL, "".join(out))


def readme_html():
    return (
        "<picture>\n"
        '  <source media="(prefers-color-scheme: dark)" srcset="assets/profile-dark.svg">\n'
        f'  <img src="assets/profile-light.svg" alt="{escape(PROFILE_LABEL)}" width="{W}">\n'
        "</picture>\n"
    )


# ---------------------------------------------------------------- data
def _gql_once(query, variables, token):
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(
        "https://api.github.com/graphql", data=body,
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-generator"})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    if d.get("errors"):
        raise RuntimeError(json.dumps(d["errors"])[:500])
    return d["data"]


def gql_raise(query, variables, token):
    last = None
    for attempt in range(3):
        try:
            return _gql_once(query, variables, token)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise
            last = e
        except RuntimeError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2 * (attempt + 1))
    raise last


def gql(query, variables, token):
    try:
        return gql_raise(query, variables, token)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"GraphQL failed: {e}")


Q_MAIN = """query($login:String!){ user(login:$login){ createdAt
 contributionsCollection{ contributionCalendar{ totalContributions weeks{ contributionDays{ date contributionCount }}}}
 repositories(ownerAffiliations: OWNER, isFork: false, first: 100){ nodes{ name isPrivate isArchived createdAt pushedAt stargazerCount description url
  languages(first: 10, orderBy:{field: SIZE, direction: DESC}){ edges{ size node{ name }}}}}}}"""

Q_UPSTREAM = """query($q:String!,$after:String){
  search(query:$q, type:ISSUE, first:100, after:$after){
    issueCount
    pageInfo{ hasNextPage endCursor }
    nodes{
      ... on PullRequest{
        merged
        state
        repository{ nameWithOwner stargazerCount isPrivate }
      }
    }
  }
}"""


def summarize_upstream(search_data):
    merged_map, open_map = {}, {}
    merged_prs = open_prs = 0
    all_repos = set()
    for n in search_data.get("nodes") or []:
        r = n.get("repository")
        if not r or r.get("isPrivate"):
            continue
        name = r["nameWithOwner"]
        stars = r["stargazerCount"]
        if n.get("merged"):
            merged_prs += 1
            all_repos.add(name)
            rec = merged_map.setdefault(name, {"name": name, "stars": stars, "count": 0})
            rec["count"] += 1
        elif n.get("state") == "OPEN":
            open_prs += 1
            all_repos.add(name)
            rec = open_map.setdefault(name, {"name": name, "stars": stars, "count": 0})
            rec["count"] += 1
    return {
        "merged_prs": merged_prs,
        "open_prs": open_prs,
        "total_repos": len(all_repos),
        "merged_repos": sorted(merged_map.values(), key=lambda x: (-x["stars"], -x["count"], x["name"])),
        "open_repos": sorted(open_map.values(), key=lambda x: (-x["stars"], -x["count"], x["name"])),
    }


def fetch_upstream(login, token):
    try:
        q = f"type:pr author:{login} -user:{login} is:public"
        nodes, after = [], None
        while True:
            page = gql_raise(Q_UPSTREAM, {"q": q, "after": after}, token)["search"]
            nodes.extend(page.get("nodes") or [])
            pi = page.get("pageInfo") or {}
            if not pi.get("hasNextPage"):
                break
            after = pi.get("endCursor")
        return summarize_upstream({"nodes": nodes})
    except Exception as e:  # noqa: BLE001
        print(f"warning: upstream query failed ({type(e).__name__}: {str(e)[:200]})", file=sys.stderr)
        return None


def parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


Q_STARS = """query($o:String!,$n:String!,$after:String){ repository(owner:$o,name:$n){
 stargazers(first:100, after:$after, orderBy:{field:STARRED_AT, direction:ASC}){
  pageInfo{ hasNextPage endCursor } edges{ starredAt }}}}"""


def _fail(method, name, e):
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            body = ""
        msg = f"HTTP {e.code} {body[:300]}"
    else:
        msg = str(e)[:300]
    print(f"stargazers[{name}] {method}: {msg}", file=sys.stderr)


def _stars_graphql(login, name, token):
    times, after = [], None
    while True:
        d = gql_raise(Q_STARS, {"o": login, "n": name, "after": after}, token)
        sg = d["repository"]["stargazers"]
        times += [parse(e["starredAt"]) for e in sg["edges"]]
        if not sg["pageInfo"]["hasNextPage"]:
            return times
        after = sg["pageInfo"]["endCursor"]


def _stars_rest(login, name, token):
    times, page = [], 1
    while True:
        url = f"https://api.github.com/repos/{login}/{name}/stargazers?per_page=100&page={page}"
        hdr = {"Accept": "application/vnd.github.star+json",
               "User-Agent": "profile-generator",
               "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            hdr["Authorization"] = f"Bearer {token}"
        items, last = None, None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=60) as r:
                    items = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 404):
                    raise
                last = e
            except Exception as e:  # noqa: BLE001
                last = e
            time.sleep(2 * (attempt + 1))
        if items is None:
            raise last
        times += [parse(i["starred_at"]) for i in items]
        if len(items) < 100:
            return times
        page += 1


def fetch_star_times(login, name, token):
    methods = []
    if token:
        methods.append(("graphql", lambda: _stars_graphql(login, name, token)))
        methods.append(("rest+token", lambda: _stars_rest(login, name, token)))
    methods.append(("rest-anon", lambda: _stars_rest(login, name, None)))
    for method, fn in methods:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            _fail(method, name, e)
    return []


Q_COMMUNITY = """query($login:String!){ user(login:$login){
 contributionsCollection{ totalCommitContributions totalPullRequestReviewContributions }
 pullRequests{ totalCount } merged: pullRequests(states: MERGED){ totalCount }
 issues{ totalCount } issueComments{ totalCount }
 repositoryDiscussions{ totalCount } repositoryDiscussionComments{ totalCount }
 answers: repositoryDiscussionComments(onlyAnswers: true){ totalCount }
 repositoriesContributedTo(first: 6, contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, PULL_REQUEST_REVIEW],
  includeUserRepositories: false){ totalCount nodes{ nameWithOwner isPrivate }}}}"""


def fetch_community(login, token):
    try:
        u = gql_raise(Q_COMMUNITY, {"login": login}, token)["user"]
        cc = u["contributionsCollection"]
        return {
            "commits": cc["totalCommitContributions"],
            "prs": u["pullRequests"]["totalCount"], "merged": u["merged"]["totalCount"],
            "issues": u["issues"]["totalCount"],
            "reviews": cc["totalPullRequestReviewContributions"],
            "discussions": u["repositoryDiscussions"]["totalCount"],
            "answers": u["answers"]["totalCount"],
            "comments": u["issueComments"]["totalCount"],
            "discussion_comments": u["repositoryDiscussionComments"]["totalCount"],
            "repos": [n["nameWithOwner"] for n in u["repositoriesContributedTo"]["nodes"]
                      if not n["isPrivate"]][:4],
        }
    except Exception as e:  # noqa: BLE001
        print(f"warning: community query failed ({type(e).__name__}: {str(e)[:200]})", file=sys.stderr)
        return None


def write_if_changed(path, content):
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


DATA = ASSETS / "data"


def write_json(name, obj):
    DATA.mkdir(exist_ok=True)
    write_if_changed(DATA / name, json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n")


def read_json(name):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def render_all(user, comm, series, up, private=False, now=None, out_dir=None, login="DRAG0NM"):
    global FONT_REG, FONT_ITA
    FONT_REG, FONT_ITA = b64("STIX-VF.woff2"), b64("STIX-Italic-VF.woff2")
    now = now or dt.datetime.now(dt.timezone.utc)
    target = Path(out_dir) if out_dir else ASSETS
    target.mkdir(parents=True, exist_ok=True)

    repos = [r for r in user["repositories"]["nodes"] if private or not r["isPrivate"]]
    lang = {}
    for r in repos:
        for e in r["languages"]["edges"]:
            lang[e["node"]["name"]] = lang.get(e["node"]["name"], 0) + e["size"]
    langs = sorted(lang.items(), key=lambda kv: (-kv[1], kv[0]))

    works = recent_works(user["repositories"]["nodes"], login)
    cal = user["contributionsCollection"]["contributionCalendar"]
    weeks = []
    for w in cal["weeks"]:
        days = w["contributionDays"]
        if days:
            weeks.append((dt.date.fromisoformat(days[0]["date"]), sum(d["contributionCount"] for d in days)))
    weeks = weeks[-52:]

    changed = []
    for mode, th in THEMES.items():
        svg = build_profile_svg(th, works, up, langs, weeks, cal["totalContributions"], comm, series, now)
        fname = f"profile-{mode}.svg"
        if write_if_changed(target / fname, svg):
            changed.append(fname)
    return changed


def main():
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("GITHUB_TOKEN is required")
    login = os.environ.get("PROFILE_USER", "DRAG0NM")
    private = os.environ.get("INCLUDE_PRIVATE") == "1"

    user = gql(Q_MAIN, {"login": login}, token)["user"]
    repos = [r for r in user["repositories"]["nodes"] if private or not r["isPrivate"]]

    series, stars_failed = [], False
    for r in repos:
        if r["isPrivate"] or r["stargazerCount"] < 1:
            continue
        times = fetch_star_times(login, r["name"], token)
        if not times:
            stars_failed = True
        if times:
            series.append((r["name"], parse(r["createdAt"]), sorted(times)))
    series.sort(key=lambda s: (-len(s[2]), s[0]))

    if stars_failed:
        cached = read_json("stars.json")
        if cached is not None:
            print("warning: star fetch failed; using assets/data/stars.json", file=sys.stderr)
            series = [(c["name"], parse(c["createdAt"]), [parse(t) for t in c["starredAt"]]) for c in cached]
    else:
        write_json("stars.json", [{"name": n, "createdAt": c.isoformat(),
                                   "starredAt": [t.isoformat() for t in ss]} for n, c, ss in series])

    comm = fetch_community(login, token)
    if comm is None:
        comm = read_json("community.json")
        if comm is not None:
            print("warning: community query failed; using assets/data/community.json", file=sys.stderr)
    else:
        write_json("community.json", comm)

    up = fetch_upstream(login, token)
    if up is None:
        up = read_json("upstream.json")
        if up is not None:
            print("warning: upstream query failed; using assets/data/upstream.json", file=sys.stderr)
    else:
        write_json("upstream.json", up)

    changed = render_all(user, comm, series, up, private=private, login=login)
    if write_if_changed(ROOT / "README.md", readme_html()):
        changed.append("README.md")
    print("updated:", ", ".join(changed) if changed else "nothing changed")


if __name__ == "__main__":
    main()
