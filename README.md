# PDF Background Remover

A macOS app that removes filled backgrounds from PDFs (table-cell shading, coloured boxes and panels, slide backgrounds, gradients, background photos) so the page prints cleanly on white paper. Text stays text, outlines and drawings stay, and annotations are left alone.

## Use
1. Drop a PDF on the window, on the Dock icon, or open one with ⌘O.
2. Compare **Before** (left) and **After** (right). Red marks show what will be removed.
3. Adjust:
   - **Remove:**
     - **Fills with content on top:** shapes with text, images or drawings on them.
     - **Include white and near-white fills:** off by default.
     - **Gradients and shadings.**
     - **Images behind content.**
   - **Colours to remove everywhere:** press **Pick from page**, then click a shape to remove every fill of its colour.
   - **Darken light text to black:** text that sat on a removed dark background would vanish on white paper. Text lighter than the slider value is set to black. Only text whose own background is removed is changed.
   - **Click a shape in Before** to remove or keep it by hand. A solid red mark means removed by hand, a green mark means kept by hand. Click again to go back to the rules. **Reset page** and **Reset all** clear hand edits.
   - **Preview → Show marks** hides or shows the marks. The legend is listed under it.
4. **Save copy…** (⌘S) writes `<name> (no background).pdf` next to the original. The original is never changed.

## Limits
- A raster image that has background and artwork baked together (e.g. a scanned page, or card art) can only be removed or kept as a whole.
- Deciding what counts as a "background" is a heuristic. Charts with value labels inside their bars, for example, may get bars marked. Check the preview and click to keep.
- Scanned PDFs have no vector backgrounds, so there is nothing to remove.

## Build and run
Needs [uv](https://docs.astral.sh/uv/).

```bash
uv sync
.venv/bin/python main.py [file.pdf]
```

Build the app with a double-click on `Ω build PDF background remover.command`. The result is `dist/PDF Background Remover.app`, about 180 MB. Drag it to `/Applications` yourself.

Run the tests:

```bash
.venv/bin/python -m pytest -q
```

## How it works
The engine (`pdfbg/engine/`, pikepdf) reads each page's content stream, including nested Form XObjects, and lists everything painted, in drawing order. It then decides which fills, shadings and images have content drawn on top of them. To remove one, it rewrites the stream:
- A fill becomes "no paint"; if the shape was also stroked, its outline stays.
- A shading or image is dropped.

Shared Form XObjects are copied for each place they appear, so other pages stay intact. Details are in `docs-dev/engine-design.md` and `docs-dev/ui-design.md`.
