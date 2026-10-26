"""Which painted items are backgrounds, and which text gets darkened."""

from __future__ import annotations

from dataclasses import dataclass, field

from pdfbg.engine.colour import RGB, is_near_white, luminance, same_colour
from pdfbg.engine.geometry import Box
from pdfbg.engine.interpret import Item

# A later item counts as "content on top" of a shape when this much of it
# lies inside the shape's box…
INSIDE_FRACTION = 0.7
# …and, for vector content, when it is clearly smaller than the shape (so
# a table rule drawn over a cell edge, or a same-size twin, does not count).
VECTOR_MAX_AREA_RATIO = 0.5
# An image on an earlier background counts as an illustration (kept) only
# when it is clearly smaller; a photo filling most of a panel is itself the
# background of the text on it.
ILLUSTRATION_MAX_AREA_RATIO = 0.5
# Text sits "on" a shape when at least this much of it is inside.
TEXT_ON_SHAPE_FRACTION = 0.5
GRID = 24


@dataclass
class Rules:
    under_content: bool = True
    near_white: bool = False
    shadings: bool = True
    images: bool = True
    darken_text: bool = True
    darken_threshold: float = 0.6  # text at least this light becomes black
    picked_colours: list[RGB] = field(default_factory=list)
    # Raster images: clean the background behind their text (runs OCR).
    clean_images: bool = False
    image_method: str = "unmix"  # pdfbg.raster.clean.METHOD_*


@dataclass
class Shape:
    """A removable item plus what the analysis found out about it."""

    item: Item
    under_content: bool
    # An image drawn just before a fill of nearly the same box: the fill's
    # drop shadow, removed together with that fill.
    shadow_of: int | None = None

    @property
    def id(self) -> int:
        return self.item.id

    @property
    def kind(self) -> str:
        return self.item.kind

    @property
    def colour(self) -> RGB | None:
        return self.item.colour

    @property
    def near_white(self) -> bool:
        return is_near_white(self.item.colour)


class _Grid:
    """Coarse spatial index of item boxes over the page."""

    def __init__(self, page: Box, items: list[Item]) -> None:
        self.page = page
        self.cells: dict[tuple[int, int], list[Item]] = {}
        for it in items:
            for key in self._keys(it.bbox):
                self.cells.setdefault(key, []).append(it)

    def _keys(self, b: Box):
        w = max(self.page.width, 1) / GRID
        h = max(self.page.height, 1) / GRID

        def clamp(v: float) -> int:
            return min(GRID - 1, max(0, int(v)))

        for i in range(clamp((b.x0 - self.page.x0) / w), clamp((b.x1 - self.page.x0) / w) + 1):
            for j in range(clamp((b.y0 - self.page.y0) / h), clamp((b.y1 - self.page.y0) / h) + 1):
                yield (i, j)

    def near(self, b: Box) -> dict[int, Item]:
        found: dict[int, Item] = {}
        for key in self._keys(b):
            for it in self.cells.get(key, ()):
                found[it.id] = it
        return found


def find_shapes(items: list[Item], page: Box) -> list[Shape]:
    grid = _Grid(page, items)
    shapes: list[Shape] = []
    for it in items:
        if not it.is_shape:
            continue
        on_top = _has_content_on_top(it, grid)
        if on_top and it.kind == "image" and _sits_on_background(it, shapes):
            # An illustration placed on a card texture or a coloured panel
            # is content of that background, even with text running over it.
            on_top = False
        shapes.append(Shape(it, on_top))
    _link_shadows(shapes)
    return shapes


# A shadow image and its fill: boxes overlapping this much (intersection
# over union), drawn at most this many items apart.
SHADOW_MIN_IOU = 0.8
SHADOW_MAX_GAP = 5


def _link_shadows(shapes: list[Shape]) -> None:
    for i, s in enumerate(shapes):
        if s.kind != "image":
            continue
        for later in shapes[i + 1 :]:
            if later.id - s.id > SHADOW_MAX_GAP:
                break
            if later.kind == "fill" and _iou(s.item.bbox, later.item.bbox) >= SHADOW_MIN_IOU:
                s.shadow_of = later.id
                break


