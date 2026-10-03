#!/usr/bin/env python3
"""Explicit code/documentation snapshots; never traverse runtime datasets."""
import hashlib
import json
import os
import shutil
from pathlib import Path

MASTER = Path(__file__).resolve().parents[1]
SKIP = {'data', 'raw', 'logs', 'output', 'models', 'venv', '.venv', '__pycache__', '.git', 'test_corpus', 'workflow', 'sessions', 'captures'}
ALLOWED = {'.py', '.sh', '.md', '.sql'}

def copy_one(source, target, records):
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if target.exists():
        previous = hashlib.sha256(target.read_bytes()).hexdigest()
        if previous == digest:
            records.append({'source': str(source), 'destination': str(target), 'state': 'identical', 'sha256': digest})
            return
        saved = MASTER/'archive/reference-snapshots/before-live-sync'/target.relative_to(MASTER)
        saved.parent.mkdir(parents=True, exist_ok=True)
        if saved.exists():
            raise RuntimeError(f'Existing variant: {saved}')
        shutil.copy2(target, saved)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    records.append({'source': str(source), 'destination': str(target), 'state': 'copied', 'sha256': digest})

def snapshot(root, target, records):
    if not root.exists():
        return
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith('.'))
        for name in sorted(files):
            source = Path(base)/name
            if source.is_symlink() or '.bak' in name:
                continue
            if source.suffix not in ALLOWED and name not in {'dossier', 'requirements.txt', 'pod_requirements_diarize.txt'}:
                continue
            copy_one(source, target/source.relative_to(root), records)

if __name__ == '__main__':
    records = []
    for source, target in [('/home/jack/performer-db', 'apps/performer-db/pipeline'),
                           ('/home/jack/subtitler', 'apps/performer-db/subtitler'),
                           ('/home/jack/srt-dossier', 'apps/performer-db/srt-dossier'),
                           ('/home/jack/session-dossier', 'apps/session-dossier')]:
        snapshot(Path(source), MASTER/target, records)
    for name in ['sitefinder.py', 'sitefinder_forums.py']:
        source = Path('/home/jack')/name
        if source.is_file():
            copy_one(source, MASTER/'apps/performer-db/sitefinder'/name, records)
    (MASTER/'docs/live-source-snapshot.json').write_text(json.dumps(records, indent=2)+'\n')
    print(f'Source/doc files: {len(records)}; copied: {sum(r["state"] == "copied" for r in records)}')
