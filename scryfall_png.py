#!/usr/bin/env python3
"""Download high-quality PNG card images from Scryfall.

Command line:
    python scryfall_png.py "Lightning Bolt" "Dark Ritual"
    python scryfall_png.py -f cards.txt -o images
    python scryfall_png.py "Lightning Bolt|m21"              # pin a specific set
    python scryfall_png.py -f cards.txt --overwrite          # re-download existing files

Graphical interface:
    python scryfall_gui.py

Input format: one card per line, "#" starts a comment.
Quantities work too: "4 Lightning Bolt" or "1x Sol Ring" - Arena/Moxfield
deck exports paste straight in. Pin a set with "Name|setcode" or an exact
printing (alternate art, ...) with "Name|setcode|number", e.g. "Forest|m21|313".
Add --pdf to also create a print-and-cut PDF with cut guides and optional
duplex card backs (needs: pip install reportlab).
Requires Python 3.8+; uses only the standard library otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from scryfall_pdf import GUIDE_STYLES, PAPERS, PdfOptions

API = "https://api.scryfall.com"
BATCH_SIZE = 75  # /cards/collection accepts up to 75 identifiers per request
USER_AGENT = "scryfall-png-downloader/1.0"


def sanitize_filename(name: str) -> str:
    """Turn a card name into a Windows-safe filename stem."""
    name = name.replace(" // ", " - ")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name)
    return re.sub(r"\s+", " ", name).strip(" .") or "unnamed"


def parse_identifier(line: str) -> dict:
    """'Lightning Bolt', 'Lightning Bolt|m21' or 'Forest|m21|313'
    -> {'name': ..., 'set': ..., 'collector_number': ...} (later keys optional)."""
    parts = [p.strip() for p in line.split("|")]
    ident = {"name": parts[0]}
    if len(parts) > 1 and parts[1]:
        ident["set"] = parts[1].lower()
    if len(parts) > 2 and parts[2]:
        ident["collector_number"] = parts[2]
    return ident


def api_identifier(ident: dict) -> dict:
    """Input parts -> a /cards/collection identifier object."""
    if ident.get("collector_number") and ident.get("set"):
        # set + collector number uniquely pin one printing (incl. alternate arts)
        return {"set": ident["set"], "collector_number": ident["collector_number"]}
    api = {"name": ident["name"]}
    if ident.get("set"):
        api["set"] = ident["set"]
    return api


# Lines that show up in deck exports but aren't cards.
DECK_HEADERS = {"deck", "sideboard", "commander", "companion"}


def parse_quantity(text: str) -> tuple[int, str]:
    """'4 Lightning Bolt' or 'Lightning Bolt x4' -> (4, 'Lightning Bolt')."""
    m = re.match(r"^(\d{1,3})\s*[xX]?\s+(.+)$", text)
    if m and int(m.group(1)) <= 99:  # "1996 World Champion" is a card, not a count
        return int(m.group(1)), m.group(2).strip()
    m = re.match(r"^(.+?)\s+[xX](\d{1,3})$", text)
    if m and int(m.group(2)) <= 99:
        return int(m.group(2)), m.group(1).strip()
    return 1, text


def collect_inputs(lines: list[str]) -> list[tuple[str, dict]]:
    """Raw text lines -> [(display, identifier)], comments/blanks removed.

    Understands quantities ("4 Lightning Bolt", "1x Sol Ring", "Bolt x3"),
    Arena deck exports ("4 Shock (M21)", Deck/Sideboard headers) and the
    "Name|set|number" pinning syntax. Duplicate entries add their counts.
    """
    ordered: list[dict] = []
    by_key: dict[tuple[str, str, str], dict] = {}
    for raw in lines:
        text = raw.split("#", 1)[0].strip()
        if not text or text.casefold() in DECK_HEADERS:
            continue
        count, text = parse_quantity(text)
        if "|" not in text:
            # Arena style "4 Shock (M21)" -> use the parenthesised set code
            m = re.search(r"\s+\(([A-Za-z0-9]{2,8})\)\s*$", text)
            if m:
                text = f"{text[:m.start()]}|{m.group(1)}"
        ident = parse_identifier(text)
        key = (
            ident.get("name", "").casefold(),
            ident.get("set", ""),
            ident.get("collector_number", ""),
        )
        if key in by_key:
            by_key[key]["count"] = by_key[key].get("count", 1) + count
        else:
            ident["count"] = count
            by_key[key] = ident
            ordered.append(ident)

    inputs: list[tuple[str, dict]] = []
    for ident in ordered:
        bits = [ident.get("name"), ident.get("set", "").upper(), ident.get("collector_number")]
        display = " | ".join(b for b in bits if b)
        if ident.get("count", 1) > 1:
            display = f"{ident['count']}x {display}"
        inputs.append((display, ident))
    return inputs


def http_json(method: str, url: str, payload=None, retries: int = 3):
    """HTTP request returning parsed JSON, with retry/backoff for transient errors."""
    for attempt in range(retries):
        try:
            data = json.dumps(payload).encode() if payload is not None else None
            headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", "replace")[:200]
            if err.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {err.code} from {url}: {body}") from err
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"network error: {err}") from err


def fetch_cards(identifiers: list[dict], delay: float) -> list[dict]:
    """Batch-look up card identifiers via /cards/collection (75 per request)."""
    cards: list[dict] = []
    for start in range(0, len(identifiers), BATCH_SIZE):
        chunk = identifiers[start:start + BATCH_SIZE]
        if start:
            time.sleep(delay)
        cards.extend(http_json("POST", f"{API}/cards/collection", {"identifiers": chunk}).get("data", []))
    return cards


def match_card(cards: list[dict], ident: dict) -> dict | None:
    """Find the card matching an input: by set + collector number when given
    (pins an exact printing), otherwise by name (front name counts for DFCs) and set."""
    if ident.get("collector_number") and ident.get("set"):
        set_code = ident["set"].lower()
        number = ident["collector_number"].casefold()
        for card in cards:
            if card.get("set", "").lower() == set_code and \
                    str(card.get("collector_number", "")).casefold() == number:
                return card
        return None

    want = ident["name"].casefold()
    set_code = ident.get("set", "").lower()
    for card in cards:
        card_name = card.get("name", "").casefold()
        if card_name != want and not card_name.startswith(want + " // "):
            continue
        if set_code and card.get("set", "").lower() != set_code:
            continue
        return card
    return None


def fuzzy_lookup(name: str, set_code: str) -> dict | None:
    """Fallback for names the batch lookup missed (typos, partial DFC names)."""
    query = f"?fuzzy={urllib.request.quote(name)}"
    if set_code:
        query += "&set=" + urllib.request.quote(set_code)
    try:
        return http_json("GET", f"{API}/cards/named{query}")
    except RuntimeError:
        return None


def faces(card: dict) -> list[tuple[str, str]]:
    """Return [(filename_stem, png_url)] for each downloadable face of a card."""
    root_uri = (card.get("image_uris") or {}).get("png")
    if root_uri:
        return [(sanitize_filename(card["name"]), root_uri)]

    entries = []
    card_faces = card.get("card_faces") or []
    for i, face in enumerate(card_faces):
        uri = (face.get("image_uris") or {}).get("png")
        if not uri:
            continue
        stem = sanitize_filename(face.get("name") or f"{card['name']} Face {i + 1}")
        # Disambiguate faces that share a name (art series, reversible cards)
        duplicates = sum(
            1 for f in card_faces
            if (f.get("name") or "").casefold() == (face.get("name") or "").casefold()
        )
        if duplicates > 1:
            suffix = "front" if i == 0 else ("back" if len(card_faces) == 2 else str(i + 1))
            stem = f"{stem} ({suffix})"
        entries.append((stem, uri))
    return entries


def download(url: str, dest: Path) -> int:
    """Download a URL to dest atomically; returns bytes written."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_name(dest.name + ".part")
    size = 0
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                fh.write(chunk)
                size += len(chunk)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return size


