"""Deploy 熊小小BOT order-group delivery to the cloud daily-order and inventory-board services.

Run on the Mac mini from a checkout whose deployed files match GitHub main:
  python3 scripts/deploy_order_notify_robot.py            # preview only
  python3 scripts/deploy_order_notify_robot.py --apply    # publish + restart + verify
  python3 scripts/deploy_order_notify_robot.py --disable  # remove robot env (old group bot only)

What it does on the cloud server (data passed via stdin, never interpolated into shell):
- copies each service's active release directory to a new release directory,
- replaces only app/main.py and app/qwai_notify.py with the GitHub main versions,
- writes zz-qwai-notify.conf (0600) with QWAI_NOTIFY_URL/TOKEN/TARGET,
- points zz-github-release.conf at the new directory, restarts, and verifies.
The robot token comes from the Mac mini robot's private broadcast.json; it is not printed.
The old group-bot webhook is untouched and remains the backup/fallback path.
"""
import json
import shlex
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = 'ubuntu@139.155.148.169'
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-i', str(Path.home() / '.ssh/xiong_operation_cloud_ed25519'), SERVER]
BROADCAST = Path.home() / 'qiwei-enterprise/Robot-Enterprise-v1.3.0/working/wechat-knowledge-bridge/control/broadcast.json'
TARGET_GROUP = '订单通知⚠️'
RELAY_URL = 'http://127.0.0.1:28877'
APPS = {'daily-order': 'daily-order', 'inventory-board': 'inventory-board'}
FILES = {
    'daily-order': ('app/main.py', 'app/qwai_notify.py'),
    'inventory-board': ('app/main.py', 'app/qwai_notify.py', 'app/daily_order_digest.py', 'scripts/send_daily_order_digest.py'),
}
DIGEST_SCRIPT = '/usr/local/lib/xiongxiaoxiao/send_daily_order_digest.py'

REMOTE = r'''
import json, os, pathlib, re, shutil, subprocess, sys, time
payload = json.load(sys.stdin)
mode = payload['mode']
out = {}
for service, app in payload['apps'].items():
    active = subprocess.check_output(['systemctl', 'show', service, '-p', 'WorkingDirectory', '--value'], text=True).strip()
    if not (active.startswith('/opt/operation-workbench-releases/') and active.endswith('/' + app)):
        raise SystemExit(service + ': unknown working directory, refusing')
    dropin = pathlib.Path('/etc/systemd/system/' + service + '.service.d')
    envconf = dropin / 'zz-qwai-notify.conf'
    info = {'active': active}
    if mode == 'disable':
        if envconf.exists():
            envconf.unlink()
        info['robot_env'] = 'removed'
    elif mode == 'apply':
        target = pathlib.Path('/opt/operation-workbench-releases/qwai-notify-' + payload['commit'] + '/' + app)
        if not target.exists():
            shutil.copytree(active, target, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
        for rel, text in payload['files'][app].items():
            compile(text, rel, 'exec')
            path = target / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + '.qwai-tmp')
            tmp.write_text(text)
            tmp.replace(path)
        release = dropin / 'zz-github-release.conf'
        stamp = str(int(time.time()))
        if release.exists():
            backup = pathlib.Path('/var/backups/xiong-operation'); backup.mkdir(parents=True, exist_ok=True, mode=0o700)
            (backup / (service + '-zz-github-release.conf.' + stamp)).write_bytes(release.read_bytes())
        text = release.read_text() if release.exists() else '[Service]\n'
        line = 'WorkingDirectory=' + str(target)
        text = re.sub(r'^WorkingDirectory=.*$', line, text, flags=re.M) if 'WorkingDirectory=' in text else text + line + '\n'
        release.write_text(text)
        env = payload['env']
        if any(c in v for v in env.values() for c in '\n\r"\\%'):
            raise SystemExit('unsupported env value')
        fd = os.open(envconf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as stream:
            stream.write('# Managed by scripts/deploy_order_notify_robot.py (GitHub main)\n[Service]\n' +
                         ''.join('Environment="%s=%s"\n' % (k, v) for k, v in env.items()))
        info['new'] = str(target)
    else:
        info['would_publish'] = '/opt/operation-workbench-releases/qwai-notify-' + payload['commit'] + '/' + app
    out[service] = info
if mode == 'apply':
    script = pathlib.Path(payload['digest_script'])
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(payload['files']['inventory-board']['scripts/send_daily_order_digest.py'])
    pathlib.Path('/etc/systemd/system/xiongxiaoxiao-daily-order-digest.service').write_text(
        '[Unit]\nDescription=Daily-supply order digest (robot group + backup group)\nAfter=inventory-board.service\n\n'
        '[Service]\nType=oneshot\nExecStart=/opt/inventory-board/.venv/bin/python ' + str(script) + '\n')
    pathlib.Path('/etc/systemd/system/xiongxiaoxiao-daily-order-digest.timer').write_text(
        payload['digest_timer'])
if mode in ('apply', 'disable'):
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    if mode == 'apply':
        subprocess.run(['systemctl', 'enable', '--now', 'xiongxiaoxiao-daily-order-digest.timer'], check=True)
        out['digest_timer'] = subprocess.check_output(['systemctl', 'list-timers', 'xiongxiaoxiao-daily-order-digest.timer', '--no-pager'], text=True).splitlines()[1:2]
    for service in payload['apps']:
        subprocess.run(['systemctl', 'restart', service], check=True)
    time.sleep(3)
    for service in payload['apps']:
        out[service]['active_state'] = subprocess.check_output(['systemctl', 'is-active', service], text=True).strip()
        pid = subprocess.check_output(['systemctl', 'show', service, '-p', 'MainPID', '--value'], text=True).strip()
        env = dict(e.split('=', 1) for e in pathlib.Path('/proc/' + pid + '/environ').read_text().split('\0') if '=' in e)
        out[service]['robot_target'] = env.get('QWAI_NOTIFY_TARGET', '')
        out[service]['robot_token_set'] = bool(env.get('QWAI_NOTIFY_TOKEN'))
print(json.dumps(out, ensure_ascii=False))
'''


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True).strip()


