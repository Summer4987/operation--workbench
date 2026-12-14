"""Run via sudo on the existing HTTPS gateway. Input only from Mac mini."""
from pathlib import Path
import os
import re
import subprocess
import sys

os.umask(0o077)
key = sys.stdin.read().strip()
if not re.fullmatch('[0-9a-f]{64}', key):
    sys.exit('Invalid key')
tls = Path('/etc/nginx/conf.d/qiwei-avatar-tls.conf')
snippet = Path('/etc/nginx/snippets/xiong-hub.conf')
mark = '    include /etc/nginx/snippets/xiong-workbench-https.conf;'
line = '    include /etc/nginx/snippets/xiong-hub.conf;'
old = tls.read_text()
previous = snippet.read_text() if snippet.exists() else None
if old.count(mark)!=1:
    sys.exit('Check gateway layout')
config = """
    location = /_hub_owner {
        internal;
        proxy_pass http://127.0.0.1:8020/api/access/check;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Cookie $http_cookie;
        proxy_set_header X-Original-URI /operation-workbench/hub/;
        proxy_set_header X-Original-Method $request_method;
    }
    location = /operation-workbench/hub/ {
        auth_request /_hub_owner;
        error_page 401 = @operation_login_redirect;
        client_max_body_size 160k;
        access_log off;
        proxy_pass http://127.0.0.1:28963/operation-workbench/hub/;
        proxy_set_header X-Hub-Key KEY_HERE;
        proxy_set_header Cookie "";
        proxy_set_header Authorization "";
        proxy_connect_timeout 4s;
        proxy_read_timeout 20s;
    }
""".replace('KEY_HERE',key)
try:
    snippet.write_text(config)
    snippet.chmod(0o600)
    if line not in old:
        tls.write_text(old.replace(mark,mark+'\n'+line))
    subprocess.run(['nginx','-t'],check=True)
    subprocess.run(['systemctl','reload','nginx'],check=True)
except Exception:
    tls.write_text(old)
    if previous is None:
        snippet.unlink(missing_ok=True)
    else:
        snippet.write_text(previous)
    raise
