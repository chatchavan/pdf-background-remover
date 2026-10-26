# PDF Background Remover

## Goal
A macOS app: drop a PDF and it removes the filled backgrounds behind content (table-cell shading, coloured panels and slide backgrounds, gradients, background photos). Optionally ("Clean text in images", off by default) it also whitens coloured backgrounds behind text baked into raster images, using Apple Vision OCR. It shows Before/After, lets the user click single shapes to remove or keep them, and saves `<name> (no background).pdf` beside the original. The original is never overwritten, and annotations (highlights, notes, ink) are never touched.

## Stack
- Python 3.14 with uv (`pyproject.toml` + `uv.lock`, venv in `.venv`). Install with `uv sync`.
- `pdfbg/engine/`: pikepdf only, no Qt. It walks and rewrites content streams. See `docs-dev/engine-design.md` for the pipeline, the heuristics and the known limits.
- `pdfbg/raster/`: numpy + Apple Vision (`pyobjc-framework-Vision`). OCR, region finding and cleaning of raster images; `pdfimage.py` connects them to the engine. The bake-off that chose the method is in `docs-dev/raster-bakeoff.md` (`tools/bakeoff.py` regenerates it).
- `pdfbg/ui/`: PySide6. PyMuPDF renders the Before/After previews. See `docs-dev/ui-design.md`.
- Packaging: PyInstaller, via `Ω build PDF background remover.command`, into `dist/`. The script adds `CFBundleDocumentTypes` for PDF and ad-hoc signs the bundle. It does not install to `/Applications`.

## Commands
- Run: `.venv/bin/python main.py [file.pdf]`
- Tests: `.venv/bin/python -m pytest -q`. The UI tests run with `QT_QPA_PLATFORM=offscreen`, which they set themselves.
- Build the app: double-click `Ω build PDF background remover.command`.

## Things that bit
- **Item locations:** `Item.loc` is (chain of `Do` op indices, op index). It is only valid because the walker (`interpret.py`) and the rewrite (`rewrite.py`) both parse with `pikepdf.parse_content_stream`. Keep it that way.
- **Darkening text:** `q`/`Q` are not allowed inside `BT`…`ET`, so darkened text is wrapped in `0 g` … original colour ops. An `sc` in a device space is restored as `rg`/`g`/`k`, because `0 g` switched the space.
- **Overlay coordinates:** `page.transformation_matrix` from PyMuPDF puts overlays in the wrong place on rotated pages with a CropBox offset. Use `pdf_to_view()` in `pdfbg/ui/coords.py`, which flips about the CropBox and then applies `rotation_matrix`.
- **PyMuPDF 2.0 layout module:** PyMuPDF 2.0 pulls in `pymupdf-layout`, `pymupdf4llm` and `onnxruntime`, and imports the layout module when it can. In the frozen app that import crashes for lack of data files, so the build excludes those modules (PyMuPDF catches the `ImportError`).
- **Raster cleaning:** the cleaned image is a new XObject (`<name>_cleanN`); the original stays for other uses. Its OCR text layer is drawn in image pixel space after the `Do` (a flipped `cm`, so glyphs need a negative y scale in `Tm`). Region growth compares only the strips next to the box; a full-image colour mask per colour took 2.3 s. Vision misreads ("note lest sticky") end up in the text layer, and cleaning sometimes fixes them on re-OCR.
- **Frozen OCR:** PyInstaller bundles `Vision` and `Foundation` from pyobjc without extra flags; no TCC permission is needed for Vision.
- **Classification rules:** they were tuned against real files. Same-colour layers and white knock-outs on a fill are not "content" (logos). An image covering less than half of an earlier non-white background is an illustration. Light text is darkened only when its own background is removed. Check any change against the stress set: the PDFs under `~/local_git` (newspaper issues, slides, game cards, R plots).

## Conventions
- Design documents go in `docs-dev/`.
- Commit locally after each work package; don't push unless asked.