def main():
    mode = 'apply' if '--apply' in sys.argv else 'disable' if '--disable' in sys.argv else 'preview'
    if mode != 'preview' and 'mini' not in socket.gethostname().lower():
        raise SystemExit('只能由 Mac mini 发布')
    git('fetch', '-q', 'origin', 'main')
    head, upstream = git('rev-parse', 'HEAD'), git('rev-parse', 'origin/main')
    if head != upstream:
        raise SystemExit('本地不是 GitHub main 最新版本，先 git pull --ff-only')
    paths = [app + '/' + rel for app in APPS.values() for rel in FILES[app]]
    timer = 'inventory-board/systemd/xiongxiaoxiao-daily-order-digest.timer'
    paths.append(timer)
    if git('status', '--porcelain', '--', *paths):
        raise SystemExit('发布文件有未提交改动，拒绝发布')
    files = {app: {rel: (ROOT / app / rel).read_text('utf-8') for rel in FILES[app]} for app in APPS.values()}
    payload = {'mode': mode, 'commit': head, 'apps': APPS, 'files': files, 'digest_script': DIGEST_SCRIPT,
               'digest_timer': (ROOT / timer).read_text('utf-8')}
    if mode == 'apply':
        token = json.loads(BROADCAST.read_text('utf-8'))['token']
        if len(token) < 24:
            raise SystemExit('broadcast token missing')
        payload['env'] = {'QWAI_NOTIFY_URL': RELAY_URL, 'QWAI_NOTIFY_TOKEN': token, 'QWAI_NOTIFY_TARGET': TARGET_GROUP}
    result = subprocess.run(SSH + ['sudo -n python3 -c ' + shlex.quote(REMOTE)], input=json.dumps(payload, ensure_ascii=False),
                            text=True, capture_output=True)
    if result.returncode:
        raise SystemExit('cloud step failed: ' + (result.stderr or result.stdout)[-800:])
    print(result.stdout.strip())
    if mode != 'preview':
        # /order-submit answers 401 without a store login by design; anything else means the service is down.
        for url, allowed in (('https://139.155.148.169/order-submit', {'200', '401'}), ('https://139.155.148.169/daily-order/', {'200'})):
            code = subprocess.run(['curl', '-k', '--retry', '3', '--retry-delay', '1', '--silent', '--output', '/dev/null',
                                   '--write-out', '%{http_code}', url], capture_output=True, text=True).stdout.strip()
            if code not in allowed:
                raise SystemExit(url + ' returned ' + code)
        print('online pages ok')


if __name__ == '__main__':
    main()
