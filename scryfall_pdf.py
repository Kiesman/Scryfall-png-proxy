"""Print-and-cut PDF generation for the Scryfall PNG downloader.

Lays card images out on printer-friendly pages with cut guides, optional
black bleed, and optional mirrored card-back pages for duplex printing.
(reportlab is imported lazily so the module itself stays dependency-free.)
"""

from __future__ import annotations

import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path

# Official Magic card size: 2.5 x 3.5 in. Scryfall PNGs (745x1043 px)
# are exactly this aspect ratio at ~298 DPI.
CARD_W_MM = 63.5
CARD_H_MM = 88.9

PAPERS = {  # width x height in mm, portrait
    "a4": (210.0, 297.0),
    "a3": (297.0, 420.0),
    "letter": (215.9, 279.4),
    "legal": (215.9, 355.6),
    "tabloid": (279.4, 431.8),
}

GUIDE_STYLES = ("corners", "crosses", "lines", "none")

# The standard Magic card back. Scryfall's CDN does not host it directly, so
# we use the (fair-use) copy from Wikipedia, cached locally after first use.
CARD_BACK_URL = (
    "https://upload.wikimedia.org/wikipedia/en/a/aa/"
    "Magic_the_gathering-card_back.jpg"
)

# Cut geometry extracted from cutting_template_front_page_1.svg (the
# Cricut/Silhouette cutting template, Letter landscape, 4x2 grid).
# Cut rectangles are 63.01317 x 88.011 mm; card images print at true
# 2.5 x 3.5 in centered on each cut rect, so the blade cuts ~0.24 mm
# inside the print horizontally and ~0.44 mm vertically.
CRICUT = {
    "x": 7.70467,        # left edge of the first cut rect
    "y_top": 17.94933,   # top edge of the first cut rect (from the page top)
    "w": 63.01317,       # cut rect width
    "h": 88.01100,       # cut rect height
    "col_pitch": 66.99250,
    "row_pitch": 91.99034,
    "cols": 4,
    "rows": 2,
}

GUIDE_LABELS = {  # GUI label -> style
    "Corner marks": "corners",
    "Crop crosses": "crosses",
    "Full lines": "lines",
    "None": "none",
}


@dataclass
class PdfOptions:
    paper: str = "letter"          # key of PAPERS
    landscape: bool = True         # landscape fits 4x2 = 8 cards per sheet
    scale: float = 1.0             # 1.0 = true to size
    per_page: int = 8              # cards per page: 8 = 4x2, 9 = 3x3, 0 = auto
    columns: int = 0               # explicit grid (overrides per_page); 0 = auto
    rows: int = 0                  # explicit grid (overrides per_page); 0 = auto
    margin_mm: float = 4.0         # paper edge -> content (4mm fits 3x3 on Letter/A4)
    gutter_mm: float = 0.0         # 0 = flush / edge-to-edge cards (default)
    guides: str = "crosses"         # corners | crosses | lines | none
    guide_color: tuple = (0.5, 0.5, 0.5)  # grey: visible over black borders and white margins
    bleed_mm: float = 0.0          # black bleed around each card
    cricut: bool = False           # Cricut template: 8mm left / 3.5mm top, 2mm gaps, landscape, true size
    backs: bool = False            # opt-in: mirrored card-back pages for duplex
    long_edge: bool = True         # duplex flip along the long edge of the sheet
    filename: str = "cards.pdf"


