"""
render_pages.py — Step 3 of the roadbook pipeline.

Renders the A4 roadbook pages TWICE per page with an identical layout:
  - "raster" pass: a low-res preview of the basemap image only (see note
    below — this is NOT what ends up in the final PDF's resolution).
  - "vector" pass: everything else (grid, gradient-colored track + dark
    casing, start/end markers, waypoint labels, scale bar, north arrow,
    colorbar, header, footer, elevation profile) on a transparent background.

The two passes are merged into one layered PDF by merge_layers.py. Keeping
them as two separate matplotlib renders (rather than one figure split into
"raster objects" vs "vector objects" after the fact) is what makes the two
PDF layers align pixel-for-pixel and keeps all text/lines as real, editable
vector objects in the final file.

Resolution note: the basemap image is NOT embedded via matplotlib's
raster_pdf output — savefig would rasterize it at the figure's dpi (a few
hundred px across at most), throwing away most of the detail actually
present in the fetched page{N}_raw.jpg mosaics. Instead, this script writes
each page's exact map-panel rectangle (post aspect-fix, as a fraction of
the page) to <basemap_dir>/map_rects.json, and merge_layers.py inserts the
raw JPG directly into the merged PDF at that rectangle, at full native
resolution. raster_pdf is kept only as a quick low-res preview.

Usage:
    python -m roadbook.render_pages work/tor450_t1_..._data.pkl work/tor450_t1_..._basemaps
"""
import argparse
import json
import math
import pickle
import re
import textwrap
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.font_manager as font_manager
import matplotlib.gridspec as gridspec
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import LineCollection
from matplotlib.patches import FancyBboxPatch, Polygon
from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap, ListedColormap, Normalize
from matplotlib.text import Text
from matplotlib.transforms import Bbox
from mpl_toolkits.axes_grid1.inset_locator import inset_axes
from PIL import Image

from roadbook.layout import (GRID, HEIGHT_RATIOS, PAGE_SIZE_IN, TABLE_FONT_PT, TABLE_HEAD_IN,
                             TABLE_ROW_IN, map_panel_rect, panel_bounds, table_rows_per_page)

from roadbook import i18n, logos
from roadbook.i18n import num as fnum, t as tt
from roadbook.config import WORK_DIR
from roadbook.parse_gpx import cumulative_gain_loss

# ---- print identity (header, footer, tables, profile text) --------------
# TORX eXperience palette; map-internal colours are unchanged.
INK = "#0b1226"        # text, rules, table header
BLUE = "#0054ff"       # accents: page badge, rule, table band
MUTED = "#5c616b"      # secondary text
HAIRLINE = "#d3dcee"   # table row rules, stat separators
ZEBRA = "#f0f4fb"      # alternate table rows
GROUP_RULE = "#b9c4da"  # vertical separators between table column groups

# Rajdhani (SIL OFL, roadbook/fonts/) for titles and figures; falls back to
# the default font when the files are missing.
for _f in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
    font_manager.fontManager.addfont(str(_f))
DISPLAY_FONT = ["Rajdhani", "DejaVu Sans"]

# ---- styling knobs -----------------------------------------------------
GRADIENT_SMOOTH_WINDOW = 11          # points, rolling average before computing % grade
GRADIENT_VMAX_CLIP = (15, 35)        # % grade range clipped for the color scale
# Direct blue -> purple -> red interpolation (no white midpoint, unlike
# RdBu_r/coolwarm) so flat/near-zero grade doesn't visually fade out
# against the white page.
GRADIENT_COLORS = [(0, 0, 1), (0.5, 0, 0.5), (1, 0, 0)]   # blue -> purple -> red
CMAP = LinearSegmentedColormap.from_list("blue_purple_red_grade", GRADIENT_COLORS)
# page geometry (HEIGHT_RATIOS, PAGE_SIZE_IN, GRID) lives in layout.py

# Legibility backing for text drawn over the busy basemap/track. Earlier
# versions used matplotlib path_effects.withStroke() (a white halo) for
# this, but that forces the PDF backend to convert the text into vector
# outline paths instead of real Tj text — invisible on screen, but it means
# the labels are no longer selectable/editable text in Illustrator/Acrobat,
# which breaks the "editable PDF" requirement this whole pipeline exists
# for. A bbox background patch achieves the same "readable over anything"
# effect while leaving the glyphs themselves as real text.
# label placement costs, see build_page (mirrored in webapp/static/app.js)
LABEL_VSTEPS = [10, 24, 38, 54, 70, -10, -24, -38, -54, -70]  # pt above (+) / below (-) the point
LABEL_TRACK_COST = 25.0  # per covered track sample, ~ px² of label overlap
LABEL_DIST_COST = 2.0    # per px of offset from the point
LABEL_CROSS_COST = 600.0  # per leader crossing another leader, or running through a label

LABEL_BG = dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor="none", alpha=0.75)
CUTOFF_RED = "#d9261c"
CUTOFF_BG = dict(boxstyle="round,pad=0.15", facecolor=CUTOFF_RED, edgecolor="none", alpha=0.95)  # white text on it
CUTOFF_TINT = "#fde3e0"  # table row of a checkpoint with a cut-off time
LABEL_BG_DARK = dict(boxstyle="round,pad=0.12", facecolor="black", edgecolor="none", alpha=0.55)

# ---- per-render style (--style JSON) ------------------------------------
# Defaults reproduce the look above exactly. The web app's style panel
# writes a JSON with any subset of these keys (see roadbook/api.py
# clean_style() for the accepted ranges).
DEFAULT_STYLE = dict(
    label_font="Rajdhani",  # font family for map + profile labels + tables (bundled, roadbook/fonts/)
    track_width=1.4,     # pt, gradient-coloured map track (dark casing drawn 0.9 pt wider)
    profile_width=0.9,   # pt, gradient-coloured profile line (dark casing 0.6 pt wider)
    grade_colors=None,   # [descent, flat, climb] colours; None = GRADIENT_COLORS
    grade_max=None,      # % grade drawn at full colour; None = auto (97th percentile, clipped)
    grade_bins=None,     # e.g. [5, 10, 20]: colour classes ±5/10/20 % instead of a smooth scale
    profile_smooth_m=0,  # moving-average window (m) for the drawn profile line; 0 = raw GPS elevations
    profile_cum_gain=False,  # dashed cumulative D+ (from the start) on a right-hand profile axis
    label_offsets={},    # {label key: [dx, dy]} — dragged labels, see label_key()
)


def load_style(path=None):
    style = dict(DEFAULT_STYLE)
    if path:
        with open(path) as f:
            style.update({k: v for k, v in json.load(f).items() if k in DEFAULT_STYLE and v is not None})
    return style


def label_key(where, pnum, which):
    """Id of a draggable label: where = "map" | "prof", which = "start" /
    "end" or the POI's km. Must match labelKey() in webapp/static/app.js.
    The stored offset [dx, dy] is in points from the labelled point to the
    label's top-left corner, y pointing DOWN (screen convention)."""
    return f"{where}:{pnum}:{which if isinstance(which, str) else f'{which:.2f}'}"


def clean_name(name):
    repl = {
        " - waypoint": "",
        "Tratto attrezzato": "(via ferrata)",
    }
    for k, v in repl.items():
        name = name.replace(k, v)
    return name.strip(" -")


def place_name(pois, km, total_km, start_name, end_name, near_km=0.3):
    """Name of the waypoint at `km` (nearest within near_km). At the track's
    start/finish, prefer a waypoint named START/FINISH (a loop has both at
    km 0) and fall back to the GPX's start/end name; elsewhere fall back
    to the distance."""
    at_start, at_end = km < near_km, km > total_km - near_km
    cands = [p for p in pois if abs(p[0] - km) <= near_km]
    if at_start:
        cands = [p for p in cands if "start" in p[1].lower()] or ([] if start_name else cands)
    elif at_end:
        cands = [p for p in cands if re.search(r"finish|arriv", p[1], re.I)] or ([] if end_name else cands)
    if cands:
        return min(cands, key=lambda p: abs(p[0] - km))[1]
    if at_start and start_name:
        return start_name
    if at_end and end_name:
        return end_name
    return tt("pdf.place_km", km=fnum(km, 1))


def page_subtitle(d0, d1, custom, pois, total_km, start_name, end_name, max_len=32):
    """Header subtitle: "km d0 → km d1" for an equal-distance split, the
    start/end place names for a custom (waypoint) split."""
    if not custom:
        return tt("pdf.km_range", a=fnum(d0, 1), b=fnum(d1, 1))
    names = [place_name(pois, k, total_km, start_name, end_name) for k in (d0, d1)]
    names = [n if len(n) <= max_len else n[:max_len - 1].rstrip() + "…" for n in names]
    return " → ".join(names)


def binned_scale(cmap, bins):
    """Colour classes instead of a smooth scale — easier to read on paper
    and in black & white. bins [5, 10, 20] gives seven classes: <= -20,
    -20..-10, -10..-5, -5..5 (flat), 5..10, 10..20, >= 20 %, coloured by
    sampling `cmap` evenly from full descent through flat to full climb.
    The outer edges (±1000 %) just catch everything steeper."""
    inner = sorted(float(b) for b in bins)
    bounds = [-1000.0, *(-b for b in reversed(inner)), *inner, 1000.0]
    n = len(bounds) - 1
    colors = [cmap(i / (n - 1)) for i in range(n)]
    return ListedColormap(colors), BoundaryNorm(bounds, n)


def smooth_elevation(dist_m, eles, window_m):
    """Moving average of `eles` over +-window_m/2 of track distance — evens
    out GPS/DEM jitter in the drawn profile. Stats and tables don't use it
    (their D+/D- have their own smoothing, parse_gpx.cumulative_gain_loss)."""
    if not window_m or window_m <= 0:
        return eles
    cs = np.r_[0.0, np.cumsum(eles)]
    lo = np.searchsorted(dist_m, dist_m - window_m / 2, side="left")
    hi = np.searchsorted(dist_m, dist_m + window_m / 2, side="right")
    return (cs[hi] - cs[lo]) / (hi - lo)


def full_track(data):
    """(eles, dist) at full GPX resolution, also after parse_gpx.simplify_track:
    D+/D- and the other stats always come from these."""
    full = data.get("full") or data
    return full["eles"], full["dist"]


