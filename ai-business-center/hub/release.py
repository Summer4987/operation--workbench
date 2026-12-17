"""Main-only release records and a local, reversible rollback rehearsal."""
import argparse
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing

import center
import hub

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parents[1]
MODULE='ai-business-center/hub'
ALLOWED=(MODULE+'/', 'ops-skills/skills/hub-handoff/','ops-skills/index.html',
         'wecom-assistant/hub.mjs','wecom-assistant/test_hub.mjs','AGENTS.md')


def git(*args):
    return subprocess.check_output(['git',*args],cwd=PROJECT,text=True).strip()


def validate_version(version):
    if not re.fullmatch('[a-f0-9]{7,40}',version):
        raise ValueError('需要明确的 Git 提交号')
    return git('rev-parse','--verify',version+'^{commit}')


def snapshot(db,root,version):
    directory=root/'release-backups'
    directory.mkdir(exist_ok=True,mode=0o700)
    temp=directory/(version+'.tmp')
    dest=directory/(version+'.sqlite')
    if not dest.exists():
        with closing(sqlite3.connect(temp)) as backup:
            db.backup(backup)
            if backup.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                raise ValueError('数据库备份校验失败')
        temp.replace(dest)
    return dest


def record(state):
    version=git('rev-parse','HEAD')
    if PROJECT!=hub.ROOT.parent/'hub-release' or git('branch','--show-current')!='main' or git('status','--porcelain') or git('rev-parse','origin/main')!=version:
        raise ValueError('只允许生产干净主分支登记发布')
    with closing(hub.connect(hub.ROOT)) as db:
        if state=='部署中':
            snapshot(db,hub.ROOT,version)
        with db:
            db.execute('BEGIN IMMEDIATE')
            rows=center.read(db,'evo-releases',[])
            if not rows or rows[0]['version']!=version:
                if state!='部署中':
                    raise ValueError('缺少本版本安装记录')
                previous=rows[0]['version'] if rows else (git('rev-list','--parents','-n','1','HEAD').split()[1:]+['未登记'])[0]
                title=git('log','-1','--format=%s')
                why=git('log','-1','--format=%b')[:500] or '详见本次提交说明'
                rows.insert(0,dict(version=version,title=title,reason=why,previous=previous,installed=hub.now()))
            rows[0].update(state=state,updated=hub.now())
            center.write(db,'evo-releases',rows)


def verify():
    import install
    subprocess.run([sys.executable,'-m','unittest','test_hub','test_bot_center','test_bot_learning','test_bot_history','test_center','test_daily','test_evolution','test_team','test_director','test_skills','test_watches'],cwd=HERE,check=True)
    subprocess.run(install.SSH+[install.HOST,'sudo python3 -'],input=(HERE/'smoke.py').read_bytes(),check=True)
    record('回归及正式入口通过')


def rollback(version,stage=False):
    """Never reset production, delete runtime data, commit, push or publish."""
    version=validate_version(version)
    base=git('rev-parse',version+'^')
    if git('rev-parse','HEAD')!=version:
        raise ValueError('仅支持当前版本单步回退，跨版本先人工审查')
    files=git('diff','--name-only',base,version).splitlines()
    if not files or not all(f.startswith(ALLOWED) for f in files):
        raise ValueError('涉及中枢范围外文件，请单独审查')
    with tempfile.TemporaryDirectory() as tmp:
        # Export only tracked Python and HTML files. No runtime data or credentials.
        work=Path(tmp)/MODULE
        for name in git('ls-tree','-r','--name-only',base,MODULE,'ops-skills/skills','scripts/analyze_order_margin_snapshots.py','scripts/order_margin_dishes.py').splitlines():
            if name.endswith(('.py','.html','SKILL.md')):
                target=Path(tmp)/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(subprocess.check_output(['git','show',base+':'+name],cwd=PROJECT))
        tests=[f.stem for f in work.glob('test_*.py') if f.stem!='test_panel']
        if not tests:
            raise ValueError('缺少回归测试')
        subprocess.run([sys.executable,'-m','unittest',*tests],cwd=work,check=True)
    print('回退预演通过',version[:10],'→',base[:10],len(files),'个文件')
    if stage:
        if PROJECT==hub.ROOT.parent/'hub-release' or not git('branch','--show-current').startswith('codex/') or git('status','--porcelain'):
            raise ValueError('仅允许干净开发分支准备回退')
        subprocess.run(['git','revert','--no-commit',version],cwd=PROJECT,check=True)
        print('已准备反向改动。需检查、测试并按主分支发布流程部署。')


if __name__=='__main__':
    os.umask(0o077)
    ap=argparse.ArgumentParser()
    ap.add_argument('--rollback')
    ap.add_argument('--stage',action='store_true')
    ap.add_argument('--verify',action='store_true')
    args=ap.parse_args()
    if args.rollback:
        rollback(args.rollback,args.stage)
    elif args.verify:
        verify()
    else:
        ap.print_help()
