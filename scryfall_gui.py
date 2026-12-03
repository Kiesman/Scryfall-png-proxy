#!/usr/bin/env python3
"""Simple GUI front end for the Scryfall PNG downloader.

Run:
    python scryfall_gui.py
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from scryfall_png import collect_inputs, run_job, sanitize_filename

APP_TITLE = "Scryfall PNG Downloader"

LIST_HINT = (
    "# One card per line. Lines starting with # are ignored.\n"
    "# Counts work: 4 Lightning Bolt - paste a deck export as-is.\n"
    "# Pin a set: Lightning Bolt|m21 — exact printing: Forest|m21|313\n"
)

FORMAT_HELP = (
    "How to write card names:\n"
    "\n"
    "  Lightning Bolt            plain name (newest printing)\n"
    "  4 Lightning Bolt          with quantity - deck exports paste as-is\n"
    "  Shock (M21)               Arena-style set in parentheses\n"
    "  Lightning Bolt|m21        pinned to one set\n"
    "  Forest|m21|313            exact printing / alternate art\n"
    "\n"
    "Set code and collector number are in the card's Scryfall URL:\n"
    "  scryfall.com/card/m21/313/forest\n"
    "\n"
    "Lines starting with # are ignored."
)

CRICUT_HELP = (
    "Matches the printed sheet to the Cricut/Silhouette cutting\n"
    "template (cutting_template_front_page_1.svg).\n"
    "\n"
    "Letter landscape, 8 cards in a 4x2 grid. Cut rectangles are\n"
    "63.013 x 88.011 mm, starting 7.705 mm from the left edge and\n"
    "17.949 mm from the top, 3.98 mm apart. Cards print at true\n"
    "2.5 x 3.5 in centered on each cut rectangle, so the blade\n"
    "cuts just inside the printed edge.\n"
    "\n"
    "Layout, per page, spacing and scale are overridden while this is on."
)

SVG_HELP = (
    "Writes a cutting-template SVG instead of a PDF: one red rounded\n"
    "rectangle per card at the exact blade positions of the matching\n"
    "printed sheet.\n"
    "\n"
    "Workflow: print the PDF with this box unchecked, then check it and\n"
    "click Create SVG. Import the SVG into Cricut Design Space or\n"
    "Silhouette Studio and cut."
)


def default_output_dir() -> str:
    """A friendly default save location, so images don't end up in Downloads."""
    pictures = Path.home() / "Pictures"
    if pictures.exists():
        return str(pictures / "Scryfall PNGs")
    return str(Path.cwd() / "scryfall_pngs")

