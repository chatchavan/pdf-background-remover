# Engine design (WP1–WP2)

`pdfbg/engine/` uses pikepdf and has no Qt dependency. PyMuPDF is used only by the tests and the UI, for rendering.

## Pipeline
1. **Walk** (`interpret.py`): parse the page's content stream, recursing into Form XObjects. Track the CTM, the clip box, fill and stroke colours, and the text state. Every painting operation becomes an `Item` in drawing order (`fill`, `shading`, `image`, `stroke`, `text`) with a page-space bbox and a `loc` = (chain of `Do` op indices, op index).
2. **Classify** (`classify.py`): a fill, shading or image has *content on top* when a later item lies ≥ 70 % inside its box and that item is either
   - text or an image, or
   - vector content smaller than half the shape that is not near-white and not the shape's own colour (otherwise logos and outlined lettering, built from same-colour layers and white knock-outs, would count).

   An image that sits inside an earlier non-white background and covers less than half of it is treated as an illustration (an icon on a card), not a background.
2b. **Drop shadows**: an image followed within 5 items by a fill whose box overlaps it with IoU ≥ 0.8 is that fill's shadow (`Shape.shadow_of`). It is removed whenever the fill is, unless it has its own hand override.
3. **Rules → plan** (`removed_ids`, `text_to_darken`):
   - Near-white shapes are kept unless that option is on. Picked colours remove fills regardless of content.
   - Otherwise the per-kind toggle applies to shapes with content on top.
   - Hand overrides win.
   - Light text (luminance ≥ threshold) is darkened only when the topmost shape under it is removed. Light text that was already on white paper is left alone.
4. **Rewrite** (`rewrite.py`):
   - Fill ops become `n`, or `S`/`s` when stroked too. `sh`, image `Do` and inline images are dropped.
   - Darkened text gets `0 g`/`0 G` before it and its original colour ops after it. `q`/`Q` are not allowed inside `BT`, and an `sc` in a device space is restored as `rg`/`g`/`k`.
   - A Form XObject with patches is cloned per placement (`<name>_nobgN`), so shared forms and other pages stay intact.
   - Annotations are never touched.

## Known limits
- A raster image that bakes background and illustration together (e.g. card art) can only be removed or kept as a whole.
- Text boxes come from font widths. They are approximate for fonts without `/Widths` and for non-Identity CMaps.
- Colours are approximate sRGB. Separation tint transforms of type 0 and 2 are evaluated; other types fall back to grey.
- Tiling-pattern fills are treated as fills with unknown colour (never near-white, never pickable).
