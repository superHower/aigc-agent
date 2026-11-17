from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw
from backend.services.media_storage import scoped, local_file, persist


MAX_MASK_BYTES = 4 * 1024 * 1024


def validate_bbox(width: int, height: int, bbox: tuple[int, int, int, int]) -> None:
    x1, y1, x2, y2 = bbox
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError("mask rectangle is outside image bounds")


def create_mask(
    width: int,
    height: int,
    bbox: tuple[int, int, int, int],
    path: Path,
) -> Path:
    validate_bbox(width, height, bbox)
    path.parent.mkdir(parents=True, exist_ok=True)
    mask = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    draw = ImageDraw.Draw(mask)
    draw.rectangle(bbox, fill=(255, 255, 255, 0))
    mask.save(path, format="PNG", optimize=True)
    if path.stat().st_size > MAX_MASK_BYTES:
        path.unlink(missing_ok=True)
        raise ValueError("generated mask exceeds the 4 MB limit")
    with Image.open(path) as saved:
        if saved.size != (width, height) or saved.mode != "RGBA":
            path.unlink(missing_ok=True)
            raise ValueError("generated mask has invalid dimensions or mode")
    return path


@scoped
def create_background_mask(input_path: Path, path: Path) -> Path:
    try:
        from rembg import remove
    except ImportError as exc:
        raise RuntimeError("background editing requires rembg; install the stage-five dependencies") from exc
    with Image.open(local_file(input_path)).convert("RGBA") as source:
        foreground = remove(source)
        alpha = foreground.getchannel("A")
        mask = Image.new("RGBA", source.size, (0, 0, 0, 255))
        mask.putalpha(alpha.point(lambda value: 0 if value < 128 else 255))
        path.parent.mkdir(parents=True, exist_ok=True)
        mask.save(path, "PNG", optimize=True)
    if path.stat().st_size > MAX_MASK_BYTES:
        path.unlink(missing_ok=True)
        raise ValueError("generated background mask exceeds the 4 MB limit")
    return path
