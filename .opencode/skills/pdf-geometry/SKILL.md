---
name: PDF Geometry Test
description: Verify PDF card and crop-guide coordinates by recording canvas calls instead of eyeballing the output
---

Never verify guide positions by eye - a positioning bug shipped that way once.

Pattern:

- Monkeypatch `reportlab.pdfgen.canvas.Canvas` with a recorder class that
  captures `line`, `rect`, `drawImage`, and `showPage` calls before calling
  `build_pdf`.
- Compute expected card edges independently from the layout constants,
  including the `CRICUT` dict when `cricut=True`.
- Assert every guide coordinate in mm against those edges. Guides come from the
  exact edges of every card, both sides of a gutter - never from
  `i*(card+gutter)`.
- Full guide lines extend 4 mm past the grid into the margins.
- Page count: regex `/Type\s*/Page[^s]` over the PDF bytes.

Also assert: Letter landscape, 4x2 grid, true 2.5x3.5 in cards, gutter 0, and
for Cricut the pitches 66.9925 / 91.99034 mm with the first cut at
x=7.70467 / y=17.94933 from the top left.
