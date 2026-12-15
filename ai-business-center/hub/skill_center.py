"""Closed local dispatcher. No network, platform credentials or shell execution."""
from datetime import date,datetime,timedelta
from functools import lru_cache
from hashlib import sha256
import json
import csv
import math
from pathlib import Path
import re
import secrets
import center
import evidence
import insights as ix
from skill_actions import ACTIONS, Context, Missing, need, crosscheck

MODES={
    '草稿':'appeal-draft dish-copy dish-photo image-fit new-banner review-draft store-header',
    '只读':'bad-reviews campaign-list chat-collect decor-check discount-list login-health menu-collect menu-compare menu-price-audit menu-verify notify-audit order-lines page-collect promo-balance promo-pace promo-trouble qwai-phone-health review-pending sales-history sales-now store-directory store-score',
    '分析':'basket-price campaign-price chat-quality coupon-profit dish-match dish-material dish-mix dish-orders dish-profit dish-sales fleet-audit issue-tags launch-review margin-drag meal-sales menu-audit month-review order-margin promo-review promo-roi promo-stack refund-audit sales-daily settlement-check slow-dishes store-compare store-deep-review store-diagnosis ticket-change',
    '预览':'batch-plan campaign-gate campaign-sync decor-sync full-reduction menu-availability menu-category menu-create menu-sync menu-update new-launch packing-fee promo-bid promo-budget promo-opening region-price store-launch',
    '受控':'budget-retry platform-access platform-export platform-recover',
    '协作':'hub-handoff',
}
POLICY={key:mode for mode,keys in MODES.items() for key in keys.split()}
BID={'promo-opening','promo-budget','promo-bid'}
PICTURES={'dish-photo','new-banner','image-fit','store-header'}
PRIVATE=re.compile(r'(?i)https?://|[<>\x00-\x08]|1[3-9]\d{9}|\d{15,}|密码|口令|验证码\s*[:：]?\s*\d|token|cookie|bearer|私钥|[\w.]+@[\w.]+')

def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

@lru_cache(maxsize=1)
def registry():
    base=evidence.PROJECT/'ops-skills/skills'
    need(set(POLICY)==set(ACTIONS)=={x.parent.name for x in base.glob('*/SKILL.md')},'技能目录与执行授权不一致')
    build=[sha256(Path(__file__).with_name(f).read_bytes()).hexdigest() for f in ('skill_center.py','skill_actions.py','skill_panel.html')]
    docs={k:(base/k/'SKILL.md').read_text() for k in POLICY}
    version=digest([build,docs])
    result={}
    for key,mode in POLICY.items():
        meta=ACTIONS[key]
        lines=docs[key].split('\n# ',1)[1].splitlines()
        group,declared=lines[2].split(' · ')
        need(mode==declared,'权限声明改变，暂停调用')
        level,access=1,'本机只读，缺资料时停止判断'
        if mode=='受控':
            level,access=2,'只做前置核查，须由生产专用入口按原授权处理'
        elif key in BID:
            level,access=3,'只看历史记录，不改变出价、策略或预算'
        elif mode in ('草稿','预览'):
            level,access=4,'仅生成草案，老板可确认交接，正式提交需另行授权和回读'
        elif meta['role']=='财务助手':
            level,access=5,'独立核账，不入账、不发布'
        result[key]=dict(skill=key,name=lines[0],group=group,q=lines[4].removeprefix('> '),mode=mode,
            level=level,access=access,version=version,**{k:v for k,v in meta.items() if k!='run'})
    return result

def catalog():
    return list(registry().values())

