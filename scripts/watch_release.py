"""Independent maintenance window. Only opt-in, tested watch releases on main."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BASE=Path.home()/'Library/Application Support/xiong-operation'
HERE=Path(__file__).resolve().parents[1]
FILES=['scripts/operating_scope.py','scripts/ai_watch_auto.py','scripts/ai_watch_request.zsh','docs/AI_WATCH_AUTO.md',
       'docs/AI_WATCH_CHAT.md','tests/test_ai_watch_auto.py']


def git(*args):
    return subprocess.check_output(['git',*args],cwd=HERE,timeout=120,text=True).strip()


def update():
    if HERE!=BASE/'watch-release' or git('branch','--show-current')!='main' or git('status','--porcelain'):
        raise RuntimeError('需要独立干净发布目录')
    if git('remote','get-url','origin')!='git@github.com:Summer4987/operation--workbench.git':
        raise RuntimeError('发布源不符')
    if (BASE/'production/config/ai_watch_auto.disabled').exists():
        return '已停用'
    git('fetch','origin','main')
    version=git('rev-parse','origin/main')
    if not git('diff','--name-only','HEAD',version,'--',*FILES):
        return '无需更新'
    git('merge-base','--is-ancestor','HEAD',version)
    if git('diff','--name-only','HEAD',version,'--','scripts/watch_release.py','scripts/install_ai_watch_auto_launchd.zsh'):
        raise RuntimeError('安装器变化须单独审核')
    release=git('log','-1','--format=%B',version,'--',*FILES)
    if 'Watch-Release: verified' not in release.splitlines():
        raise RuntimeError('候选版本未标明已验证')
    with tempfile.TemporaryDirectory() as folder:
        for name in FILES:
            target=Path(folder)/name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(git('show',version+':'+name)+'\n')
        subprocess.run(['/bin/zsh','-n','scripts/ai_watch_request.zsh'],cwd=folder,check=True)
        subprocess.run([sys.executable,'-m','unittest','discover','-s','tests','-p','test_ai_watch_auto.py','-k','AutoWatchTest'],
                       cwd=folder,check=True,timeout=90,env=dict(os.environ,WATCH_PRODUCTION='0',OPERATION_ROOT=folder))
    if (BASE/'production/outputs/ai_watch/lock').exists() or git('status','--porcelain'):
        raise RuntimeError('现场忙或版本变化')
    git('merge','--ff-only',version)
    if git('rev-parse','HEAD')!=version:
        raise RuntimeError('版本不一致')
    return '已验证并更新 '+version[:10]


if __name__=='__main__':
    from datetime import datetime
    now=datetime.now()
    if HERE!=BASE/'watch-release':
        sys.exit(64)
    if not (now.weekday()==0 and now.hour==4) and '--maintenance' not in sys.argv:
        sys.exit(0)
    try:
        print(now,update())
    except Exception:
        subprocess.run([sys.executable,str(BASE/'production/scripts/ops_notify.py')],
            input='【技术值守】本周版本检查未通过，请核对发布标记、回归结果与运行状态。\n'+str(now)[:16],
            text=True,timeout=35)
        raise
