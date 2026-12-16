"""
layout.py — A4 page geometry shared by fetch_basemap.py (which sizes each
page's basemap to fill the map panel) and render_pages.py (which lays the
page out). Kept free of matplotlib so fetching doesn't import it.
"""
PAGE_SIZE_IN = (8.27, 11.69)             # A4 portrait
HEIGHT_RATIOS = [0.62, 7.88, 1.3, 0.2]   # header / map / profile / footer
GRID = dict(hspace=0.10, top=0.985, bottom=0.012, left=0.025, right=0.975)


def map_panel_size_in():
    """(width, height) in inches of the GridSpec cell holding the map —
    same arithmetic as matplotlib's GridSpecBase.get_grid_positions."""
    n = len(HEIGHT_RATIOS)
    tot_h = (GRID["top"] - GRID["bottom"]) * PAGE_SIZE_IN[1]
    cell_h = tot_h / (n + GRID["hspace"] * (n - 1))
    h = HEIGHT_RATIOS[1] * cell_h * n / sum(HEIGHT_RATIOS)
    w = (GRID["right"] - GRID["left"]) * PAGE_SIZE_IN[0]
    return w, h


def map_panel_aspect():
    """width / height of the map panel."""
    w, h = map_panel_size_in()
    return w / h


def map_panel_rect():
    """The map panel as (x0, y0, x1, y1) figure fractions, bottom-left origin
    — same arithmetic as matplotlib's GridSpecBase.get_grid_positions. The
    track is fitted inside this rectangle; the basemap itself now spans the
    whole page (see expand_box_to_page) with the text boxes laid over it."""
    n = len(HEIGHT_RATIOS)
    cell_h = (GRID["top"] - GRID["bottom"]) / (n + GRID["hspace"] * (n - 1))
    sep = GRID["hspace"] * cell_h
    norm = cell_h * n / sum(HEIGHT_RATIOS)
    top = GRID["top"] - HEIGHT_RATIOS[0] * norm - sep
    return GRID["left"], top - HEIGHT_RATIOS[1] * norm, GRID["right"], top


def expand_box_to_page(box):
    """Grow a panel-filling lat/lon box (dict with west/east/south/north) to
    the whole sheet, at the same ground scale and with the panel where it is,
    so the basemap covers the full page and the track still sits in the same
    place as before. Linear in lon/lat, like fill_panel."""
    x0, y0, x1, y1 = map_panel_rect()
    lon_f = (box["east"] - box["west"]) / (x1 - x0)   # degrees per page width
    lat_f = (box["north"] - box["south"]) / (y1 - y0)  # degrees per page height
    return dict(box, west=box["west"] - x0 * lon_f, east=box["east"] + (1 - x1) * lon_f,
                south=box["south"] - y0 * lat_f, north=box["north"] + (1 - y1) * lat_f)


def panel_bounds(bounds):
    """Inverse of expand_box_to_page: the map panel's lon/lat limits inside a
    whole-page bounds dict (west/east/south/north) — where the track,
    labels and map furniture live."""
    x0, y0, x1, y1 = map_panel_rect()
    w, e, s, n = bounds["west"], bounds["east"], bounds["south"], bounds["north"]
    return dict(west=w + x0 * (e - w), east=w + x1 * (e - w),
                south=s + y0 * (n - s), north=s + y1 * (n - s))


def body_height_in():
    """Height in inches from the top of the map cell to the bottom of the
    profile cell — the area the waypoint-table page uses for its table."""
    n = len(HEIGHT_RATIOS)
    tot_h = (GRID["top"] - GRID["bottom"]) * PAGE_SIZE_IN[1]
    cell_h = tot_h / (n + GRID["hspace"] * (n - 1))
    return (HEIGHT_RATIOS[1] + HEIGHT_RATIOS[2]) * cell_h * n / sum(HEIGHT_RATIOS) + GRID["hspace"] * cell_h


# waypoint table geometry (inches / points), shared by render_pages and
# the web preview
TABLE_HEAD_IN = 0.42
TABLE_ROW_IN = 0.26          # fixed row height (fits the two-line time cells)
TABLE_FONT_PT = 7.5          # one row font on every table page: readable, not oversized


def table_rows_per_page():
    """Most rows one table page holds at the fixed row height."""
    return max(1, int((body_height_in() * 0.99 - 0.10 - TABLE_HEAD_IN) / TABLE_ROW_IN))