def valid(sample,v,key=''):
    if type(sample)==dict:
        need(type(v)==dict and len(v)<=200,'需要填写字段组')
        if key in ('单位成本','在售天数'):
            need(v,'请逐菜填写'+key)
            for name,item in v.items():
                valid('',name)
                valid(1,item,key)
        else:
            need(sample.keys()==v.keys(),'字段不完整或有额外指令')
            for name,item in v.items():
                valid(sample[name],item,name)
    elif type(sample)==list:
        need(type(v)==list and 1<=len(v)<=200,'需要非空清单')
        if type(sample[0]) in (int,float):
            need(len(v)==len(sample),'阶梯需要门槛和减免金额')
        for item in v:
            valid(sample[0],item)
    elif type(sample)==bool:
        need(type(v)==bool,'请明确选择是否')
    elif type(sample)==str:
        need(type(v)==str and v==v.strip() and 0<len(v)<=300 and not PRIVATE.search(v),'请检查文字长度并移除隐私、链接和凭证')
        if key=='餐段':
            need(v in ('午餐','晚餐'),'请指定午餐或晚餐')
        if key in ('截止日','有效至','生效日','开始','结束','首售日'):
            need(re.fullmatch(r'\d{4}-\d{2}-\d{2}',v),'请填写完整日期')
    else:
        need(type(v) in (float,int) and 0<=v<=10000000 and math.isfinite(v),'数值超出范围')
        if key in '天数 在售天数 宽度 高度 必选数 限购 盒数 位置 实做份数 字数上限'.split():
            need(type(v)==int and v>0,'数量须为正整数')
        if key in ('安全边距','扫描前','扫描后','上报前','上报后'):
            need(type(v)==int,'须为整数')

def compute(db,h,root,key,s,p,d,v,rows=None):
    meta=registry()[key]
    c=Context(db,h,root,s,p,d,v,rows)
    state={'草稿':'草稿生成','预览':'预览生成','受控':'仅完成前置核查'}.get(meta['mode'],'已分析')
    if key in PICTURES:
        state='排版方案生成'
    if v:
        c.source('提交材料')
    try:
        if 'children' in meta:
            results=[]
            for child in meta['children']:
                x=compute(db,h,root,child,s,p,d,v.get(child,{}),rows)
                c.sources.update(x['sources'])
                results.append(registry()[child]['name']+' · '+x['state']+'\n'+x['text'])
                if not x['ready']:
                    state='待补证'
            text='\n'.join(results)
            if state!='待补证':
                try:
                    text+='\n'+crosscheck(c,key)
                except Missing as e:
                    text+='\n'+str(e)
                    state='待补证'
        else:
            text=ACTIONS[key]['run'](c)
        need(isinstance(text,str) and text.strip() and not PRIVATE.search(text),'结果为空或含敏感信息，需脱敏复核')
        need(len(text)<=16000,'结果过长，请缩小范围')
    except Missing as e:
        state,text='待补证',str(e)
    except (ValueError,KeyError,IndexError,TypeError,AssertionError,ArithmeticError,OSError,AttributeError,csv.Error):
        state,text='待补证','原始资料格式或完整性未通过，请核对日期、字段和覆盖范围'
    if not c.sources:
        c.source('本机经营资料')
    stores={s,v.get('对照店')}|{child.get('对照店') for child in v.values() if type(child)==dict}
    context={k:t for k,t in c.data.items() if k.split('|')[0] in stores and k.endswith('|'+p+'|'+d)}
    return dict(text=text,state=state,ready=state!='待补证',sources=sorted(c.sources),
                fingerprint=digest([key,s,p,d,v,meta['version'],context,text,state]))

def view(db,h):
    # Include the same offline copy instructions as the standalone catalogue.
    folder=evidence.PROJECT/'ops-skills/skills'
    tools=[dict(x,guide=(folder/x['skill']/'SKILL.md').read_text().split('## 处理步骤',1)[-1].strip()) for x in catalog()]
    return dict(skills=tools,stores=list(ix.STORES),platforms=list(ix.PLATFORMS),today=h.now()[:10],
                history=[{k:v for k,v in x.items() if k!='params'} for x in center.read(db,'skill-log',[])],
                automatic=list(center.read(db,'skill-auto',{}).values()))