if sys.platform == "win32":  # crisp text on high-DPI displays
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def _next_pdf_path(out_dir: Path, base: str = "cards", suffix: str = ".pdf") -> Path:
    """First free file name: cards.pdf, cards-2.pdf, ... (any base/suffix)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    candidate = out_dir / f"{base}{suffix}"
    n = 1
    while candidate.exists():
        n += 1
        candidate = out_dir / f"{base}-{n}{suffix}"
    return candidate


class ToolTip:
    """Minimal mouse-over tooltip: attach to any widget, shows after a delay."""

    def __init__(self, widget, text: str, delay: int = 500):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after_id = None
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule)
        widget.bind("<Leave>", self._hide)
        widget.bind("<Button-1>", self._hide)

    def _schedule(self, _event=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
            self._after_id = None

    def _show(self):
        if self._tip is not None or not self.text:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tip = tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)  # no title bar
        tip.wm_geometry(f"+{x}+{y}")
        tk.Label(
            tip, text=self.text, justify="left", background="#FFFFE1",
            foreground="#111111", relief="solid", borderwidth=1,
            font=("Segoe UI", 9), padx=8, pady=6,
        ).pack()

    def _hide(self, _event=None):
        self._cancel()
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.minsize(640, 700)
        self.queue: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.pending_pdf: dict[str, int] = {}  # png path -> count, from the last job
        self.pending_failed: list[str] = []    # card names that failed in the last job
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Control-Return>", lambda _e: self._start())
        self.after(100, self._drain_queue)

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        header = ttk.Label(
            self, text="Card list — paste one card per line (hover here for formatting help):"
        )
        header.pack(anchor="w", padx=12, pady=(10, 2))
        ToolTip(header, FORMAT_HELP)
        self.card_list = scrolledtext.ScrolledText(
            self, height=9, width=64, font=("Consolas", 10), undo=True
        )
        self.card_list.pack(fill="both", expand=True, padx=12)
        self.card_list.insert("1.0", LIST_HINT)

        options = ttk.LabelFrame(self, text="Options")
        options.pack(fill="x", padx=12, pady=8)
        options.columnconfigure(1, weight=1)

        ttk.Label(options, text="Save to:").grid(row=0, column=0, sticky="w", padx=8, pady=(8, 2))
        self.output_var = tk.StringVar(value=default_output_dir())
        ttk.Entry(options, textvariable=self.output_var).grid(
            row=0, column=1, sticky="ew", padx=4, pady=(8, 2)
        )
        ttk.Button(options, text="Browse...", command=self._browse).grid(
            row=0, column=2, sticky="e", padx=8, pady=(8, 2)
        )
        ttk.Button(options, text="Open", command=self._open_output).grid(
            row=0, column=3, sticky="e", padx=(0, 8), pady=(8, 2)
        )

        self.overwrite_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options, text="Re-download files that already exist", variable=self.overwrite_var
        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=8, pady=2)

        ttk.Label(options, text="Delay between requests (s):").grid(
            row=2, column=0, sticky="w", padx=8, pady=(2, 8)
        )
        self.delay_var = tk.StringVar(value="0.15")
        ttk.Spinbox(
            options, from_=0.05, to=1.0, increment=0.05, textvariable=self.delay_var, width=6
        ).grid(row=2, column=1, sticky="w", padx=4, pady=(2, 8))

        # ---- PDF (print & cut) ------------------------------------------------
        pdf_frame = ttk.LabelFrame(self, text="PDF (print & cut)")
        pdf_frame.pack(fill="x", padx=12, pady=(0, 8))

        self.create_pdf_btn = ttk.Button(pdf_frame, text="Create PDF", command=self._make_pdf)
        self.create_pdf_btn.grid(row=0, column=0, sticky="w", padx=8, pady=(6, 2))
        self.backs_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            pdf_frame, text="Card backs (duplex printing)", variable=self.backs_var
        ).grid(row=0, column=2, columnspan=2, sticky="w", padx=8, pady=(6, 2))

        ttk.Label(pdf_frame, text="Paper:").grid(row=1, column=0, sticky="e", padx=(8, 2), pady=(2, 8))
        self.paper_var = tk.StringVar(value="Letter")
        ttk.Combobox(
            pdf_frame, textvariable=self.paper_var, state="readonly", width=8,
            values=("Letter", "A4", "Legal", "A3", "Tabloid"),
        ).grid(row=1, column=1, sticky="w")
        ttk.Label(pdf_frame, text="Layout:").grid(row=1, column=2, sticky="e", padx=(8, 2))
        self.orientation_var = tk.StringVar(value="Landscape")
        self.orientation_combo = ttk.Combobox(
            pdf_frame, textvariable=self.orientation_var, state="readonly", width=9,
            values=("Portrait", "Landscape"),
        )
        self.orientation_combo.grid(row=1, column=3, sticky="w")
        ttk.Label(pdf_frame, text="Scale %:").grid(row=1, column=4, sticky="e", padx=(8, 2))
        self.pdf_scale_var = tk.StringVar(value="100")
        self.pdf_scale_spin = ttk.Spinbox(
            pdf_frame, from_=50, to=100, increment=5, textvariable=self.pdf_scale_var, width=5
        )
        self.pdf_scale_spin.grid(row=1, column=5, sticky="w")
        ttk.Label(pdf_frame, text="Cut guides:").grid(row=2, column=0, sticky="e", padx=(8, 2), pady=(2, 8))
        self.guides_var = tk.StringVar(value="Crop crosses")
        ttk.Combobox(
            pdf_frame, textvariable=self.guides_var, state="readonly", width=12,
            values=("Corner marks", "Crop crosses", "Full lines", "None"),
        ).grid(row=2, column=1, sticky="w")
        ttk.Label(pdf_frame, text="Per page:").grid(row=2, column=2, sticky="e", padx=(8, 2), pady=(2, 8))
        self.per_page_var = tk.StringVar(value="8")
        self.per_page_combo = ttk.Combobox(
            pdf_frame, textvariable=self.per_page_var, state="readonly", width=5,
            values=("8", "9", "6", "Auto"),
        )
        self.per_page_combo.grid(row=2, column=3, sticky="w")
        ttk.Label(pdf_frame, text="Spacing:").grid(row=2, column=4, sticky="e", padx=(8, 2), pady=(2, 8))
        self.spacing_var = tk.StringVar(value="Flush")
        self.spacing_combo = ttk.Combobox(
            pdf_frame, textvariable=self.spacing_var, state="readonly", width=6,
            values=("Flush", "2 mm", "4 mm"),
        )
        self.spacing_combo.grid(row=2, column=5, sticky="w")

        self.cricut_var = tk.BooleanVar(value=False)
        cricut_check = ttk.Checkbutton(
            pdf_frame, text="Cricut Template Spacing", variable=self.cricut_var,
            command=self._on_cricut_toggle,
        )
        cricut_check.grid(row=3, column=0, columnspan=3, sticky="w", padx=8, pady=(2, 8))
        ToolTip(cricut_check, CRICUT_HELP)

        self.svg_var = tk.BooleanVar(value=False)
        svg_check = ttk.Checkbutton(
            pdf_frame, text="SVG cutting template instead of PDF",
            variable=self.svg_var, command=self._on_svg_toggle,
        )
        svg_check.grid(row=3, column=3, columnspan=3, sticky="w", padx=8, pady=(2, 8))
        ToolTip(svg_check, SVG_HELP)

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", padx=12)
        self.download_btn = ttk.Button(buttons, text="Download", command=self._start)
        self.download_btn.pack(side="left")
        self.cancel_btn = ttk.Button(buttons, text="Cancel", command=self._cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=8)
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(buttons, textvariable=self.status_var).pack(side="right")

        self.progress = ttk.Progressbar(self, mode="determinate")
        self.progress.pack(fill="x", padx=12, pady=(8, 0))

        self.log = scrolledtext.ScrolledText(
            self, height=8, width=64, state="disabled", font=("Consolas", 9)
        )
        self.log.pack(fill="both", expand=True, padx=12, pady=10)
        for tag, color in (("ok", "#1a7f37"), ("fail", "#c62828"), ("skip", "#6e7781")):
            self.log.tag_configure(tag, foreground=color)

    # --------------------------------------------------------------- actions

    def _browse(self):
        chosen = filedialog.askdirectory(
            initialdir=self.output_var.get() or str(Path.home()), title="Choose save folder"
        )
        if chosen:
            self.output_var.set(chosen)

    def _open_output(self):
        """Open the save folder in Windows Explorer (created if needed)."""
        path = Path(self.output_var.get().strip() or ".")
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path.resolve()))
        except OSError as err:
            messagebox.showerror(APP_TITLE, f"Could not open folder:\n\n{err}")

    def _start(self):
        if self.worker and self.worker.is_alive():
            return
        inputs = collect_inputs(self.card_list.get("1.0", "end").splitlines())
        if not inputs:
            messagebox.showinfo(APP_TITLE, "Paste at least one card name first.")
            return
        try:
            delay = max(0.0, float(self.delay_var.get().replace(",", ".")))
        except ValueError:
            delay = 0.15
        out_dir = Path(self.output_var.get().strip() or "scryfall_pngs")

        self.cancel_event.clear()
        self._set_running(True)
        self._log_line(f"Saving to {out_dir.resolve()}", None)
        self.progress.configure(value=0, maximum=len(inputs))
        self.status_var.set(f"Downloading 0/{len(inputs)}...")

        self.worker = threading.Thread(
            target=self._work, args=(inputs, out_dir, self.overwrite_var.get(), delay),
            daemon=True,
        )
        self.worker.start()

    def _cancel(self):
        self.cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("Cancelling...")

    def _work(self, inputs, out_dir, overwrite, delay):
        def log(line, tag=None):
            self.queue.put(("line", line, tag))

        def progress(done):
            self.queue.put(("progress", done))

        try:
            result = run_job(
                inputs, out_dir, overwrite=overwrite, delay=delay,
                log=log, cancel=self.cancel_event.is_set, progress=progress,
            )
            self.queue.put(("done", result))
        except Exception as err:  # defensive: never let the thread die silently
            self.queue.put(("error", str(err)))

    # ------------------------------------------------------------------ PDF

    def _on_cricut_toggle(self):
        """Cricut mode overrides layout/per page/spacing/scale - lock those."""
        state = "disabled" if self.cricut_var.get() else "readonly"
        for combo in (self.orientation_combo, self.per_page_combo, self.spacing_combo):
            combo.configure(state=state)
        self.pdf_scale_spin.configure(
            state="disabled" if self.cricut_var.get() else "normal"
        )

    def _on_svg_toggle(self):
        self.create_pdf_btn.configure(
            text="Create SVG" if self.svg_var.get() else "Create PDF"
        )

    def _pdf_options(self):
        """Read the PDF widgets into a PdfOptions object."""
        from scryfall_pdf import GUIDE_LABELS, PdfOptions

        try:
            scale = max(0.1, min(1.5, float(self.pdf_scale_var.get().replace(",", ".")) / 100.0))
        except ValueError:
            scale = 1.0
        try:
            per_page = int(self.per_page_var.get().strip())
        except ValueError:  # "Auto"
            per_page = 0
        spacing_map = {"Flush": 0.0, "2 mm": 2.0, "4 mm": 4.0}
        return PdfOptions(
            paper=self.paper_var.get().casefold(),
            landscape=self.orientation_var.get() == "Landscape",
            scale=scale,
            per_page=per_page,
            gutter_mm=spacing_map.get(self.spacing_var.get(), 0.0),
            guides=GUIDE_LABELS.get(self.guides_var.get(), "crosses"),
            backs=self.backs_var.get(),
            cricut=self.cricut_var.get(),
        )

    def _make_pdf(self):
        """Build the print-and-cut PDF on demand (not after every download)."""
        if self.worker and self.worker.is_alive():
            return
        opts = self._pdf_options()
        out_dir = Path(self.output_var.get().strip() or "scryfall_pngs")

        if self.svg_var.get():
            # Cutting template only depends on the grid, not on the cards.
            svg_path = _next_pdf_path(out_dir, base="cutting_template", suffix=".svg")
            self._set_running(True, cancellable=False)
            self.status_var.set("Creating SVG...")
            self.worker = threading.Thread(
                target=self._pdf_work, args=([], svg_path, opts, True), daemon=True
            )
            self.worker.start()
            return

        items, missing = self._pdf_items(out_dir)
        if self.pending_failed:
            for name in self.pending_failed:
                self._log_line(f"[fail] Not in PDF - download failed: {name}", "fail")
        for name in missing:
            self._log_line(f"[fail] Not in PDF - no image in folder for: {name}", "fail")
        if not items:
            messagebox.showinfo(APP_TITLE, "Nothing to put in the PDF - download some cards first.")
            return

        pdf_path = _next_pdf_path(out_dir)
        self._set_running(True, cancellable=False)
        self.status_var.set("Creating PDF...")
        self.worker = threading.Thread(
            target=self._pdf_work, args=(items, pdf_path, opts, False), daemon=True
        )
        self.worker.start()

    def _pdf_items(self, out_dir: Path):
        """Decide what goes into the PDF.

        Precedence: the last download run's cards (keeps decklist counts);
        else the pasted card list matched against PNGs already in the folder;
        else one copy of every PNG in the folder.
        Returns (items, missing_display_names).
        """
        if self.pending_pdf:
            return [(Path(p), c) for p, c in self.pending_pdf.items()], []

        inputs = collect_inputs(self.card_list.get("1.0", "end").splitlines())
        if inputs:
            folder = {p.name.casefold(): p for p in out_dir.glob("*.png")} if out_dir.exists() else {}
            items, missing = [], []
            for display, ident in inputs:
                stem = sanitize_filename(ident["name"])
                if ident.get("collector_number") and ident.get("set"):
                    stem += f" ({ident['set'].upper()}-{ident['collector_number']})"
                hit = folder.get((stem + ".png").casefold())
                if hit is None:
                    missing.append(display)
                else:
                    items.append((hit, max(1, int(ident.get("count", 1)))))
            if items or missing:
                self._log_line(
                    f"No downloads this session; matching the card list against {out_dir}.", None
                )
                return items, missing

        pngs = sorted(out_dir.glob("*.png")) if out_dir.exists() else []
        if pngs:
            self._log_line(
                f"No downloads this session and an empty card list; "
                f"using {len(pngs)} PNG(s) from the folder (1 copy each).", None
            )
        return [(p, 1) for p in pngs], []

    def _pdf_work(self, items, out_path, opts, as_svg=False):
        def log(line, tag=None):
            self.queue.put(("line", line, tag))

        try:
            if as_svg:
                from scryfall_pdf import build_cutting_svg

                count = build_cutting_svg(opts, out_path, log=log)
                self.queue.put(("pdf_done", 1, count, str(out_path), "SVG"))
            else:
                from scryfall_pdf import build_pdf

                pages, cards = build_pdf(items, out_path, opts, log=log)
                self.queue.put(("pdf_done", pages, cards, str(out_path), "PDF"))
        except Exception as err:
            self.queue.put(("error", str(err)))

    # ------------------------------------------------------------- UI plumbing

    def _set_running(self, running: bool, cancellable: bool = True):
        state = "disabled" if running else "normal"
        self.download_btn.configure(state=state)
        self.create_pdf_btn.configure(state=state)
        self.cancel_btn.configure(
            state="normal" if (running and cancellable) else "disabled"
        )

    def _log_line(self, line: str, tag: str | None):
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n", tag or ())
        self.log.configure(state="disabled")
        self.log.see("end")

    def _drain_queue(self):
        try:
            while True:
                msg = self.queue.get_nowait()
                kind = msg[0]
                if kind == "line":
                    self._log_line(msg[1], msg[2])
                elif kind == "progress":
                    self.progress.configure(value=msg[1])
                    self.status_var.set(
                        f"Downloading {msg[1]}/{int(self.progress['maximum'])}..."
                    )
                elif kind == "done":
                    downloaded, skipped, failed, failed_names, cancelled, pdf_items = msg[1]
                    for path, count in pdf_items or []:
                        self.pending_pdf[str(path)] = count
                    self.pending_failed = list(failed_names or [])
                    self.progress.configure(value=self.progress["maximum"])
                    summary = (
                        f"{downloaded} downloaded, {skipped} skipped, {failed} failed"
                        + (" (cancelled)" if cancelled else "")
                    )
                    self._log_line("-" * 60, None)
                    self._log_line(summary, "fail" if failed else "ok")
                    if failed_names:
                        self._log_line("Failed cards: " + ", ".join(failed_names), "fail")
                    self.status_var.set(summary)
                    self._set_running(False)
                elif kind == "pdf_done":
                    pages, cards, path, label = msg[1], msg[2], msg[3], msg[4]
                    if label == "SVG":
                        self._log_line(f"[ ok ] SVG saved: {path} ({cards} cut rectangles)", "ok")
                        self.status_var.set(f"SVG created: {cards} cut rectangles")
                    else:
                        self._log_line(
                            f"[ ok ] PDF saved: {path} ({pages} pages, {cards} cards)", "ok"
                        )
                        self.status_var.set(f"PDF created: {pages} pages, {cards} cards")
                    self._set_running(False)
                elif kind == "error":
                    self._log_line(f"error: {msg[1]}", "fail")
                    self.status_var.set("Error — see log.")
                    self._set_running(False)
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def _on_close(self):
        self.cancel_event.set()
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
