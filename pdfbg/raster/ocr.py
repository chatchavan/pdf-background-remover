"""Text-line recognition with Apple Vision (macOS only)."""

from __future__ import annotations

from dataclasses import dataclass

LANGUAGES = ["en-US", "de-DE"]


@dataclass
class OcrLine:
    text: str
    confidence: float
    # Pixel box in the image, top-left origin: x0, y0, x1, y1.
    box: tuple[int, int, int, int]


def recognise(image_bytes: bytes, width: int, height: int) -> list[OcrLine]:
    """Text lines in an encoded image (JPEG, PNG, …). `width`/`height` are
    the image's pixel size, used to scale Vision's normalised boxes."""
    import Vision
    from Foundation import NSData

    data = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    request.setRecognitionLanguages_(LANGUAGES)
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Vision text recognition failed: {error}")
    lines = []
    for obs in request.results() or []:
        candidates = obs.topCandidates_(1)
        if not candidates:
            continue
        best = candidates[0]
        b = obs.boundingBox()  # normalised, bottom-left origin
        x0 = round(b.origin.x * width)
        x1 = round((b.origin.x + b.size.width) * width)
        y0 = round((1 - b.origin.y - b.size.height) * height)
        y1 = round((1 - b.origin.y) * height)
        lines.append(OcrLine(str(best.string()), float(best.confidence()), (x0, y0, x1, y1)))
    return lines