def full_gain_loss(data):
    """(D+, D-) from the start at every full-resolution point (smoothed as in
    parse_gpx.cumulative_gain_loss, the same sums as the header stats)."""
    eles, dist = full_track(data)
    return cumulative_gain_loss(dist, eles)


def track_cum_gain(data):
    """D+ from the start of the full track, at the (maybe simplified) drawn points."""
    return np.interp(data["dist"], full_track(data)[1], full_gain_loss(data)[0])


def compute_gradient(eles, dist, window=GRADIENT_SMOOTH_WINDOW):
    pad = window // 2
    padded = np.pad(eles, (pad, pad), mode="edge")
    smoothed = np.convolve(padded, np.ones(window) / window, mode="valid")[: len(eles)]
    d_dist_m = np.diff(dist)
    d_ele_s = np.diff(smoothed)
    with np.errstate(divide="ignore", invalid="ignore"):
        grad = np.where(d_dist_m > 1, d_ele_s / d_dist_m * 100.0, 0.0)
    return grad


def track_gradient(data):
    """% grade per drawn segment. A simplified track is already smooth and
    its points are far apart, so the point-count window would blur
    kilometres of it: no extra smoothing there."""
    return compute_gradient(data["eles"], data["dist"], window=1 if "full" in data else GRADIENT_SMOOTH_WINDOW)


ARROW_STEP_IN = 1 / 2.54   # direction arrows on the route: one per cm of paper


def direction_arrows(lons, lats, grads, extent, page_in, step_in=ARROW_STEP_IN, size_in=0.09, skip_in=0.14):
    """Small arrowheads along the route, one every `step_in` inches of paper
    (1 cm on A4), pointing the way it runs. Returns (triangle in data coords, grade at that spot) pairs.
    Pure drawing aid: works on the already-computed track, touches no stats."""
    west, east, south, north = extent
    W_in, H_in = page_in
    x = (np.asarray(lons) - west) / (east - west) * W_in
    y = (np.asarray(lats) - south) / (north - south) * H_in
    seg = np.hypot(np.diff(x), np.diff(y))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = cum[-1]
    tris = []
    s = step_in / 2
    while s < total - skip_in:
        if s > skip_in:
            # heading over +-0.08 in of path, so a jittery sample can't flip it
            cx, cy = np.interp(s, cum, x), np.interp(s, cum, y)
            a = np.interp(max(s - 0.08, 0), cum, x), np.interp(max(s - 0.08, 0), cum, y)
            b = np.interp(min(s + 0.08, total), cum, x), np.interp(min(s + 0.08, total), cum, y)
            h = math.atan2(b[1] - a[1], b[0] - a[0])
            ux, uy = math.cos(h), math.sin(h)
            px, py = -uy, ux
            L, Wd = size_in, size_in * 0.8
            pts = [(cx + ux * L / 2, cy + uy * L / 2),
                   (cx - ux * L / 2 + px * Wd / 2, cy - uy * L / 2 + py * Wd / 2),
                   (cx - ux * L * 0.25, cy - uy * L * 0.25),
                   (cx - ux * L / 2 - px * Wd / 2, cy - uy * L / 2 - py * Wd / 2)]
            k = min(int(np.searchsorted(cum, s, side="right")) - 1, len(grads) - 1)
            tris.append(([(west + a_ / W_in * (east - west), south + b_ / H_in * (north - south)) for a_, b_ in pts], grads[k]))
        s += step_in
    return tris


