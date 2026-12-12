"""Scheduled Mac mini runner. Preview is the default, backfills never notify."""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from atomic_io import atomic_write_text
from recap_language import narrate, change
from business_recap import add_complaints, ACTIONS, FIELDS, advise, build, daily, load, realtime, shift
from longxia_advisor import ROOT, invoke

CODE = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs/business_recap'
REMOTE = '/var/www/html/operation-workbench'
SLOTS = {'全天':'daily','午间':'13','晚间':'20'}


def publish(filename, raw):
    assert filename in ('business-recap.json','business-recap.js','business-recap.css','index.html')
    command = (f'set -e; cd {REMOTE}; tmp=$(mktemp .recap.XXXXXX); '
               'trap \'rm -f "$tmp"\' EXIT; cat > "$tmp"; '
               f'echo "{hashlib.sha256(raw).hexdigest()}  $tmp" | sha256sum -c - >/dev/null; '
               f'chmod 644 "$tmp"; mv "$tmp" {filename}')
    subprocess.run(['/usr/bin/ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',
                    '-i',str(Path.home()/'.ssh/xiong_operation_cloud_ed25519'),
                    'ubuntu@139.155.148.169',command],input=raw,timeout=35,check=True)


def publish_home():
    # Preserve the active dashboard asset versions. Refuse unrelated HTML drift.
    import re
    remote = subprocess.check_output(['/usr/bin/ssh','-o','BatchMode=yes','-i',
        str(Path.home()/'.ssh/xiong_operation_cloud_ed25519'),'ubuntu@139.155.148.169',
        f'cat {REMOTE}/index.html'],timeout=25).decode()
    template = (CODE/'index.html').read_text()
    def without_module(html):
        return ''.join(line for line in html.splitlines(True)
                       if 'business-recap.' not in line and 'id="businessRecap"' not in line
                       and 'href="#business-recap"' not in line)
    versions = dict(re.findall(r'\./([a-z.-]+)\?v=([a-zA-Z0-9-]+)"',remote))
    for asset,version in versions.items():
        if not asset.startswith('business-recap'):
            template = re.sub(r'\./'+re.escape(asset)+r'\?v=[^"]+',f'./{asset}?v={version}',template)
    if without_module(template)!=without_module(remote):
        raise RuntimeError('首页存在其他变更，停止发布')
    publish('index.html',template.encode())


def refresh():
    reports = [load(f) for f in sorted(OUT.glob('????-??-??-*.json'),reverse=True)]
    reports = [r for r in reports if r.get('stores')]
    reports.sort(key=lambda r:(r['day'],SLOTS[r['period']]),reverse=True)
    if not reports:
        raise ValueError('无复盘')
    lunches={r['day']:r for r in reports if r['period']=='午间'}
    for r in reports[:22]:
        if r['period']=='全天':
            rows={(r['day'],s['store'],p['platform']):p['now'] for s in r['stores'] for p in s['parts']}
            if any('complaints' in x and 'topics' not in x for x in rows.values()):
                add_complaints(ROOT,r['day'],rows)
        narrate(r,lunches.get(r['day']) if r['period']=='晚间' else None)
    raw = json.dumps(dict(reports=reports[:22],fields=FIELDS,actions=ACTIONS),ensure_ascii=False)
    atomic_write_text(OUT/'latest.json',raw)
    publish('business-recap.json',raw.encode())


def brief(report):
    lunch=load(OUT/(report['day']+'-13.json')) if report['period']=='晚间' else None
    narrate(report,lunch)
    text = [f"【经营复盘｜{report['period']}】{report['day']} {report['stamp']}",report['headline']]
    for sign in (-1,1):
        r = next((s for s in report['stores'] if (s['diff'] or 0)*sign>0),None)
        if r:
            story=r['story']
            text.append(f"{r['store']}{change(r['diff'])}。{story['short']}。{story['why']}")
            if not report['stamp']:
                text.append(story['next'])
    text.append('详情见看板左侧的 AI 经营复盘。')
    return '\n'.join(text)


def scheduled(now):
    t = now.hour*60+now.minute
    day = now.date().isoformat()
    if 8*60+15 <= t <= 12*60+45:
        return shift(day,1),'全天'
    if 13*60+15 <= t <= 14*60+15:
        return day,'午间'
    if 20*60+30 <= t <= 21*60+30:
        return day,'晚间'


def run(args):
    slot = scheduled(datetime.now()) if args.scheduled else (args.day,args.period)
    if not slot:
        return
    day,period = slot
    path = OUT / f'{day}-{SLOTS[period]}.json'
    done = path.with_suffix('.published')
    if args.scheduled and done.exists():
        return
    report = load(path) if args.scheduled else {}
    if not report:
        if period == '全天':
            rows,stamps = daily(ROOT,day),{}
        else:
            rows,stamps = realtime(ROOT,day,SLOTS[period])
        last = {'全天':765,'午间':855,'晚间':1290}[period]
        now = datetime.now()
        if args.scheduled and now.hour*60+now.minute < last and sum(d==day and 'orders' in row for (d,_,_),row in rows.items()) < 32:
            print(day,period,'等待双平台门店数据')
            return
        report = build(rows,day,period,stamps)
        if not args.rules:
            try:
                advise(report,invoke)
            except Exception as exc:
                print('采用规则分析',type(exc).__name__,file=sys.stderr)
        print(report['provider'],brief(report))
        if not (args.save or args.scheduled):
            return
        atomic_write_text(path,json.dumps(report,ensure_ascii=False))
    if args.scheduled:
        refresh()
        if period!='午间' or any((r['diff'] or 0)<=-15 and r['orders']<=-4*r['diff'] for r in report['stores']):
            sys.path.insert(0,str(ROOT/'scripts'))
            from ops_notify import notify
            if not notify(brief(report)):
                raise RuntimeError('通知未送达')
        atomic_write_text(done,datetime.now().isoformat())


if __name__=='__main__':
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    for flag in ('scheduled','publish','assets'):
        mode.add_argument('--'+flag,action='store_true')
    mode.add_argument('--day')
    p.add_argument('--period',choices=SLOTS,default='全天')
    p.add_argument('--rules',action='store_true')
    p.add_argument('--save',action='store_true')
    args=p.parse_args()
    if args.day and not args.save:
        run(args)
    else:
        if 'mini' not in socket.gethostname().lower() or ROOT.name!='production':
            raise SystemExit('仅生产主机可写入')
        OUT.mkdir(parents=True,exist_ok=True)
        with (OUT/'lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if args.publish:
                refresh()
            elif args.assets:
                for file in ('business-recap.css','business-recap.js'):
                    publish(file,(CODE/file).read_bytes())
                publish_home()
            else:
                run(args)
