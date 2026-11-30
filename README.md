# Scryfall PNG Proxy

Downloads high-quality Magic: The Gathering card images from the Scryfall API
and generates print-and-cut PDF proxy sheets.

Two front ends share one core:

- **GUI** (tkinter) — paste a card list, download PNGs, create a PDF on demand
- **CLI** — scriptable, same features

## Features

- Downloads Scryfall's high-resolution PNGs (745 x 1043 px, true 2.5 x 3.5 in
  at ~300 DPI)
- Decklist input: quantities (`4 Lightning Bolt`), Arena exports
  (`4 Shock (M21)`), `Deck`/`Sideboard` headers
- Pin a set (`Lightning Bolt|m21`) or an exact printing / alternate art
  (`Forest|m21|313`); double-faced cards save both faces
- Print-and-cut PDF: Letter/A4/Legal/A3/Tabloid, portrait or landscape,
  8 per page (4x2 landscape) by default, true-size cards, flush or gapped
  spacing, cut guides (crop crosses / corner marks / full lines), black bleed
- Optional duplex card backs, mirrored for long- or short-edge flipping
- **Cricut mode**: grid pinned to a Cricut cutting template — first card
  8 mm from the left short edge, 3.5 mm from the top long edge (landscape),
  cards 2 mm apart, true size
- Images already on disk are skipped (cached); failed or missing cards are
  reported in the log instead of silently dropped

## Requirements

- Windows, Python 3.8+ (tested on 3.13)
- `pip install reportlab pillow` (PDF generation; the downloader works
  without them)

## Usage

### GUI

```powershell
python scryfall_gui.py
```

Paste one card per line, pick the save folder, **Download**, then
**Create PDF**. Hover the card list header for input-format help.

### CLI

```powershell
python scryfall_png.py "Lightning Bolt" "4 Shock" "Forest|m21|313"
python scryfall_png.py -f decklist.txt -o images --pdf
python scryfall_png.py -f decklist.txt --pdf --pdf-cricut --pdf-backs
python scryfall_png.py --help    # all PDF/layout options
```

## Card list syntax

```
Lightning Bolt            plain name (newest printing)
4 Lightning Bolt          quantity; also "1x Name" / "Name x3"
Shock (M21)               Arena-style set in parentheses
Lightning Bolt|m21        pinned to one set
Forest|m21|313            exact printing / alternate art (collector number)
```

`#` starts a comment. Set code and collector number are visible in a card's
Scryfall URL, e.g. `scryfall.com/card/m21/313/forest`.

## Building the shareable app

```powershell
pip install pyinstaller
python -m PyInstaller --windowed --clean --name "Scryfall PNG Downloader" "Scryfall PNG Downloader.pyw"
```

Produces `dist\Scryfall PNG Downloader\` — a folder build that runs without
Python installed. Share it zipped. Close any running instance before
replacing the folder.

## Notes

- Scryfall API guidelines are followed: batched lookups, request delay,
  local image caching. Rate limit: 10 requests/second.
- The standard MTG card back (for duplex printing) is fetched from Wikipedia
  and cached locally as `card-back.jpg`; it is not hosted on Scryfall's CDN.
- Print at **Actual size** (never "fit to page") so cards stay true
  2.5 x 3.5 in.
- Magic: The Gathering card images and mana symbols are property of Wizards
  of the Coast. This tool is for personal proxy use.
