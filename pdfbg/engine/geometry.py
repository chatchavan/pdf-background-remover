"""Affine matrices and boxes in PDF user space (bottom-left origin)."""

from __future__ import annotations

from dataclasses import dataclass

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m: Matrix, n: Matrix) -> Matrix:
    """m then n (PDF convention: a point is transformed by m, then by n)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (
        a * A + b * C,
        a * B + b * D,
        c * A + d * C,
        c * B + d * D,
        e * A + f * C + E,
        e * B + f * D + F,
    )


def apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @staticmethod
    def of_points(points: list[tuple[float, float]]) -> "Box | None":
        if not points:
            return None
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return Box(min(xs), min(ys), max(xs), max(ys))

    def transformed(self, m: Matrix) -> "Box":
        corners = [(self.x0, self.y0), (self.x1, self.y0), (self.x0, self.y1), (self.x1, self.y1)]
        return Box.of_points([apply(m, x, y) for x, y in corners])  # type: ignore[return-value]

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height

    def intersect(self, other: "Box | None") -> "Box":
        if other is None:
            return self
        return Box(max(self.x0, other.x0), max(self.y0, other.y0), min(self.x1, other.x1), min(self.y1, other.y1))

    def overlap_area(self, other: "Box") -> float:
        return self.intersect(other).area if self.x1 > other.x0 and other.x1 > self.x0 else 0.0

    def fraction_inside(self, outer: "Box") -> float:
        """How much of this box lies inside `outer` (0..1). A zero-area box
        (a hairline) counts by its extent instead."""
        if self.area > 0:
            return self.overlap_area(outer) / self.area
        inside = (
            outer.x0 <= self.x0 and self.x1 <= outer.x1 and outer.y0 <= self.y0 and self.y1 <= outer.y1
        )
        return 1.0 if inside else 0.0
