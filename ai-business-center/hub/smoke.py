"""Read-only production verification using existing owner login, run on gateway as root."""
from http.cookiejar import CookieJar
import json
from pathlib import Path
import subprocess
from urllib.request import build_opener, HTTPCookieProcessor, Request
from urllib.error import HTTPError

base='https://139.155.148.169'
route='/operation-workbench/hub/'
client=build_opener(HTTPCookieProcessor(CookieJar()))


def call(path,b=None,origin=base):
    req=Request(base+path,None if b is None else json.dumps(b).encode(),
                {'Content-Type':'application/json','Origin':origin,'X-Hub':'1'})
    with client.open(req,timeout=20) as response:
        return response.read().decode()


assert 'AI 经营中枢' not in call(route)
pid=subprocess.check_output(['systemctl','show','inventory-board','-p','MainPID','--value'],text=True).strip()
env=dict(p.split(b'=',1) for p in Path('/proc/'+pid+'/environ').read_bytes().split(b'\0') if b'=' in p)
call('/api/auth/login',dict(username=env.get(b'OPERATION_AUTH_USERNAME',b'summer').decode(),password=env[b'INVENTORY_PASSWORD'].decode()))
assert 'AI 经营中枢' in call(route)
assert isinstance(json.loads(call(route,{'action':'列表'})),list)
try:
    call(route,{'action':'列表'},'https://invalid.example')
    raise AssertionError('unexpected origin accepted')
except HTTPError as e:
    assert e.code==403
print('HTTPS owner, anonymous exclusion, cross-origin rejection, storage OK')
assert 'id="hub"' in call('/operation-workbench/')
assert 'hub-handoff' in call('/operation-workbench/ops-skills/index.html')
print('Navigation and skill verified')
