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


assert 'id="sections"' not in call(route)
pid=subprocess.check_output(['systemctl','show','inventory-board','-p','MainPID','--value'],text=True).strip()
env=dict(p.split(b'=',1) for p in Path('/proc/'+pid+'/environ').read_bytes().split(b'\0') if b'=' in p)
call('/api/auth/login',dict(username=env.get(b'OPERATION_AUTH_USERNAME',b'summer').decode(),password=env[b'INVENTORY_PASSWORD'].decode()))
assert 'id="sections"' in call(route)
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

panel=call(route)
assert 'id="botOpen"' not in panel
shell=call('/operation-workbench/')
assert shell.count('href="#hub-bot"')==1 and 'id="hub-bot"' not in shell
assert 'DeepSeek · 静默学习中' in panel and '聊天记录 · 180 天' in panel
assert 'id="botDesk"' in panel and '熊小小BOT 管理中心' in panel
bot=json.loads(call(route,{'action':'BOT管理'}))
assert len(bot['stores'])==16 and len(bot['direct'])==5 and not bot['notes']
print('BOT owner register, empty unscoped notes and store directory verified')
assert all(label in panel for label in ['AI 员工工作室','看门店','门店活动','监测观察','工具仓库','同活动跨门店横向对比'])
assert all(label in panel for label in ['查一家店','看门店','监测观察','给 AI 的要求','补资料和对账','保存资料'])
assert '按下方示例粘贴核验数据' not in panel
board=json.loads(call(route,{'action':'驾驶舱'}))
assert len(board['profiles'])==16 and not board['health']
assert len(board['trend'])==14 and board['trend'][-1]['expected']==32
print('Verified store coverage, dashboard, decisions, diagnosis and model panel')

assert '自动任务有没有出错？' in panel and '更多 ▾' not in panel
evo=json.loads(call(route,{'action':'内核进化'}))
assert 'drafts' in evo and evo['releases']
print('Evolution and release register available')

assert '老板工作台' in panel and '查一家店' in panel
team=json.loads(call(route,{'action':'老板工作台'}))
assert len(team['roles'])==6 and len(team['clock'])==7 and not team['error']
assert '联合调查' in call('/operation-workbench/ops-skills/index.html')
print('Boss workbench, team schedule and skill verified')

assert '推广出价回顾' in panel and 'learning' in team
assert '推广学习报告' in call('/operation-workbench/ops-skills/index.html')
print('Verified promotion learning panel and skill')

manager=json.loads(call(route,{'action':'总经理'}))
assert all(label in panel for label in ['总经理','自动任务有没有出错？','补充资料','平台打款对不对'])
assert len(manager['skills'])>=79 and not manager['error']
assert '单平台主餐' in call('/operation-workbench/ops-skills/index.html')
print('Verified operating plan, evidence intake, recovery dashboard and skills')
assert manager['services'] and any(x['title']=='中枢巡检' and x['state']!='未加载' for x in manager['services'])
print('Production schedule available')
skills=json.loads(call(route,{'action':'技能中心'}))
assert len({x['skill'] for x in skills['skills']})==80
assert all(x['standard'] and x['access'] and x['role'] for x in skills['skills'])
assert 'skillsPanel' in panel and 'launchSkill' in call('/operation-workbench/ops-skills/index.html')
assert 'advice-box' in panel and 'hub-top' in panel
assert '昨日中差评' in panel and '昨日直营店顾客投诉' in panel
brief=json.loads(call(route,{'action':'今日经营'}))
assert '昨日复盘' in panel and '今天订单变化明显的店' in panel and len(brief['changes'])==2
assert '今天曾触发提醒' in panel and '任一触发就提醒' in panel
for group in brief['changes']:
    if group.get('at'):
        assert {'comparisons','recovered','pending'}<=group.keys()
        names=[a['name'] for key in ('alerts','recovered','pending') for a in group[key]]
        assert len(names)==len(set(names))
        assert all(a['trend'] in ('持续下滑','正在追回') for a in group['alerts'] if a['risk'])
assert '今日推广消耗与归因' in panel and '不含 5 家直营店' in panel
assert set(brief['promotion'])=={'美团','淘宝闪购'}
print('Sales scope',brief['live'].get('franchiseOnly'),'promotion',[(k,v.get('at'),v.get('count')) for k,v in brief['promotion'].items()])
assert {'today','day','chat','franchise','direct','live'}<=brief.keys()
print('Daily brief', brief['day'], 'review coverage', [brief[k].get('count') for k in ('direct','franchise')], 'chat coverage',brief['chat'].get('count'))
print('Verified 80 owner skill routes and skill catalogue link')