def action(db,h,root,b):
    log=center.read(db,'skill-log',[])
    now=h.now()
    if b['action']=='技能运行':
        need(set(b)==set('action skill store platform day params version request'.split()),'仅允许核查参数')
        key,s,p,d,v,req=[b[k] for k in ('skill','store','platform','day','params','request')]
        need(type(key)==str and key in registry() and registry()[key]['version']==b['version'],'未知技能或版本过期，请刷新')
        need(type(s)==str and s in ix.STORES and p in ix.PLATFORMS and type(d)==str and re.fullmatch(r'\d{4}-\d{2}-\d{2}',d)
             and 0<=(date.fromisoformat(now[:10])-date.fromisoformat(d)).days<=119,'门店、平台或业务日无效')
        need(type(req)==str and re.fullmatch('[a-f0-9-]{16,64}',req),'缺请求标识')
        valid(registry()[key]['example'],v)
        need(len(json.dumps(v,ensure_ascii=False))<=10000,'材料过长')
        for r in log:
            if r['request']==req:
                need(r['input']==digest(b),'请勿跨范围复用请求')
                return r
        result=compute(db,h,root,key,s,p,d,v)
        r=dict(skill=key,meal=v.get('餐段',''),store=s,platform=p,day=d,at=now,params=v,request=req,input=digest(b),rev=1,
               id=secrets.token_hex(12),version=b['version'],**result)
        log.insert(0,r)
    else:
        need(set(b)==set('action id rev fingerprint decision'.split()),'复核不能修改原始范围')
        r=next((x for x in log if x['id']==b['id']),None)
        need(r and r['rev']==b['rev']==1 and r['fingerprint']==b['fingerprint'],'记录已变化或已复核')
        decision=b['decision']
        meta=registry()[r['skill']]
        need(decision in ('退回','有用','确认交接'),'不支持该操作')
        if decision!='退回':
            need(r['ready'] and meta['version']==r['version'],'资料不完整或版本已变更')
        if decision=='确认交接':
            need(meta['level']==4 and timedelta(0)<=datetime.fromisoformat(now)-datetime.fromisoformat(r['at'])<timedelta(hours=24),'只允许交接一天内的草案')
            cur=compute(db,h,root,r['skill'],r['store'],r['platform'],r['day'],r['params'])
            need(cur['ready'] and cur['fingerprint']==r['fingerprint'],'资料变化，请重做核查')
            goal='仅交接草案，未授权平台操作。正式执行前另核授权，执行后须独立回读。\n'+meta['standard']+'\n'+r['text']
            need(len(goal)<4000,'草案过长，请拆分复核')
            t=h.change(db,dict(action='建单',scope=r['store'],title=f"{r['platform']} · {r['day']} · {meta['name']}草案复核",goal=goal),
                       True,extra=dict(skillReceipt=r['id'],skillFingerprint=r['fingerprint'],role=meta['role']))
            r['task']=t['id']
        r.update(decision=decision,reviewed=now,rev=2)
    center.write(db,'skill-log',log[:150])
    return r

def sweep(db,h,root,plans,rows,stamp):
    old=center.read(db,'skill-auto',{})
    out={}
    for plan in list(plans.values())[:6]:
        s,p,d=plan['store'],plan['platform'],plan['day']
        jobs={'sales-daily':{},'store-diagnosis':{},'promo-roi':{},'order-margin':{},'dish-mix':{'天数':1},
              'chat-quality':{},'issue-tags':{},'store-score':{},'menu-audit':{}}
        if rows.get((s,p,d),{}).get('negative'):
            jobs.update({'review-pending':{'天数':1},'bad-reviews':{'天数':1}})
        if rows.get((s,p,d),{}).get('spend'):
            jobs['午餐']={'餐段':'午餐'}
            jobs['晚餐']={'餐段':'晚餐'}
        if center.read(db,'materials',{}).get('|'.join([s,p,d]),{}).get('launch'):
            jobs['menu-verify']={}
        for label,v in jobs.items():
            key='promo-review' if '餐段' in v else label
            meta=registry()[key]
            need(meta['mode'] in ('分析','只读'),'禁止自动运行受限技能')
            uid='|'.join([s,p,d,label])
            if uid in out:continue
            prev=old.get(uid,{})
            result=compute(db,h,root,key,s,p,d,v,rows)
            same=prev.get('fingerprint')==result['fingerprint']
            retries=(prev.get('attempts',0)+1 if same else 1) if not result['ready'] else 0
            out[uid]=dict(skill=key,meal=v.get('餐段',''),store=s,platform=p,day=d,at=stamp,attempts=retries,
                          next='已核查' if result['ready'] else ('交'+meta['role']+'补证' if retries>=3 else '下轮重查'),**result)
    center.write(db,'skill-auto',out)