def _iou(a: Box, b: Box) -> float:
    inter = a.overlap_area(b) if a.y1 > b.y0 and b.y1 > a.y0 else 0.0
    union = a.area + b.area - inter
    return inter / union if union > 0 else 0.0


def _has_content_on_top(shape: Item, grid: _Grid) -> bool:
    if shape.bbox.area <= 0:
        return False
    for other in grid.near(shape.bbox).values():
        if other.id <= shape.id:
            continue
        if other.bbox.fraction_inside(shape.bbox) < INSIDE_FRACTION:
            continue
        if other.kind in ("text", "image"):
            return True
        # Vector pieces only count when they could be drawings on the
        # shape: not white knock-outs and not more of the same colour
        # (both are how logos and outlined lettering are built).
        if (
            other.bbox.area < VECTOR_MAX_AREA_RATIO * shape.bbox.area
            and not is_near_white(other.colour)
            and not same_colour(other.colour, shape.colour)
        ):
            return True
    return False


def _sits_on_background(image: Item, earlier: list[Shape]) -> bool:
    return any(
        s.under_content and not s.near_white and s.kind in ("image", "fill")
        and image.bbox.fraction_inside(s.item.bbox) >= INSIDE_FRACTION
        and image.bbox.area < ILLUSTRATION_MAX_AREA_RATIO * s.item.bbox.area
        for s in earlier
    )


def rule_removes(shape: Shape, rules: Rules) -> bool:
    """What the rules alone decide, before any hand override."""
    if shape.near_white and not rules.near_white:
        return False
    if shape.kind == "fill" and any(same_colour(shape.colour, c) for c in rules.picked_colours):
        return True
    if not shape.under_content:
        return False
    return {"fill": rules.under_content, "shading": rules.shadings, "image": rules.images}[shape.kind]


def removed_ids(shapes: list[Shape], rules: Rules, overrides: dict[int, bool] | None = None) -> set[int]:
    overrides = overrides or {}
    removed = {s.id for s in shapes if overrides.get(s.id, rule_removes(s, rules))}
    for s in shapes:
        if s.shadow_of in removed and s.id not in overrides:
            removed.add(s.id)
    return removed


def text_to_darken(items: list[Item], shapes: list[Shape], removed: set[int], rules: Rules) -> set[int]:
    """Light text whose background is removed, so it would end up on white
    paper. Light text that was already on the page (e.g. grey captions) or
    on a kept shape stays as it is."""
    if not rules.darken_text:
        return set()
    page = _bounds(items)
    if page is None:
        return set()
    grid = _Grid(page, [s.item for s in shapes])
    by_id = {s.id: s for s in shapes}
    out = set()
    for it in items:
        if it.kind != "text" or not _is_light_text(it, rules.darken_threshold):
            continue
        under = [
            by_id[i] for i, other in grid.near(it.bbox).items()
            if i < it.id and it.bbox.fraction_inside(other.bbox) >= TEXT_ON_SHAPE_FRACTION
        ]
        top = max(under, key=lambda s: s.id, default=None)
        if top is not None and top.id in removed:
            out.add(it.id)
    return out


def _is_light_text(it: Item, threshold: float) -> bool:
    fills = it.render_mode in (0, 2, 4, 6)
    strokes = it.render_mode in (1, 2, 5, 6)
    light_fill = fills and it.colour is not None and luminance(it.colour) >= threshold
    light_stroke = strokes and it.stroke_colour is not None and luminance(it.stroke_colour) >= threshold
    return light_fill or light_stroke


def _bounds(items: list[Item]) -> Box | None:
    if not items:
        return None
    return Box(
        min(i.bbox.x0 for i in items), min(i.bbox.y0 for i in items),
        max(i.bbox.x1 for i in items), max(i.bbox.y1 for i in items),
    )
