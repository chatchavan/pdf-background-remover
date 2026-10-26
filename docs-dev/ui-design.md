# UI design

One PDF at a time. Annotations (highlights, notes, ink) are never touched.

## Window
- **Toolbar:** Open…, file name, page ◀ n / N ▶, view mode (Side by side / Before / After), zoom − Fit + with percentage.
- **Before** (left): the original page with a mark on every shape the rules or hand edits remove. Clicking a shape toggles it between remove and keep. When shapes overlap, the click picks the smallest one under the pointer; among shapes of equal size it picks the topmost, because PDFs often paint the same image twice. Dragging pans the view. Hovering shows the shape's outline and a tooltip with its kind, colour, size and whether content is drawn on top.
- **After** (right): the result. Its zoom and scroll follow Before.
- **Drop:** drop a PDF anywhere on the window, or on the Dock icon, or press ⌘O.

## Marks
| Mark | Meaning |
|---|---|
| red dashed outline + hatch | removed by a rule |
| red solid outline + hatch | removed by hand (overrides the rules) |
| green dashed outline | kept by hand (overrides the rules) |
| grey dotted outline, hover only | other shapes, which are kept |

A hand edit that matches what the rules decide is dropped, so clicking twice restores "follow the rules".

## Rules panel
- **Remove:**
  - Fills with content on top (default on)
  - Include white and near-white fills (default off)
  - Gradients and shadings (on)
  - Images behind content (on)
- **Colours to remove everywhere:** a list of swatches. "Pick from page" arms a one-shot pick: the next click on a shape adds its fill colour instead of toggling the shape. "Remove colour" takes the selected colour out of the list.
- **Text:** "Darken light text to black" (on), with a "Lighter than" slider (30–95 %, default 60 %).
- **Hand edits:** a count for this page and in total, with Reset page and Reset all.
- **Preview:** the "Show marks" checkbox with the legend of marks under it (moved here from the toolbar after the WP0 review).
- **Summary + Save copy…:** saves beside the original as `<name> (no background).pdf` and never overwrites the original.

## Implementation notes
- Marks follow each shape's real path (clipped to its visible box), not just its bounding box. Images and shadings use their box.
- Overlays are placed with a flip about the PDF CropBox followed by PyMuPDF's `rotation_matrix`. `page.transformation_matrix` is wrong on rotated pages that have a CropBox offset; `tests/test_ui.py` checks the placement against rendered pixels for all four rotations.
- The After view re-renders a one-page rewritten PDF on every change. That takes about 0.1 s for a dense newspaper page.
- ⌘S saves without a dialog, to `<name> (no background).pdf`, and asks before replacing an existing output.
