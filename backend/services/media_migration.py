"""Durable, resumable image migration. Never includes video or receipts."""
import json
import threading
from pathlib import Path
from uuid import uuid4

from backend.db.task_store import utc_now
from backend.services.media_storage import DIRECTORIES, IMAGE_SUFFIXES, StorageError


def references(storage):
    found = set()
    with storage.store.transaction() as db:
        for table, fields in (('files', ('path',)), ('jobs', ('input_path', 'output_path', 'mask_path')),
                              ('payment_assets', ('path',)), ('showcase_cases', ('image_path',))):
            for row in db.execute('SELECT '+','.join(fields)+' FROM '+table):
                found.update(str(Path(row[f]).absolute()) for f in fields if row[f] and Path(row[f]).suffix.lower() in IMAGE_SUFFIXES)
    return found


def scan(storage):
    paths, rejected = {}, 0
    for directory in DIRECTORIES:
        root = storage.root / directory
        if root.is_symlink():
            rejected += 1
            continue
        for path in root.rglob('*'):
            if path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            try:
                path = storage.canonical(path)
                if path.is_file():
                    paths[str(path)] = path.stat().st_size
            except (OSError, StorageError):
                rejected += 1
    refs = references(storage)
    missing = [p for p in refs if not Path(p).is_file() and not storage.record(p)]
    return {'count': len(paths), 'bytes': sum(paths.values()), 'rejected': rejected,
            'missing': len(missing), 'unreferenced': sum(p not in refs for p in paths),
            'sample': [str(Path(p).relative_to(storage.root)) for p in list(paths)[:20]], 'paths': paths}


def status(storage):
    with storage.store.transaction() as db:
        task = db.execute('SELECT * FROM media_migrations ORDER BY created_at DESC LIMIT 1').fetchone()
        if not task:
            return None
        groups = {r['status']: r['count'] for r in db.execute('SELECT status,COUNT(*) AS count FROM media_migration_items WHERE migration_id=? GROUP BY status', (task['id'],))}
        released = db.execute("SELECT COALESCE(SUM(size),0) FROM media_migration_items WHERE migration_id=? AND status='done'", (task['id'],)).fetchone()[0]
        errors = [{'path': str(Path(r['path']).relative_to(storage.root)), 'error': r['error']} for r in db.execute("SELECT path,error FROM media_migration_items WHERE migration_id=? AND status='failed' LIMIT 20", (task['id'],))]
    return {**dict(task), 'counts': groups, 'released_bytes': released, 'errors': errors}


def run(storage, ident):
    try:
        with storage.store.transaction() as db:
            items = db.execute("SELECT * FROM media_migration_items WHERE migration_id=? AND status!='done'", (ident,)).fetchall()
        for item in items:
            if storage.stopping.is_set():
                return
            path = Path(item['path'])
            try:
                with storage.lock:
                    # Conservatively wait for queued/running jobs, including video references.
                    with storage.store.transaction() as db:
                        busy = db.execute("SELECT 1 FROM tasks WHERE status IN ('queued','running','cancelling') LIMIT 1").fetchone()
                    if busy or storage.leases.get(str(path)):
                        raise StorageError('图片可能正在使用，请任务结束后重试')
                    storage.canonical(path)
                    if path.is_file():
                        storage.publish(path)
                    row = storage.record(path)
                    if not row:
                        raise StorageError('本地原件缺失且未登记 OSS 对象')
                    storage.verify_remote(row['object_key'], row['size'], row['sha256'])
                    storage.release_original(path)
                    if path.exists():
                        raise StorageError('OSS 已保存，本地原件尚未释放，请重试')
                state, error = 'done', ''
            except Exception as exc:
                state = 'failed'
                error = str(exc) if isinstance(exc, StorageError) else '迁移失败，本地原件保留；请检查 OSS 连接和文件权限后重试'
            with storage.store.transaction() as db:
                db.execute('UPDATE media_migration_items SET status=?,error=? WHERE migration_id=? AND path=?', (state, error, ident, str(path)))
                db.execute('UPDATE media_migrations SET updated_at=? WHERE id=?', (utc_now(), ident))
        with storage.store.transaction() as db:
            failed = db.execute("SELECT 1 FROM media_migration_items WHERE migration_id=? AND status!='done' LIMIT 1", (ident,)).fetchone()
            db.execute('UPDATE media_migrations SET status=?,updated_at=? WHERE id=?', ('partial_failed' if failed else 'completed', utc_now(), ident))
    finally:
        storage.maintenance_lock.release()


def start(storage, actor, retry=False):
    if not storage.maintenance_lock.acquire(blocking=False):
        raise StorageError('迁移或清理正在执行，请稍后再试')
    try:
        latest = status(storage)
        if retry and latest:
            ident = latest['id']
            with storage.store.transaction() as db:
                db.execute("UPDATE media_migrations SET status='running',updated_at=? WHERE id=?", (utc_now(), ident))
        else:
            if latest and latest['status'] in ('running', 'interrupted', 'partial_failed'):
                raise StorageError('存在未完成迁移，请重试未完成项')
            preview = scan(storage)
            ident, now = uuid4().hex, utc_now()
            with storage.store.transaction() as db:
                db.execute('INSERT INTO media_migrations VALUES (?,?,?,?,?)', (ident, actor, 'running', now, now))
                for path, size in preview['paths'].items():
                    db.execute('INSERT INTO media_migration_items (migration_id,path,size,status) VALUES (?,?,?,?)', (ident, path, size, 'pending'))
        with storage.store.transaction() as db:
            db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor, 'oss_migration_retry' if retry else 'oss_migration_start', ident, '图片迁移到 OSS，校验后删除本地原件', json.dumps({'migration_id': ident}), utc_now()))
        storage.worker = threading.Thread(target=run, args=(storage, ident), daemon=True, name='oss-image-migration')
        storage.worker.start()
        return ident
    except BaseException:
        storage.maintenance_lock.release()
        raise
