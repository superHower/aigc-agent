from PIL import Image

from backend.services.thumbnails import thumbnail_path


def test_preview_is_small_cached_and_invalidated_when_original_changes(tmp_path):
    source = tmp_path / 'original.png'
    cache = tmp_path / 'previews'
    Image.new('RGB', (2400, 1200), 'red').save(source)
    original = source.read_bytes()
    preview = thumbnail_path(source, cache)
    with Image.open(preview) as image:
        assert image.format == 'WEBP'
        assert image.size == (480, 240)
    timestamp = preview.stat().st_mtime_ns
    assert thumbnail_path(source, cache) == preview
    assert preview.stat().st_mtime_ns == timestamp
    assert source.read_bytes() == original
    Image.new('RGB', (600, 1800), 'blue').save(source)
    updated = thumbnail_path(source, cache)
    assert updated != preview
    with Image.open(updated) as image:
        assert image.size == (160, 480)