def fetch_card_back(cache_path: Path, timeout: int = 30) -> Path | None:
    """Download (and cache) the standard Magic card back image."""
    cache_path = Path(cache_path)
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path
    try:
        req = urllib.request.Request(
            CARD_BACK_URL, headers={"User-Agent": "scryfall-png-downloader/1.0"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
    except OSError:
        return None
    if not data:
        return None
    cache_path.write_bytes(data)
    return cache_path


def _grid(page_w: float, page_h: float, opts: PdfOptions, cw: float, ch: float):
    """Pick the card grid for a page.

    Precedence: explicit columns/rows, then per_page (choosing the widest
    factor pair that fits, e.g. 8 -> 4x2), then automatic fit.
    Returns (cols, rows, warning) - warning is None or a message to log when
    the requested cards-per-page can't fit and was reduced.
    """
    usable_w = page_w - 2 * opts.margin_mm
    usable_h = page_h - 2 * opts.margin_mm
    g = opts.gutter_mm

    def fit(usable: float, cell: float) -> int:
        return max(1, int((usable + g) // (cell + g)))

    def fits(cols: int, rows: int) -> bool:
        return (cols * cw + (cols - 1) * g <= usable_w + 1e-6
                and rows * ch + (rows - 1) * g <= usable_h + 1e-6)

    warning = None
    if opts.columns and opts.rows:
        cols, rows = opts.columns, opts.rows
    elif opts.per_page:
        pairs = [(c, opts.per_page // c) for c in range(1, 9)
                 if opts.per_page % c == 0]
        for cols, rows in sorted(pairs, key=lambda cr: -cr[0]):  # widest first
            if fits(cols, rows):
                return cols, rows, None
        cols, rows = fit(usable_w, cw), fit(usable_h, ch)
        warning = (f"{opts.per_page} cards per page do not fit on {opts.paper} "
                   f"at this scale; using {cols}x{rows}")
    else:
        cols, rows = fit(usable_w, cw), fit(usable_h, ch)

    grid_w = cols * cw + (cols - 1) * g
    grid_h = rows * ch + (rows - 1) * g
    if grid_w > page_w or grid_h > page_h:
        raise ValueError(
            f"{cols}x{rows} grid does not fit on {opts.paper} paper - "
            "reduce the scale, margins or gutter"
        )
    return cols, rows, warning


def build_pdf(items, out_path, opts: PdfOptions | None = None, log=print):
    """Build the print-and-cut PDF.

    items    : list of (image_path, count) tuples
    out_path : destination .pdf file
    Returns (page_count, card_count).

    Cards are placed in the order given; counts expand to that many cells.
    """
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdfcanvas

    opts = opts or PdfOptions()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if opts.paper not in PAPERS:
        raise ValueError(f"unknown paper size '{opts.paper}'")
    if opts.guides not in GUIDE_STYLES:
        raise ValueError(f"unknown guide style '{opts.guides}'")

    if opts.cricut:
        # Registered to the cut geometry in cutting_template_front_page_1.svg
        # (Letter landscape, 4x2 cut grid; images centered on the cut rects).
        opts = replace(opts, landscape=True, scale=1.0, per_page=8,
                       columns=0, rows=0, gutter_mm=0.0)

    page_w, page_h = PAPERS[opts.paper]
    if opts.landscape:
        page_w, page_h = page_h, page_w
    cw, ch = CARD_W_MM * opts.scale, CARD_H_MM * opts.scale
    if opts.cricut:
        cols, rows = CRICUT["cols"], CRICUT["rows"]
    else:
        cols, rows, grid_warning = _grid(page_w, page_h, opts, cw, ch)
        if grid_warning:
            log(f"[warn] {grid_warning}", "fail")
    per_page = cols * rows

    cells: list[Path] = []
    missing: list[Path] = []
    for path, count in items:
        path = Path(path)
        if not path.exists():
            missing.append(path)
            continue
        cells.extend([path] * max(1, int(count)))
    for path in missing:
        log(f"[fail] Skipped in PDF - not downloaded yet: {path.name}", "fail")
    page_cards = [cells[i:i + per_page] for i in range(0, len(cells), per_page)]
    if not page_cards:
        raise ValueError("no card images to place in the PDF - download some cards first")

    back_img = None
    if opts.backs:
        back_img = fetch_card_back(out_path.parent / "card-back.jpg")
        if back_img is None:
            log("[warn] could not fetch the card-back image; printing fronts only", "fail")

    total_pages = len(page_cards) * (2 if back_img else 1)
    canvas = pdfcanvas.Canvas(str(out_path), pagesize=(page_w * mm, page_h * mm))
    canvas.setTitle("Proxy sheets - Scryfall PNG Downloader")

    # Grid geometry (mm coordinates, origin bottom-left)
    if opts.cricut:
        # Images centered on the template cut rects (built-in print bleed).
        bleed_x = (cw - CRICUT["w"]) / 2
        bleed_y = (ch - CRICUT["h"]) / 2
        right = CRICUT["x"] + (CRICUT["cols"] - 1) * CRICUT["col_pitch"] + CRICUT["w"] + bleed_x
        bottom = CRICUT["y_top"] + (CRICUT["rows"] - 1) * CRICUT["row_pitch"] + CRICUT["h"] + bleed_y
        if right > page_w + 1e-6 or bottom > page_h + 1e-6:
            raise ValueError(f"cut template does not fit on {opts.paper} paper")

        def cell_xy(index: int):
            col, row = index % cols, index // cols
            cut_x = CRICUT["x"] + col * CRICUT["col_pitch"]
            cut_y_top = CRICUT["y_top"] + row * CRICUT["row_pitch"]
            x = cut_x - bleed_x
            y = page_h - cut_y_top - CRICUT["h"] - bleed_y  # bottom edge of the image
            return x, y

        guide_params = (CRICUT["x"], page_h - CRICUT["y_top"], cols, rows,
                        CRICUT["w"], CRICUT["h"],
                        CRICUT["col_pitch"] - CRICUT["w"])
    else:
        grid_w = cols * cw + (cols - 1) * opts.gutter_mm
        grid_h = rows * ch + (rows - 1) * opts.gutter_mm
        x0 = (page_w - grid_w) / 2
        y_top = (page_h + grid_h) / 2

        def cell_xy(index: int):
            col, row = index % cols, index // cols
            x = x0 + col * (cw + opts.gutter_mm)
            y = y_top - (row + 1) * ch - row * opts.gutter_mm  # bottom edge of the cell
            return x, y

        guide_params = (x0, y_top, cols, rows, cw, ch, opts.gutter_mm)

    def draw_image_page(images_by_cell: dict[int, Path], page_number: int):
        canvas.saveState()
        for index, img in images_by_cell.items():
            x, y = cell_xy(index)
            if opts.bleed_mm > 0:
                canvas.setFillColorRGB(0, 0, 0)
                canvas.rect(
                    (x - opts.bleed_mm) * mm, (y - opts.bleed_mm) * mm,
                    (cw + 2 * opts.bleed_mm) * mm, (ch + 2 * opts.bleed_mm) * mm,
                    stroke=0, fill=1,
                )
            canvas.drawImage(str(img), x * mm, y * mm, cw * mm, ch * mm)
        _draw_guides(canvas, opts, *guide_params)
        canvas.setFont("Helvetica", 6)
        canvas.setFillColorRGB(0.45, 0.45, 0.45)
        canvas.drawRightString(
            (page_w - 4) * mm, 2.2 * mm, f"page {page_number}/{total_pages}"
        )
        canvas.restoreState()
        canvas.showPage()

    page_number = 0
    for cards_on_page in page_cards:
        page_number += 1
        fronts = {i: img for i, img in enumerate(cards_on_page)}
        draw_image_page(fronts, page_number)

        if back_img is not None:
            page_number += 1
            # Mirror the grid so backs land behind their fronts after a duplex
            # flip: columns reverse for a long-edge flip, rows for short-edge.
            backs = {}
            for i in range(per_page):
                col, row = i % cols, i // cols
                if opts.long_edge:
                    col = cols - 1 - col
                else:
                    row = rows - 1 - row
                backs[row * cols + col] = back_img
            draw_image_page(backs, page_number)

    canvas.save()
    return total_pages, len(cells)


def _draw_guides(canvas, opts: PdfOptions, x0, y_top, cols, rows, cell_w, cell_h, gap):
    """Draw cut guides for the grid in mm coordinates.

    Positions are the exact edges of every card (both sides of a gutter),
    so marks line up with the artwork no matter what spacing is used.
    Full lines are extended past the grid into the page margins, otherwise
    they would be invisible on the cards' black borders. In Cricut mode the
    caller passes the template cut-rect geometry, so guides mark the blade
    lines.
    """
    if opts.guides == "none":
        return
    from reportlab.lib.units import mm

    canvas.saveState()
    canvas.setStrokeColorRGB(*opts.guide_color)
    canvas.setLineWidth(0.4)
    g = gap

    # Every card edge (both sides of a gutter; edges coincide when flush)
    xs: list[float] = []
    ys: list[float] = []
    for col in range(cols):
        left = x0 + col * (cell_w + g)
        xs.extend((left, left + cell_w))
    for row in range(rows):
        top = y_top - row * (cell_h + g)
        ys.extend((top, top - cell_h))
    xs.sort()
    ys.sort(reverse=True)  # top -> bottom

    arm = 3.0
    extend = min(4.0, opts.margin_mm)  # how far lines reach into the margins

    if opts.guides == "lines":
        for x in xs:
            canvas.line(x * mm, (ys[-1] - extend) * mm, x * mm, (ys[0] + extend) * mm)
        for y in ys:
            canvas.line((xs[0] - extend) * mm, y * mm, (xs[-1] + extend) * mm, y * mm)
    elif opts.guides == "crosses":
        for x in xs:
            for y in ys:
                canvas.line((x - arm) * mm, y * mm, (x + arm) * mm, y * mm)
                canvas.line(x * mm, (y - arm) * mm, x * mm, (y + arm) * mm)
    else:  # corners: L-shaped marks just outside every card corner
        mark_gap = 0.6
        for row in range(rows):
            for col in range(cols):
                x = x0 + col * (cell_w + g)
                y = y_top - (row + 1) * cell_h - row * g  # bottom edge of the card
                for cx, dx in ((x, -1), (x + cell_w, 1)):
                    for cy, dy in ((y, -1), (y + cell_h, 1)):
                        canvas.line(
                            (cx + dx * mark_gap) * mm, cy * mm,
                            (cx + dx * (mark_gap + arm)) * mm, cy * mm,
                        )
                        canvas.line(
                            cx * mm, (cy + dy * mark_gap) * mm,
                            cx * mm, (cy + dy * (mark_gap + arm)) * mm,
                        )
    canvas.restoreState()
