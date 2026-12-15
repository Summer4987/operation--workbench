"""Apply on the HTTPS gateway from a verified Mac mini checkout, without changing routing."""
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import tempfile

ROUTES = Path('/etc/nginx/snippets/xiong-workbench-https.conf')
MARK = '# workbench-transfer-v1'
COMPRESS = """        # workbench-transfer-v1
        gzip on;
        gzip_vary on;
        gzip_min_length 1024;
        gzip_comp_level 4;
        gzip_types application/javascript text/javascript text/css application/json image/svg+xml;
"""


def configure(text):
    for key in ('location = /operation-workbench/workbench-data.js {', 'location /operation-workbench/ {'):
        if text.count(key) != 1:
            raise ValueError('Unexpected dashboard locations')
        start = text.index(key) + len(key)
        end = text.index('\n    }', start)
        block = text[start:end]
        if 'auth_request /_operation_auth;' not in block or '{' in block:
            raise ValueError('Check access configuration')
        if MARK in block:
            if COMPRESS.strip() not in block:
                raise ValueError('Modified compression settings')
            continue
        if 'gzip' in block:
            raise ValueError('Existing compression policy')
        if 'workbench-data.js' in key:
            # Keep identity-specific browser validators only. Always reauthorize before reuse.
            old = 'add_header Cache-Control "no-store, no-cache, must-revalidate" always;'
            if block.count(old) != 1 or block.count('expires -1;') != 1:
                raise ValueError('Unknown cache policy')
            block = block.replace(old, 'add_header Cache-Control "private, no-cache, must-revalidate" always;\n        add_header Vary "Cookie" always;')
            block = block.replace('expires -1;', 'etag on;')
        text = text[:start] + '\n' + COMPRESS.rstrip() + block + text[end:]
    return text


def replace(path,text):
    with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False) as f:
        f.write(text)
    shutil.copymode(path,f.name)
    os.replace(f.name,path)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    original=ROUTES.read_text()
    updated=configure(original)
    if not args.apply or updated==original:
        print('Dashboard transfer configuration checked. Change needed:',updated!=original)
        return
    subprocess.run(['nginx','-t'],check=True)
    with tempfile.NamedTemporaryFile('w',prefix='workbench-before-',dir='/root',delete=False) as backup:
        backup.write(original)
    if ROUTES.read_text()!=original:
        raise RuntimeError('Concurrent gateway edit')
    replace(ROUTES,updated)
    try:
        subprocess.run(['nginx','-t'],check=True)
        subprocess.run(['systemctl','reload','nginx'],check=True)
    except BaseException:
        replace(ROUTES,original)
        subprocess.run(['nginx','-t'],check=True)
        subprocess.run(['systemctl','reload','nginx'],check=True)
        raise


if __name__=='__main__':
    main()
