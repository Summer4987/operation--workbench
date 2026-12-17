"""Local, after-meal outcome study. Money in cents. No network or bidding API."""
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
import json
import os
import re
import tempfile

if __package__:
    from . import longxia_advisor as ai
else:
    import longxia_advisor as ai


def load(path):
    try:
        data=json.loads(path.read_text())
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):
        return {}


def valid_bid(x):
    return type(x) is int and 30<=x<=110 and x%10==0


def outcomes(logs,day,meal):
    """Require an actual decision, its confirmed edit and the next comparable round."""
    start,end=(630,750) if meal=='lunch' else (1020,1200)
    prev=edit=None
    rows=[]
    for v in sorted(logs,key=lambda r:r.get('at',0)):
        at=v.get('at')
        if type(at) is not int:
            continue
        dt=datetime.fromtimestamp(at/1000)
        minute=dt.hour*60+dt.minute
        if dt.date()!=day or not start<=minute<end:
            continue
        kind=v.get('type')
        if kind in ('blocked','error') or v.get('opening') or v.get('simulation'):
            prev=edit=None
            continue
        if kind=='verified':
            if prev and not edit and 0<=at-prev['at']<=120000 and all(prev.get(k)==v.get(k) for k in ('before','after','curve','budget','scope')):
                edit=v
            else:
                prev=edit=None
            continue
        if kind!='decision':
            continue
        if (v.get('simulation') is not False or not valid_bid(v.get('before')) or
            not re.fullmatch('[0-9a-f]{24}',str(v.get('curve',''))) or
            not all(type(v.get(k)) is int and v[k]>=0 for k in ('actual','expected','readAt','budget')) or
            not 0<=at-v['readAt']<=300000 or max(v['expected'],v['actual'])>v['budget']):
            prev=edit=None
            continue
        if (prev and edit and all(v.get(k)==prev.get(k) for k in ('curve','budget','scope')) and
            v['before']==edit['after'] and v['readAt']>max(edit['at'],prev['readAt']) and
            120000<=at-prev['at']<=420000 and v['actual']>=prev['actual'] and v['expected']>prev['expected']):
            delta=prev['after']-prev['before']
            gap=prev['expected']-prev['actual']
            following=v['expected']-v['actual']
            m=datetime.fromtimestamp(prev['at']/1000)
            if abs(delta) in (10,20,30) and delta*gap>0 and prev.get('action')==('increase_bid' if delta>0 else 'decrease_bid'):
                rows.append(dict(half=m.hour*2+m.minute//30,early=m.hour*60+m.minute<start+40,curve=v['curve'],delta=delta,bid=prev['before'],
                    gap=abs(gap)//500,error=abs(following),initial=abs(gap),minutes=round((at-prev['at'])/60000),
                    planned=v['expected']-prev['expected'],spent=v['actual']-prev['actual'],
                    over=gap*following<0 and abs(following)>=100,learned=bool(prev.get('learning')),
                    original=prev.get('rawTarget',prev['after'])-prev['before']))
        prev,edit=v,None
    return rows


def replay(history):
    """Matched historical comparisons, not counterfactual platform responses."""
    groups=defaultdict(lambda:defaultdict(list))
    for day,events in history:
        for x in events:
            if x['learned']:
                continue
            sign=1 if x['delta']>0 else -1
            k=(x['curve'],x['half'],x['bid'],x['gap'],sign)
            groups[k][abs(x['delta'])].append((day,x))
    rules=[]
    for (curve,half,bid,gap,sign),steps in groups.items():
        for size in (20,30):
            base=steps.get(size,[])
            alt=steps.get(size-10,[])
            # One pair per day per arm. Match similar starting lag, pace and observation interval.
            pairs=[]
            used=set()
            for d,x in sorted(base,key=lambda a:a[0],reverse=True):
                if d in used:
                    continue
                matches=[(e,y) for e,y in alt if e!=d and e not in used and
                         abs(x['minutes']-y['minutes'])<=1 and
                         abs(x['initial']-y['initial'])<=max(100,x['initial']*.2) and
                         abs(x['planned']-y['planned'])<=x['planned']*.2]
                if matches:
                    e,y=max(matches,key=lambda a:a[0])
                    used.update([d,e])
                    pairs.append((max(d,e),x,y,min(d,e)))
            pairs.sort(key=lambda p:p[0])
            if len(pairs)<3:
                continue
            # Hold the most recent pair out of fitting. Reject chronic lag after a smaller raise.
            train=[(d,x,y) for d,x,y,_ in pairs[:-1] if d<pairs[-1][3]]
            if len(train)<2:
                continue
            pairs=train+[pairs[-1][:3]]
            loss=sum(x['error'] for _,x,y in train)
            cost=sum(y['error'] for _,x,y in train)
            _,x,y=pairs[-1]
            if (not loss or cost>loss*.8 or y['error']>=x['error'] or
                sum(int(x['over']) for _,x,y in train)<2 or
                sum(int(y['over']) for _,x,y in pairs)>=sum(int(x['over']) for _,x,y in pairs) or
                (sign>0 and any(y['spent']<y['planned']*.8 for _,x,y in pairs))):
                continue
            if any(z['learned'] and z['curve']==curve and z['half']==half and z['original']==sign*size
                   and z['error']>=z['initial'] for _,events in history[-3:] for z in events):
                continue
            rules.append(dict(curve=curve,half=half,bid=bid,gap=gap,delta=sign*size,days=len(pairs),
                              controlDays=len(pairs),gain=round(1-cost/loss,3),test=True))
    return rules


