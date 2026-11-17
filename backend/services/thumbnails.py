"""Small, versioned previews; originals remain untouched."""
import hashlib
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageOps
from backend.services.media_storage import scoped, local_file, available, persist


@scoped
def thumbnail_path(source: Path, cache: Path, edge: int = 480) -> Path:
    identity = str(source.resolve())
    source = local_file(source)
    stat = source.stat()
    from backend.services.media_storage import service_for
    storage = service_for(identity)
    record = storage.record(identity) if storage else None
    version = f'{identity}:{record["sha256"] if record else stat.st_mtime_ns}:{stat.st_size}:{edge}'
    target = cache / (hashlib.sha256(version.encode()).hexdigest() + '.webp')
    if available(target):
        return target
    cache.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=cache, suffix='.webp')
    os.close(descriptor)
    temporary = Path(name)
    try:
        with Image.open(source) as image:
            image.draft('RGB', (edge, edge))
            image = ImageOps.exif_transpose(image)
            image.thumbnail((edge, edge))
            image.convert('RGBA' if 'A' in image.getbands() else 'RGB').save(temporary, 'WEBP', quality=78)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    persist(target)
    return target
