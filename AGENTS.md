# Agent Handoff — Scryfall PNG Downloader

Windows desktop tool that downloads high-quality Magic card PNGs from the
Scryfall API and produces print-and-cut PDF proxy sheets. Two front ends share
one core: a tkinter GUI (primary - the user's non-technical friend is the main
end user) and a CLI. The friend receives a PyInstaller **folder build** that
requires no Python.

You are the continuing agent. Read this file fully, then the source files,
before changing anything. Keep the established conventions and test before
rebuilding.

## Files

| Path | Role |
|---|---|
| `scryfall_png.py` | Core: input parsing, Scryfall API, downloads, `run_job()`. Also the CLI (`--pdf` etc.) |
| `scryfall_gui.py` | tkinter GUI: worker thread + queue, tooltips, PDF creation on demand |
| `scryfall_pdf.py` | PDF layout engine (reportlab imported **lazily** inside functions) |
| `Scryfall PNG Downloader.pyw` | Double-click launcher (pythonw, no console); must stay next to the modules |
| `Scryfall PNG Downloader\` | PyInstaller folder build (the shareable app, ~1000 files) |
| `cards example.txt` | The user's example card list (note: space, not dot - user-created, do not rename) |
| `*.7z` | The user's own archives - leave untouched |

The project previously lived in `...\Opencode Projects\Generic` and was moved
here; Generic is now empty.

## Running (development)

```powershell
python scryfall_gui.py                  # GUI
python scryfall_png.py "Lightning Bolt" -o images
python scryfall_png.py -f cards.txt --pdf --pdf-backs
python scryfall_png.py --help           # full flag list
```

Requires Python 3.8+; `pip install reportlab pillow` for PDFs (already in the
user's environment). Python 3.13.2 on this machine.

## Card input syntax (parsed by `collect_inputs`)

```
Lightning Bolt            plain name (newest printing)
4 Lightning Bolt          quantity; also "1x Name" / "Name x3"
Shock (M21)               Arena-style set in parentheses
Lightning Bolt|m21        pinned to a set
Forest|m21|313            exact printing / alternate art (collector number)
```

- `#` comments; `Deck`/`Sideboard`/`Commander`/`Companion` header lines skipped
- Duplicate entries merge (sum) their counts
- Quantity cap of 99 so "1996 World Champion" parses as a card name
- Set + collector number go to the API as `{"set", "collector_number"}`; the
  saved file gets a `(SET-123)` suffix so alternate arts don't collide
- Double-faced cards save every face (file per face name)

## Architecture / behavioral contract

These decisions were each explicitly requested - preserve them:

1. **`run_job(inputs, out_dir, ...)`** is the shared engine. It returns
   `(downloaded, skipped, failed, failed_names, cancelled, pdf_items)` where
   `pdf_items` is `[(png_path, count)]`. The GUI uses the items later; the CLI
   builds the PDF immediately when `pdf=PdfOptions(...)` is passed.
2. **GUI never auto-creates the PDF.** Download and Create PDF are separate
   buttons (user asked, "in case there's download failures"). Create PDF
   resolves content in this order: last run's `pending_pdf` (path -> count,
   keeps decklist quantities) -> the pasted card list matched against PNGs in
   the save folder (case-insensitive; missing entries log an error) -> every
   `*.png` in the folder, 1 copy each.
3. **PDF filenames increment**: `cards.pdf`, `cards-2.pdf`, ... (`_next_pdf_path`).
4. **PDF defaults**: Letter, **landscape, 8 per page (4x2)**, true 2.5x3.5in at
   100%, **flush spacing (gutter 0)**, **crop-cross guides (grey 0.5)**, card
   backs **off** by default.
4b. **Cricut mode** (`cricut=True`, GUI checkbox "Cricut Template Spacing",
   CLI `--pdf-cricut`): aligns the print to the cut geometry in
   `cutting_template_front_page_1.svg` - Letter landscape, 4x2 cut rects of
   63.01317 x 88.011 mm, first cut at x=7.70467 / y=17.94933 from the top
   left, pitches 66.9925 / 91.99034 mm (constants in the `CRICUT` dict).
   Cards print at true 2.5x3.5 in, centered on each cut rect - the blade
   cuts ~0.24 mm inside the print horizontally, ~0.44 mm vertically.
   Scale, orientation, per page and spacing are forced; the GUI disables
   those widgets. Geometry is covered by the fake-canvas test pattern.
