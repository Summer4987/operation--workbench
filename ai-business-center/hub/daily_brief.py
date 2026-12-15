"""Owner-only daily brief. No chat excerpts, customer identifiers or platform calls."""
import json
import re
from promotion import DIRECT, STORES
from datetime import date, datetime, timedelta

# Only controlled labels and suggested checks leave the host.
RULES = [
    ('异物|塑料|铁丝|玻璃|虫子|头发|钢丝','疑似异物','核对顾客图片、同批次原料与包装，跟进食安售后'),
    ('没熟|不熟|夹生|生肉','顾客反映餐品疑似未熟','核实出餐记录、加热过程和顾客后续反馈'),
    ('吃.*拉肚子|吃.*肚子疼','顾客反映食用后不适','核实同批次记录和顾客后续反馈'),
    ('发霉|变质|馊了|臭了','疑似变质','核查同批食材和储存记录'),
    ('不新鲜|熟过头|发黑|发软','食材新鲜度','检查到货批次、切配和报损记录'),
    ('咬不动|太硬|嚼不动','口感偏硬','核对肉品批次、切法和加热时长'),
    ('餐具.*不配|没给餐具|没有餐具','餐具缺失','核对餐具选项和打包记录'),
    ('少送|漏送|没给送|漏放|少了一|送错|漏发|少了份','漏送或错送','核对装袋清单、补送或退款结果'),
    ('这么慢|没出餐|等了.*分钟|配送超时|送餐超时|出餐超时|没送到','出餐或配送延误','查出餐时间、骑手交接和退单结果'),
    ('怎么不是|描述不符|和图片不一样','商品与预期不符','核对下单页的图片和说明'),
    ('凉透|冷了|凉了','餐品温度低','核查出餐到送达的时长'),
    ('太咸|有点咸|齁咸','口味偏咸','检查腌制与调味用量'),
    ('洒了|撒了|包装破|漏汤','包装破损','检查封口和配送交接'),
    ('投诉|差评|赔偿|食安售后','售后争议','查清顾客诉求与处理结果'),
]


def classify(text):
    found = [(i,label,check) for i,(pat,label,check) in enumerate(RULES) if re.search(pat,text)]
    food = next((x for x in ('牛油果','牛肉','牛五花','米饭','虾','三文鱼','鸡蛋','土豆泥') if x in text),'')
    if '塑料' in text and found and found[0][0]==0:
        found[0]=(0,'顾客反映疑似有塑料',found[0][2])
    return dict(urgent=any(i<4 for i,_,_ in found),food=food,
                topic='、'.join(x[1] for x in found[:3]),
                check=found[0][2] if found else '查看原评价和附图')


def reviews(data,day):
    info=data['review_summary']
    if info['used_date']!=day or info['status']!='ready':
        return {}
    rows=[]
    seen=set()
    count=0
    for store,item in info['stores'].items():
        if item['date']!=day:
            continue
        for platform,v in item['platforms'].items():
            if v['status']!='ready' or len(v['bad_reviews'])!=v['negative_count']:
                continue
            count+=1
            for x in v['bad_reviews']:
                key=(platform,store,x['review_id'])
                if key in seen:
                    continue
                if not key[-1] or x['date']!=day or float(x['rating']) not in (1,2,3):
                    return {}
                seen.add(key)
                rows.append(dict(store=store,platform=platform.replace('饿了么','淘宝闪购'),
                    stars=int(float(x['rating'])),reply=x.get('replied') if isinstance(x.get('replied'),bool) else None,
                    blocked='已拦截评分' in str(x.get('appeal_status')),**classify(x.get('content') or '')))
    return dict(count=count,rows=rows,at=info['collected_at'][:16])


def complaints(data,day):
    if data['target_date']!=day:
        return {}
    rows=[]
    count=0
    seen=set()
    for s in data['scopes'].values():
        if s['date']!=day or s['status']!='ready' or not s['list_complete']:
            continue
        count+=1
        for a in s['sessions']:
            key=(s['store'],s['platform'],a['id'])
            if key in seen or a.get('group'):
                continue
            seen.add(key)
            msgs=[m for m in a['messages'] if m['on_target_date']]
            customer=[m['content'] for m in msgs if m['role']=='customer']
            issue=classify('\n'.join(customer))
            if not issue['topic']:
                continue
            first=next((i for i,m in enumerate(msgs) if m['role']=='customer' and classify(m['content'])['topic']),len(msgs))
            answers=[m for m in msgs[first+1:] if m['role']=='merchant']
            text=' '.join(m['content'] for m in answers)
            state=next((label for pat,label in [('已同意退单','已同意退单'),('食安理赔','已提示申请理赔'),('申请.*退款','已建议申请退款')] if re.search(pat,text)),None)
            reply=state or ('有门店回复' if any(m['reply_type']=='门店回复' for m in answers) else '仅见自动回复' if answers else '未见后续回复')
            rows.append(dict(store=s['store'],platform=s['platform'],response=reply,**issue))
    return dict(count=count,rows=sorted(rows,key=lambda x:not x['urgent']),at=data['generated_at'][:16])


def live(folder,today):
    def extract(x):
        s=x['summary']
        stores={v['store']:v['orders'] for v in x['stores']}
        if (x['status']!='ok' or not stores or set(stores)!=set(x['target_stores'])
            or s['platform_store_count']!=2*len(stores) or s['missing_count'] or s['income_missing_count']
            or s['account_out_count'] or sum(stores.values())!=s['total_orders']):
            raise ValueError('incomplete')
        return dict(at=x['generated_at'][:16],orders=s['total_orders'],income=s['total_income'],stores=stores)
    current=extract(json.loads((folder/'latest.json').read_text()))
    if current['at'][:10]!=today:
        return {}
    names={s.removesuffix('店') for s in current['stores']}
    current['franchiseOnly']=bool(names) and names<=set(STORES)-DIRECT
    prev=date.fromisoformat(today)-timedelta(days=7)
    match=datetime.fromisoformat(current['at'])-timedelta(days=7)
    distance=301
    file=folder/(str(prev)+'.jsonl')
    if file.exists():
        for line in file.read_text().splitlines():
            try:
                old=extract(json.loads(line))
                gap=abs((datetime.fromisoformat(old['at'])-match).total_seconds())
                if gap<distance and old['stores'].keys()==current['stores'].keys():
                    current['previous']=old
                    distance=gap
            except (KeyError,ValueError,TypeError):
                continue
    return current


def read(root,today):
    day=str(date.fromisoformat(today)-timedelta(days=1))
    out=dict(today=today,day=day)
    def load(path):
        return json.loads((root/path).read_text())
    for key,fn in [
        ('live',lambda:live(root/'outputs/realtime_order_income',today)),
        ('direct',lambda:reviews(load('business-report-dashboard/data/direct-latest.json'),day)),
        ('franchise',lambda:reviews(load('business-report-dashboard/data/latest.json'),day)),
        ('chat',lambda:complaints(load('outputs/customer_messages/latest.json'),day))]:
        try:
            out[key]=fn()
        except (OSError,TypeError,ValueError,AttributeError,KeyError):
            out[key]={}
    return out
