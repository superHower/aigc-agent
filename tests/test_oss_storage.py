import io
from pathlib import Path

import pytest
from PIL import Image

from backend.db.task_store import TaskStore
from backend.db.operations import bootstrap_admin
from backend.services.media_storage import MediaStorage, StorageError, media_scope, local_file, persist, available, file_response
from backend.services.media_migration import scan, start, status
from backend.services.thumbnails import thumbnail_path
from backend.services.compositor import compose_images


class Bucket:
    bucket_name = 'test-private'

    def __init__(self):
        self.objects = {}
        self.corrupt = False
        self.writes = 0

    def object_exists(self, key):
        return key in self.objects

    def put_object_from_file(self, key, path, headers=None):
        self.objects[key] = Path(path).read_bytes()
        self.writes += 1

    def get_object(self, key):
        return io.BytesIO(b'corrupt' if self.corrupt else self.objects[key])

    def get_object_to_file(self, key, path):
        Path(path).write_bytes(b'corrupt' if self.corrupt else self.objects[key])

    def sign_url(self, method, key, ttl, params=None):
        return 'https://test-private.example/'+key+'?signature=test'


@pytest.fixture
def storage(tmp_path):
    store = TaskStore(tmp_path / 'data.sqlite')
    actor = bootstrap_admin(store, 'admin', 'test-password-123')
    root = tmp_path / 'media'
    root.mkdir()
    service = MediaStorage(store, root, Bucket())
    service.actor = actor
    yield service
    service.close()


def picture(storage, name='source/one.png'):
    path = storage.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (20, 10), 'red').save(path)
    return path


def test_publish_commit_read_preview_and_compose_after_original_removed(storage):
    path = picture(storage)
    expected = path.read_bytes()
    with media_scope():
        persist(path)
        assert path.is_file()
    assert not path.exists() and available(path)
    assert file_response(path).status_code == 307
    with media_scope():
        restored = local_file(path)
        assert restored.read_bytes() == expected
        assert restored != path
    assert not restored.exists() and storage.temporary_bytes == 0
    preview = thumbnail_path(path, storage.root / 'thumbnails')
    assert available(preview) and not preview.exists()
    assert thumbnail_path(path, storage.root / 'thumbnails') == preview
    output = storage.root / 'composite' / 'combined.png'
    compose_images([path], output, width=100, gap=0, background_color='#ffffff', padding_top=0, padding_bottom=0)
    assert output.is_file()


def test_failed_business_transaction_keeps_original(storage):
    path = picture(storage)
    with pytest.raises(RuntimeError):
        with media_scope():
            persist(path)
            raise RuntimeError('business commit failed')
    assert path.is_file()


def test_integrity_failure_and_database_failure_never_delete_original(storage, monkeypatch):
    path = picture(storage)
    storage.bucket.corrupt = True
    with pytest.raises(StorageError, match='完整性'):
        with media_scope():
            persist(path)
    assert path.is_file() and storage.record(path) is None
    storage.bucket.corrupt = False
    def failed():
        raise RuntimeError('db unavailable')
    monkeypatch.setattr(storage.store, 'transaction', failed)
    with pytest.raises(StorageError):
        storage.publish(path)
    assert path.is_file()


def test_read_integrity_and_temporary_budget_cleanup(storage):
    path = picture(storage)
    storage.publish(path)
    storage.bucket.corrupt = True
    with pytest.raises(StorageError):
        with media_scope():
            local_file(path)
    assert storage.temporary_bytes == 0
    assert not list((storage.root / '.oss-temp').iterdir())
    storage.bucket.corrupt = False
    storage.temporary_limit = 1
    with pytest.raises(StorageError, match='临时空间'):
        with media_scope():
            local_file(path)
    assert storage.temporary_bytes == 0


def test_migration_excludes_video_and_receipts_is_idempotent(storage):
    path = picture(storage)
    video = storage.root / 'output' / 'movie.mp4'
    video.parent.mkdir()
    video.write_bytes(b'video')
    receipt = storage.root / 'receipts' / 'result.json'
    receipt.parent.mkdir()
    receipt.write_text('{}')
    assert scan(storage)['count'] == 1
    ident = start(storage, storage.actor)
    storage.worker.join(10)
    result = status(storage)
    assert result['id'] == ident and result['counts'] == {'done': 1}
    assert result['released_bytes'] > 0 and not path.exists()
    assert video.read_bytes() == b'video' and receipt.exists()
    writes = storage.bucket.writes
    start(storage, storage.actor, retry=True)
    storage.worker.join(10)
    assert storage.bucket.writes == writes


def test_lease_protects_local_original_and_retry_releases(storage):
    path = picture(storage)
    with media_scope():
        assert local_file(path) == path
        start(storage, storage.actor)
        storage.worker.join(10)
        assert status(storage)['status'] == 'partial_failed'
        assert path.is_file()
    start(storage, storage.actor, retry=True)
    storage.worker.join(10)
    assert status(storage)['status'] == 'completed' and not path.exists()


def test_failed_migration_and_restart_can_resume(storage):
    path = picture(storage)
    storage.bucket.corrupt = True
    start(storage, storage.actor)
    storage.worker.join(10)
    assert path.is_file() and status(storage)['status'] == 'partial_failed'
    with storage.store.transaction() as db:
        db.execute("UPDATE media_migrations SET status='running'")
    bucket = storage.bucket
    storage.close()
    resumed = MediaStorage(storage.store, storage.root, bucket)
    try:
        assert status(resumed)['status'] == 'interrupted'
        bucket.corrupt = False
        start(resumed, storage.actor, retry=True)
        resumed.worker.join(10)
        assert status(resumed)['status'] == 'completed'
        assert not path.exists()
    finally:
        resumed.close()


def test_outside_root_and_symlinks_are_rejected(storage, tmp_path):
    outside = tmp_path / 'outside.png'
    outside.write_bytes(b'do not delete')
    with pytest.raises(StorageError):
        storage.publish(outside)
    path = storage.root / 'source' / 'link.png'
    path.parent.mkdir()
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip('symlink permission unavailable')
    assert scan(storage)['count'] == 0
    with pytest.raises(StorageError):
        storage.publish(path)
    assert outside.read_bytes() == b'do not delete'


def test_authenticated_api_upload_and_download(storage, monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from backend.main import app
    monkeypatch.setattr(app.state, 'store', storage.store, raising=False)
    monkeypatch.setattr(app.state, 'settings', SimpleNamespace(data_dir=storage.root), raising=False)
    monkeypatch.setattr(app.state, 'media_storage', storage, raising=False)
    client = TestClient(app)
    assert client.post('/api/auth/login', json={'account': 'admin', 'password': 'test-password-123'}).status_code == 200
    client.headers['X-CSRF-Token'] = client.cookies['csrf']
    payload = io.BytesIO()
    Image.new('RGB', (30, 20), 'green').save(payload, format='PNG')
    response = client.post('/api/upload', files={'files': ('new.png', payload.getvalue(), 'image/png')})
    assert response.status_code == 200, response.text
    file_id = response.json()['files'][0]['file_id']
    record = storage.store.get_file(file_id)
    assert not Path(record['path']).exists() and storage.record(record['path'])
    assert client.get('/api/files/'+file_id, follow_redirects=False).status_code == 307
    assert client.get('/api/files/'+file_id+'/thumbnail', follow_redirects=False).status_code == 307
    assert TestClient(app).get('/api/files/'+file_id, follow_redirects=False).status_code == 401
    assert client.get('/api/admin/storage/oss').json()['enabled']
    assert client.post('/api/admin/storage/oss/migrate', json={'confirm': False}).status_code == 422
