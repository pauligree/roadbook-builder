# Roadbook Builder

Turns a GPX track into a print-ready, multi-page A4 roadbook PDF: a real
OpenTopoMap basemap, the track colored by steepness (blue = descending, red =
climbing), waypoints pulled straight from the GPX, an elevation/gradient
profile, and a two-layer PDF (raster basemap + vector track/text) that opens
in Illustrator as separate, editable layers.

This is a standalone local version of a pipeline originally prototyped inside
a sandboxed AI coding session (see `PROCESS_NOTES.md` if you want the full
story of how it was built and why it looks the way it does). Running it here,
on your own machine, is actually **better** than that original prototype:
your machine has normal internet access, so basemap tiles are downloaded
directly — no browser workaround, and no ~1500px resolution cap. You can
push `--zoom` as high as you want for genuinely sharp print output.

## 1. One-time setup

Requires Python 3.10+ and git.

```bash
cd ~
git clone https://github.com/pauligree/roadbook-builder.git
cd roadbook-builder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

To come back later in a new terminal session, you only need:

```bash
cd ~/roadbook-builder
source .venv/bin/activate
```

## 2. Running it

Drop a GPX file into `input/`, then:

```bash
python -m roadbook.run_pipeline "input/TOR450 Tor des Glaciers T1 V7.0 START - Rif. Sella - UP2025.gpx"
```

That single command runs all four steps and writes the final PDF to
`output/<slug>_roadbook.pdf`. Useful flags:

```bash
python -m roadbook.run_pipeline input/mytrack.gpx \
    --pages 4 \                 # how many A4 pages to split the track into
    --zoom 13 \                 # tile zoom — controls label style/detail, not sharpness (see below)
    --race-title "TOR450 - TOR DES GLACIERS" \   # overrides the auto-guessed header title
    --waypoint-radius-m 60 \    # how close a GPX <wpt> must be to the track to be shown
    --lang it                   # language of the PDF text: en (default), it, ... (webapp/static/locales/)