5. **Guide geometry**: positions come from the *exact edges of every card*
   (both sides of a gutter), never from `i*(card+gutter)` - that older formula
   was a real bug. Full lines extend 4 mm past the grid into the margins so
   they stay visible against black borders.
6. **Card backs**: the standard back image is NOT on Scryfall's CDN - fetched
   from Wikipedia and cached as `card-back.jpg` next to the PDF. Back pages
   mirror the grid (columns reversed for long-edge duplex, rows for short).
7. **Logging format**: lines start with `[ ok ]`, `[skip]`, `[fail]`, `[warn]`
   plus tag strings ('ok'/'fail'/'skip') the GUI colors. Every way a card can
   be excluded from a PDF must log an error naming it (download failed /
   file missing / not in folder).
8. Downloads: batched via `POST /cards/collection` (75 ids/request), 0.15 s
   delay, retry with backoff; fuzzy `/cards/named` fallback only when no
   collector number was pinned. Files already on disk are skipped (cache).

## Testing (do this before shipping changes)

- `python -m py_compile scryfall_png.py scryfall_gui.py scryfall_pdf.py`
- Headless GUI pattern: `App()` + `withdraw()`, set widget vars, `_start()`,
  `worker.join()`, `_drain_queue()`, assert on `status_var` / log text.
- PDF geometry: monkeypatch `reportlab.pdfgen.canvas.Canvas` with a recorder
  class before calling `build_pdf`, then assert line coordinates in mm against
  independently computed card edges. Do not trust eyeballing - a previous
  guide-positioning bug shipped because it was only eyeballed.
- PDF page count via regex `/Type\s*/Page[^s]` over the file bytes.

## Building the shareable app (folder build, onedir - deliberately NOT onefile)

```powershell
python -m PyInstaller --windowed --clean --name "Scryfall PNG Downloader" "Scryfall PNG Downloader.pyw"
```

Then move `dist\Scryfall PNG Downloader\` over the existing folder at the
project root and delete `build\`, `dist\`, and the `.spec`.

**Critical: kill every running instance of `Scryfall PNG Downloader.exe`
first.** A running instance locks DLLs; attempting to delete/replace the
folder mid-run once left it corrupted (23 of 1001 files). Verify the final
folder has ~1001 files and launch-test the exe afterward.

## Gotchas / notes

- The friend's copy is unsigned: Windows SmartScreen will show "Windows
  protected your PC" - she clicks More info -> Run anyway. Zip the folder to
  send it.
- The exe folder must be shared as a whole; the exe won't start without its
  sibling files. The `.pyw` must likewise stay next to the `.py` modules.
- Scryfall rate limit is 10 req/s; keep the delay and the image caching.
- reportlab is imported inside `build_pdf`/`_pdf_options` so the modules (and
  the GUI) still import without it installed.
- Filenames are Windows-sanitized via `sanitize_filename` (no `<>:"/\|?*`).
- The GUI is for a layman: sensible defaults, the card-list header has a
  hover tooltip (`ToolTip` + `FORMAT_HELP`) explaining the input syntax.
- Default save location: `Pictures\Scryfall PNGs`.

## Status and possible next steps

Everything above is implemented and tested as of 2026-11. Ideas discussed but
not built: a "retry failed cards only" button, an in-GUI PDF preview, token
auto-import, a custom exe icon. Ask the user before adding scope.

## Releases

GitHub: `Kiesman/Scryfall-png-proxy`. Release procedure: annotated tag
(`git tag -a vX.Y.Z -m "..."`, `git push origin vX.Y.Z`), then create the
Release via the REST API and upload the zipped app folder
(`Scryfall-PNG-Downloader-vX.Y.Z.zip`) as an asset. The API token comes from
`git credential fill` (Git Credential Manager) - use it in a header, never
print it. Kill running app instances before zipping (locked DLLs).