def describe(r,meal):
    points=sorted(r.get('points',[]))
    edits=sorted(r.get('edits',[]))
    weak=flat=flip=early=0
    first=630 if meal=='lunch' else 1020
    for i,(m,step) in enumerate(edits):
        if i and m-edits[i-1][0]<=15 and step*edits[i-1][1]<0:
            flip+=1
        before=[p for p in points if 0<=m-p[0]<=1]
        after=[p for p in points if 2<=p[0]-m<=7]
        if not before or not after:
            continue
        a,b=before[-1],after[0]
        if b[3]!=a[3]+step or b[2]<=a[2] or b[1]<a[1] or (i+1<len(edits) and edits[i+1][0]<b[0]):
            continue
        if step>0 and b[1]<b[2] and b[1]-a[1]<.8*(b[2]-a[2]):
            weak+=1
            early+=int(m<first+40)
        if step<0 and b[1]==a[1]:
            flat+=1
    endGap=points[-1][2]-points[-1][1] if points else None
    return dict(edits=len(edits),weak=weak,early=early,flat=flat,flip=flip,endGap=endGap,
                last=points[-1][0] if points else None)


def archive(folder,day,meal,live=False,base=ai.BASE,fleet=ai.FLEET):
    prefix=day.isoformat()+'-'+meal
    source=load(folder.parent/'bid_ai'/(prefix+'-review.json'))
    if source.get('meal')!=meal or source.get('at','')[:10]!=day.isoformat() or not source.get('rows'):
        raise ValueError('缺少同日同餐正式复盘')
    history=defaultdict(list)
    for i in range(27,0,-1):
        dt=day-timedelta(days=i)
        d=load(folder/(str(dt)+'-'+meal+'.json'))
        if d.get('day')!=str(dt) or d.get('meal')!=meal or d.get('mode')!='validated':
            continue
        for key,r in d['rows'].items():
            if not r['excluded'] and (dt.weekday()<5)==((day+timedelta(days=1)).weekday()<5):
                history[key].append((str(dt),r['events']))
    balance=load(folder.parent/'bid_funds'/(prefix+'.json'))
    result={}
    for key,r in source['rows'].items():
        if not re.fullmatch('(mt|el):[A-Za-z0-9]+',key):
            continue
        tag,ident=key.split(':')
        excluded=bool(r.get('fundsExhausted') or key in balance.get('empty',[]) or not r.get('points'))
        state=load((fleet if tag=='mt' else base/'xiong-eleme-fleet')/('state-'+ident+'.json'))
        if meal=='dinner' and tag=='mt':
            if __package__:
                from .opening_ai import suspect_dinner
            else:
                from opening_ai import suspect_dinner
            for row in state.get('logs',[]):
                if row.get('type')!='decision' or row.get('simulation') is not False:
                    continue
                dt=datetime.fromtimestamp(row['at']/1000)
                if dt.date()==day and dt.hour>=17 and suspect_dinner(row,dt.hour*60+dt.minute-1020):
                    excluded=True
                    break
        events=[] if excluded else outcomes(state.get('logs',[]),day,meal)
        h=history[key]
        if (day.weekday()<5)==((day+timedelta(days=1)).weekday()<5):
            h.append((str(day),events))
        result[key]=dict(name=r.get('name') or '未命名',excluded=excluded,events=events,
                         summary=describe(r,meal) if not excluded else {},rules=[] if excluded else replay(h),
                         comparableDays=sum(bool(v) for _,v in h),
                         applied=sum(x['learned'] for x in events))
        item=result[key]
        item['validation']='排除' if excluded else '通过' if item['rules'] else ('跨日样本不足六天' if item['comparableDays']<6 else '匹配或独立验证未通过')
    doc=dict(version=1,mode='validated' if live else 'preview',day=str(day),
             forDay=str(day+timedelta(days=1)),meal=meal,rows=result)
    if live:
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        dest=folder/(prefix+'.json')
        if dest.exists():
            return load(dest)
        with tempfile.NamedTemporaryFile('w',dir=folder,delete=False) as f:
            json.dump(doc,f,ensure_ascii=False,allow_nan=False)
        os.replace(f.name,dest)
    return doc


def evidence(folder,day,meal):
    """Only surface numeric evidence to the existing bounded opener."""
    if (folder/'disabled').exists():
        return {}
    d=load(folder/(str(day-timedelta(days=1))+'-'+meal+'.json'))
    if d.get('mode')!='validated' or d.get('forDay')!=str(day) or d.get('meal')!=meal or d.get('version')!=1:
        return {}
    if d.get('day')!=str(day-timedelta(days=1)):
        return {}
    result={}
    for key,r in d['rows'].items():
        events=r['events']
        if not events or r['excluded']:
            continue
        weak=[x for x in events if x['delta']>0 and x['spent']<.8*x['planned']]
        result[key]=[sum(x['early'] for x in weak),len(weak),
                     sum(x['delta']<0 and x['spent']==0 for x in events),
                     sum(x['over'] for x in events)]
    return result


def dashboard(root):
    folder=root/'outputs/bid_learning'
    entries=[]
    for meal in ('lunch','dinner'):
        files=sorted(folder.glob('????-??-??-'+meal+'.json'))
        if not files:
            continue
        doc=load(files[-1])
        if doc.get('mode')!='validated' or doc.get('meal')!=meal:
            continue
        shops=[]
        for k,r in doc['rows'].items():
            shops.append(dict(name=r['name'],platform='美团' if k.startswith('mt:') else '淘宝闪购',
                   excluded=r['excluded'],samples=len(r['events']),passed=len(r['rules']),applied=r['applied'],
                   decisions=[{k:rule[k] for k in ('half','delta','days','gain','bid')} for rule in r['rules']],**r['summary']))
        entries.append(dict(day=doc['day'],meal='午餐' if meal=='lunch' else '晚餐',next=doc['forDay'],shops=shops))
    return dict(entries=entries,disabled=(folder/'disabled').exists())