```

First run on a new machine will be slow-ish (downloading tiles); re-runs with
the same GPX are instant to re-render if you only change styling — see §4.

### Running the steps individually

Useful when tweaking one stage without re-downloading tiles:

```bash
python -m roadbook.parse_gpx      input/mytrack.gpx
python -m roadbook.fetch_basemap  work/mytrack_data.pkl --pages 4 --zoom 13
python -m roadbook.render_pages   work/mytrack_data.pkl work/mytrack_basemaps --pages 4
python -m roadbook.merge_layers   work/mytrack_vector.pdf work/mytrack_basemaps output/mytrack_roadbook.pdf
```

`work/` holds everything intermediate (parsed GPX cache, basemap tiles, the
two un-merged PDFs) so you can re-run just the rendering step after a style
change without re-fetching tiles. `output/` holds only the final deliverables.

## 2b. Web app

A local browser UI on top of the same pipeline — pick a GPX, tweak options,
see a live schematic preview of every page (no tiles fetched), then render
the real PDF. See `PLAN.md` for where this is heading (Mac app, iPad/iPhone).
New here? Press **Tour** in the top bar: a short guided walkthrough of the
main controls (it also starts by itself the first time; leave it with Skip, ✕
or Esc, restart it any time).

```bash
pip install -r requirements.txt     # adds fastapi/uvicorn
python -m webapp.server
# open http://127.0.0.1:8000
```

- **Overview** tab: whole track coloured by grade, each page's exact
  (tile-snapped) map area, elevation profile split by page. Click a page box.
- **Page layout** tab: A4 wireframe with the same geometry `render_pages.py`
  uses — header text, aspect-correct map panel, labels, profile, footer — plus
  tile count and approximate print ppi for the chosen zoom.
- **Final PDF** tab: the rendered roadbook, once you press *Render roadbook*.
- **Event logo:** under *Basics*, drop a PNG / JPG / WebP / GIF / SVG on the
  dashed area (or *Upload…*). The logo goes top left in the page header,
  before the title, and is kept in the logo library (`logos/`, gitignored) so
  every track with the same race title reuses it. No logo = the plain header.
- **Times:** *Times* (tab bar) holds Faster / Slower / Cut-off times per
  waypoint, by day and hour; *Fill estimate* computes them from a start time
  and a pace. They are printed in the waypoint tables. A checkpoint with a
  Cut-off time is highlighted in red: its table row, and its label on the map and
  in the elevation profile, which also carry the cut-off time.
- **Languages:** the web app is available in English and Italian; the
  selector in the top bar switches it live and is remembered (the first visit
  follows the browser's language). Texts live in `webapp/static/locales/<code>.json`
  (BCP 47 codes, flat `key: message` files, `{name}` placeholders, plurals as
  `key_one` / `key_other`); `locales/index.json` lists the languages offered. To add
  one, copy `en.json` to e.g. `fr.json`, translate the values and add
  `{ "code": "fr", "name": "Français" }` to `index.json`: missing keys fall back to
  English. The text printed in the PDF uses the same files (keys `pdf.*`): pick
  its language under *Basics → PDF language* (default: the interface language),
  or `--lang it` on the command line. Numbers follow the language (`13,7 km`);
  `index.json` also says each language's decimal and thousands separators. Only the
  canvas preview and server messages stay English.
- **Layout:** the sidebar sections can be dragged into your preferred order;
  below 900 px wide they become bottom sheets (phone / small tablet).
- **Race presets:** the *Race preset* box at the top of Options saves the
  whole option set (pages, zoom, provider + style ID, tables, race title,
  radius, style) under a name, e.g. `TORX 2026`, as `presets/<name>.json`
  (gitignored). Picking a preset loads it; *Save* with an existing name
  overwrites it. API keys are never stored in presets. Per-track settings —
  custom page splits and moved labels — stay with the GPX, not the preset.
- **Batch render:** open *Batch render* under the render button, tick the
  tracks (a folder's checkbox ticks the whole folder) and press *Render N
  tracks*. They render one after another with the current options — pick a
  race preset first — in list order, each with its own custom split and moved
  labels. A failing track doesn't stop the rest. With *Also merge into one
  PDF* the successful ones are combined into `output/<race title>_ALL.pdf`,
  like the CLI's `--merge` (one shared layer pair for the whole book).
- **Deleting files:** click the **×** button beside a GPX or an output PDF, then
  **Delete?** to confirm. Files go to the macOS Trash, not straight to oblivion.

**Desktop launcher.** `scripts/make_desktop_app.sh` creates
`~/Desktop/Roadbook Builder.app`: double-click starts the server in the
background (if not already running; log in `work/server.log`) and opens the
app in your default browser. If the project lives inside a protected folder
(e.g. `~/Documents`), first launch may ask to allow access to it — click
*Allow*. Stop the server with
`scripts/launch.sh --stop`. Re-run the script if you move the project folder.

GPX files are listed from `input/` and `input-TORX/`; uploads go to `input/`.
Renders run one at a time and write to `output/` exactly like the CLI.

## 3. Choosing a zoom level

**Two different things are easy to confuse here — zoom does not control
label size.** Every page shows a *fixed* real-world area (set by how the
track is split into pages, not by zoom) squeezed into a *fixed* print
panel, so the map scale (real meters per printed inch) never changes with
zoom. What zoom actually selects is *which pre-designed map style
renders*: low zoom pulls in the tile provider's decluttered "regional
overview" style — fewer labels, each with more visual weight, meant to be
read at a glance. High zoom pulls in the "close-up navigation" style —
more real detail (minor trails, spot elevations, dense contour numbers)
but many small labels packed tightly, meant for viewing a tiny area. Force
that high-zoom style to cover several km on one A4 page and everything
shrinks to fit.

**So: lower `--zoom` for bigger-looking native labels. Raise it for more
real terrain detail** (extra trails, finer contour intervals) **at the
cost of denser, smaller text.** Each level up roughly quadruples tile
count/download time/disk use for the same area, and (independently)
roughly doubles embedded print resolution:

| zoom | feel | approx. print ppi (non-retina / retina) |
|---|---|---|
| 13 (default) | decluttered overview style, biggest native labels | ~90 / ~180 |
| 14 | a bit more trail/contour detail | ~180 / ~360 |
| 15 | noticeably denser labels | ~360 / ~720 |
| 16+ | close-up navigation style — small, packed labels | ~720+ / ~1440+ |

(ppi figures assume a page covering ~9km printed into a ~7.5in map panel —
your actual numbers scale with however much ground your page covers.)

13 is the default: at any reasonable zoom the embedded resolution is
already well past print quality (300ppi), so the label-size/detail
tradeoff above — not sharpness — is what actually drives your choice.
Raising zoom does **not** fix small text; if anything it makes native
labels smaller. The vector-layer text this pipeline draws itself
(waypoint names, header, footer — see `render_pages.py`'s font-size
constants) is unaffected either way, since that's independent real vector
type, not part of the fetched basemap image.

The merged PDF embeds `page{N}_raw.jpg` directly at its native fetched
resolution (see §5, "Resolution") — so whatever `--zoom` you fetch at is
exactly what ends up in the final print file, no extra downsampling in
between.

### Retina/HiDPI tiles via `--provider mapbox` or `--provider maptiler`

OpenTopoMap (the default provider when no MapTiler key is configured — see
`config.local.json` below) does not serve a genuine `@2x` tile
variant — its tiles come at one fixed pixel density regardless of screen
DPI (confirmed against the OSM wiki's tile provider comparison, which
lists retina support explicitly for other providers but not for
OpenTopoMap).

If you have a Mapbox access token, `fetch_basemap.py` can pull genuinely
higher-density tiles from Mapbox's Static Tiles API instead — the same
labels rendered sharper/crisper (not bigger — see §3 above for what
actually controls apparent label size), not an interpolated upscale:

```bash
python -m roadbook.run_pipeline input/mytrack.gpx --provider mapbox --api-key pk.xxxxxxxx
# or, to avoid putting the token on the command line / in shell history:
export MAPBOX_ACCESS_TOKEN=pk.xxxxxxxx
python -m roadbook.run_pipeline input/mytrack.gpx --provider mapbox
```

Notes:

- Default style is `mapbox/outdoors-v12` (contours, trails, terrain shading
  — the closest match to OpenTopoMap's look). Override with `--mapbox-style
  your-username/your-style-id` if you've built a custom style in Mapbox
  Studio.
- Tiles are requested at `tilesize=256` + `@2x`, i.e. genuine 512×512px
  retina tiles on the exact same tile grid `--zoom` already uses for
  OpenTopoMap — no other tile math changes. Mapbox's own docs note this
  costs **4x the API requests** of their default 512px tiles for the same
  area (their default trades off request volume against pixel density
  differently); check your plan's request quota if you're batch-processing
  many sectors. See [Mapbox's Static Tiles
  pricing](https://docs.mapbox.com/api/maps/static-tiles/#static-tiles-api-pricing).
- **Attribution is stricter than OpenTopoMap's.** OpenTopoMap only needs the
  on-map credit line this pipeline already draws. Mapbox's terms for
  [static/print
  use](https://docs.mapbox.com/help/dive-deeper/attribution/#static--print)
  require the text `© Mapbox, © OpenStreetMap` near the image at minimum —
  the pipeline sets this automatically when `--provider mapbox` is used —
  but printed/distributed roadbooks (e.g. handed out at a race) may fall
  under different terms than personal use. This isn't legal advice — check
  Mapbox's [attribution guide](https://docs.mapbox.com/help/dive-deeper/attribution/)
  and [terms of service](https://www.mapbox.com/tos/) against your actual
  distribution plan before printing at scale.
- A bad or missing token fails fast with a clear error before any tiles are
  fetched, rather than silently producing a blank basemap.

**MapTiler is also supported**, same idea, different account/API:

```bash
export MAPTILER_API_KEY=xxxxxxxx
python -m roadbook.run_pipeline input/mytrack.gpx --provider maptiler
```

- Default map ID is `topo-v4`. MapTiler occasionally renames/reversions
  its style catalog — if you get a `404 Style not found` error, check
  [cloud.maptiler.com/maps/](https://cloud.maptiler.com/maps/) (in your
  MapTiler account) for the current outdoor map's ID and pass it with
  `--maptiler-map-id`.
- To avoid exporting the key every time, put it (and optionally your own
  map ID) in `config.local.json` at the project root — gitignored, used by
  both the CLI and the web app when no `--api-key` / env var is given:
  `{"maptiler": {"api_key": "xxxx", "style_id": "<map id>"}}`
  Easiest: `cp config.local.example.json config.local.json`, then edit it.
  With a MapTiler key configured (here or via the env var), **maptiler
  becomes the default provider** for both the CLI and the web app.
- Also requests genuine 512×512px `@2x` retina tiles on the same tile grid
  as OpenTopoMap — no other tile math changes.
- Attribution requirement is `© MapTiler © OpenStreetMap contributors`
  (set automatically); check MapTiler's own
  [attribution guide](https://docs.maptiler.com/guides/map-design/attribution/add-attribution/)
  and [terms](https://www.maptiler.com/terms/) before printing/distributing
  at scale, same caveat as Mapbox above.
- Same fail-fast behavior on a missing/bad key or a bad map ID.

## 4. Customizing the look

Edit the constants near the top of `roadbook/render_pages.py`, then just
re-run the render + merge steps (no need to re-fetch tiles):

```python
GRADIENT_SMOOTH_WINDOW = 11        # raise if the color looks noisy on GPS jitter
GRADIENT_VMAX_CLIP = (15, 35)      # % grade mapped to full blue/full red
GRADIENT_COLORS = [...]            # blue -> purple -> red ramp (CMAP is built from it)
```

Page geometry (`HEIGHT_RATIOS`: header / map / profile / footer, table row
height and font) lives in `roadbook/layout.py`, shared with the web preview.

Then:

```bash
python -m roadbook.render_pages work/mytrack_data.pkl work/mytrack_basemaps --pages 4
python -m roadbook.merge_layers work/mytrack_vector.pdf work/mytrack_basemaps output/mytrack_roadbook.pdf
```

### Page split (`--splits`)

By default the track is cut into `--pages` equal-distance pages. To end
pages at specific points instead (e.g. at refuges), pass the distances in
km — the page count becomes the number of splits + 1:

```bash
python -m roadbook.run_pipeline input/mytrack.gpx --splits 11.95,139.16
```

The web app does the same from the *Waypoints* list, which has two columns of
checkboxes: *Show* (the point appears on map, profile and tables) and *Page end*
(a page ends there). Ticking a *Page end* switches to the custom split, starting
from the current pages; the page bounds depend only on that second selection. Each page header carries a subtitle: `km 41.5 →
km 83.0` for an equal split, the start/end waypoint names (`Rif. Bonatti →
Rif. Deffeyes`) for a custom one. Either way, each page's map is sized to fill the
whole map panel (no blank bands) — the basemap box is grown to the panel's
proportions around the page's track — and the map itself runs under the whole
sheet (see *Page design* below).

### Page design

The basemap covers the full A4 sheet; header, elevation profile, map legend
and north mark sit on translucent white boxes so they stay readable over it.
The header carries the optional event logo (a square at the left), the title
and sector line, the blue km-range badge and a row of figure chips (sector
n/N, distance, D+, D-, min/max elevation). Numbered waypoint pins match the
numbers on the profile. Small arrows along the route, one per centimetre of
paper and coloured like the track under them, show the direction of travel.
Table pages share the header and footer and use one fixed row font (7.5 pt) on
every page. Choosing `--logo <name>` (a file in `logos/`) from the CLI or the
*Event logo* field in the web app adds the logo.

### Overlap and map scale (`--overlap-km`, `--same-scale`)

Each map also shows the first/last 0.5 km of the neighbouring parts, dashed
and faded, so the hand-over between pages is easy to follow (profile,
stats and waypoints still cover only the page's own part). Change it with
`--overlap-km 1` or turn it off with `--overlap-km 0`.

Every page's map is normally zoomed to fit its own part, so the scale varies
from page to page. `--same-scale` prints every map page at the largest
page's scale instead (smaller parts simply get more surrounding terrain),
which keeps distances on the map comparable between pages. The web app has
both under Options and shows the resulting scale (`Map scale ≈ 1:64,000`).

**Fixed print scale.** `--print-scale 25000` (or 50000, ...) prints every
map at exactly 1:25,000 and works out the page count itself: as few pages
as possible with each part's track (plus the overlap and a margin for
labels) on its map — an equal-distance split when one fits, otherwise each
page filled as far as it goes. `--pages` is then ignored; `--splits` still
wins, with a warning for any page whose track doesn't fit at that scale.
The scale bar shows the scale (`1 km · 1:25,000`). A big scale needs a
higher `--zoom` to stay sharp (1:25,000 → zoom 15 or so); the web app's
zoom note shows the resulting print ppi. Web app: *Map scale* under Options.

### Basemap look (`--saturation`, `--lighten`, `--hillshade`)

Busy topo maps can drown the coloured track. `--saturation 0.5` mutes the
basemap's colours (0 = greyscale), `--lighten 0.3` fades it towards white.
`--hillshade 0.6` adds relief shading computed from the open
[Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) on AWS (no
key; cached in `work/tiles/terrarium/` like map tiles; credited in the
attribution line). Useful on styles without their own relief, or to
strengthen it. Applied to the page images only — cached tiles stay as
served, so changing these never re-downloads the map. Web app: three
sliders under Options (final PDF only; the preview has no basemap).

### Waypoint tables

Two kinds of table page, both on by default:

- **After each map page** (`--no-part-tables` to turn off): that part's
  points, with the map page's header repeated (title, sector line +
  subtitle, stats). When a page edge isn't at a waypoint (equal-distance
  split), italic *Part N start* / *Part N end* rows mark it, so the rows
  chain from the page start to the page end.
- **Final table** (`--no-final-table`): every point on the track, with a
  header covering the whole track.

Columns: point name, km from start, km / D+ / D- from the previous point,
D+ / D- to the next point, D+ / D- from the start. Rows are the GPX
waypoints plus track start and finish; "previous" and "next" run along the
whole track, also across part breaks. D+/D- use the same elevation sums as
the header stats (see *D+ / D-* below). A list longer than a page (about 35 rows at the fixed
row height) continues on another page.
Table pages carry no basemap. Web app: two checkboxes under Options; in
*Page layout*, ‹ › step through every page in print order and the
*All points* chip jumps to the final table.

### D+ / D-

Elevation gain and loss (header stats, waypoint tables, cumulative D+ on the
profile) are computed as [gpx.studio](https://github.com/gpxstudio/gpx.studio)
does (`gpx-rs/src/core/statistics/compute.rs`, MIT): the profile's turning
points (summits, cols, valley floors) are found with Douglas-Peucker on
distance/elevation at 20 m and keep their real elevation; between two of them
each point is averaged with the points within 100 m of track distance; D+ / D-
are the sums of the smoothed rises and drops. A raw sum of every elevation
step grows with GPS noise, and a per-step threshold (e.g. "ignore steps under
1 m") loses the gentle climbs of a densely sampled track; this stays stable
with both. Constants: `ELE_EXTREMA_TOL_M`, `ELE_SMOOTH_WINDOW_M` in
`roadbook/parse_gpx.py`.

### Hiding waypoints (`--hide-waypoints`)

To leave a GPX waypoint out of the roadbook, pass its km:
`--hide-waypoints 4.3,15.5` drops the waypoint nearest to each value. A
hidden point is not drawn on the map or the profile, has no table row, and
the legs around it are measured straight across it (km / D+ / D- from the
previous point then run to the point before it). It's matched by km, not
name, so on a loop course you can hide one passage of a point and keep the
other. Web app: untick it in the *Waypoints* list under Options (saved per
track, like custom splits and moved labels); *Show all* brings them back.

### Track simplification (`--simplify-m`)

Some GPX files carry a point every metre or two. `--simplify-m 10` thins
the track with Douglas-Peucker: a point is dropped when leaving it out
moves the line by less than 10 m, sideways on the map or in height on the
profile (so summits and cols stay). Only the drawn line changes — the kept
points keep their original km, and distances, D+/D- (headers, tables, the
cumulative D+ line) still come from every GPX point. Web app: *Track
simplification* slider (0 = off), with the resulting point count below it.

### Style file (`--style`)

Label font, line widths, colour scale and hand-placed label positions can
also be set per render with a JSON file — this is what the web app's
*Style* panel sends:

```json
{
  "label_font": "Avenir Next Condensed",
  "track_width": 2.0,
  "profile_width": 1.2,
  "grade_colors": ["#1a9850", "#e6c229", "#d73027"],
  "grade_max": 25,
  "grade_bins": [5, 10, 20],
  "profile_smooth_m": 150,
  "profile_cum_gain": true,
  "label_offsets": {"map:1:12.40": [-90, 20], "prof:1:12.40": [10, -30]}
}
```

```bash
python -m roadbook.run_pipeline input/mytrack.gpx --style mystyle.json
```

Every key is optional (see `DEFAULT_STYLE` in `render_pages.py`).
`label_offsets` keys are `map|prof:<page>:<km of the POI>` (or
`map:<page>:start|end`); values are points from the labelled point to the
label's top-left corner, y down. In the web app you set them by dragging
labels in *Page layout* — they're remembered per GPX file in the browser.

`grade_bins` swaps the smooth colour scale for classes: `[5, 10, 20]` gives
seven — steeper than -20 %, -20 to -10, -10 to -5, -5 to +5 (flat), +5 to
+10, +10 to +20, steeper than +20 — coloured evenly along `grade_colors`
from full descent through flat to full climb (`grade_max` is then
ignored). Distinct steps read far better on paper, and with the black &
white colour preset they become clearly separate greys. The colour bar on
each map turns into the matching legend, with the class edges labelled.
Web app: *Colour steps* under Style.

`profile_smooth_m` draws the elevation profile as a moving average over
that many metres of track, ironing out GPS/DEM jitter (only the drawn
line: stats and tables keep their own D+ / D- smoothing, see *D+ / D-*
above). `profile_cum_gain` adds a dashed line of D+ from the start on a
right-hand axis of the profile. Web app: *Profile smoothing* and
*Cumulative D+ on the profile* under Style.

## 5. Using the output

**Illustrator.** Open the PDF normally. The Layers panel shows two entries:
*Basemap (raster)* and *Track, labels & text (vector)*. Everything in the
vector layer — headers, waypoint names, distances, scale bar, "km" labels —
is real, editable type; the track is real vector paths, colored per segment.
Hide/lock/reorder the layers independently, or select and edit any text/path
directly.

**Printing.** Pages are true A4 (210×297mm) with minimal margins. Print at
**100% / "Actual size"** — the scale bar and grid are only accurate at 1:1.
Don't let the print driver "fit to page."

**Swapping in a different basemap later.** Since the basemap is its own
layer, you can delete it and paste in a higher-res export from QGIS or IGN
Géoportail if you ever need one — as long as you scale/position it to match
the vector layer's page frame, everything else lines up.

**Resolution.** The basemap image in the merged PDF is the raw
`page{N}_raw.jpg` fetched from the tile server, embedded directly at its
native pixel resolution — it is not re-rasterized or downsampled by
matplotlib on the way in. Sharpness in the final PDF is controlled entirely
by `--zoom` in step 2 (see §3); the intermediate `work/*_raster.pdf` is a
low-res preview only and isn't used in the merge.

## 6. GPX filename convention (optional but recommended)

If your GPX filenames follow the pattern used for the TOR450 files —

```
<RACE NAME> T<N> V<version> <START NAME> - <END NAME> - UP<year>.gpx
```

e.g. `TOR450 Tor des Glaciers T2 V7.0 Rif. Sella - Oyace - UP2025.gpx` — the
header/subtitle/footer text is filled in automatically (race name, sector
code, start/end names, revision). Anything that doesn't match this pattern
still works fine; the header just falls back to the bare filename, or you can
force it with `--race-title`.

**Single-page override.** Any filename containing **"backup route"**
(case-insensitive) is always rendered as a single page, ignoring `--pages` —
useful for short alternate/backup route files that don't warrant splitting
across multiple A4 sheets. To add more trigger phrases, edit
`SINGLE_PAGE_FILENAME_MARKERS` at the top of `roadbook/run_pipeline.py`.

## 7. Batch-processing all sectors of a race

Point `run_pipeline` at a **directory** instead of a single file and it scans
it for every `*.gpx` and runs the full pipeline on each one:

```bash
python -m roadbook.run_pipeline input/
python -m roadbook.run_pipeline input/ --pages 4 --zoom 13   # flags apply to every file
```

Each GPX gets its own `work/<slug>_*` intermediates and its own
`output/<slug>_roadbook.pdf`. If one file fails (bad GPX, network hiccup),
the rest of the batch keeps going — a pass/fail summary prints at the end.
`--out` is ignored in directory mode (only meaningful for a single file).

## 8. Tile usage / attribution

Tiles come from OpenTopoMap (built on OpenStreetMap + SRTM data), licensed
CC-BY-SA. The rendered pages always include the required attribution line in
the map's corner — don't remove it if you redistribute the PDFs. The fetch
script sets a descriptive `User-Agent` and uses modest concurrency
(`--workers`, default 4); please don't crank that way up for large batch
jobs.

**Tile cache.** Every downloaded tile is kept in `work/tiles/<provider>/<style>/z/x/y.tile`
and reused by later renders, so re-rendering the same race after tweaking
options fetches nothing new (the console says `N from cache`). Tiles older
than 30 days are downloaded again — maps change, and Mapbox/MapTiler only
allow caching for a limited time. The API key is never stored with them.
Delete `work/tiles/` any time to start fresh, or pass `--no-tile-cache` to
`run_pipeline` / `fetch_basemap` to bypass it for one run.

## 9. Known limitations

- The full-bleed map is built so that the basemap box has exactly the sheet's
  proportions (`layout.expand_box_to_page`), so the track is not distorted;
  `set_aspect("auto")` then just fills the sheet. Tile download grows a little
  with the area outside the map panel.
- Arrows on the route can touch a numbered pin on very tight bends.
- Waypoint labels can occasionally overlap when two POIs are very close
  together (e.g. right at a page's start/end). Cosmetic only.
- Elevation values come straight from the GPX; if your device/track has
  noisy barometric or GPS altitude, consider smoothing the source file first
  (e.g. in GPSBabel) — `GRADIENT_SMOOTH_WINDOW` only smooths the gradient
  *color*, not the profile line's raw shape.

## 10. Folder structure

```
roadbook-builder/
├── README.md                 (this file)
├── requirements.txt
├── input/                    put source .gpx files here (the web app also lists input-TORX/)
├── work/                     intermediates (parsed cache, tiles, un-merged PDFs) — safe to delete, regenerable;
│                             move it with ROADBOOK_WORK_DIR or "work_dir" in config.local.json
├── output/                   final roadbook PDFs
├── presets/                  web app race presets (<name>.json), created on first save
├── logos/                    event logo library (web app / --logo), gitignored
├── scripts/                  launch.sh, make_desktop_app.sh, make_icon.py (desktop launcher)
├── PLAN.md, PROCESS_NOTES.md roadmap and build notes
└── roadbook/
    ├── parse_gpx.py          step 1: GPX -> work/<slug>_data.pkl
    ├── fetch_basemap.py      step 2: tiles -> work/<slug>_basemaps/ (pageN_raw.jpg, bounds.json)
    ├── render_pages.py       step 3: -> work/<slug>_raster.pdf (preview), _vector.pdf,
    │                                    work/<slug>_basemaps/map_rects.json
    ├── merge_layers.py       step 4: raw JPGs + _vector.pdf -> output/<slug>_roadbook.pdf (2 PDF layers)
    ├── run_pipeline.py       runs all four steps in one command
    ├── layout.py             A4 page geometry shared with the web preview
    ├── i18n.py               PDF text language (reads webapp/static/locales/*.json)
    ├── logos.py              event logo library (validation, loading, SVG rasterising)
    ├── config.py             project paths, config.local.json
    └── api.py                analyze()/render() for front-ends
webapp/
    ├── server.py             FastAPI server (python -m webapp.server)
    └── static/               index.html, app.js, i18n.js + locales/ (languages), tour.js (guided tour), style.css (no build step)
```
