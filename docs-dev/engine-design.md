# Engine design (WP1–WP2, WP6–WP7)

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

## Raster images (WP7, "Clean text in images")
Off by default; with it on, OCR runs once per image the first time a page is planned (`Document.image_regions`).
1. **Which images:** image XObjects not removed whole by the rules (the "Images behind content" rule wins). Inline images, image masks and images under 48 px are skipped. Images are decoded with PyMuPDF (`Pixmap(doc, xref)`), converted to RGB.
2. **Regions** (`raster/clean.py`):
   - Text: Apple Vision OCR lines (en + de); each line's background is the mode colour around it. Lines on the plain page (every channel ≥ 250) get no region. The line box grows by 4 px strips while a strip is ≥ 90 % background colour (only strips are compared, ~0.1 s per page). Overlapping boxes of the same colour merge.
   - Flat colour blocks without text: the image is cut into ~400 cells along its long side; flat cells of similar colour are joined (gradients allowed). A join of ≥ 0.2 % of the image that fills ≥ 85 % of its box, with each side ≥ 5 % of the short image side, is a block.
   - A region whose background is near-white (min channel ≥ 242) is kept unless "Include near-white fills" is on, as for vector fills.
3. **Cleaning** (`clean_image`):
   - `unmix` (default): each pixel's share along background → ink is redrawn on white in the print ink (the original, or black when it is light).
   - `ocr_text`: the region is whitened.
   - Blocks are colour-masked. A ring of 12 % of the region size around it loses shadows (light, low-chroma pixels) and the rim that blends the region colour into white.
4. **Rewrite:** the `Do` paints a new DCTDecode RGB image (JPEG quality estimated from the original's quantisation table, else 90; `/SMask` kept), named `<name>_cleanN`, followed by a text layer in image pixel space: Helvetica (WinAnsi), invisible (`3 Tr`, stretched to each OCR box) for `unmix`, visible in the print ink and fitted for `ocr_text`. One new stream per cleaned image and region set is shared by all its placements in a file.
5. **Overrides:** per region, keyed `(page, image item id, region index)`, separate from shape overrides.

## Known limits
- A raster image without text whose background is not a flat colour block (e.g. card art on a texture) can only be removed or kept as a whole.
- OCR text in the text layer has Vision's errors, and only the cleaned regions get a text layer.
- Text boxes come from font widths. They are approximate for fonts without `/Widths` and for non-Identity CMaps.
- Colours are approximate sRGB. Separation tint transforms of type 0 and 2 are evaluated; other types fall back to grey.
- Tiling-pattern fills are treated as fills with unknown colour (never near-white, never pickable).
