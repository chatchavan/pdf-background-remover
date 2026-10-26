# UI design (WP0 mock)

One PDF at a time. Annotations (highlights, notes, ink) are never touched.

## Window
- **Toolbar:** Open…, file name, page ◀ n / N ▶, view mode (Side by side / Before / After), zoom − Fit + with percentage, "Show marks".
- **Before** (left): the original page with a mark on every shape the rules or hand edits remove. Clicking a shape toggles it between remove and keep. When shapes overlap, the click picks the smallest one under the pointer. Dragging pans the view. Hovering shows the shape's outline and a tooltip with its kind, colour, size and whether content is drawn on top.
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
- **Summary + Save copy…:** saves beside the original as `<name> (no background).pdf` and never overwrites the original.

## Mock limitations (replaced in WP1–WP3)
- Shapes come from PyMuPDF `get_drawings()`. Marks are bounding boxes, and shadings and images are not listed yet.
- "Content on top" is guessed from text overlap only.
- The After view is faked: it whitens the pixels that match each removed fill's colour. Text darkening is not shown, and Save writes nothing.
