# Raster text cleanup: bake-off (WP5)

`tools/bakeoff.py sample/raster-background.pdf docs-dev/bakeoff/bakeoff.png` runs Apple Vision OCR on the page image, finds one region per sticky note, and renders each region with three methods side by side.

## Pipeline (`pdfbg/raster/`)
- **OCR** (`ocr.py`): `VNRecognizeTextRequest`, accurate, en-US + de-DE. About 1 s for the 4528×5553 sample, 25 lines, all with confidence 1.0. One error: "note lest sticky".
- **Regions** (`clean.py`):
  - The background colour is the mode (5-bit bins) of the pixels in and around each OCR line.
  - Each line box grows outwards in 4 px steps while the strip outside is ≥ 90 % that colour.
  - Overlapping boxes of the same colour merge into one region.
  - The colour tolerance is 28, shrinking to (255 − min channel) / 2 for near-white backgrounds. Otherwise the light-grey note grew into the white page.
- **Ink colour:** the median of the pixels farthest from the background inside the lines. It prints as black when its luminance is > 0.6.
- **Rim and shadow:** a ring of 8 % of the region's short side around it is whitened if a pixel is light and grey (the shadow) or lies on the line from the region colour to white (the anti-aliased rim).

## Methods compared
- **a. Colour mask:** background-coloured pixels become white. Halos are acceptable, but it fails on light-on-dark text (white text on the black note stays white).
- **b. Unmix and re-ink:** each pixel's ink share α along background→ink, clamped (α − 0.12) / 0.76, redrawn on white in the print ink colour. Clean edges, and it handles the black note.
- **c. OCR text:** the region is whitened and the OCR lines are drawn in Helvetica, fitted to each line box. It repeats OCR errors and loses the font and line sizes.

The user's spec chose b plus an invisible OCR text layer (default), and c as the alternative.
