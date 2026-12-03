---
name: Build EXE
description: Rebuild the PyInstaller folder build of Scryfall PNG Downloader and replace the shareable app folder
---

Onedir (folder) build - deliberately NOT onefile.

1. Kill every running `Scryfall PNG Downloader.exe`. A running instance locks
   DLLs; replacing the folder mid-run once left it corrupted (23 of 1001 files).
2. Run:

   ```powershell
   python -m PyInstaller --windowed --clean --name "Scryfall PNG Downloader" "Scryfall PNG Downloader.pyw"
   ```

3. Move `dist\Scryfall PNG Downloader\` over the existing folder at the project
   root.
4. Delete `build\`, `dist\`, and the generated `.spec`.
5. Verify the final folder has ~1001 files.
6. Launch-test the exe, then close it.
