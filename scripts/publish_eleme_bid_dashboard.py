"""Publish only the allowlisted Taobao readback. Never start a browser or runner."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from datetime import datetime

from atomic_io import atomic_write_text
from eleme_bid_dashboard import build, TZ
from operating_scope import closed_stores

HOME = Path.home()
BASE = HOME / 'Library/Application Support/xiong-operation'
ROOT = BASE / 'production'
LABEL = 'com.summer.operation.eleme-dashboard'
JOB = HOME / 'Library/LaunchAgents' / (LABEL + '.plist')
TARGET = '/var/www/html/operation-workbench/outputs/eleme_bid_dashboard'


def publish(root=ROOT):
    snapshot = root / 'outputs/eleme_bid_fleet/latest.json'
    marker = root / 'outputs/eleme_bid_dashboard/published.sha256'
    if not snapshot.exists():
        return
    # Publish only complete rounds. A concurrent write will be picked up next tick.
    before = snapshot.read_bytes()
    day = datetime.now(TZ).date().isoformat()
    # The final order receipt may arrive after the last bid snapshot.
    closed = sorted(closed_stores(root/'outputs', day))
    version = json.dumps(['pause-v1', day, closed]).encode()
    digest = hashlib.sha256(version + before).hexdigest()
    if marker.exists() and marker.read_text().strip() == digest:
        return
    payload = build(root)
    if before != snapshot.read_bytes() or not payload.get('generatedAt'):
        return
    raw = json.dumps(payload, ensure_ascii=False).encode()
    command = (f'set -e; cd {TARGET}; tmp=$(mktemp .readback.XXXXXX); '
               'trap \'rm -f "$tmp"\' EXIT; cat > "$tmp"; '
               f'echo "{hashlib.sha256(raw).hexdigest()}  $tmp" | sha256sum -c - >/dev/null; '
               'chmod 644 "$tmp"; mv "$tmp" latest.json')
    subprocess.run(['/usr/bin/ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    '-i', str(HOME / '.ssh/xiong_operation_cloud_ed25519'),
                    'ubuntu@139.155.148.169', command], input=raw, timeout=25, check=True)
    atomic_write_text(marker, digest)


def install():
    release = BASE / 'order-margin-release'
    if Path(__file__).resolve().parents[1] != release.resolve():
        raise SystemExit('Only install from the Mac mini release checkout')
    domain = f'gui/{os.getuid()}'
    job = dict(Label=LABEL, RunAtLoad=True, StartInterval=30,
               ProgramArguments=[str(ROOT / 'business-report-dashboard/.venv/bin/python'), str(Path(__file__).resolve())],
               StandardErrorPath=str(BASE / 'eleme-dashboard-publish.log'))
    atomic_write_text(JOB, plistlib.dumps(job).decode(), mode=0o600)
    subprocess.run(['launchctl', 'bootout', domain + '/' + LABEL], capture_output=True)
    subprocess.run(['launchctl', 'bootstrap', domain, str(JOB)], check=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--install']:
        install()
    elif not sys.argv[1:]:
        publish()
    else:
        raise SystemExit('Usage: publish_eleme_bid_dashboard.py [--install]')
