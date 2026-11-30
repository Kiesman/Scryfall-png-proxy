"""Double-clickable launcher for the Scryfall PNG Downloader GUI.

Windows runs .pyw files with pythonw.exe, so double-clicking this file opens
the GUI directly with no console window. Keep this file in the same folder as
scryfall_gui.py and scryfall_png.py.
"""
import sys
import traceback
from pathlib import Path

# Make sure the GUI module (kept next to this file) is importable
# no matter which directory the file is launched from.
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from scryfall_gui import main
    main()
except Exception:
    # pythonw has no console, so surface any startup error as a dialog.
    import tkinter
    from tkinter import messagebox

    root = tkinter.Tk()
    root.withdraw()
    messagebox.showerror(
        "Scryfall PNG Downloader",
        "Startup failed:\n\n" + traceback.format_exc(limit=3),
    )
