"""Private OSS objects behind stable legacy path identifiers.

Paths in business records are identifiers, not a promise of a local file.
Every consumer must use local_file/available/response to resolve them.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import os
import tempfile
import threading
import json
import time
import urllib.request
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path

from backend.db.task_store import utc_now

IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff'}
DIRECTORIES = {'source', 'output', 'masks', 'composite', 'thumbnails', 'case-previews', 'payments'}
_services = {}
_scope = ContextVar('media_scope', default=None)


class StorageError(RuntimeError):
    pass


class EcsRoleProvider:
    """IMDSv2 credentials, refreshed before expiry; never persisted to disk."""
    def __init__(self, role):
        from urllib.parse import quote
        self.role = quote(role, safe='')
        self.lock = threading.Lock()
        self.cached = None
        self.expires = 0

    def get_credentials(self):
        from datetime import datetime
        from oss2.credentials import Credentials
        with self.lock:
            if self.cached and time.time() < self.expires - 300:
                return self.cached
            base = 'http://100.100.100.200/latest/'
            try:
                request = urllib.request.Request(base+'api/token', method='PUT',
                    headers={'X-aliyun-ecs-metadata-token-ttl-seconds': '60'})
                with urllib.request.urlopen(request, timeout=5) as response:
                    token = response.read().decode()
                request = urllib.request.Request(base+'meta-data/ram/security-credentials/'+self.role,
                    headers={'X-aliyun-ecs-metadata-token': token})
                with urllib.request.urlopen(request, timeout=5) as response:
                    data = json.load(response)
                if data.get('Code') != 'Success':
                    raise ValueError('metadata credentials unavailable')
                self.expires = datetime.fromisoformat(data['Expiration'].replace('Z', '+00:00')).timestamp()
                self.cached = Credentials(data['AccessKeyId'], data['AccessKeySecret'], data['SecurityToken'])
                return self.cached
            except Exception:
                raise StorageError('无法获取 ECS RAM 角色凭据，请检查角色绑定与元数据访问') from None


@contextmanager
def media_scope():
    with ExitStack() as stack:
        stack.media_success = False
        token = _scope.set(stack)
        try:
            yield
            stack.media_success = True
        finally:
            _scope.reset(token)


def scoped(function):
    if asyncio.iscoroutinefunction(function):
        @functools.wraps(function)
        async def asynchronous(*args, **kwargs):
            with media_scope():
                return await function(*args, **kwargs)
        return asynchronous
    @functools.wraps(function)
    def synchronous(*args, **kwargs):
        with media_scope():
            return function(*args, **kwargs)
    return synchronous


def service_for(path):
    candidate = Path(path).absolute()
    for root, storage in list(_services.items()):
        if candidate.is_relative_to(root):
            return storage
    return None


def available(path):
    if not path:
        return False
    storage = service_for(path)
    return bool(storage and storage.record(path)) or Path(path).is_file()


def local_file(path):
    """Resolve within a media_scope; leases last until that scope exits."""
    storage = service_for(path)
    if not storage:
        return Path(path)
    stack = _scope.get()
    if stack is None:
        raise RuntimeError('local_file requires media_scope')
    return stack.enter_context(storage.local(path))


def persist(path):
    storage = service_for(path)
    if storage and Path(path).suffix.lower() in IMAGE_SUFFIXES:
        storage.publish(path)
        stack = _scope.get()
        if stack is not None:
            stack.callback(lambda: storage.release_original(Path(path)) if stack.media_success else None)
    return Path(path)


def file_response(path, *, media_type=None, filename=None, headers=None):
    from fastapi.responses import FileResponse, RedirectResponse
    from starlette.background import BackgroundTask
    storage = service_for(path)
    row = storage.record(path) if storage else None
    if row:
        # The caller has already performed resource-specific authorization.
        url = storage.public_bucket.sign_url('GET', row['object_key'], 300,
            params={'response-content-disposition': FileResponse(path, filename=filename).headers['content-disposition']} if filename else {})
        return RedirectResponse(url, status_code=307, headers={'Cache-Control': 'private, no-store'})
    if storage and Path(path).suffix.lower() in IMAGE_SUFFIXES:
        lease = storage.local(path)
        resolved = lease.__enter__()
        return FileResponse(resolved, media_type=media_type, filename=filename, headers=headers,
                            background=BackgroundTask(lease.__exit__, None, None, None))
    return FileResponse(path, media_type=media_type, filename=filename, headers=headers)


class MediaStorage:
    def __init__(self, store, root, bucket, public_bucket=None, prefix='prod'):
        self.store, self.root = store, Path(root).resolve()
        self.bucket = bucket
        self.public_bucket = public_bucket or bucket
        self.prefix = prefix.strip('/')
        if not self.prefix or any(part in ('.', '..') for part in self.prefix.split('/')):
            raise StorageError('OSS_PREFIX 配置无效')
        self.lock = threading.RLock()
        self.maintenance_lock = threading.Lock()
        self.leases = {}
        self.worker = None
        self.stopping = threading.Event()
        self.temporary_bytes = 0
        self.temporary_limit = int(os.getenv('OSS_TEMP_MAX_BYTES', str(2 * 1024**3)))
        if self.temporary_limit <= 0:
            raise StorageError('OSS_TEMP_MAX_BYTES 必须大于 0')
        cache = self.root / '.oss-temp'
        if cache.is_symlink():
            raise StorageError('临时目录不能是符号链接')
        # Application runs one worker; files here are owned exclusively by this process.
        if cache.is_dir():
            for leftover in cache.iterdir():
                if leftover.is_file() and not leftover.is_symlink():
                    leftover.unlink()
        with self.store.transaction() as db:
            db.execute("UPDATE media_migrations SET status='interrupted',updated_at=? WHERE status='running'", (utc_now(),))
        _services[self.root] = self

    @classmethod
    def from_env(cls, store, root):
        if os.getenv('MEDIA_STORAGE', 'local') == 'local':
            return None
        if os.getenv('MEDIA_STORAGE') != 'oss':
            raise StorageError('MEDIA_STORAGE 只能为 local 或 oss')
        import oss2
        from oss2.credentials import EnvironmentVariableCredentialsProvider
        name = os.getenv('OSS_BUCKET', '')
        endpoint = os.getenv('OSS_ENDPOINT', '')
        public_endpoint = os.getenv('OSS_PUBLIC_ENDPOINT', '')
        if not name or not endpoint.startswith('https://') or not public_endpoint.startswith('https://'):
            raise StorageError('请配置 OSS_BUCKET 和 HTTPS 的 OSS_ENDPOINT、OSS_PUBLIC_ENDPOINT')
        provider = EcsRoleProvider(os.environ['OSS_RAM_ROLE']) if os.getenv('OSS_RAM_ROLE') else EnvironmentVariableCredentialsProvider()
        auth = oss2.ProviderAuth(provider)
        return cls(store, root, oss2.Bucket(auth, endpoint, name, connect_timeout=30),
                   oss2.Bucket(auth, public_endpoint, name, connect_timeout=30), os.getenv('OSS_PREFIX', 'prod'))

    def canonical(self, path):
        original = Path(path).absolute()
        resolved = original.resolve()
        if not resolved.is_relative_to(self.root) or resolved == self.root:
            raise StorageError('图片路径超出媒体目录')
        relative = original.relative_to(self.root)
        if relative.parts[0] not in DIRECTORIES or original.suffix.lower() not in IMAGE_SUFFIXES:
            raise StorageError('此资源不属于图片迁移范围')
        current = original
        while current != self.root:
            if current.is_symlink():
                raise StorageError('拒绝处理符号链接')
            current = current.parent
        return original

    def record(self, path):
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM media_objects WHERE path=?', (str(Path(path).absolute()),)).fetchone()
        if row and row['bucket'] != self.bucket.bucket_name:
            raise StorageError('图片所属 Bucket 与当前配置不同，请恢复正确配置')
        return row

    @staticmethod
    def digest_file(path):
        digest = hashlib.sha256()
        with Path(path).open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()

    def verify_remote(self, key, size, digest):
        remote = self.bucket.get_object(key)
        checksum, count = hashlib.sha256(), 0
        try:
            for chunk in iter(lambda: remote.read(1024 * 1024), b''):
                checksum.update(chunk)
                count += len(chunk)
        finally:
            remote.close()
        if count != size or checksum.hexdigest() != digest:
            raise StorageError('OSS 图片完整性校验失败，本地原件已保留')

    def publish(self, path):
        path = self.canonical(path)
        try:
            with self.lock:
                before = path.stat()
                digest = self.digest_file(path)
                # Content-addressed keys make retries safe and prevent overwrites.
                key = f'{self.prefix}/{path.relative_to(self.root).parts[0]}/{digest}{path.suffix.lower()}'
                if not self.bucket.object_exists(key):
                    self.bucket.put_object_from_file(key, str(path), headers={'x-oss-forbid-overwrite': 'true'})
                self.verify_remote(key, before.st_size, digest)
                after = path.stat()
                if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size) or self.digest_file(path) != digest:
                    raise StorageError('上传期间图片发生变化，本地原件已保留')
                with self.store.transaction() as db:
                    db.execute('''INSERT INTO media_objects (path,bucket,object_key,size,sha256,created_at)
                        VALUES (?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET
                        bucket=excluded.bucket,object_key=excluded.object_key,size=excluded.size,
                        sha256=excluded.sha256,created_at=excluded.created_at''',
                        (str(path), self.bucket.bucket_name, key, before.st_size, digest, utc_now()))
        except StorageError:
            raise
        except Exception:
            raise StorageError('OSS 写入失败，本地原件已保留，请检查配置或重试') from None

    def release_original(self, path):
        with self.lock:
            path = self.canonical(path)
            row = self.record(path)
            if row and path.is_file() and not self.leases.get(str(path)):
                if path.stat().st_size == row['size'] and self.digest_file(path) == row['sha256']:
                    path.unlink()

    @contextmanager
    def local(self, path):
        # Video outputs and other non-image files continue to use local storage.
        if Path(path).suffix.lower() not in IMAGE_SUFFIXES:
            yield Path(path)
            return
        path = self.canonical(path)
        temporary = None
        reserved = 0
        with self.lock:
            ident = str(path)
            self.leases[ident] = self.leases.get(ident, 0) + 1
        try:
            row = self.record(path)
            if row:
                with self.lock:
                    if self.temporary_bytes + row['size'] > self.temporary_limit:
                        raise StorageError('图片临时空间已满，请等待当前处理结束后重试')
                    reserved = row['size']
                    self.temporary_bytes += reserved
                cache = self.root / '.oss-temp'
                cache.mkdir(exist_ok=True)
                descriptor, name = tempfile.mkstemp(dir=cache, suffix=path.suffix)
                os.close(descriptor)
                temporary = Path(name)
                # No persistent read cache: each operation owns and releases its files.
                self.bucket.get_object_to_file(row['object_key'], str(temporary))
                if temporary.stat().st_size != row['size'] or self.digest_file(temporary) != row['sha256']:
                    raise StorageError('OSS 图片读取校验失败')
                yield temporary
            else:
                yield path
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
            with self.lock:
                self.temporary_bytes -= reserved
                self.leases[ident] -= 1
                if not self.leases[ident]:
                    del self.leases[ident]

    def close(self):
        self.stopping.set()
        if self.worker:
            self.worker.join(timeout=35)
        _services.pop(self.root, None)