def build_page(mode, page, ctx):
    """mode: 'raster' (basemap image only) or 'vector' (everything else)."""
    d = ctx["data"]
    lats, lons, eles, dist = d["lats"], d["lons"], d["eles"], d["dist"]
    n_pages = ctx["n_pages"]
    edges = ctx["edges"]
    grad_all = ctx["grad_all"]
    cmap, norm = ctx["cmap"], ctx["norm"]
    basemap_bounds, basemap_imgs = ctx["basemap_bounds"], ctx["basemap_imgs"]
    race_title = ctx["race_title"]
    sector_code, start_name, end_name = d["sector_code"], d["start_name"], d["end_name"]
    version, update_tag = d["version"], d["update_tag"]
    pois_all = ctx["pois_all"]
    style = ctx["style"]
    font_kw = dict(fontfamily=[style["label_font"], "DejaVu Sans"]) if style["label_font"] else {}
    offsets = style["label_offsets"]
    dist_km = dist / 1000.0

    pnum = page + 1
    d0, d1 = edges[page], edges[page + 1]
    mask = (dist_km >= d0 - 0.1) & (dist_km <= d1 + 0.1)
    idx = np.where(mask)[0]
    seg_lon, seg_lat = lons[idx], lats[idx]
    seg_ele = eles[idx]
    seg_dist = dist_km[idx]
    seg_grad = grad_all[idx[:-1]]

    seg_len, seg_gain, seg_loss, seg_min, seg_max = segment_stats(d, d0, d1)

    page_pois = [p for p in pois_all if d0 - 0.05 <= p[0] <= d1 + 0.05]
    page_pois.sort(key=lambda p: p[0])
    merged = []
    for p in page_pois:
        if merged and abs(p[0] - merged[-1][0]) < 0.3:
            prev = merged[-1]
            merged[-1] = ((prev[0] + p[0]) / 2, prev[1] + " / " + p[1], p[2], p[3], (prev[4] + p[4]) / 2)
        else:
            merged.append(p)
    page_pois = merged
    times = d.get("times") or {}

    is_vector = mode == "vector"

    fig = plt.figure(figsize=PAGE_SIZE_IN)
    if is_vector:
        fig.patch.set_alpha(0.0)
    gs = gridspec.GridSpec(4, 1, height_ratios=HEIGHT_RATIOS, **GRID)

    # ---- HEADER ----
    ax_h = fig.add_subplot(gs[0])
    _hb, _hi = header_rects()
    ax_h.set_position([_hi[0], _hi[1], _hi[2] - _hi[0], _hi[3] - _hi[1]])
    if is_vector:
        subtitle = page_subtitle(d0, d1, ctx["custom_split"], pois_all, d["total_dist_km"],
                                 start_name, end_name)
        draw_header(ax_h, ctx, subtitle, stat_cells(f"{pnum}/{n_pages}", seg_len, seg_gain, seg_loss, seg_min, seg_max))
    else:
        ax_h.axis("off"); ax_h.patch.set_alpha(0.0)

    # ---- MAP ----
    # The basemap covers the whole sheet (fetch_basemap.page_bboxes grew each
    # box from the map panel to the page at the same scale), so the axes are
    # the full page. The track, furniture and labels stay inside the panel
    # (the former map cell); header and profile/footer sit in boxes on top.
    ax_m = fig.add_axes([0, 0, 1, 1])
    ax_m.set_zorder(0)
    ax_m.patch.set_alpha(0.0)
    bb = basemap_bounds[pnum]
    west, east, south, north = bb["west"], bb["east"], bb["south"], bb["north"]
    pb = panel_bounds(bb)
    xmin, xmax, ymin, ymax = pb["west"], pb["east"], pb["south"], pb["north"]  # the panel
    lat0 = (ymin + ymax) / 2
    px0, py0, px1, py1 = map_panel_rect()

    ax_m.set_xlim(west, east); ax_m.set_ylim(south, north)
    # fetch_basemap sized the bounds to the page's true proportions (same
    # equirectangular cos(lat0) scaling), so a free aspect is exact to within
    # a pixel and the map fills the sheet with no margin.
    ax_m.set_aspect("auto")
    map_rect = dict(x0=0.0, y0=0.0, x1=1.0, y1=1.0)

    if not is_vector:
        # Low-res preview only — matplotlib's savefig dpi would otherwise
        # downsample the fetched mosaic before it ever reaches the PDF.
        # The final merged PDF embeds the raw page{N}_raw.jpg directly at
        # full native resolution instead (see merge_layers.py + map_rect
        # returned below); this figure/raster_pdf exists just so you can
        # quickly eyeball a page without waiting for the full merge.
        ax_m.imshow(basemap_imgs[pnum], extent=[west, east, south, north], origin="upper", zorder=0)
    else:
        km_per_deg_lat = 111.32
        km_per_deg_lon = 111.32 * math.cos(math.radians(lat0))

        grid_step = 2 if (xmax - xmin) * km_per_deg_lon < 15 else 5
        dlon = grid_step / km_per_deg_lon
        dlat = grid_step / km_per_deg_lat
        for gx in np.arange(math.floor(west / dlon) * dlon, east, dlon):
            ax_m.axvline(gx, color="white", linewidth=0.5, alpha=0.5, zorder=1)
        for gy in np.arange(math.floor(south / dlat) * dlat, north, dlat):
            ax_m.axhline(gy, color="white", linewidth=0.5, alpha=0.5, zorder=1)

        # neighbouring parts' track (fetch_basemap.page_bboxes made room
        # for it), faded + dashed so it can't be mistaken for this part's
        ov = bb.get("overlap_km", 0.0)
        for a, b in ((d0 - ov, d0), (d1, d1 + ov)) if ov > 0 else ():
            m = (dist_km >= a) & (dist_km <= b)
            if m.sum() > 1:
                ax_m.plot(lons[m], lats[m], color="#1a1a1a", linewidth=style["track_width"], alpha=0.45,
                          linestyle=(0, (2, 1.5)), dash_capstyle="round", zorder=1.9)

        ax_m.plot(seg_lon, seg_lat, color="#1a1a1a", linewidth=style["track_width"] + 0.9, solid_capstyle="round",
                  solid_joinstyle="round", zorder=2)

        pts_xy = np.array([seg_lon, seg_lat]).T.reshape(-1, 1, 2)
        segs = np.concatenate([pts_xy[:-1], pts_xy[1:]], axis=1)
        lc = LineCollection(segs, cmap=cmap, norm=norm, linewidth=style["track_width"], zorder=3,
                             capstyle="round", joinstyle="round")
        lc.set_array(seg_grad)
        ax_m.add_collection(lc)

        for tri, g in direction_arrows(seg_lon, seg_lat, seg_grad, (west, east, south, north), PAGE_SIZE_IN):
            # same colour as the track under it (grade ramp), white outline to stand out
            ax_m.add_patch(Polygon(tri, closed=True, facecolor=cmap(norm(g)), edgecolor="white", linewidth=0.6,
                                   joinstyle="round", zorder=3.5))

        is_true_start = page == 0
        is_true_end = page == n_pages - 1
        start_label = tt("pdf.start") if is_true_start else tt("pdf.from_part", km=fnum(d0, 1), n=pnum - 1)
        end_label = tt("pdf.finish") if is_true_end else tt("pdf.continues_part", km=fnum(d1, 1), n=pnum + 1)

        ax_m.scatter([seg_lon[0]], [seg_lat[0]], marker="o", s=70, facecolor="#1b8a3a",
                     edgecolor="white", linewidth=1.2, zorder=6)
        ax_m.scatter([seg_lon[-1]], [seg_lat[-1]], marker="o", s=70, facecolor="#c0392b",
                     edgecolor="white", linewidth=1.2, zorder=6)
        for k, (_km, _name, plat, plon, _pele) in enumerate(page_pois, 1):
            # numbered pin: the same number marks the point on the profile
            ax_m.annotate(str(k), xy=(plon, plat), ha="center", va="center", fontsize=5.5, fontweight="bold",
                          color="white", zorder=7,
                          bbox=dict(boxstyle="circle,pad=0.22", facecolor="#c0392b", edgecolor="white", linewidth=0.8))

        # ---- map furniture, drawn before the labels so they can avoid it --
        # One legend box (grade colour bar, scale bar + ratio, attribution) at
        # the panel's bottom-left and a north disc at its top-left, both on
        # translucent white; drawn in inches on a full-page overlay axes.
        W_in, H_in = PAGE_SIZE_IN
        width_km = (xmax - xmin) * km_per_deg_lon
        # longest round length up to ~40 % of the map width (5 km on a
        # 15-20 km wide map, 1 km at 1:25k where the map is ~5 km wide)
        sb_len = max([l for l in (0.5, 1, 2, 5, 10, 20, 50) if l <= width_km * 0.4] or [0.5])
        sb_in = sb_len / width_km * (px1 - px0) * W_in
        print_scale = bb.get("print_scale")
        sb_text = tt("pdf.scale_bar", len=fnum(sb_len, 1 if sb_len % 1 else 0)) + (tt("pdf.scale_ratio", scale=fnum(print_scale, 0, True)) if print_scale else "")
        ax_l = fig.add_axes([0, 0, 1, 1])
        ax_l.set_xlim(0, W_in); ax_l.set_ylim(0, H_in); ax_l.axis("off"); ax_l.patch.set_alpha(0.0)
        ax_l.set_zorder(3)
        rend = fig.canvas.get_renderer()

        def tw(t):
            w = t.get_window_extent(rend).width / fig.dpi
            t.remove()
            return w

        pad = 0.10
        t_attr = ax_l.text(0, 0, ctx["attribution"], fontsize=6)
        t_scale = ax_l.text(0, 0, sb_text, fontsize=7.5)
        inner_w = max(1.7, sb_in + 0.08 + tw(t_scale), tw(t_attr))
        box_w = inner_w + 2 * pad
        y_attr = pad
        y_scale = y_attr + 0.17
        y_bar = y_scale + 0.30
        box_h = y_bar + 0.08 + 0.02 + 0.09 + pad
        lx0 = px0 * W_in + 0.10
        ly0 = py0 * H_in + 0.10
        text_box(fig, lx0 / W_in, ly0 / H_in, (lx0 + box_w) / W_in, (ly0 + box_h) / H_in, LEGEND_ALPHA)
        ax_l.text(lx0 + pad, ly0 + y_attr, ctx["attribution"], fontsize=6, color=MUTED, va="bottom", ha="left")
        sx, sy = lx0 + pad, ly0 + y_scale + 0.05
        ax_l.plot([sx, sx + sb_in], [sy, sy], color=INK, linewidth=1.6, solid_capstyle="butt")
        for dx in (0, sb_in):
            ax_l.plot([sx + dx, sx + dx], [sy - 0.035, sy + 0.035], color=INK, linewidth=1.6, solid_capstyle="butt")
        ax_l.text(sx + sb_in + 0.08, sy, sb_text, fontsize=7.5, color=INK, va="center", ha="left")
        ax_l.text(lx0 + pad, ly0 + y_bar + 0.10, tt("pdf.grade"), fontsize=6, color=MUTED, va="bottom", ha="left")
        cax = fig.add_axes([(lx0 + pad) / W_in, (ly0 + y_bar) / H_in, inner_w / W_in, 0.08 / H_in])
        cax.set_zorder(5)
        if isinstance(norm, BoundaryNorm):
            # equal-width blocks, ticks on the class edges ("-20", ..., "+20")
            edges = list(norm.boundaries[1:-1])
            cbar = fig.colorbar(lc, cax=cax, orientation="horizontal", spacing="uniform", ticks=edges)
            cbar.ax.set_xticklabels([f"{t:+g}" for t in edges])
        else:
            cbar = fig.colorbar(lc, cax=cax, orientation="horizontal")
        cbar.ax.tick_params(labelsize=6, colors=INK, length=2, pad=1.5)
        cbar.outline.set_edgecolor("#b8c0cc"); cbar.outline.set_linewidth(0.4)

        # north: arrow in a white disc
        ncx, ncy, nr = px0 * W_in + 0.10 + 0.17, py1 * H_in - 0.10 - 0.17, 0.17
        text_box_disc = FancyBboxPatch((ncx - nr, ncy - nr), 2 * nr, 2 * nr, boxstyle="round,pad=0,rounding_size=0.17",
                                       facecolor=(1, 1, 1, LEGEND_ALPHA), edgecolor="#b8c0cc", linewidth=0.5, zorder=1)
        ax_l.add_patch(text_box_disc)
        ax_l.add_patch(Polygon([(ncx, ncy + nr * 0.62), (ncx - nr * 0.3, ncy - nr * 0.2), (ncx + nr * 0.3, ncy - nr * 0.2)],
                               closed=True, facecolor=INK, edgecolor="none", zorder=2))
        ax_l.text(ncx, ncy - nr * 0.62, "N", fontsize=7.5, fontweight="bold", color=INK, ha="center", va="center", zorder=2)

        fw_px, fh_px = fig.bbox.width, fig.bbox.height
        furniture_artists = []  # obstacles for the label placement below
        furniture_boxes = [
            Bbox.from_extents(lx0 / W_in * fw_px, ly0 / H_in * fh_px, (lx0 + box_w) / W_in * fw_px, (ly0 + box_h) / H_in * fh_px),
            Bbox.from_extents((ncx - nr) / W_in * fw_px, (ncy - nr) / H_in * fh_px, (ncx + nr) / W_in * fw_px, (ncy + nr) / H_in * fh_px),
        ]

        # ---- labels: collision-aware placement ---------------------------
        # Each label (start/end and every POI) tries a ring of offsets around
        # its point — either side, two distances out, stepping further away
        # vertically — and takes the one with the lowest cost:
        #   overlap area with labels placed so far, markers and map furniture
        #   (legend box, north disc)
        #   + LABEL_TRACK_COST per track sample (~3 px apart) it covers
        #   + LABEL_DIST_COST per px of offset (nearer is better)
        #   + LABEL_CROSS_COST per crossing with a leader line placed so far,
        #     and per leader running through a label (this one's or another's)
        #   + a huge penalty for leaving the map panel.
        # A label is measured once per alignment; candidates are scored by
        # translating that box, so no annotation is created per candidate.
        # Dragged labels go first and are fixed obstacles for the rest.
        # webapp/static/app.js mirrors this (placeLabels) for the preview.
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        fw, fh = fig.bbox.width, fig.bbox.height
        map_disp_bbox = Bbox.from_extents(px0 * fw, py0 * fh, px1 * fw, py1 * fh)  # labels stay in the panel
        px_per_pt = fig.dpi / 72

        marker_r_px = 8  # keep labels clear of marker glyphs, not just each other

        def marker_obstacle(lon, lat):
            dxpx, dypx = ax_m.transData.transform((lon, lat))
            return Bbox.from_extents(dxpx - marker_r_px, dypx - marker_r_px,
                                      dxpx + marker_r_px, dypx + marker_r_px)

        def overlap_area(b1, b2):
            dx = min(b1.x1, b2.x1) - max(b1.x0, b2.x0)
            dy = min(b1.y1, b2.y1) - max(b1.y0, b2.y0)
            return max(dx, 0.0) * max(dy, 0.0)

        track_px = ax_m.transData.transform(np.column_stack([seg_lon, seg_lat]))
        step_px = np.r_[0.0, np.cumsum(np.hypot(*np.diff(track_px, axis=0).T))]
        _, keep = np.unique(np.floor(step_px / 3.0), return_index=True)
        track_x, track_y = track_px[keep].T

        obstacle_boxes = [marker_obstacle(seg_lon[0], seg_lat[0]), marker_obstacle(seg_lon[-1], seg_lat[-1])]
        obstacle_boxes += [marker_obstacle(plon, plat) for (_k, _n, plat, plon, _e) in page_pois]
        obstacle_boxes += [a.get_window_extent(renderer=renderer) for a in furniture_artists]
        obstacle_boxes += furniture_boxes

        leaders = []      # (anchor px, label attach px) of labels placed so far
        label_boxes = []  # their boxes (leaders must not run through these)

        def attach(box, a):
            """Point of `box` nearest to `a` — where the leader line meets the label."""
            return (min(max(a[0], box.x0), box.x1), min(max(a[1], box.y0), box.y1))

        def crosses(p1, p2, q1, q2):
            def orient(a, b, c):
                return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            return (orient(p1, p2, q1) * orient(p1, p2, q2) < 0 and
                    orient(q1, q2, p1) * orient(q1, q2, p2) < 0)

        def through(a, b, box):
            """Does segment a-b pass through `box` (shrunk 1 px, so a leader
            ending on its own label's edge doesn't count)? Sampled."""
            t = np.linspace(0.05, 0.95, 12)
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            return bool(np.any((x > box.x0 + 1) & (x < box.x1 - 1) & (y > box.y0 + 1) & (y < box.y1 - 1)))

        def cost(box, dist_px, anchor):
            c = sum(overlap_area(box, ob) for ob in obstacle_boxes)
            tip = attach(box, anchor)
            c += LABEL_CROSS_COST * sum(crosses(anchor, tip, a, b) for a, b in leaders)
            c += LABEL_CROSS_COST * sum(through(anchor, tip, lb) for lb in label_boxes)
            c += LABEL_CROSS_COST * sum(through(a, b, box) for a, b in leaders)
            c += LABEL_TRACK_COST * np.count_nonzero((track_x >= box.x0) & (track_x <= box.x1) &
                                                     (track_y >= box.y0) & (track_y <= box.y1))
            c += LABEL_DIST_COST * dist_px
            if not (box.x0 >= map_disp_bbox.x0 and box.x1 <= map_disp_bbox.x1 and
                    box.y0 >= map_disp_bbox.y0 and box.y1 <= map_disp_bbox.y1):
                c += 1e7  # dwarfs any real cost, but finite so the least-bad one still wins
            return c

        def candidates(x_px, dxs):
            sides = (1, -1) if x_px <= map_disp_bbox.x0 + map_disp_bbox.width / 2 else (-1, 1)
            for side in sides:
                for dx in dxs:
                    for dy in LABEL_VSTEPS:
                        yield side * dx, dy, "left" if side > 0 else "right"

        def place_label(text, xy, dxs, text_kw, leader_color):
            """Annotate `text` at the cheapest candidate offset; returns its box."""
            anchor = tuple(ax_m.transData.transform(xy))
            x_px = anchor[0]
            measured, best = {}, None
            for dx, dy, ha in candidates(x_px, dxs):
                if ha not in measured:
                    probe = ax_m.annotate(text, xy, xytext=(0, 0), textcoords="offset points",
                                          ha=ha, va="baseline", **text_kw)
                    # + the background's padding (pad 0.15 x font size)
                    pad = 0.15 * probe.get_fontsize() * px_per_pt
                    measured[ha] = probe.get_window_extent(renderer=renderer).padded(pad)
                    probe.remove()
                box = measured[ha].translated(dx * px_per_pt, dy * px_per_pt)
                c = cost(box, math.hypot(dx, dy) * px_per_pt, anchor)
                if best is None or c < best[0]:
                    best = (c, dx, dy, ha, box)
            _c, dx, dy, ha, box = best
            ax_m.annotate(text, xy, xytext=(dx, dy), textcoords="offset points", ha=ha, va="baseline",
                          **text_kw,
                          arrowprops=dict(arrowstyle="-", color=leader_color, linewidth=0.5,
                                          shrinkA=0, shrinkB=0))
            leaders.append((anchor, attach(box, anchor)))
            label_boxes.append(box)
            return box

        def place_dragged(text, xy, off, text_kw, leader_color):
            ann = ax_m.annotate(text, xy, xytext=(off[0], -off[1]), textcoords="offset points",
                                ha="left", va="top", **text_kw,
                                arrowprops=dict(arrowstyle="-", color=leader_color, linewidth=0.5,
                                                shrinkA=0, shrinkB=0) if leader_color else None)
            box = Text.get_window_extent(ann, renderer).padded(0.15 * ann.get_fontsize() * px_per_pt)
            anchor = tuple(ax_m.transData.transform(xy))
            leaders.append((anchor, attach(box, anchor)))
            label_boxes.append(box)
            return box  # text box only, not the leader

        end_kw = dict(fontsize=8.5, fontweight="bold", zorder=8, bbox=LABEL_BG, **font_kw)
        labels = [  # key, text, anchor, candidate dx (pt), text kwargs, leader colour
            (label_key("map", pnum, "start"), start_label, (seg_lon[0], seg_lat[0]), (8, 24),
             dict(end_kw, color="#1b8a3a"), "#1b8a3a"),
            (label_key("map", pnum, "end"), end_label, (seg_lon[-1], seg_lat[-1]), (8, 24),
             dict(end_kw, color="#c0392b"), "#c0392b"),
        ] + [
            (label_key("map", pnum, km),
             tt("pdf.poi_label", name=name, km=fnum(km, 1), ele=fnum(pele))
             + (f"\n{cutoff_text(co)}" if (co := cutoff_time(times, km)) else ""),
             (plon, plat), (12, 30),
             dict(fontsize=8, color="white" if co else "#1a1a2e", zorder=8,
                  bbox=CUTOFF_BG if co else LABEL_BG, **font_kw), CUTOFF_RED if co else "#333333")
            for (km, name, plat, plon, pele) in page_pois
        ]
        for key, text, xy, _dxs, text_kw, leader in labels:
            if offsets.get(key):
                obstacle_boxes.append(place_dragged(text, xy, offsets[key], text_kw, leader))
        for key, text, xy, dxs, text_kw, leader in labels:
            if not offsets.get(key):
                obstacle_boxes.append(place_label(text, xy, dxs, text_kw, leader))

    ax_m.set_xticks([]); ax_m.set_yticks([])
    for spine in ax_m.spines.values():  # full-bleed map: no frame
        spine.set_visible(False)

    # ---- ELEVATION PROFILE ----
    ax_e = fig.add_subplot(gs[2])
    cum_gain = style["profile_cum_gain"]
    fx0, fy0, fx1, fy1 = footer_rect()
    w_in, h_in = PAGE_SIZE_IN
    box_y0 = fy1 + BOX_GAP_IN / h_in                      # profile box sits on the footer strip
    box_y1 = map_panel_rect()[1]                          # ... and ends where the map panel starts
    tick_in = 0.22                                        # room for tick labels + "km" under the axes
    right_in = 0.62 if cum_gain else 0.12                 # right-hand D+ axis labels
    ax_e.set_position([fx0 + (PAD_IN + 0.50) / w_in, box_y0 + (PAD_IN + tick_in) / h_in,
                       (fx1 - fx0) - (2 * PAD_IN + 0.50 + right_in) / w_in,
                       box_y1 - box_y0 - (2 * PAD_IN + tick_in) / h_in])
    if is_vector:
        text_box(fig, _hb[0], _hb[1], _hb[2], _hb[3], HEADER_ALPHA)
        text_box(fig, fx0, box_y0, fx1, box_y1, PROFILE_ALPHA)
    for a in (ax_h, ax_e):
        a.set_zorder(2)
    cum_gain = style["profile_cum_gain"]
    ax_e.patch.set_alpha(0.0)
    if not is_vector:
        ax_e.axis("off")
    else:
        ax_e.set_facecolor("none")
        prof_ele = ctx["profile_ele"][idx]  # smoothed when profile_smooth_m is set
        on_line = lambda km, ele: float(np.interp(km, dist_km, ctx["profile_ele"])) if style["profile_smooth_m"] else ele
        ax_e.plot(seg_dist, prof_ele, color="#1a1a1a", linewidth=style["profile_width"] + 0.6, solid_capstyle="round",
                  solid_joinstyle="round", zorder=2)
        epts = np.array([seg_dist, prof_ele]).T.reshape(-1, 1, 2)
        esegs = np.concatenate([epts[:-1], epts[1:]], axis=1)
        elc = LineCollection(esegs, cmap=cmap, norm=norm, linewidth=style["profile_width"], zorder=3,
                              capstyle="round", joinstyle="round")
        elc.set_array(seg_grad)
        ax_e.add_collection(elc)

        # faint bands under the curve: climbing red, descending blue
        y_floor = min(float(prof_ele.min()) - 100, 900)
        g = np.append(seg_grad, seg_grad[-1] if len(seg_grad) else 0.0)
        # trend over ~1.5 km so the bands follow real climbs and descents, not every wiggle
        step_km = max(float(np.median(np.diff(seg_dist))), 1e-6) if len(seg_dist) > 1 else 1.0
        win = int(min(len(g), max(3, round(1.5 / step_km)))) | 1
        g = np.convolve(np.pad(g, win // 2, mode="edge"), np.ones(win) / win, mode="valid")
        ax_e.fill_between(seg_dist, y_floor, prof_ele, where=g >= 0, color="#c0392b", alpha=0.10, linewidth=0, zorder=0.5)
        ax_e.fill_between(seg_dist, y_floor, prof_ele, where=g < 0, color="#2a62d9", alpha=0.10, linewidth=0, zorder=0.5)

        for pin, (km, name, plat, plon, pele) in enumerate(page_pois, 1):
            ax_e.axvline(km, color="#dddddd", linewidth=0.4, zorder=1)
            wrapped = textwrap.fill(name, width=11)
            lines = wrapped.split("\n")
            if len(lines) > 2:
                lines = lines[:2]
                lines[-1] = lines[-1] + "..."
            wrapped = "\n".join(lines)
            co = cutoff_time(times, km)
            if co:
                wrapped += "\n" + cutoff_text(co, prefix=False)
            off = offsets.get(label_key("prof", pnum, km))
            pos = (dict(xytext=(off[0], -off[1]), ha="left", va="top",
                        arrowprops=dict(arrowstyle="-", color="#888888", linewidth=0.4, shrinkA=0, shrinkB=0))
                   if off else dict(xytext=(0, 8), ha="center", va="bottom"))
            ax_e.annotate(wrapped, xy=(km, on_line(km, pele)), textcoords="offset points", **pos, **font_kw,
                          rotation=0, fontsize=6.5, color="white" if co else INK,
                          linespacing=1.15, zorder=5,
                          bbox=CUTOFF_BG if co else LABEL_BG)
            ax_e.annotate(str(pin), xy=(km, on_line(km, pele)), ha="center", va="center", fontsize=5.5,
                          fontweight="bold", color="white", zorder=6,
                          bbox=dict(boxstyle="circle,pad=0.22", facecolor="#c0392b", edgecolor="white", linewidth=0.6))

        ax_e.scatter([seg_dist[0]], [prof_ele[0]], marker="o", s=40, facecolor="#1b8a3a", edgecolor="white", linewidth=1.0, zorder=7)
        ax_e.scatter([seg_dist[-1]], [prof_ele[-1]], marker="s", s=40, facecolor="#c0392b", edgecolor="white", linewidth=1.0, zorder=7)

        if cum_gain:
            # behind the profile: the twin axes go one level down, and the
            # profile axes' (transparent) patch lets it show through
            ax_c = ax_e.twinx()
            ax_c.set_zorder(ax_e.get_zorder() - 1)
            seg_cum = ctx["cum_gain"][idx]
            ax_c.plot(seg_dist, seg_cum, color=CUM_COLOR, linewidth=0.8, linestyle=(0, (4, 2)))
            lo, hi = float(seg_cum.min()), float(seg_cum.max())
            ax_c.set_ylim(lo, hi + max(hi - lo, 50) * 0.35)  # headroom like the elevation axis
            ax_c.set_ylabel(tt("pdf.axis_cum_gain"), fontsize=7, color=CUM_COLOR)
            ax_c.tick_params(labelsize=6.5, colors=CUM_COLOR)
            ax_c.spines["top"].set_visible(False)
            ax_c.spines["right"].set_color(CUM_COLOR)

        ax_e.set_xlim(d0, d1)
        ax_e.set_ylim(min(float(prof_ele.min()) - 100, 900), float(prof_ele.max()) + 340)
        ax_e.set_ylabel(tt("pdf.axis_elevation"), fontsize=7.5)
        ax_e.tick_params(labelsize=7)
        ax_e.grid(axis="x", color="#eeeeee", linewidth=0.4)
        for spine in ["top", "right"]:
            ax_e.spines[spine].set_visible(False)
        xticks = [t for t in ax_e.get_xticks() if d0 <= t <= d1]
        ax_e.set_xticks(xticks)
        ax_e.annotate(tt("pdf.axis_km"), xy=(1.0, 0), xycoords=("axes fraction", "axes fraction"),
                      xytext=(4, -11 if cum_gain else -3),  # below the D+ axis' "0"
                      textcoords="offset points", fontsize=7.5,
                      color="#333333", ha="left", va="top")

    # ---- FOOTER ----
    ax_f = fig.add_subplot(gs[3])
    ax_f.set_position([fx0, fy0, fx1 - fx0, fy1 - fy0])
    ax_f.set_zorder(2)
    if is_vector:
        draw_footer(ax_f, ctx, ctx["sheets"].index(dict(kind="map", page=page)) + 1)
    else:
        ax_f.axis("off"); ax_f.patch.set_alpha(0.0)

    return fig, map_rect


# Layout of the text boxes laid over the map (inches). One margin to the sheet
# edge, one padding inside every box, same on all four sides.
MARGIN_IN = 0.10
PAD_IN = 0.12
HEADER_BOX_IN = 0.98     # header box height (top margin included in its position)
FOOTER_IN = 0.26         # dark footer strip
BOX_GAP_IN = 0.06        # between profile box and footer strip
HEADER_ALPHA, PROFILE_ALPHA, LEGEND_ALPHA = 0.94, 0.96, 0.82
CUM_COLOR = "#a8571a"   # copper: cumulative D+ axis, apart from the elevation curve
FOOTER_COLOR = "#14213d"


def _frac(x_in, y_in):
    return x_in / PAGE_SIZE_IN[0], y_in / PAGE_SIZE_IN[1]


def header_rects():
    """(box, content): figure-fraction (x0, y0, x1, y1) of the header box and
    of the padded area its text lives in."""
    w, h = PAGE_SIZE_IN
    top = h - MARGIN_IN
    box = (MARGIN_IN / w, (top - HEADER_BOX_IN) / h, 1 - MARGIN_IN / w, top / h)
    inner = ((MARGIN_IN + PAD_IN) / w, (top - HEADER_BOX_IN + PAD_IN) / h,
             1 - (MARGIN_IN + PAD_IN) / w, (top - PAD_IN) / h)
    return box, inner


def footer_rect():
    w, h = PAGE_SIZE_IN
    return (MARGIN_IN / w, MARGIN_IN / h, 1 - MARGIN_IN / w, (MARGIN_IN + FOOTER_IN) / h)


def text_box(fig, x0, y0, x1, y1, alpha=0.94):
    """Rounded white box (figure fractions) behind text that sits on the
    map, so it stays readable on any basemap. Below the text axes (zorder 2),
    above the full-page map (zorder 0). `alpha` per role: header and profile
    nearly opaque, lighter for map furniture."""
    w_in, h_in = PAGE_SIZE_IN
    fig.add_artist(FancyBboxPatch((x0 + 0.02 / w_in, y0 - 0.025 / h_in), x1 - x0, y1 - y0, transform=fig.transFigure,
                                  boxstyle="round,pad=0,rounding_size=0.006", mutation_aspect=w_in / h_in,
                                  facecolor=(0, 0, 0, 0.10), edgecolor="none", zorder=0.9))  # soft drop shadow
    fig.add_artist(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, transform=fig.transFigure,
                                  boxstyle="round,pad=0,rounding_size=0.006", mutation_aspect=w_in / h_in,
                                  facecolor=(1, 1, 1, alpha), edgecolor="#b8c0cc", linewidth=0.5, zorder=1))


def stats_text(length, gain, loss, ele_min, ele_max):
    """English one-line summary (the web preview's table header); the PDF draws stat_cells()."""
    return (f"Distance {length:.1f} km  |  D+ {gain:.0f} m  |  D- {loss:.0f} m  |  "
            f"Elev {ele_min:.0f} m / {ele_max:.0f} m")


def stat_cells(part, length, gain, loss, ele_min, ele_max):
    """The header's figure chips as (kind, value) pairs; kind picks the icon and
    label, the value is already written in the PDF language."""
    return [("PART", part),
            ("DISTANCE", f"{fnum(length, 1)} km"),
            ("D+", f"{fnum(gain)} m"),
            ("D-", f"{fnum(loss)} m"),
            ("ELEV", f"{fnum(ele_min)} m / {fnum(ele_max)} m")]


def _icon(ax, kind, cx, cy, sz=0.11):
    """Tiny glyph (data coords = inches) that says what a figure is."""
    if kind == "DISTANCE":      # a measured line
        ax.plot([cx - sz / 2, cx + sz / 2], [cy, cy], color=INK, linewidth=0.9, solid_capstyle="butt")
        for dx in (-sz / 2, sz / 2):
            ax.plot([cx + dx, cx + dx], [cy - sz * 0.3, cy + sz * 0.3], color=INK, linewidth=0.9)
    elif kind == "D+":
        ax.add_patch(Polygon([(cx - sz / 2, cy - sz * 0.4), (cx + sz / 2, cy - sz * 0.4), (cx, cy + sz * 0.5)],
                             closed=True, facecolor="#c0392b", edgecolor="none"))
    elif kind == "D-":
        ax.add_patch(Polygon([(cx - sz / 2, cy + sz * 0.4), (cx + sz / 2, cy + sz * 0.4), (cx, cy - sz * 0.5)],
                             closed=True, facecolor="#2a62d9", edgecolor="none"))
    elif kind == "ELEV":  # two peaks
        ax.add_patch(Polygon([(cx - sz * 0.6, cy - sz * 0.4), (cx - sz * 0.2, cy + sz * 0.45), (cx + sz * 0.05, cy),
                              (cx + sz * 0.25, cy + sz * 0.25), (cx + sz * 0.6, cy - sz * 0.4)],
                             closed=True, facecolor=MUTED, edgecolor="none"))
    else:                       # PART: a folded map sheet = one sector of the route
        w, h = sz * 1.1, sz * 0.9
        x0, y0 = cx - w / 2, cy - h / 2
        ax.add_patch(Polygon([(x0, y0 + h * 0.15), (x0 + w / 3, y0), (x0 + 2 * w / 3, y0 + h * 0.15), (x0 + w, y0),
                              (x0 + w, y0 + h * 0.85), (x0 + 2 * w / 3, y0 + h), (x0 + w / 3, y0 + h * 0.85),
                              (x0, y0 + h)], closed=True, facecolor=BLUE, edgecolor="none"))
        for fx in (w / 3, 2 * w / 3):
            ax.plot([x0 + fx, x0 + fx], [y0 + h * 0.1, y0 + h * 0.9], color="white", linewidth=0.5)


def load_logo(path):
    """RGBA array of the event logo, or None (no logo, or unreadable: the header
    then keeps its plain layout rather than failing the render)."""
    if not path:
        return None
    try:
        return logos.load_rgba(path)
    except Exception as e:
        print(f"  !! logo skipped: {e}")
        return None


def draw_header(ax_h, ctx, subtitle, cells):
    """Page header, laid out in inches inside the padded area `ax_h` covers:
    race title + sector line on the left, blue km-range badge on the right,
    a row of figure chips (icon, small label, bold value) below. Shared by
    the map pages (inside a white box) and the table pages."""
    d = ctx["data"]
    fig = ax_h.figure
    pos = ax_h.get_position()
    W, H = pos.width * PAGE_SIZE_IN[0], pos.height * PAGE_SIZE_IN[1]
    ax_h.set_xlim(0, W); ax_h.set_ylim(0, H); ax_h.axis("off")
    ax_h.patch.set_alpha(0.0)
    renderer = fig.canvas.get_renderer()

    def width_in(t):
        return t.get_window_extent(renderer).width / fig.dpi

    # event logo: inscribed in a square as tall as the header's padded area (same
    # margins to the box edge as the text has), title and sector follow it
    tx, sector_y = 0.0, 0.46  # sector line sits under the title, clear of the chips
    logo = ctx.get("logo")
    if logo is not None:
        side = H
        lh_px, lw_px = logo.shape[:2]
        k = side / max(lh_px, lw_px)
        lw, lh = lw_px * k, lh_px * k
        # interpolation="none": vector backends then embed the pixels as they are
        # (otherwise matplotlib resamples the logo to 72 dpi and it turns blocky)
        ax_h.imshow(logo, extent=((side - lw) / 2, (side + lw) / 2, (H - lh) / 2, (H + lh) / 2),
                    aspect="auto", zorder=3, interpolation="none")
        ax_h.set_xlim(0, W); ax_h.set_ylim(0, H)
        tx = side + 0.16
    ax_h.text(tx, H + 0.03, ctx["race_title"], fontsize=20, fontfamily=DISPLAY_FONT, fontweight="bold",
              va="top", ha="left", color=INK)
    ax_h.text(tx, sector_y, tt("pdf.sector_line", code=d["sector_code"], start=d["start_name"], end=d["end_name"]), fontsize=9,
              va="top", ha="left", color=MUTED)

    # badge: km range on TORX blue, equal padding left and right
    bh = 0.36
    probe = ax_h.text(0, 0, subtitle, fontsize=12, fontfamily=DISPLAY_FONT, fontweight="bold")
    bw = min(0.62 * W, width_in(probe) + 2 * 0.13)
    probe.remove()
    ax_h.add_patch(FancyBboxPatch((W - bw, H - bh), bw, bh, boxstyle="round,pad=0,rounding_size=0.04",
                                  facecolor=BLUE, edgecolor="none"))
    ax_h.text(W - bw / 2, H - bh / 2, subtitle, fontsize=12, fontfamily=DISPLAY_FONT, fontweight="bold",
              va="center", ha="center", color="white", zorder=5)

    right_note = tt("pdf.rev", version=d["version"], tag=d["update_tag"]) if (d["version"] or d["update_tag"]) else ""
    if right_note:
        ax_h.text(W, 0.325, right_note, fontsize=7, va="center", ha="right", color=MUTED)

    # figure chips: light rounded pill per figure, icon + LABEL + value
    ch, pad, gap, y, ic = 0.26, 0.08, 0.07, 0.0, 0.11
    chips = []
    for key, value in cells:
        # compact chips: the icon already says distance and part, ELEV keeps MIN/MAX, D+ / D-
        # are written as such; the part's km range is in the blue badge
        shown = {"DISTANCE": "", "PART": "", "ELEV": tt("pdf.chip_minmax"),
                 "D+": tt("pdf.dplus"), "D-": tt("pdf.dminus")}[key]
        tl = ax_h.text(0, 0, shown, fontsize=6, va="center", ha="left", color=MUTED)
        tv = ax_h.text(0, 0, value, fontsize=10, fontfamily=DISPLAY_FONT, fontweight="bold",
                       va="center", ha="left", color=INK)
        wl, wv = width_in(tl), width_in(tv)
        lab_w = wl + 0.08 if shown else 0.0
        chips.append((key, tl, tv, lab_w, pad + ic + 0.05 + lab_w + wv + pad))
    # spread over the row: first chip under the title (right of the logo square, if
    # any), last chip ends on the badge's right edge, equal gaps between
    x = tx
    if len(chips) > 1:
        gap = max(gap, (W - tx - sum(c[4] for c in chips)) / (len(chips) - 1))
    for key, tl, tv, wl, cw in chips:
        ax_h.add_patch(FancyBboxPatch((x, y), cw, ch, boxstyle="round,pad=0,rounding_size=0.05",
                                      facecolor="#eef2f8", edgecolor="#d3dcee", linewidth=0.5))
        _icon(ax_h, key, x + pad + ic / 2, y + ch / 2, ic)
        tl.set_position((x + pad + ic + 0.05, y + ch / 2 - 0.004))
        tv.set_position((x + pad + ic + 0.05 + wl, y + ch / 2 - 0.006))
        x += cw + gap


def draw_footer(ax_f, ctx, num_):
    """Footer: dark rounded strip with the physical page number (position in
    ctx["sheets"]) on the left and the generation note on the right."""
    d = ctx["data"]
    total = len(ctx["sheets"])
    pos = ax_f.get_position()
    W, H = pos.width * PAGE_SIZE_IN[0], pos.height * PAGE_SIZE_IN[1]
    ax_f.axis("off"); ax_f.patch.set_alpha(0.0)
    ax_f.set_xlim(0, W); ax_f.set_ylim(0, H)
    ax_f.add_patch(FancyBboxPatch((0, 0), W, H, boxstyle="round,pad=0,rounding_size=0.05",
                                  facecolor=FOOTER_COLOR, edgecolor="none", clip_on=False))
    ax_f.add_patch(plt.Rectangle((PAD_IN, H * 0.28), 0.06, H * 0.44, facecolor=BLUE, edgecolor="none"))
    ax_f.text(PAD_IN + 0.14, H / 2 - 0.005, tt("pdf.footer_left", code=d["sector_code"], num=num_, total=total),
              fontsize=7.5, color="white", va="center")
    ax_f.text(W - PAD_IN, H / 2 - 0.005, tt("pdf.footer_right", date=date.today().isoformat(), start=d["start_name"], end=d["end_name"],
                tag=d["update_tag"]), fontsize=7.5, color="#c6cfe0", ha="right", va="center")

def merge_close_pois(pois, within_km=0.3):
    """Waypoints closer than within_km along the track become one entry
    ("A / B") — same rule the map labels use."""
    merged = []
    for p in sorted(pois, key=lambda p: p[0]):
        if merged and abs(p[0] - merged[-1][0]) < within_km:
            prev = merged[-1]
            merged[-1] = ((prev[0] + p[0]) / 2, prev[1] + " / " + p[1], p[2], p[3], (prev[4] + p[4]) / 2)
        else:
            merged.append(p)
    return merged


def waypoint_table(data, pois, extra=()):
    """Every point along the track (start and finish always included), as
    dicts with name, km, boundary, and the distance / D+ / D- to the
    previous and next point and from the start. "Previous" and "next" run
    along the whole track, also across page breaks. `extra` adds (km, name)
    points — page start/end rows, flagged boundary=True — unless a point
    already sits within 0.3 km. D+/D- are the smoothed sums of
    full_gain_loss(), the same as the header stats."""
    dist_km = full_track(data)[1] / 1000.0
    total = float(data["total_dist_km"])
    cum_up, cum_down = full_gain_loss(data)

    # a waypoint at the very start/finish *is* that end of the track
    points = [(0.0 if p[0] <= 0.3 else total if p[0] >= total - 0.3 else float(p[0]), p[1], False)
              for p in merge_close_pois(pois)]
    if not points or points[0][0] > 0.3:
        points.insert(0, (0.0, data["start_name"] or tt("pdf.name_start"), False))
    if points[-1][0] < total - 0.3:
        points.append((total, data["end_name"] or tt("pdf.name_finish"), False))
    for k, name in extra:
        if all(abs(p[0] - k) > 0.3 for p in points):
            points.append((float(k), name, True))
    points.sort(key=lambda p: p[0])

    km = [p[0] for p in points]
    up = np.interp(km, dist_km, cum_up).tolist()
    down = np.interp(km, dist_km, cum_down).tolist()
    rows = []
    for i, (k, name, boundary) in enumerate(points):
        prev_i, next_i = (i - 1 if i else None), (i + 1 if i + 1 < len(points) else None)
        rows.append(dict(
            name=name, km=k, boundary=boundary,
            dkm_prev=None if prev_i is None else k - km[prev_i],
            dkm_next=None if next_i is None else km[next_i] - k,
            up_prev=None if prev_i is None else up[i] - up[prev_i],
            down_prev=None if prev_i is None else down[i] - down[prev_i],
            up_next=None if next_i is None else up[next_i] - up[i],
            down_next=None if next_i is None else down[next_i] - down[i],
            up_total=up[i], down_total=down[i],
        ))
    return rows


def _chunks(rows):
    n = table_rows_per_page()
    return [rows[i:i + n] for i in range(0, len(rows), n)] or [[]]


def build_sheets(data, pois, edges, part_tables=True, final_table=True):
    """The document's page sequence: each map page, optionally followed by
    its part table, then optionally the final table of all points. Each
    entry is a dict(kind="map"|"part"|"final", page, rows, chunk, n_chunks);
    tables longer than one page are split into chunks. A sheet's position
    in this list + 1 is its page number (footer). Part tables also get
    "Part N start/end" rows at the page edges (when no waypoint is there),
    so their rows chain from the page start to the page end."""
    n_parts = len(edges) - 1
    sheets = []
    for p in range(n_parts):
        sheets.append(dict(kind="map", page=p))
        if part_tables:
            d0, d1 = float(edges[p]), float(edges[p + 1])
            extra = ([(d0, tt("pdf.part_start", n=p + 1))] if p > 0 else []) + \
                    ([(d1, tt("pdf.part_end", n=p + 1))] if p < n_parts - 1 else [])
            part = [r for r in waypoint_table(data, pois, extra) if d0 - 0.05 <= r["km"] <= d1 + 0.05]
            chunks = _chunks(part)
            sheets += [dict(kind="part", page=p, rows=c, chunk=i, n_chunks=len(chunks))
                       for i, c in enumerate(chunks)]
    # one map page + part table already lists every waypoint: no duplicate
    if final_table and not (n_parts == 1 and part_tables):
        chunks = _chunks(waypoint_table(data, pois))
        sheets += [dict(kind="final", page=None, rows=c, chunk=i, n_chunks=len(chunks))
                   for i, c in enumerate(chunks)]
    return sheets


def segment_stats(data, d0, d1):
    """(length km, D+, D-, min ele, max ele) of the track between d0 and d1
    km — the same slice and sums a map page's header uses."""
    eles, dist = full_track(data)
    dist_km = dist / 1000.0
    m = (dist_km >= d0 - 0.1) & (dist_km <= d1 + 0.1)
    seg_ele, seg_dist = eles[m], dist_km[m]
    seg_up, seg_down = (c[m] for c in full_gain_loss(data))
    return (float(seg_dist[-1] - seg_dist[0]), float(seg_up[-1] - seg_up[0]), float(seg_down[-1] - seg_down[0]),
            float(seg_ele.min()), float(seg_ele.max()))


def table_header_cells(sheet, data, edges, custom_split, pois):
    """(subtitle, figure chips) of a table sheet's header, in the PDF language."""
    total = float(data["total_dist_km"])
    if sheet["kind"] == "part":
        p = sheet["page"]
        d0, d1 = float(edges[p]), float(edges[p + 1])
        part = f"{p + 1}/{len(edges) - 1}" if len(edges) > 2 else tt("pdf.chip_all")
    else:
        d0, d1 = 0.0, total
        part = tt("pdf.chip_all")
    subtitle = page_subtitle(d0, d1, custom_split, pois, total, data["start_name"], data["end_name"])
    return subtitle, stat_cells(part, *segment_stats(data, d0, d1))


def table_header(sheet, data, edges, custom_split, pois):
    """(subtitle, English stats line) for a table sheet: a part table repeats its
    map page's header, the final table covers the whole track. The web preview
    shows the line; the PDF draws table_header_cells()."""
    more = f" {sheet['chunk'] + 1}/{sheet['n_chunks']}" if sheet["n_chunks"] > 1 else ""
    total = float(data["total_dist_km"])
    if sheet["kind"] == "part":
        p = sheet["page"]
        d0, d1 = float(edges[p]), float(edges[p + 1])
        label = (f"Part {p + 1}/{len(edges) - 1} waypoints{more}" if len(edges) > 2
                 else f"All waypoints{more}")
    else:
        d0, d1 = 0.0, total
        label = f"All waypoints{more}"
    subtitle = page_subtitle(d0, d1, custom_split, pois, total, data["start_name"], data["end_name"])
    return subtitle, f"{label} ({d0:.1f}-{d1:.1f} km)  |  " + stats_text(*segment_stats(data, d0, d1))


def head_short(key):
    """Column header text in the PDF language."""
    return {"name": tt("pdf.col_point"), "t_fast": tt("pdf.time_fast"), "t_slow": tt("pdf.time_slow"),
            "t_cutoff": tt("pdf.time_cutoff")}.get(key) or (
        "km" if key in ("km", "dkm_prev", "dkm_next") else
        tt("pdf.dplus") if key.startswith("up_") else tt("pdf.dminus"))

# three groups of km / D+ / D- (from start | to next point | from previous),
# then a TIMES group of empty write-in columns (fmt "" = nothing drawn)
TABLE_GROUPS = ((1, 4, "pdf.group_from_start"), (4, 7, "pdf.group_to_next"), (7, 10, "pdf.group_from_prev"),
                (10, 13, "pdf.group_times"))  # (first column, end column, message key)
TIME_KEYS = ("t_fast", "t_slow", "t_cutoff")
TABLE_COLUMNS = [  # (key, header, width fraction, format)
    ("name", "Point", 0.20, None),
    ("km", "km", 0.056, "{:.1f}"),
    ("up_total", "D+", 0.050, "{:.0f}"),
    ("down_total", "D-", 0.050, "{:.0f}"),
    ("dkm_next", "km", 0.056, "{:.1f}"),
    ("up_next", "D+", 0.050, "{:.0f}"),
    ("down_next", "D-", 0.050, "{:.0f}"),
    ("dkm_prev", "km", 0.056, "{:.1f}"),
    ("up_prev", "D+", 0.050, "{:.0f}"),
    ("down_prev", "D-", 0.050, "{:.0f}"),
    ("t_fast", "Faster", 0.111, ""),
    ("t_slow", "Slower", 0.111, ""),
    ("t_cutoff", "Cut-off", 0.110, ""),
]


# TIMES columns: day in a filled circle (white bold number), hh:mm and the
# estimated average speed in the same colour
TIME_COLORS = {"t_fast": "#0054ff", "t_slow": "#111111", "t_cutoff": "#d9261c"}


def _hours(c):
    """Hours since the start of day 0 of a time cell {d, t}; a missing day counts as day 1."""
    h, m = (int(x) for x in c["t"].split(":"))
    return (c["d"] or 1) * 24 + h + m / 60


def cutoff_time(times, km):
    """The cut-off {d, t} entered for the checkpoint at `km` (within 300 m, the
    nearest one), or None. The start has none."""
    best = None
    for key, v in (times or {}).items():
        c = v.get("cutoff")
        k = float(key)
        if c and k > 0.3 and abs(k - km) <= 0.3 and (best is None or abs(k - km) < abs(best[0] - km)):
            best = (k, c)
    return best[1] if best else None


def cutoff_text(c, prefix=True):
    """"CUT-OFF D-2 11:30" (or "D-2 11:30" without the word) for a cut-off {d, t}."""
    day = tt("pdf.day_badge", day=c["d"]) if c.get("d") else ""
    return " ".join(x for x in ((tt("pdf.cutoff_word") if prefix else ""), day, c["t"]) if x)


def time_cells(rows, times):
    """{km key: {fast|slow|cutoff: {d, t, speed}}} for the waypoint rows (boundary
    rows skipped). speed (km/h) is the distance from the nearest earlier waypoint
    that has a time in the same column — the previous point when it has one —
    divided by the elapsed time between the two; None if there is none or the
    time doesn't advance."""
    out = {}
    for field in ("fast", "slow", "cutoff"):
        last = None  # (km, hours) of the last waypoint with a time in this column
        start = True
        for r in rows:
            if r.get("boundary"):
                continue
            is_start, start = start, False  # the start has a start time (Faster/Slower) but no cut-off
            c = None if (is_start and field == "cutoff") else times.get(f"{r['km']:.2f}", {}).get(field)
            if not c:
                continue
            hrs = _hours(c)
            speed = None
            if last and hrs > last[1] and r["km"] > last[0]:
                speed = (r["km"] - last[0]) / (hrs - last[1])
            out.setdefault(f"{r['km']:.2f}", {})[field] = dict(c, speed=speed)
            last = (r["km"], hrs)
    return out


def _round_rect(x, y, w, h, r):
    """Rounded-rectangle outline as a list of (x, y) points, in inches."""
    pts = []
    for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for k in range(7):
            a = np.radians(a0 + 15 * k)
            pts.append((cx + r * np.cos(a), cy + r * np.sin(a)))
    return pts


def draw_time_cell(ax, info, color, cx, cy, row_h, size, w_in, h_in, font_kw, label=None):
    """Day badge (rounded rectangle, white bold number) + hh:mm, with the km/h
    under the hh:mm and left-aligned with it; centred on (cx, cy), axes
    fractions. Badge and time have fixed widths so they line up down the column.
    `label` (the start row: "Start time") goes in front, in the same line;
    `info` may then be None (label only, to write the time in by hand)."""
    renderer = ax.figure.canvas.get_renderer()
    wide = lambda t: (t.get_window_extent(renderer).width) / ax.figure.dpi / w_in  # noqa: E731
    lw = 0.0
    if label:
        probe = ax.text(0, cy, label, fontsize=size * 0.85, fontweight=600, **font_kw)
        lw = wide(probe); probe.remove()
    lgap = 0.06 / w_in if label else 0.0
    if info is None:
        ax.text(cx, cy, label, fontsize=size * 0.85, color=color, fontweight=600, ha="center", va="center", **font_kw)
        return
    two = info["speed"] is not None
    ty = cy + (row_h * 0.17 if two else 0)
    probe = ax.text(0, ty, "00:00", fontsize=size, fontweight=600, **font_kw)
    tw = wide(probe); probe.remove()
    day = info["d"]
    # same badge size for every day (1..10): sized for the 2-digit case
    bh_in = min(row_h * h_in * 0.46, size / 72 * 1.6)
    bw = bh_in * 2.1 / w_in
    gap = 0.03 / w_in
    x0 = cx - (lw + lgap + (bw + gap if day else 0) + tw) / 2
    if label:
        ax.text(x0, ty, label, fontsize=size * 0.85, color=color, fontweight=600, ha="left", va="center", **font_kw)
        x0 += lw + lgap
    if day:
        pts = _round_rect(x0 * w_in, ty * h_in - bh_in / 2, bw * w_in, bh_in, bh_in * 0.22)
        ax.add_patch(Polygon([(px / w_in, py / h_in) for px, py in pts], closed=True, facecolor=color, edgecolor="none"))
        ax.text(x0 + bw / 2, ty, tt("pdf.day_badge", day=day), fontsize=bh_in * 72 * 0.56, color="white", fontweight="bold",
                ha="center", va="center_baseline", **font_kw)
    tx = x0 + (bw + gap if day else 0)
    ax.text(tx, ty, info["t"], fontsize=size, color=color, fontweight=600, ha="left", va="center", **font_kw)
    if two:
        ax.text(tx, cy - row_h * 0.27, tt("pdf.speed", v=fnum(info["speed"], 1)), fontsize=size * 0.68, color=color,
                ha="left", va="center", **font_kw)


def build_table_page(num, ctx):
    """Vector-only waypoint-table page for ctx["sheets"][num - 1] — a
    part table (after its map page) or the final table of all points."""
    sheet = ctx["sheets"][num - 1]
    fig = plt.figure(figsize=PAGE_SIZE_IN)
    fig.patch.set_alpha(0.0)
    gs = gridspec.GridSpec(4, 1, height_ratios=HEIGHT_RATIOS, **GRID)
    ax_h = fig.add_subplot(gs[0])
    _hb, _hi = header_rects()
    ax_h.set_position([_hi[0], _hi[1], _hi[2] - _hi[0], _hi[3] - _hi[1]])
    draw_header(ax_h, ctx,
                *table_header_cells(sheet, ctx["data"], ctx["edges"], ctx["custom_split"], ctx["pois_all"]))

    # table fills the map + profile rows
    top = fig.add_subplot(gs[1]).get_position()
    bottom = fig.add_subplot(gs[2]).get_position()
    for a in fig.axes[1:]:
        a.remove()
    gap = 0.10 / PAGE_SIZE_IN[1]  # air between the header chips and the table
    ax = fig.add_axes([top.x0, bottom.y0, top.width, top.y1 - gap - bottom.y0])
    ax.axis("off"); ax.patch.set_alpha(0.0)
    ax.set_xlim(0, 1); ax.set_ylim(0, 1)

    rows = sheet["rows"]
    wt = waypoint_table(ctx["data"], ctx["pois_all"])
    tcells = time_cells(wt, ctx["data"].get("times") or {})
    start_key = f"{next(r for r in wt if not r.get('boundary'))['km']:.2f}"
    w_in = top.width * PAGE_SIZE_IN[0]
    height_in = (top.y1 - gap - bottom.y0) * PAGE_SIZE_IN[1]
    head_h = TABLE_HEAD_IN / height_in                          # axes fraction
    row_h = TABLE_ROW_IN / height_in                            # fixed: same on every table page
    size = TABLE_FONT_PT                                        # pt, same on every table page
    font_kw = dict(fontfamily=[ctx["style"]["label_font"], "DejaVu Sans"]) if ctx["style"]["label_font"] else {}
    max_chars = int(TABLE_COLUMNS[0][2] * top.width * PAGE_SIZE_IN[0] * 72 / (size * 0.55))

    xs = np.concatenate([[0], np.cumsum([c[2] for c in TABLE_COLUMNS])])
    pad = 0.006
    band_h = head_h * 0.38  # group band: room above and below the label
    ax.add_patch(plt.Rectangle((0, 1 - head_h), 1, head_h, facecolor=INK, edgecolor="none"))
    ax.add_patch(plt.Rectangle((xs[1], 1 - band_h), 1 - xs[1], band_h, facecolor=BLUE, edgecolor="none"))
    for k0, k1, label in TABLE_GROUPS:
        ax.text((xs[k0] + xs[k1]) / 2, 1 - band_h / 2, tt(label), color="white", fontsize=6.5,
                fontfamily=DISPLAY_FONT, fontweight="bold", ha="center", va="center_baseline")
        if k0 > 1:
            ax.plot([xs[k0]] * 2, [1 - band_h, 1 - head_h], color=BLUE, linewidth=0.8)
    cell_y = 1 - band_h - (head_h - band_h) / 2
    for (key, _, _, _), x0, x1 in zip(TABLE_COLUMNS, xs[:-1], xs[1:]):
        label = head_short(key)
        ax.text((x0 + x1) / 2, cell_y if key != "name" else 1 - head_h / 2, label,
                color="white", fontsize=9, fontfamily=DISPLAY_FONT, fontweight=600,
                ha="center", va="center", linespacing=1.0)
    for i, r in enumerate(rows):
        y1 = 1 - head_h - i * row_h
        has_cutoff = not r["boundary"] and "cutoff" in tcells.get(f"{r['km']:.2f}", {})
        if has_cutoff:
            ax.add_patch(plt.Rectangle((0, y1 - row_h), 1, row_h, facecolor=CUTOFF_TINT, edgecolor="none"))
        elif i % 2:
            ax.add_patch(plt.Rectangle((0, y1 - row_h), 1, row_h, facecolor=ZEBRA, edgecolor="none"))
        ax.plot([0, 1], [y1 - row_h] * 2, color=HAIRLINE, linewidth=0.4)
        for (key, _, _, fmt), x0, x1 in zip(TABLE_COLUMNS, xs[:-1], xs[1:]):
            if fmt == "":  # TIMES column: the entered time (and speed), or empty to write in
                if not r["boundary"] and f"{r['km']:.2f}" == start_key:
                    # start row: one merged, centred "Start time" cell over Faster + Slower + Cut-off
                    if key == "t_fast":
                        xe = xs[[c[0] for c in TABLE_COLUMNS].index(key) + 3]
                        draw_time_cell(ax, tcells.get(start_key, {}).get("fast"), TIME_COLORS["t_fast"],
                                       (x0 + xe) / 2, y1 - row_h / 2, row_h, size, w_in, height_in, font_kw,
                                       label=tt("pdf.start_time"))
                    continue
                info = None if r["boundary"] else tcells.get(f"{r['km']:.2f}", {}).get(key[2:])
                if info:
                    draw_time_cell(ax, info, TIME_COLORS[key], (x0 + x1) / 2, y1 - row_h / 2, row_h, size,
                                   w_in, height_in, font_kw)
                continue
            v = r[key]
            if has_cutoff and key == "name":  # red box, white name
                ax.add_patch(plt.Rectangle((x0 + pad / 2, y1 - row_h + row_h * 0.12), x1 - x0 - pad, row_h * 0.76,
                                           facecolor=CUTOFF_RED, edgecolor="none"))
            if fmt is None:
                text = v if len(v) <= max_chars else v[:max_chars - 1].rstrip() + "…"
            else:
                text = "–" if v is None else fnum(v, int(fmt[3]))  # fmt is "{:.Nf}"
            # every value centred in its cell: baseline placed so the digits' height (~0.7 em) is centred,
            # the same for bold and regular
            ax.text((x0 + x1) / 2, y1 - row_h / 2 - 0.35 * size / 72 / height_in, text, fontsize=size,
                    ha="center", va="baseline",
                    color="white" if has_cutoff and key == "name" else MUTED if r["boundary"] else INK,
                    fontstyle="italic" if r["boundary"] else "normal",
                    fontweight="bold" if key in ("name", "km") else "normal", **font_kw)
    # light separators: between the name column and the three groups
    y_end = 1 - head_h - len(rows) * row_h
    for k in (g[0] for g in TABLE_GROUPS):
        ax.plot([xs[k], xs[k]], [y_end, 1], color=GROUP_RULE, linewidth=0.5)
    start_top = 1 - head_h - row_h if rows and not rows[0]["boundary"] and f"{rows[0]['km']:.2f}" == start_key else None
    for k in range(TABLE_GROUPS[-1][0] + 1, TABLE_GROUPS[-1][1]):
        if start_top is None:
            ax.plot([xs[k], xs[k]], [y_end, 1 - band_h], color=GROUP_RULE, linewidth=0.3)
        else:  # the start row is one merged cell: no divider through it
            ax.plot([xs[k], xs[k]], [1 - head_h, 1 - band_h], color=GROUP_RULE, linewidth=0.3)
            ax.plot([xs[k], xs[k]], [y_end, start_top], color=GROUP_RULE, linewidth=0.3)
    if not rows:
        ax.text(0.5, 1 - head_h - 0.05, tt("pdf.no_waypoints"), ha="center", va="top", fontsize=9, color=MUTED)

    ax_f = fig.add_subplot(gs[3])
    fx0, fy0, fx1, fy1 = footer_rect()
    ax_f.set_position([fx0, fy0, fx1 - fx0, fy1 - fy0])
    draw_footer(ax_f, ctx, num)
    return fig


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data_pkl", help="Output of parse_gpx.py")
    ap.add_argument("basemap_dir", help="Output folder of fetch_basemap.py (contains pageN_raw.jpg + bounds.json)")
    ap.add_argument("--pages", type=int, default=4,
                     help="Only used for basemap dirs older than bounds.json page edges (d0/d1); "
                          "the page split is otherwise read from bounds.json (default: 4)")
    ap.add_argument("--race-title", default=None, help="Override the header race title (default: guessed from filename)")
    ap.add_argument("--logo", default=None, help="Event logo image file, drawn left of the title in the header")
    ap.add_argument("--lang", default="en", help="Language of the text in the PDF (code of a locales/*.json file)")
    ap.add_argument("--out-dir", default=None, help="Output folder for the two intermediate PDFs (default: work/)")
    ap.add_argument("--style", default=None,
                     help="JSON file overriding DEFAULT_STYLE (label font, line widths, colour scale, label offsets)")
    ap.add_argument("--no-part-tables", action="store_true",
                     help="Don't add a waypoint-table page after each map page")
    ap.add_argument("--no-final-table", action="store_true",
                     help="Don't add the final waypoint table of all points")
    ap.add_argument("--no-tables", action="store_true", help="Neither of the two")
    args = ap.parse_args()
    i18n.set_language(args.lang)  # before build_sheets: row names such as "Part 2 start" are translated

    data_pkl = Path(args.data_pkl)
    with open(data_pkl, "rb") as f:
        data = pickle.load(f)

    basemap_dir = Path(args.basemap_dir)
    with open(basemap_dir / "bounds.json") as f:
        basemap_bounds = {int(k): v for k, v in json.load(f).items()}
    basemap_imgs = {p: np.asarray(Image.open(basemap_dir / f"page{p}_raw.jpg")) for p in basemap_bounds}

    provider_meta_path = basemap_dir / "provider.json"
    if provider_meta_path.exists():
        with open(provider_meta_path) as f:
            attribution = json.load(f)["attribution"]
    else:
        # Older basemap_dir from before provider.json existed — fall back
        # to the OpenTopoMap default that fetch_basemap.py used exclusively.
        attribution = "Map data (c) OpenStreetMap contributors, SRTM | Map style (c) OpenTopoMap (CC-BY-SA)"

    pois_all = [(km, clean_name(name), plat, plon, pele) for (km, name, plat, plon, pele) in data["pois"]]

    grad_all = track_gradient(data)
    style = load_style(args.style)
    if style["grade_max"]:
        grad_vmax = float(style["grade_max"])
    else:
        grad_vmax = float(np.clip(np.percentile(np.abs(grad_all), 97), *GRADIENT_VMAX_CLIP))
    cmap = (LinearSegmentedColormap.from_list("custom_grade", style["grade_colors"])
            if style["grade_colors"] else CMAP)
    norm = Normalize(vmin=-grad_vmax, vmax=grad_vmax)
    if style["grade_bins"]:
        cmap, norm = binned_scale(cmap, style["grade_bins"])

    pages_sorted = sorted(basemap_bounds)
    if all("d0" in basemap_bounds[p] for p in pages_sorted):
        # the split fetch_basemap actually used (equal or --splits)
        edges = np.array([basemap_bounds[p]["d0"] for p in pages_sorted]
                         + [basemap_bounds[pages_sorted[-1]]["d1"]])
    else:
        edges = np.linspace(0, data["total_dist_km"], args.pages + 1)
    n_pages = len(edges) - 1
    custom_split = any(basemap_bounds[p].get("split") == "custom" for p in pages_sorted)

    ctx = dict(
        data=data, n_pages=n_pages, edges=edges, custom_split=custom_split, grad_all=grad_all,
        sheets=build_sheets(data, pois_all, edges,
                            part_tables=not (args.no_tables or args.no_part_tables),
                            final_table=not (args.no_tables or args.no_final_table)),
        cmap=cmap, norm=norm, basemap_bounds=basemap_bounds, basemap_imgs=basemap_imgs,
        profile_ele=smooth_elevation(data["dist"], data["eles"], style["profile_smooth_m"]),
        cum_gain=track_cum_gain(data),
        race_title=args.race_title or data.get("race_title", "Roadbook"),
        pois_all=pois_all, attribution=attribution, style=style,
        logo=load_logo(args.logo),
    )

    slug = data_pkl.stem.replace("_data", "")
    out_dir = Path(args.out_dir) if args.out_dir else WORK_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    raster_pdf = out_dir / f"{slug}_raster.pdf"
    vector_pdf = out_dir / f"{slug}_vector.pdf"

    # map_rects is keyed by vector-PDF page (1-based); "basemap" names the
    # pageN_raw.jpg to place there. Table pages have no entry (no basemap).
    map_rects = {}
    with PdfPages(raster_pdf) as pdf_r, PdfPages(vector_pdf) as pdf_v:
        for num, sheet in enumerate(ctx["sheets"], start=1):
            if sheet["kind"] == "map":
                page = sheet["page"]
                fig_r, _ = build_page("raster", page, ctx)
                pdf_r.savefig(fig_r)
                plt.close(fig_r)

                fig_v, map_rect = build_page("vector", page, ctx)
                map_rects[num] = dict(map_rect, basemap=page + 1)
            else:
                fig_v = build_table_page(num, ctx)
            pdf_v.savefig(fig_v, transparent=True)
            plt.close(fig_v)

    map_rects_path = basemap_dir / "map_rects.json"
    with open(map_rects_path, "w") as f:
        json.dump(map_rects, f, indent=2)

    n_tables = sum(s["kind"] != "map" for s in ctx["sheets"])
    print(f"Rendered {n_pages} map pages + {n_tables} waypoint-table pages "
          f"(grad_vmax={grad_vmax:.1f}%)")
    print(f"  raster -> {raster_pdf}  (low-res preview only)")
    print(f"  vector -> {vector_pdf}")
    print(f"  map rects -> {map_rects_path}  (used by merge_layers.py to place full-res JPGs)")


if __name__ == "__main__":
    main()
