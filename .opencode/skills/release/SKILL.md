---
name: Release
description: Cut a GitHub release for Scryfall PNG Downloader - tag, zip the app folder, create the release, upload the asset
---

Repo: `Kiesman/Scryfall-png-proxy`, remote `origin`.

1. Kill every running `Scryfall PNG Downloader.exe` - locked DLLs break the zip.
2. Confirm the folder build is current (see the `build-exe` skill).
3. Zip `Scryfall PNG Downloader\` as `Scryfall-PNG-Downloader-vX.Y.Z.zip` at the
   repo root.
4. Annotated tag: `git tag -a vX.Y.Z -m "..."`, then `git push origin vX.Y.Z`.
5. Create the release with `POST /repos/Kiesman/Scryfall-png-proxy/releases`
   (`tag_name`, `name`, `body`).
6. Upload the asset to the `upload_url` with `Content-Type: application/zip`
   and `--data-binary @Scryfall-PNG-Downloader-vX.Y.Z.zip`.
7. Verify `size` and `browser_download_url` in the response.

Auth: `git credential fill` (Git Credential Manager) supplies the token. Send
it in an `Authorization: Bearer` header; never print it or write it to a file.

Version bump: minor for features, patch for fixes. Ask the user when the bump
is ambiguous.
