#!/usr/bin/env python3
"""Bounded project backup retention. Preview by default; --apply deletes."""
import argparse
import re
import shutil
from pathlib import Path

BACKUPS = Path('/opt/aigc-backups')
ARCHIVES = Path('/opt/aigc-agent/.releases')


def candidates(root, pattern, complete):
    if not root.is_dir() or root.is_symlink():
        return []
    return sorted((p for p in root.iterdir()
                   if not p.is_symlink() and re.fullmatch(pattern, p.name)
                   and complete(p)), key=lambda p: p.name, reverse=True)


def cleanup(backup_root=BACKUPS, archive_root=ARCHIVES, keep=1, apply=False):
    if keep < 1:
        raise ValueError('Keep at least one backup')
    groups = [
        candidates(backup_root, r'\d{8}T\d{6}Z-\d+',
                   lambda p: p.is_dir() and (p / 'data/tasks.db').is_file()
                   and (p / 'media').is_dir() and (p / 'frontend.tar.gz').is_file()
                   and (p / '.backup-complete').is_file()),
        candidates(backup_root, r'\d{8}-\d{6}',
                   lambda p: p.is_dir() and (p / 'tasks.db').is_file()
                   and (p / 'media').is_dir()),
        candidates(archive_root, r'\d{8}T\d{6}Z-[a-f0-9]{8}\.tar\.gz',
                   lambda p: p.is_file()),
    ]
    removed = []
    for group in groups:
        for path in group[keep:]:
            # Never cross the two explicitly configured project directories.
            if path.resolve().parent != path.parent.resolve():
                raise ValueError(f'Unsafe target: {path}')
            print(('Removing ' if apply else 'Would remove ') + str(path))
            if apply:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            removed.append(path)
    return removed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--keep', type=int, default=1)
    args = parser.parse_args()
    cleanup(keep=args.keep, apply=args.apply)