def run_job(inputs, out_dir, overwrite=False, delay=0.15, log=print, cancel=None,
            progress=None, pdf=None):
    """Download PNGs for inputs = [(display, identifier), ...].

    log(line, tag)  -> status line callback; tag is 'ok', 'fail', 'skip', or None
    cancel()        -> return True to stop the job early
    progress(done)  -> called after each input card has been handled
    pdf             -> optional scryfall_pdf.PdfOptions; when given, a
                       print-and-cut PDF is built from the downloaded images
                       (counts from the card list are applied).
    Returns (downloaded, skipped, failed, failed_names, was_cancelled,
    pdf_items) where pdf_items is [(path, count)] for every image that is on
    disk (downloaded or previously cached) - ready for a deferred PDF build.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    log(f"Looking up {len(inputs)} card(s) on Scryfall...", None)
    try:
        cards = fetch_cards([api_identifier(ident) for _, ident in inputs], delay)
    except RuntimeError as err:
        log(f"[fail] could not reach Scryfall: {err}", "fail")
        return 0, 0, len(inputs), [display for display, _ in inputs], False

    downloaded = skipped = failed = 0
    failed_names: list[str] = []
    pdf_items: list[tuple[Path, int]] = []
    done = 0

    for display, ident in inputs:
        if cancel and cancel():
            log("Cancelled.", "fail")
            return downloaded, skipped, failed, failed_names, True, pdf_items

        card = match_card(cards, ident)
        note = ""
        if card is None and not ident.get("collector_number"):
            # The fuzzy fallback ignores collector numbers, so only use it for
            # plain name lookups (typos, partial DFC names).
            time.sleep(delay)
            card = fuzzy_lookup(ident["name"], ident.get("set", ""))
            note = " (fuzzy match)"
        if card is None:
            hint = " (check the set code / collector number)" if ident.get("collector_number") else ""
            log(f"[fail] {display}: not found on Scryfall{hint}", "fail")
            failed += 1
            failed_names.append(display)
            done += 1
            if progress:
                progress(done)
            continue

        status = card.get("image_status", "")
        entries = faces(card)
        if ident.get("collector_number"):
            # Distinguish printings of the same card (alternate arts, variants)
            printing = f" ({card.get('set', '').upper()}-{card.get('collector_number', '')})"
            entries = [(stem + printing, url) for stem, url in entries]
        if not entries or status == "placeholder":
            log(f"[fail] {display}: no image available yet (status: {status or 'none'})", "fail")
            failed += 1
            failed_names.append(display)
            done += 1
            if progress:
                progress(done)
            continue

        count = max(1, int(ident.get("count", 1)))
        for stem, url in entries:
            if cancel and cancel():
                log("Cancelled.", "fail")
                return downloaded, skipped, failed, failed_names, True, pdf_items
            dest = out_dir / f"{stem}.png"
            if dest.exists() and not overwrite:
                log(f"[skip] {display}: {dest.name} (already exists)", "skip")
                skipped += 1
                pdf_items.append((dest, count))
                continue
            try:
                time.sleep(delay)
                size = download(url, dest)
            except RuntimeError as err:
                log(f"[fail] {display}: {err}", "fail")
                failed += 1
                failed_names.append(display)
                continue
            downloaded += 1
            pdf_items.append((dest, count))
            log(f"[ ok ] {display}{note} -> {dest.name} ({size / 1_048_576:.1f} MB)", "ok")

        done += 1
        if progress:
            progress(done)

    if pdf is not None and pdf_items:
        try:
            from scryfall_pdf import build_pdf

            pdf_path = Path(out_dir) / pdf.filename
            pages, cards_placed = build_pdf(pdf_items, pdf_path, pdf, log=log)
            log(f"[ ok ] PDF saved: {pdf_path} ({pages} pages, {cards_placed} cards)", "ok")
        except Exception as err:
            log(f"[fail] PDF generation failed: {err}", "fail")
            failed += 1

    return downloaded, skipped, failed, failed_names, False, pdf_items


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(
        description="Download high-quality PNG card images from Scryfall."
    )
    parser.add_argument(
        "names", nargs="*",
        help='card names, e.g. "Lightning Bolt", "Lightning Bolt|m21" or "Forest|m21|313"',
    )
    parser.add_argument("-f", "--file", help="text file with one card per line (# comments allowed)")
    parser.add_argument("-o", "--output", default="scryfall_pngs", help="output directory (default: scryfall_pngs)")
    parser.add_argument("--overwrite", action="store_true", help="re-download even if the PNG already exists")
    parser.add_argument("--delay", type=float, default=0.15, help="seconds between HTTP requests (default: 0.15)")
    parser.add_argument("--pdf", action="store_true", help="also create a print-and-cut PDF (needs: pip install reportlab)")
    parser.add_argument("--pdf-paper", default="letter", choices=sorted(PAPERS), help="PDF paper size (default: letter)")
    parser.add_argument("--pdf-portrait", action="store_true", help="PDF pages in portrait orientation (default: landscape)")
    parser.add_argument("--pdf-scale", type=float, default=1.0, help="card scale, 1.0 = true 2.5x3.5in size (default: 1.0)")
    parser.add_argument("--pdf-per-page", type=int, default=8, help="cards per page: 8 = 4x2 landscape (default), 9 = 3x3, 0 = auto")
    parser.add_argument("--pdf-guides", default="crosses", choices=list(GUIDE_STYLES), help="cut guide style (default: crosses)")
    parser.add_argument("--pdf-backs", action="store_true", help="add card-back pages for duplex printing")
    parser.add_argument("--pdf-short-edge", action="store_true", help="duplex flips on the short edge (default: long edge)")
    parser.add_argument("--pdf-margin", type=float, default=4.0, help="PDF page margin in mm (default: 4)")
    parser.add_argument("--pdf-gutter", type=float, default=0.0, help="spacing between cards in mm, 0 = flush (default: 0)")
    parser.add_argument("--pdf-bleed", type=float, default=0.0, help="black bleed around cards in mm (default: 0)")
    parser.add_argument("--pdf-cricut", action="store_true", help="Cricut template layout: first card 8mm from the left short edge, 3.5mm from the top long edge (landscape), 2mm apart, true size, 8 per page")
    parser.add_argument("--pdf-out", default="cards.pdf", help="PDF file name (default: cards.pdf)")
    args = parser.parse_args()

    lines = list(args.names)
    if args.file:
        lines += Path(args.file).read_text(encoding="utf-8-sig").splitlines()

    inputs = collect_inputs(lines)
    if not inputs:
        parser.error("no card names given - pass names on the command line or use -f FILE")

    pdf_opts = None
    if args.pdf:
        pdf_opts = PdfOptions(
            paper=args.pdf_paper,
            landscape=not args.pdf_portrait,
            scale=args.pdf_scale,
            per_page=args.pdf_per_page,
            guides=args.pdf_guides,
            backs=args.pdf_backs,
            long_edge=not args.pdf_short_edge,
            margin_mm=args.pdf_margin,
            gutter_mm=args.pdf_gutter,
            bleed_mm=args.pdf_bleed,
            cricut=args.pdf_cricut,
            filename=args.pdf_out,
        )

    def print_line(line, tag=None):
        print(line)

    downloaded, skipped, failed, failed_names, cancelled, _pdf_items = run_job(
        inputs, Path(args.output), overwrite=args.overwrite, delay=args.delay,
        log=print_line, pdf=pdf_opts,
    )

    print("-" * 60)
    print(f"{downloaded} downloaded, {skipped} skipped, {failed} failed. Saved to: {Path(args.output).resolve()}")
    if failed_names:
        print("Failed cards: " + ", ".join(failed_names))
    return 1 if (failed or cancelled) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
