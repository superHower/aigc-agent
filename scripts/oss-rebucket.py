"""Verified same-region OSS copy; explicit finalize requires a stopped application."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import sqlite3

import oss2
from backend.services.media_storage import EcsRoleProvider


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True)
    parser.add_argument('--source', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--finalize', action='store_true')
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    assert args.source != args.target
    auth = oss2.ProviderAuth(EcsRoleProvider(os.environ['OSS_RAM_ROLE']))
    endpoint = os.environ['OSS_ENDPOINT']
    # Full SHA-256 readback below provides integrity; avoid Python CRC64 overhead.
    target = oss2.Bucket(auth, endpoint, args.target, enable_crc=False)
    assert target.get_bucket_info().data_redundancy_type == 'LRS'
    manifest = Path(args.manifest)
    saved = json.loads(manifest.read_text()) if manifest.exists() else {}
    assert saved.get('source', args.source) == args.source
    assert saved.get('target', args.target) == args.target
    done = saved.get('verified', {})
    errors = []
    with sqlite3.connect('file:' + args.database + '?mode=ro', uri=True) as db:
        rows = db.execute('SELECT DISTINCT object_key,size,sha256 FROM media_objects WHERE bucket=?', (args.source,)).fetchall()

    def copy(row):
        key, size, digest = row
        assert key.startswith('prod/')
        if done.get(key) == [size, digest]:
            return row
        if not target.object_exists(key):
            target.copy_object(args.source, key, key, headers={'x-oss-forbid-overwrite': 'true'})
        remote = target.get_object(key)
        checksum, count = hashlib.sha256(), 0
        try:
            for chunk in iter(lambda: remote.read(1024 * 1024), b''):
                checksum.update(chunk)
                count += len(chunk)
        finally:
            remote.close()
        assert count == size and checksum.hexdigest() == digest, 'Target integrity mismatch'
        return row

    def save():
        temporary = manifest.with_suffix('.tmp')
        temporary.write_text(json.dumps({'source': args.source, 'target': args.target, 'verified': done, 'errors': errors, 'total': len(rows)}))
        temporary.replace(manifest)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(copy, row): row[0] for row in rows}
        for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
            try:
                key, size, digest = future.result()
                done[key] = [size, digest]
            except Exception as exc:
                errors.append({'key': futures[future], 'error': type(exc).__name__})
            if i % 250 == 0:
                save()
                print('Verified', len(done), '/', len(rows), 'errors', len(errors), flush=True)
    save()
    assert not errors, 'Some objects failed validation; source remains unchanged'
    if args.finalize:
        # Caller must stop application writes before invoking --finalize.
        with sqlite3.connect(args.database) as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT DISTINCT object_key,size,sha256 FROM media_objects WHERE bucket=?', (args.source,)).fetchall()
            assert all(done.get(key) == [size, digest] for key, size, digest in current)
            changed = db.execute('UPDATE media_objects SET bucket=? WHERE bucket=?', (args.target, args.source)).rowcount
        print('MAPPINGS_SWITCHED', changed, flush=True)
    print('COPY_FINISHED', len(rows), 'errors', len(errors), flush=True)


if __name__ == '__main__':
    main()
