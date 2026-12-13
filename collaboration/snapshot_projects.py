"""Index local project documents by path/hash, without copying document contents."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import os
from contextlib import closing

ROOT = Path(__file__).resolve().parent
PROJECTS_HOME = Path('C:/Users/<user>/Documents/ChatGPT')
DB = Path('C:/Users/<user>/context-link/context-link.db')
EXCLUDE = {'.git', 'node_modules', 'venv', '.venv', '__pycache__', 'backups',
           'runs', 'cloud', 'archive', 'archives', 'exports', 'memories', '.codex', '.claude', 'claude-next'}
LABELS = {'Codex-Claude Code': 'Hermes-Codex-Claude', 'Architecture': 'AI Engineering/Architecture'}
sys.stdout.reconfigure(encoding='utf-8')


def document_refs(root):
    files = []
    candidates = []
    for directory, dirs, names in os.walk(root, followlinks=False):
        relative = Path(directory).relative_to(root)
        dirs[:] = [d for d in dirs if d not in EXCLUDE and not (Path(directory) / d).is_symlink()]
        if len(relative.parts) >= 3:
            dirs[:] = []
        candidates.extend(Path(directory) / n for n in names if n.lower().endswith('.md'))
    for f in candidates:
        relative = f.relative_to(root)
        if len(relative.parts) > 4 or any(part in EXCLUDE for part in relative.parts):
            continue
        if f.is_symlink() or f.stat().st_size > 2_000_000:
            continue
        if any(word in f.name.lower() for word in ('secret', 'credential', 'token', 'auth')):
            continue
        files.append({'path': str(f.resolve()), 'sha256': hashlib.sha256(f.read_bytes()).hexdigest(),
                      'bytes': f.stat().st_size})
    return sorted(files, key=lambda x: x['path'].casefold())


def snapshot(root, label=None):
    refs = document_refs(root)
    obj = {'project': label or LABELS.get(root.name, root.name), 'root': str(root.resolve()),
           'documents': refs, 'scope': 'document references; not full chat history',
           'source_actor': 'codex', 'completion_status': 'not inferred from file changes'}
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')
    obj['fingerprint'] = hashlib.sha256(raw).hexdigest()
    obj['marker'] = 'project-snapshot:' + obj['fingerprint']
    return obj


def collect():
    roots = [(p, None) for p in PROJECTS_HOME.iterdir() if p.is_dir() and not p.is_symlink()]
    roots.append((Path('C:/Users/<user>/context-link'), 'context-link'))
    catalog = ROOT / 'extra-projects.json'
    if catalog.exists():
        known = {str(p.resolve()).casefold() for p, _ in roots}
        for item in json.loads(catalog.read_text(encoding='utf-8')):
            p = Path(item['path'])
            if p.is_dir() and str(p.resolve()).casefold() not in known:
                roots.append((p, item['label']))
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        result = []
        for root, label in sorted(roots, key=lambda x: str(x[0]).casefold()):
            obj = snapshot(root, label)
            seen = db.execute('SELECT 1 FROM records WHERE body LIKE ? LIMIT 1',
                              ('%' + obj['marker'] + '%',)).fetchone()
            obj['already_shared'] = bool(seen)
            result.append(obj)
    return {'local_projects': result,
            'cloud_projects': [{'project': '영상', 'status': 'completed response excerpt accessible; original document not retrieved'}],
            'new_or_changed': [x['project'] for x in result if not x['already_shared']]}


if __name__ == '__main__':
    obj = collect()
    if '--write' in sys.argv:
        path = ROOT / 'project_snapshot.json'
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'path': str(path), 'projects': len(obj['local_projects']),
                          'documents': sum(len(p['documents']) for p in obj['local_projects']),
                          'new_or_changed': obj['new_or_changed']}, ensure_ascii=False))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
