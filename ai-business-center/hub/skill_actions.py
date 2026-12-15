"""Local business operations. Every entry below is explicitly registered, never evaluated from text."""
import csv
import json
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta
from decimal import Decimal,ROUND_CEILING
from statistics import median
import re
import unicodedata
from functools import cached_property
import center
import evidence
import insights as ix
from analyze_order_margin_snapshots import parse_record
from order_margin_dishes import main_dish,summarize

ACTIONS={}
PRODUCT,OPS,FIN,PROMO,TECH,GM='产品经理 运营经理 财务助手 推广经理 技术值守 总经理'.split()
def register(name,role,standard,example=None):
    def bind(fn):
        if name in ACTIONS:
            raise RuntimeError(name)
        ACTIONS[name]=dict(role=role,standard=standard,example=example or {},run=fn)
        return fn
    return bind

class Missing(ValueError):
    pass

def need(condition,why):
    if not condition:
        raise Missing(why)

def amount(x,upper=10000000):
    need(type(x) in (float,int) and 0<=x<=upper,'数值缺失或超出范围')
    return Decimal(str(x))

def money(x):
    return f'{x:.2f}'

def clean(x):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',x)).strip()

def table(items):
    need(items,'没有可核实的记录')
    return '\n'.join(items)

def delta(old,new):
    return f'{old:g} → {new:g}（{new-old:+g}）'

def spec(item):
    return clean(item['name'])+' / '+'、'.join(sorted(item['variants']))

class Context:
    def __init__(self,db,h,root,s,p,d,params,rows=None):
        self.db,self.h,self.root,self.s,self.p,self.d,self.v=db,h,root,s,p,d,params
        self.old=ix.shift(d,-7)
        self.data=center.read(db,'materials',{})
        self.material=self.data.get('|'.join([s,p,d]),{})
        self.sources=set()
        self.cache={}
        if rows is not None:
            self.rows=rows
    def source(self,name):
        self.sources.add(name)
    def load(self,path):
        self.source(path.split('/')[0])
        return ix.load(self.root/'outputs'/path)
    @cached_property
    def rows(self):
        return ix.read(self.root,self.d)[0]
    def daily(self,d=None,s=None):
        self.source('经营日报')
        r=self.rows.get((s or self.s,self.p,d or self.d),{})
        need(all(r.get(k)!=None for k in ('orders','income')),'缺同店同平台日报 '+(d or self.d))
        return r
    def menu(self,s=None,d=None):
        store=s or self.s
        day=d or self.d
        self.source('经营资料 · 完整菜单')
        v=self.data.get('|'.join([store,self.p,day]),{}).get('menu')
        need(v and v.get('complete') and v.get('items'),store+' '+day+' 请在经营资料补完整菜单')
        rows={spec(r):r for r in v['items']}
        need(len(rows)==len(v['items']),'同名同规格有歧义，请补商品编号')
        return rows
    def item(self):
        name=self.v['菜名']
        found=[r for r in self.menu().values() if r['name']==name and (not self.v.get('规格') or self.v['规格'] in r['variants'])]
        need(len(found)==1,'目标商品不唯一或没有对应规格')
        return found[0]
    def other(self):
        s=self.v.get('对照店')
        need(s in ix.STORES and s!=self.s,'需要另一家有效门店')
        return s
    def days(self):
        n=self.v.get('天数',1)
        need(type(n)==int and 1<=n<=31,'天数须为 1 到 31')
        return [ix.shift(self.d,-i) for i in reversed(range(n))]
    def orders(self,d=None):
        d=d or self.d
        if d not in self.cache:
            filename=('mt-' if self.p=='美团' else 'ele-')+self.s+'店.json'
            doc=self.load('order_margin/snapshots/'+d+'/'+filename)
            need(ix.key(doc)==(self.s,self.p,d) and doc.get('total') and __debug__,d+' 缺可核实订单快照，不按零算')
            self.cache[d]=parse_record(doc,{},normalize_name=lambda n,_:n.strip())
        return self.cache[d]
    def valid(self,d=None):
        return [o for o in self.orders(d) if not o['refunded'] and not o['canceled']]
    def volume(self,days=None):
        counts=Counter()
        for d in days or self.days():
            for o in self.valid(d):
                for i in o['expanded_items']:
                    k=main_dish(i['name'])
                    if k:
                        counts[k]+=i['quantity']
        need(counts,'未匹配有效主餐')
        return counts
    def margin(self,d=None):
        d=d or self.d
        doc=self.load('order_margin/days/'+d+'.json')
        a=[r for r in doc.get('rows',[]) if ix.key(r)==(self.s,self.p,d)]
        need(doc.get('date')==d and doc.get('status')=='complete' and len(a)==1 and a[0]['status']=='ok','缺完整唯一的当日毛利明细')
        return a[0]
    def review(self):
        meal=self.v.get('餐段','午餐')
        need(meal in ('午餐','晚餐'),'请选择午餐或晚餐')
        suffix='lunch' if meal=='午餐' else 'dinner'
        name='bid_ai/'+self.d+'-'+suffix
        doc=self.load(name+'-review.json')
        pre='mt:' if self.p=='美团' else 'el:'
        items=[(k,r) for k,r in doc.get('rows',{}).items() if k.startswith(pre) and r.get('name','').rstrip('店')==self.s]
        need(len(items)==1 and doc.get('at','')[:10]==self.d and doc.get('meal')==suffix,'缺当店当餐正式复盘')
        k,r=items[0]
        return name,k,r
    def ratings(self):
        fn='review_pages/latest.json'
        doc=self.load(fn)
        values=[v for a in doc.get('scopes',{}).values() if ix.key(a)[1]==self.p and a.get('ratings_status')=='ready'
                for s,v in a.get('ratings',{}).items() if s.rstrip('店')==self.s and (v.get('collected_at','')[:10]==self.d or
                doc.get('target_date')==self.d and v.get('collected_at','')[:10]==ix.shift(self.d,1))]
        need(len(values)==1,'未匹配指定日的唯一平台评分')
        return values[0]
    def reviews(self):
        self.source('评价样本')
        samples=[]
        dates=set(self.days())
        seen=set()
        for prefix in ('','direct_'):
            f=self.root/'business-report-dashboard/data'/(prefix+'unified_reviews.csv')
            if not f.exists():
                continue
            with f.open(encoding='utf-8-sig') as src:
                for r in csv.DictReader(src):
                    if ix.key(r)[:2]!=(self.s,self.p) or r['date'] not in dates:
                        continue
                    if r.get('review_id') and r['review_id'] in seen:
                        continue
                    seen.add(r.get('review_id'))
                    samples.append(r)
        need(samples,'指定范围无可核实评价样本，不能推断零差评')
        return samples

DISH={'菜名':'示例主餐饭','规格':'标准'}
OTHER={'对照店':'清河'}
TIME={'天数':7}
MEAL={'餐段':'午餐'}

@register('menu-create',PRODUCT,'查重、成本、规格、图片与上架时段齐全；只生成草案',{'描述':'示例描述','餐盒费':1,'供应时段':'10:30-20:00','必选数':1})
def create(c):
    x=c.material.get('launch')
    need(x,'请先补新品计划')
    hours=c.v['供应时段'].split('-')
    need(len(hours)==2 and datetime.strptime(hours[0],'%H:%M')<datetime.strptime(hours[1],'%H:%M'),'供应时段请按 10:30-20:00 格式填写')
    need(len(set(x['variants']))==len(x['variants']),'规格不能重名')
    need(not any(clean(i['name'])==clean(x['name']) for i in c.menu().values()),'同名商品已存在，含下架商品')
    need(x['picture'] and x['price']>x['cost'] and 0<c.v['必选数']<=len(x['variants']),'图片、规格必选数或成本未通过')
    return f"新增 {x['category']} / {spec(x)}，标价 {x['price']} 元，餐盒费 {amount(c.v['餐盒费'])} 元，必选 {c.v['必选数']}，供应 {c.v['供应时段']}。{c.v['描述']}"

@register('menu-sync',PRODUCT,'按规格锁定来源与目标，只比较分类和图片，保留目标售价、库存及活动',OTHER)
def sync(c):
    a,b=c.menu(c.other()),c.menu()
    return '来源 '+c.other()+'，目标 '+c.s+'，保留本店价格、上下架与活动。\n'+table([
        k+' '+('缺对应规格，跳过' if k not in b else '，'.join(f"{label} {b[k][f]} → {r[f]}" for f,label in [('category','分类'),('picture','图片状态')] if r[f]!=b[k][f]) or '无差异') for k,r in a.items()])

@register('menu-collect',PRODUCT,'完整菜单含在售和下架，逐规格列出分类和售价')
def collect(c):
    return table([f"{r['category']} · {k} · {r['price']} 元 · "+('可售' if r['available'] else '不可售') for k,r in c.menu().items()])

@register('menu-compare',PRODUCT,'两店同平台同日，保留单侧商品与不同字段',OTHER)
def compare(c):
    a,b=c.menu(),c.menu(c.other())
    return c.s+' 对照 '+c.other()+'\n'+table([k+' '+('仅'+c.s if k not in b else '仅'+c.other() if k not in a else
        '、'.join(label for f,label in [('price','售价'),('category','分类'),('available','可售'),('picture','有图')] if a[k][f]!=b[k][f]) or '一致') for k in sorted(a.keys()|b.keys())])

@register('menu-price-audit',PRODUCT,'逐规格对照标价与实录折后价，缺价不可判一致',dict(DISH,商品折后价=22))
def price(c):
    r=c.item()
    return spec(r)+' 标价与商品折后价 '+delta(r['price'],float(amount(c.v['商品折后价'])))+' 元，不含券、满减和配送'

@register('region-price',PRODUCT,'按指定地区和店型基准测算，生效日期须覆盖业务日',dict(DISH,地区='北京',店型='直营',生效日='2026-01-01',基准价=25))
def region(c):
    r=c.item()
    need(date.fromisoformat(c.v['生效日'])<=date.fromisoformat(c.d),'基准未生效')
    return c.v['地区']+c.v['店型']+' '+spec(r)+' 现价与地区基准 '+delta(r['price'],float(amount(c.v['基准价'])))+' 元'

@register('dish-match',PRODUCT,'原名与规格保留，歧义不得自动合并',{'原名':'【推荐】牛肉饭 150g','目标名':'牛肉饭 150g'})
def match(c):
    def norm(t):
        return re.sub(r'^[【「][^】」]+[】」]','',clean(t)).lower().replace('克','g')
    a,b=map(norm,[c.v['原名'],c.v['目标名']])
    return a+' / '+b+'，'+('标准名匹配，仍需同一规格编号' if a and a==b else '名称或规格有差异，禁止合并')

@register('menu-update',PRODUCT,'锁定商品及规格，冻结旧值，未指定字段不变',dict(DISH,字段='售价',新值='28'))
def update(c):
    item=c.item()
    f={'售价':'price','分类':'category'}.get(c.v['字段'])
    need(f,'只支持已核验的售价或分类字段')
    v=c.v['新值']
    if f=='price':
        need(0<float(v)<100000 and round(float(v),2)==float(v),'售价应为正数，最多两位小数')
    return spec(item)+' '+c.v['字段']+' '+str(item[f])+' → '+v+'。其他字段不变'

@register('menu-availability',PRODUCT,'区分估清、时段和整品状态，套餐关联需另核',dict(DISH,目标='临时估清',恢复条件='库存补齐'))
def availability(c):
    i=c.item()
    need(c.v['目标'] in ('临时估清','整品下架','恢复可售','时段停售'),'不支持的状态')
    return spec(i)+' '+('在售' if i['available'] else '不可售')+' → '+c.v['目标']+'，恢复条件 '+c.v['恢复条件']+'。关联套餐需复核'

@register('menu-category',PRODUCT,'给出原分类、目标分类和店内位置',dict(DISH,分类='主餐',位置=1))
def category(c):
    i=c.item()
    need(1<=c.v['位置']<=len(c.menu()),'目标位置超出菜单')
    return spec(i)+' '+i['category']+' → '+c.v['分类']+' 第'+str(c.v['位置'])+'位'

@register('packing-fee',PRODUCT,'按件或按单计算，检查封顶及差额',{'计费':'按件','盒数':2,'单价':1,'封顶':3,'实际':2})
def packing(c):
    v=c.v
    need(v['计费'] in ('按件','按单'),'明确计费方式')
    fee=amount(v['单价'])*(amount(v['盒数']) if v['计费']=='按件' else 1)
    due=min(fee,amount(v['封顶']))
    return f"应收 {due} 元，实收减应收 {amount(v['实际'])-due} 元"

@register('menu-audit',PRODUCT,'检查缺品、图片、价格、规格和可售状态')
def audit(c):
    c.menu()
    return evidence.menu(c.material['menu'])[0]

@register('dish-sales',PRODUCT,'套餐展开，排除退款取消，列有效主餐份数',TIME)
def dish_sales(c):
    return table([f'{k} {n} 份' for k,n in c.volume().most_common()])

@register('dish-mix',PRODUCT,'主餐数量占比以已识别主餐为分母',TIME)
def mix(c):
    counts=c.volume()
    return table([f'{k} {n}/{sum(counts.values())} 份，占 {n/sum(counts.values()):.1%}' for k,n in counts.most_common()])

@register('dish-orders',PRODUCT,'统计有效主餐单和单列商品同单搭配，排除套餐内含项，隐藏订单标识',{'菜名':'示例主餐饭'})
def containing(c):
    name=c.v['菜名']
    orders=c.valid()
    groups=[{main_dish(i['name']) for i in o['expanded_items']}-{None} for o in orders]
    text=f'{name} 出现于 {sum(name in x for x in groups)} 单，其中仅此主餐 {groups.count({name})} 单'
    baskets=[]
    for o in orders:
        if any(i['parts'] for i in o['items']):
            continue
        mains={main_dish(i['name']) for i in o['items']}-{None}
        if len(mains)!=1:
            continue
        extras={i['name'] for i in o['items'] if not main_dish(i['name']) and Decimal(i['line_amount'])>0}
        baskets.append((name in mains,extras))
    rows=[x for match,x in baskets if match]
    other=[x for match,x in baskets if not match]
    if not rows:
        return text+'。无可比单点主餐样本'
    counts=Counter(k for x in rows for k in x)
    lines=[text,'仅看无套餐且一种已识别主餐的订单，按单去重。正标价非主餐行共现，未核赠品、必选和在售，不能认定自选加购。']
    for k in sorted(counts,key=lambda x:(-counts[x],x))[:3]:
        n=counts[k]
        m=sum(k in x for x in other)
        contrast=f'{m}/{len(other)}（{m/len(other):.1%}）' if other else '缺样本'
        lines.append(f'{k} {n}/{len(rows)}（{n/len(rows):.1%}），其他主餐 {contrast}')
    if not counts:
        lines.append('未找到正标价非主餐行')
    return table(lines)

@register('dish-profit',FIN,'行金额分摊实收，套餐展开，成本缺失不算利润',{'单位成本':{'示例主餐饭':12}})
def profit(c):
    costs=c.v['单位成本']
    result=summarize(c.valid(),lambda n: amount(costs[n]) if n in costs else None)
    return table([k+' '+('缺成本或行金额' if x.missing_cost or x.missing_income else '每份毛利 '+money((x.income-x.cost)/x.quantity)+' 元') for k,x in result.items()])

@register('dish-material',PRODUCT,'按实做份数、净重与出成率计算采购毛重',{'菜名':'示例主餐饭','原料':'牛肉','每份净重克':120,'出成率':0.8,'实做份数':10})
def recipe(c):
    v=c.v
    yield_rate=amount(v['出成率'],1)
    need(yield_rate>0,'出成率必须大于零')
    net=amount(v['每份净重克'])*amount(v['实做份数'])
    return v['菜名']+' · '+v['原料']+f' 净耗 {net} 克，采购毛重 {money(net/yield_rate)} 克'

@register('ticket-change',OPS,'同期同口径收入、单量和客单价拆解')
def ticket(c):
    a,b=c.daily(),c.daily(c.old)
    need(min(a['orders'],b['orders'])>0,'无可比有效订单')
    old=b['income']/b['orders']
    return f"客单价 {old:.2f} → {a['income']/a['orders']:.2f} 元，单量影响 {(a['orders']-b['orders'])*old:+.2f} 元，客单影响 {a['income']-a['orders']*old:+.2f} 元"

@register('launch-review',PRODUCT,'按首售日起算，前移七日比较等长窗口，不推断因果',{'菜名':'示例主餐饭','首售日':'2026-12-01'})
def launch_review(c):
    d=c.v['首售日']
    n=(date.fromisoformat(c.d)-date.fromisoformat(d)).days+1
    need(1<=n<=7,'选择首售后首周内的截止日期')
    old,new=[c.volume([ix.shift(d,i-j) for i in range(n)]) for j in (7,0)]
    name=c.v['菜名']
    need(name in new,'缺新品首售证据')
    return f"首 {n} 天新品 {new[name]} 份，其他主餐 "+delta(sum(old.values())-old[name],sum(new.values())-new[name])+' 份，仅作同期观察'

@register('slow-dishes',PRODUCT,'只比较有在售天数及销量证据的商品，按日均份数排序',{'天数':28,'在售天数':{'示例主餐饭':25}})
def slow(c):
    counts=c.volume()
    rows=sorted((counts[k]/n,k,n) for k,n in c.v['在售天数'].items() if k in counts and type(n)==int and 0<n<=c.v['天数'])
    return table([f'{k} 每日 {v:.2f} 份，在售 {n} 天' for v,k,n in rows])

@register('store-diagnosis',OPS,'同星期拆解订单与客单，核对进店、下单与每千曝光收入')
def diagnose(c):
    a,b=c.daily(),c.daily(c.old)
    parts=['订单 '+delta(b['orders'],a['orders'])]
    if min(a['orders'],b['orders'])>0:
        parts.append(ticket(c))
    else:
        parts.append('有一期无有效订单，无法拆解单均收入')
    for field,label in [('visit_conversion','进店率'),('order_conversion','下单率')]:
        old,new=b.get(field),a.get(field)
        if None in (old,new) or not (0<=old<=1 and 0<=new<=1):
            parts.append(label+'资料不全或口径待核')
        else:
            parts.append(f'{label} {old:.1%} → {new:.1%}')
    if all((x.get('impressions') or 0)>0 for x in (b,a)):
        old,new=[1000*x['income']/x['impressions'] for x in (b,a)]
        parts.append(f"曝光 {b['impressions']:g} → {a['impressions']:g}，每千曝光收入 {old:.2f} → {new:.2f} 元（全店日报，非广告归因）")
        if a['orders']>b['orders'] and new<old:
            parts.append('订单增加但每千曝光收入下降，先核对流量来源、主餐组合与商家优惠承担，再看总毛利')
    else:
        parts.append('曝光缺失或非正，无法计算每千曝光收入')
    if a['orders']<b['orders']:
        if all(x.get('visit_conversion') is not None and 0<=x['visit_conversion']<=1 for x in (a,b)) and a['visit_conversion']<b['visit_conversion']:
            parts.append('进店率回落，核对同址列表图、预计送达和配送费')
        if all(x.get('order_conversion') is not None and 0<=x['order_conversion']<=1 for x in (a,b)) and a['order_conversion']<b['order_conversion']:
            parts.append('下单率回落，核对招牌分时可售、必选与结算到手价')
    elif a['orders']>b['orders']>0 and a['income']/a['orders']<b['income']/b['orders']:
        parts.append('增单伴随单均收入下降，分开查大单、普通单中位数和套餐替代，不据此直接涨价')
    return '。'.join(parts)

@register('store-compare',OPS,'同日同平台同口径对照单量与收入',OTHER)
def compare_stores(c):
    a,b=c.daily(),c.daily(s=c.other())
    return c.s+' / '+c.other()+f"，订单 {a['orders']:g} / {b['orders']:g}，收入 {a['income']:.2f} / {b['income']:.2f} 元"

COUPON={'门槛':30,'减免':6,'商家比例':0.5,'成本':12,'其他费用':2}
@register('coupon-profit',OPS,'门槛前后各一分，区分平台与商家出资',COUPON)
def coupon(c):
    v=c.v
    limit=amount(v['门槛'])
    cut=amount(v['减免'])*amount(v['商家比例'],1)
    need(limit>0 and amount(v['减免'])<=limit,'门槛或减免不合理')
    return table([f"金额 {x} 元，商家承担 {money(cut if x>=limit else 0)} 元，预估毛利 {money(x-amount(v['成本'])-amount(v['其他费用'])-(cut if x>=limit else 0))} 元" for x in (limit-Decimal('.01'),limit,limit+Decimal('.01'))])

def floor_price(v):
    rate=amount(v['折扣系数'],1)*(1-amount(v['扣点率'],1))
    step=amount(v['步长'])
    need(rate>0 and step>=Decimal('.01'),'净收入比例及步长必须为正')
    cost=amount(v['成本'])+amount(v['固定及活动费用'])
    price=((cost+amount(v['目标毛利']))/rate/step).to_integral_value(rounding=ROUND_CEILING)*step
    return price,price*rate-cost

@register('campaign-price',OPS,'实收按折后价扣点，向上取到指定步长',{'折扣系数':0.8,'扣点率':0.06,'成本':12,'目标毛利':8,'固定及活动费用':2,'步长':0.1})
def campaign_price(c):
    price,profit=floor_price(c.v)
    return f'最低标价 {money(price)} 元，反算毛利 {money(profit)} 元'

@register('discount-list',OPS,'区分当前有效、已结束、未开始，核对原价及限购',dict(DISH,折后价=20,开始='2026-12-01',结束='2026-12-31',限购=1))
def discount(c):
    r=c.item();v=c.v
    need(date.fromisoformat(v['开始'])<=date.fromisoformat(v['结束']) and amount(v['折后价'])<=amount(r['price']) and v['限购']>=1,'折扣价格、限购或日期冲突')
    status='未开始' if c.d<v['开始'] else '已结束' if c.d>v['结束'] else '有效期内'
    return f"{spec(r)} {r['price']} → {v['折后价']} 元，{status}，截止 {v['结束']}，限购 {v['限购']}"

def campaign(c,store=None):
    a=c.data.get('|'.join([store or c.s,c.p,c.d]),{}).get('campaign')
    c.source('经营资料 · 活动')
    need(a,'缺店铺对应日期的活动核验材料')
    need(0<=a['merchant']<=a['discount']<=a['threshold'],'活动门槛或出资异常')
    return a

@register('campaign-list',OPS,'按实录场景核对门槛和双方承担，未登记活动不推断未参加')
def campaign_list(c):
    a=campaign(c)
    return f"{a['scene']} 满 {a['threshold']} 减 {a['discount']}，商家 {a['merchant']}，平台 {a['discount']-a['merchant']:.2f} 元。以已录入条款为限"

@register('campaign-sync',OPS,'来源和目标同场景核对，资格未通过阻断',dict(OTHER,资格已核实=True))
def campaign_sync(c):
    a,b=campaign(c),campaign(c,c.other())
    need(a['scene']==b['scene'] and c.v['资格已核实'],'场景或资格未核实')
    return '对照 '+c.other()+' 的条款，'+table([v+' '+delta(a[k],b[k]) for k,v in [('threshold','门槛'),('discount','减免'),('merchant','商家承担')]])

@register('full-reduction',OPS,'按明确阶梯规则测算每档前后一分并应用封顶',{'阶梯':[[30,5],[50,9]],'累加':False,'封顶':12})
def reductions(c):
    v=c.v
    steps=sorted((amount(x),amount(y)) for x,y in v['阶梯'])
    need(len({x for x,y in steps})==len(steps) and all(x>0 and x>=y for x,y in steps),'阶梯重复或减免过大')
    out=[]
    for t,_ in steps:
        for n in (t-Decimal('.01'),t,t+Decimal('.01')):
            hits=[y for x,y in steps if x<=n]
            cut=min(amount(v['封顶']),sum(hits) if v['累加'] else (hits or [0])[-1])
            need(cut<=n,'减免超过商品金额')
            out.append(f'{n} 元减 {cut} 元')
    return table(out)

BASKET={'商品金额':35,'餐盒':2,'配送':3}
STACK={'商品金额':35,'券额':3,'商家券承担':1,'允许叠加':True}
@register('promo-stack',OPS,'核对活动与券的互斥关系，分别列顾客与商家优惠',STACK)
def stack(c):
    v=c.v;a=campaign(c)
    total=amount(v['商品金额'])
    cut,merchant=(amount(a['discount']),amount(a['merchant'])) if total>=amount(a['threshold']) else (0,0)
    q,m=amount(v['券额']),amount(v['商家券承担'])
    need(m<=q and max(q,cut)<=total,'券额或承担不合理')
    combos=[('活动',cut,merchant),('券',q,m)]
    if v['允许叠加']:
        need(cut+q<=total,'叠加后金额为负')
        combos.append(('叠加',cut+q,merchant+m))
    return table([f'{t} 商品实付 {total-x}，商家承担 {y} 元' for t,x,y in combos])

@register('basket-price',OPS,'按当前场景分列实付、平台补贴和商家承担',BASKET)
def basket(c):
    v=c.v;a=campaign(c)
    base=amount(v['商品金额']);hit=base>=amount(a['threshold'])
    cut=amount(a['discount']) if hit else 0
    cost=amount(a['merchant']) if hit else 0
    need(cut<=base,'减免超过金额')
    return f"商品 {base}，含餐盒配送实付 {base+amount(v['餐盒'])+amount(v['配送'])-cut}，平台承担 {cut-cost}，商家承担 {cost} 元"

def funds(c):
    suffix={'午餐':'lunch','晚餐':'dinner'}[c.v['餐段']]
    doc=c.load('bid_funds/'+c.d+'-'+suffix+'.json')
    pre='mt:' if c.p=='美团' else 'el:'
    rows=[r for k,r in doc.get('rows',{}).items() if k.startswith(pre) and r['name'].rstrip('店')==c.s]
    need(len(rows)==1,'缺对应餐段门店余额记录')
    row=rows[0]
    need(row.get('at') and datetime.fromtimestamp(row['at']/1000,datetime.fromisoformat(c.h.now()).tzinfo).date().isoformat()==c.d,'余额或预算记录日期不匹配')
    return row

@register('promo-balance',PROMO,'只核真实余额，自动充值店豁免；历史记录不当即时可用余额',MEAL)
def balance(c):
    f=funds(c)
    if f.get('autoFunded'):
        return '该店平台自动充值，不参加余额预警或限价'
    need(f.get('value')!=None and f.get('need')!=None and f.get('at'),'余额、时间或剩余目标不全')
    at=datetime.fromtimestamp(f['at']/1000,datetime.fromisoformat(c.h.now()).tzinfo)
    need(at.date().isoformat()==c.d,'余额读数跨日')
    return f"{at:%H:%M} 快照余额 {f['value']/100:.2f}，剩余目标 {f['need']/100:.2f} 元。只供复核，不充值"

@register('promo-budget',PROMO,'校验当餐已花和剩余目标，区分午餐与日累计，无写入',MEAL)
def budget(c):
    v=funds(c)
    need(v.get('spend')!=None and v.get('need')!=None,'预算快照不完整')
    return ('午餐' if c.v['餐段']=='午餐' else '晚餐日累计')+f"已耗 {v['spend']/100:.2f}，剩余目标 {v['need']/100:.2f} 元。原预算以设置结果为准"

@register('promo-opening',PROMO,'按相同平台门店和餐段识别正式开场策略，策略不算已提交',MEAL)
def opening(c):
    name,k,_=c.review()
    doc=c.load(name+'.json');r=doc.get('rows',{}).get(k)
    need(r and doc.get('day')==c.d and doc.get('mode')=='live' and doc.get('meal')==name.rsplit('-',1)[-1],'缺正式开场策略')
    need(30<=r['bid']<=110 and abs(r['bid']-r['base'])<=10,'开场价超出复核边界')
    return f"基准 {r['base']/100:.2f}，目标 {r['bid']/100:.2f} 元，样本 {r['samples']}，不代表平台回读"

@register('promo-bid',PROMO,'只解释正式历史调价，不生成实时出价或写策略',MEAL)
def bid(c):
    r=c.review()[2]
    need(r.get('points'),'缺出价记录')
    m,x,t,b=r['points'][-1]
    return f"{m//60:02d}:{m%60:02d} 价 {b/100:.2f}，落后 {((t-x)/100):+.2f} 元，反向 {r['reversals']} 次，耗尽 {bool(r.get('fundsExhausted'))}。仅核对历史读数，不能据此提交"

@register('promo-pace',PROMO,'同一时点计划与实际比较，目标为零不算达成率',MEAL)
def pace(c):
    r=c.review()[2];need(r.get('points'),'缺分时记录')
    m,x,t,_=r['points'][-1]
    return f"{m//60:02d}:{m%60:02d} 实际 {x/100:.2f} / 计划 {t/100:.2f} 元，"+(f'达成 {x/t:.1%}' if t else '目标为零')

@register('promo-roi',PROMO,'使用平台同期归档，标明估算与非因果')
def roi(c):
    r=c.daily()
    need(all(r.get(k)!=None for k in ('spend','promo_visits','roi')) and r['spend']>0,'归因数据缺失或花费为零')
    return f"花费 {r['spend']:.2f} 元，推广进店 {r['promo_visits']:g}，估算投入产出比 {r['roi']:.2f}，不代表增量收益"

@register('promo-review',PROMO,'回放餐段读数、调整方向与反向次数，金额由分转元',MEAL)
def review_promo(c):
    r=c.review()[2]
    return c.v['餐段']+' '+pace(c)+f"，共 {len(r['points'])} 次读数，反向 {r['reversals']} 次。"+('、'.join(f'{m//60:02d}:{m%60:02d} {v/100:+.2f}' for m,v in r['edits']) or '无调价记录')

@register('promo-trouble',PROMO,'先检查验证、余额和消耗，再查复盘标记，禁止推断充值或改价',MEAL)
def trouble(c):
    r=c.review()[2]
    return balance(c)+'。'+pace(c)+'。'+('、'.join(r['flags']) or '无复盘标记')+'。现时账号状态另核'

@register('budget-retry',TECH,'仅核原失败店、当日时段、暂停与补跑上限，交原受控入口复核',MEAL)
def retry(c):
    t=c.load('promo_budget_result/latest.json')
    need(t.get('generated_at','')[:10]==c.d==c.h.now()[:10] and t.get('period')==c.v['餐段'],'仅支持当日相符餐段')
    r=t['platforms']['meituan' if c.p=='美团' else 'eleme']
    def has(k):
        return any(isinstance(v,str) and v.rstrip('店')==c.s for v in r.get(k,[]))
    need(has('failed_stores') and not has('success_stores') and not has('skipped_stores'),'非唯一失败候选，不补跑')
    start,end=('10:50','12:30') if t['period']=='午餐' else ('16:20','19:30')
    need(start<=c.h.now()[11:16]<=end,'已超出受控补跑窗口')
    return '原结果列为失败，须由专用入口复核暂停、原目标、正式任务锁及每日次数，未触发补跑'

@register('sales-now',OPS,'匹配今天、采集目标、唯一平台记录及收入完整性')
def realtime(c):
    d=c.load('realtime_order_income/latest.json')
    need(d.get('generated_at','')[:10]==c.d==c.h.now()[:10] and d.get('status')=='ok','缺今天成功快照')
    need(c.s in {s.rstrip('店') for s in d['target_stores']},'非本次实时目标')
    matches=[x for x in d['items'] if ix.key(x)[:2]==(c.s,c.p)]
    need(len(matches)==1 and not d.get('missing') and not d.get('income_missing'),'采集不完整或门店重复')
    r=matches[0]
    return f"{d['generated_at'][:16]} {amount(r['orders'])} 单，收入 {amount(r['income'])} 元"

@register('sales-history',OPS,'逐日同店同平台，缺日不外推',TIME)
def history(c):
    return table([f"{d} {c.daily(d)['orders']:g} 单 · {c.daily(d)['income']:.2f} 元" for d in c.days()])

@register('order-lines',FIN,'校验日期、有效订单和明细总数，使用本轮匿名序号')
def lines(c):
    return table([f"第 {i} 单 · {len(x['items'])} 行 · {sum(p['quantity'] for p in x['expanded_items'])} 件 · 预计收入 {x['income']} 元 · "+('取消或退款' if x['refunded'] or x['canceled'] else '有效') for i,x in enumerate(c.orders(),1)])

@register('order-margin',FIN,'仅完整报表，核对收入减成本，列已知损耗与可算单量')
def margin(c):
    r=c.margin();n=r['order_count']
    income,cost,profit=[Decimal(str(r[k])) for k in ('income','cost','profit')]
    need(n>0 and abs(income-cost-profit)<Decimal('.005'),'缺有效订单或成本不平')
    return f"{n} 单，收入 {income} 元，成本 {cost} 元，毛利 {profit} 元，单均毛利 {money(profit/n)} 元，另列已知损耗 {r['known_waste']} 元"

@register('margin-drag',FIN,'按基准毛利率算逐单拖累，未匹配成本不得参与',{'基准毛利率':0.4,'单位成本':{'示例主餐饭':12}})
def drag(c):
    costs=c.v['单位成本'];rows=[];missing=0
    for i,o in enumerate(c.valid(),1):
        if any(x['name'] not in costs for x in o['expanded_items']):
            missing+=1;continue
        cost=sum(amount(costs[x['name']])*x['quantity'] for x in o['expanded_items'])
        loss=cost-Decimal(o['income'])*(1-amount(c.v['基准毛利率'],1))
        rows.append((loss,i))
    need(rows,'无完整成本订单')
    return f'可算 {len(rows)} 单，排除缺成本 {missing} 单。'+('、'.join(f'第 {i} 单拖累 {money(n)} 元' for n,i in sorted(rows,reverse=True)[:10] if n>0) or '未发现低于基准的订单')

@register('sales-daily',OPS,'分列经营日报、费用和评价，缺字段不填零')
def daily(c):
    x=c.daily()
    return f"{x['orders']:g} 单，收入 {x['income']:.2f} 元，客单 "+(money(x['income']/x['orders']) if x['orders'] else '不可算')+'。'+'，'.join(name+' '+evidence.num(x.get(k)) for k,name in [('spend','推广'),('profit','订单毛利'),('rating','样本评分'),('negative','差评')])

@register('meal-sales',OPS,'按下单时间左闭右开，餐外单列，分餐列十五分钟到单峰值',{'午起':'10:30','午止':'13:30','晚起':'17:00','晚止':'20:00'})
def meal(c):
    a,b,d,e=[datetime.strptime(c.v[k],'%H:%M').time() for k in ['午起','午止','晚起','晚止']]
    need(a<b<=d<e,'时段重叠或无效')
    count=Counter();inc=Counter();slots=defaultdict(Counter)
    def minutes(t):return t.hour*60+t.minute
    def clock(n):return f"{n//60:02d}:{n%60:02d}"
    for x in c.valid():
        t=datetime.strptime(x['order_time'][6:11],'%H:%M').time()
        k='午餐' if a<=t<b else '晚餐' if d<=t<e else '其他'
        count[k]+=1;inc[k]+=Decimal(x['income'])
        if k!='其他':
            start=minutes(a if k=='午餐' else d)
            slots[k][start+(minutes(t)-start)//15*15]+=1
    lines=[f'{k} {count[k]} 单，预计收入 {inc[k]} 元' for k in ('午餐','晚餐','其他')]
    for k,end in [('午餐',minutes(b)),('晚餐',minutes(e))]:
        full={i:n for i,n in slots[k].items() if i+15<=end}
        if full:
            peak=max(full.values())
            times='、'.join(clock(i)+'–'+clock(i+15) for i in sorted(full) if full[i]==peak)
            lines.append(f'{k}十五分钟到单峰值 {peak} 单，{times}')
        for i,n in slots[k].items():
            if i+15>end:
                lines.append(f'{k}尾段 {clock(i)}–{clock(end)} 共 {n} 单，不参与峰值比较')
    lines.append('仅统计快照内有效下单，非出餐能力。')
    return table(lines)

@register('refund-audit',FIN,'已标记退款与取消分开，未给售后终态不推算实付退款',TIME)
def refunds(c):
    rows=[r for d in c.days() for r in c.orders(d) if r['refunded'] or r['canceled']]
    names=Counter(main_dish(x['name']) for r in rows for x in r['expanded_items'] if main_dish(x['name']))
    return f"退款或取消标记 {len(rows)} 单，取消剔除 {sum(r['canceled'] for r in rows)} 单。涉及主餐 "+('、'.join(f'{n} {q} 行' for n,q in names.most_common(8)) or '无可识别明细')+'，需对照最终售后单'

@register('settlement-check',FIN,'逐批应结减实收，正数为少收，禁止入账')
def settlement(c):
    c.source('经营资料 · 结算批次')
    result=[]
    for k,x in c.material.items():
        if not k.startswith('settlement-'):continue
        due=sum(Decimal(str(x[t]))*n for t,n in dict(gross=1,subsidy=1,commission=-1,delivery=-1,refund=-1,adjustment=1).items())
        result.append(f"{x['batch']} 应结 {due}，实收 {x['received']}，差额 {due-Decimal(str(x['received']))} 元")
    return table(result)

@register('store-score',OPS,'平台店铺分与评价样本均分分开，核采集时间')
def score(c):
    r=c.ratings()
    need(type(r.get('value')) in (int,float) and 0<=r['value']<=5,'店铺评分缺失或越界')
    return ('次日采集，非当日时点分数 · ' if r['collected_at'][:10]!=c.d else '采集于 ')+r['collected_at'][:16]+f" 店铺评分 {r['value']}，较上次变化 "+evidence.num(r.get('delta'))

def negative(c):
    return [r for r in c.reviews() if r.get('negative','').lower() in ('true','1') or (ix.number(r.get('rating')) or 99)<=3]

@register('bad-reviews',OPS,'只显示日期、星级、主题与申诉是否有记录，不返回原文',TIME)
def bad(c):
    return '\n'.join(r['date']+' · '+str(ix.number(r['rating']))+' · '+('、'.join(evidence.topics(r.get('content',''))) or '需人工分类')+' · '+('有申诉状态' if r.get('appeal_status') else '申诉状态未知') for r in negative(c)) or '现有样本未发现低星或差评标记'

@register('review-pending',OPS,'区分明确未回复与未知，未自动回复',TIME)
def pending(c):
    rows=negative(c)
    count=Counter(r.get('replied','').lower() for r in rows)
    n=count['false']+count['0']
    return f"中差评 {len(rows)} 条，明确未回复 {n} 条，回复状态未知 {len(rows)-n-count['true']-count['1']} 条"

@register('review-draft',OPS,'仅用已确认事实，不承诺赔付，不外发',{'问题':'示例问题','已核实':'示例事实','可提供处理':'示例处理方式'})
def reply(c):
    v=c.v
    need(not any(k in v['可提供处理'] for k in ('赔付','赔偿','退款','返现','免单','转账','红包')),'涉及补偿承诺，请交老板独立核实')
    return f"您好，感谢您反馈{v['问题']}，抱歉给您带来不便。我们已核实{v['已核实']}。我们可以{v['可提供处理']}，请通过平台订单页与门店联系。"

@register('chat-collect',OPS,'校验日期、店号、会话列表与正文完整性，仅交付匿名统计')
def chat(c):
    c.source('客服快照')
    sessions=c.load('customer_messages/'+c.d+'/snapshot.json').get('scopes',{}).get(c.s+'店|'+c.p,{}).get('sessions',[])
    need(all(s.get('history_complete') or s.get('is_group') or '群聊' in str(s.get('label','')) for s in sessions),'普通会话历史不完整')
    r=evidence.chats(c.root,c.s,c.p,c.d)
    need(r,'缺完整客服快照，三方群聊可跳过')
    return r

@register('chat-quality',OPS,'区分未答、推断时间和可比首回，不因跨日判违规')
def quality(c):
    summary=chat(c)
    doc=c.load('customer_messages/'+c.d+'/snapshot.json')
    delays=[]
    for s in doc['scopes'][c.s+'店|'+c.p]['sessions']:
        if not s.get('history_complete') or s.get('is_group') or '群聊' in str(s.get('label','')):continue
        start=None
        for m in s['messages']:
            if not m.get('on_target_date'):continue
            try:
                t=datetime.fromisoformat(str(m.get('timestamp'))) if not m.get('time_inferred') else None
            except ValueError:
                t=None
            if m['role']=='customer' and start is None:start=t or False
            if m['role']=='merchant':
                if start and t and t>=start:delays.append((t-start).total_seconds())
                start=None
    return summary+'。'+(f'可比首回 {len(delays)} 组，含自动回复，中位 {median(delays):.0f} 秒' if delays else '缺可比首回时间')

@register('issue-tags',OPS,'按来源计主题，无法跨来源关联时不相加')
def tags(c):
    c.source('评价及客服样本')
    a=evidence.reviews(c.root,c.s,c.p,c.d);b=evidence.chats(c.root,c.s,c.p,c.d)
    need(a or b,'缺同日评价和客服样本')
    return '评价 '+(a or '缺样本')+'。客服 '+(b or '缺样本')+'。跨来源未去重，不合计'

@register('appeal-draft',OPS,'核对申诉时限、允许理由与证据，不外发',{'截止日':'2026-12-30','理由':'示例理由','时间线':'示例时间线','证据':'示例凭证'})
def appeal(c):
    v=c.v
    need(date.fromisoformat(v['截止日'])>=date.fromisoformat(c.h.now()[:10]),'申诉已过期')
    return f"申请复核{v['理由']}。核实时间线为{v['时间线']}。可提供{v['证据']}，请平台按实际履约记录核查。"

IMAGE={'宽度':1000,'高度':750,'安全边距':32,'标题':'示例主餐','素材版本':'样张A'}
def image_plan(c,slot):
    v=c.v;w,h,m=v['宽度'],v['高度'],v['安全边距']
    need(64<=w<=4096 and 64<=h<=4096 and 0<=m<min(w,h)/3,'画幅或安全边距超限')
    return f"{slot} · {v['素材版本']} · {w}×{h}，安全区 {w-2*m}×{h-2*m}，文案「{v['标题']}」。选用已授权原图本机排版，生成后核实主体与遮罩"
@register('dish-photo',PRODUCT,'保留实物比例和份量，核对画幅和主体完整性',IMAGE)
def photo(c):return image_plan(c,'单品主图')
@register('new-banner',PRODUCT,'双图并排，文案位于安全区，预览不发布',IMAGE)
def banner(c):return image_plan(c,'双品横幅')
@register('store-header',PRODUCT,'核对门店名与招牌安全区，禁止跨店发布',IMAGE)
def header(c):
    need(c.s in c.v['标题'],'招牌须包含目标店名')
    return image_plan(c,'门店招牌')
@register('image-fit',PRODUCT,'等比缩放，保留完整主体，按指定像素输出',IMAGE)
def fit(c):return image_plan(c,'等比适配')

DECOR={'槽位':'头图','当前版本':'样张A','目标版本':'样张B','目标门店':'清河','有效至':'2026-12-31'}
@register('decor-check',PRODUCT,'检查店铺归属、素材版本和有效日期',DECOR)
def decor(c):
    v=c.v
    need(v['目标门店']==c.s,'素材链接指向其他门店')
    return v['槽位']+' '+('版本一致' if v['当前版本']==v['目标版本'] else '版本不同')+'，'+('已过期' if date.fromisoformat(v['有效至'])<date.fromisoformat(c.d) else '有效期内')
@register('decor-sync',PRODUCT,'展示槽位变更与可回退版本，核对有效期',DECOR)
def decor_sync(c):
    check=decor(c)
    need('已过期' not in check,'素材已过期')
    return check+'。预演 '+c.v['当前版本']+' → '+c.v['目标版本']+'，保留原版'
COPY={'菜名':'示例饭','主料':'牛肉','做法':'炙烤','克重':100,'字数上限':60}
@register('dish-copy',PRODUCT,'仅依据核实配方，不写未经证实的宣传语',COPY)
def copy(c):
    v=c.v
    text=f"{v['菜名']}｜{v['做法']}{v['主料']}，每份{v['主料']}{v['克重']}克。"
    need(0<v['克重'] and len(text)<=v['字数上限'],'克重或字数不符合要求')
    return text

@register('login-health',TECH,'只报当日有效期和范围，不接触登录凭证')
def login(c):
    guard=c.load('platform_auth_guard/'+('meituan' if c.p=='美团' else 'eleme')+'.json')
    need(guard.get('status')!='blocked','当前有验证暂停，须本人在官方入口处理')
    if c.p=='美团':
        d=c.load('meituan_login_expiry/latest.json')
        need(d.get('generated_at','')[:10]==c.d,'缺指定日登录检查')
        def remaining(r):
            n=r['days_left']
            if n is None:return '有效期未知'
            if n<=0:return '已到期或即将到期，需本人核实'
            return f'剩余 {n} 天'+('，请本人安排重新登录' if n<=10 else '')
        matches=[r for r in d['sessions'] if c.s in r['name']]
        if not matches:
            matches=[r for r in d['sessions'] if '总部' in r['name'] or '直营' in r['name']]
            note='仅有共用账号记录，门店独立状态未知。'
        else:note=''
        return d['generated_at'][:16]+' 历史检查。'+note+table([r['name']+' '+remaining(r) for r in matches])
    d=c.load('platform_login_preflight/latest.json')
    checks=[r['status'] for r in d.get('checks',[]) if ix.key(r)[1]==c.p]
    if checks and d.get('generated_at','')[:10]==c.d:
        return d['generated_at'][:16]+' 平台预检 '+'、'.join(checks)+'，登录到期时间未知'
    doc=c.load('eleme_context/latest.json')
    need(doc.get('checkedAt','')[:10]==c.d and doc.get('browsers'),'缺指定日淘宝闪购范围检查')
    need(doc.get('ok') is True and doc.get('auth') is False,'淘宝闪购范围未核实，请核查官方登录状态')
    result=[]
    for port,name in [('9222','总部'),('9223','推广')]:
        r=doc['browsers'].get('http://127.0.0.1:'+port,{})
        result.append(name+('范围检查通过' if r.get('ok') is True and r.get('scope') in ('熊小小牛排饭pokebear（全国）',['熊小小牛排饭pokebear（全国）']) else '范围未核实'))
    return doc['checkedAt'][:16]+' '+'，'.join(result)+'。仅为当时范围记录，当前登录状态及到期时间未知'

@register('platform-access',TECH,'只查验证暂停、锁和范围证据；切换必须走原入口')
def access(c):
    platform='eleme' if c.p=='淘宝闪购' else 'meituan'
    guard=c.load('platform_auth_guard/'+platform+'.json')
    need(guard.get('status')!='blocked','验证暂停，请本人在官方入口处理')
    locks=[p for p in ('9222','9223') if (c.root/'outputs/eleme_browser_lock'/(p+'.lock')).exists()]
    return ('需原任务持锁核对全国和16店，浏览器锁 '+('、'.join(locks) or '未见占用') if platform=='eleme' else '由原任务核对账号与门店绑定')+'。未切换。'+login(c)

@register('store-directory',OPS,'只显示授权门店和平台资料覆盖，不推断账号绑定')
def directory(c):
    c.source('门店名录与经营日报')
    return table([s+' · '+c.p+' · '+('日报已匹配' if c.rows.get((s,c.p,c.d),{}).get('orders') is not None else '日报待核实') for s in ix.STORES])

@register('platform-export',TECH,'复用本地报表并核对日期与门店，缺档只生成原入口需求',TIME)
def export(c):
    return '本地日报复用，未新建平台导出。\n'+history(c)

@register('page-collect',TECH,'核对订单快照总数、页号连续和跨页去重')
def pages(c):
    n=len(c.orders())
    f=('mt-' if c.p=='美团' else 'ele-')+c.s+'店.json'
    d=c.load('order_margin/snapshots/'+c.d+'/'+f)
    numbers=[int(x['page']) for x in d['pages']]
    need(numbers and numbers==list(range(1,len(numbers)+1)),'分页不连续')
    need(n==d['total'],'二次读取总数变化，请重查')
    return f'共 {len(numbers)} 页，{n} 个独立订单，核对页码及声明总数一致'

@register('platform-recover',TECH,'真实限制停止，业务提示仅交范围校准流程；不得自行重试',{'现象':'页面卡住'})
def recover(c):
    s=c.v['现象']
    c.source('验证暂停记录')
    d=c.load('platform_auth_guard/'+('eleme' if c.p=='淘宝闪购' else 'meituan')+'.json')
    if d.get('status')=='blocked' or any(x in s for x in ['验证','登录','掉线','滑块']):
        return '停止访问，联系本人在平台官方入口验证，不收验证码'
    if any(x in s for x in ['429','请求限制']):
        return '停止请求，不重试。'+('淘宝调价至少暂停30分钟' if c.p=='淘宝闪购' else '按账号暂停')
    if c.p=='淘宝闪购' and '系统被限流' in s:
        return '由原值守持锁单店切回全国，核16店，仅重读一次，失败即停，禁止重复提交'
    return '先核任务锁与最新成功回执，原值守排除页面问题后按采集权限验证。未操作后台'

@register('menu-verify',PRODUCT,'独立核对已录新品目标和同日完整菜单，差异逐项报告')
def verify(c):
    x=c.material.get('launch')
    need(x,'缺新品目标')
    rows=[i for i in c.menu().values() if i['name']==x['name']]
    need(len(rows)==1,'当前完整菜单未唯一匹配新品')
    diff=[name for f,name in [('price','售价'),('variants','规格'),('picture','图片'),('category','分类')] if x[f]!=rows[0][f]]
    if not rows[0]['available']:diff.append('不可售')
    return '材料核对差异 '+('、'.join(diff) or '无')+'，不等同在线回读'

@register('batch-plan',GM,'对象和版本唯一，成功跳过不重做，未知和旧值漂移阻断',{'清单':[{'对象':'示例商品','版本':'甲','状态':'失败','原值':'1','现值':'1'}]})
def batch(c):
    rows=c.v['清单'];seen=set();counts=Counter();retryable=[]
    for x in rows:
        key=(x['对象'],x['版本'])
        need(key not in seen and x['状态'] in ('成功','失败','跳过','未知','待执行'),'重复对象版本或未识别状态')
        seen.add(key)
        counts[x['状态']]+=1
        if x['状态']=='失败' and x['原值']==x['现值']:retryable.append(x['对象'])
    return f"共 {len(rows)} 项。"+'，'.join(k+str(n) for k,n in counts.items())+'。可复核重试 '+('、'.join(retryable) or '无')+'。未知和旧值变化禁止重提'

@register('fleet-audit',PRODUCT,'品牌16店双平台，缺门店单列，缺失不视为空菜单')
def fleet(c):
    c.source('经营资料 · 双平台菜单')
    found=[]
    for s in ix.STORES:
        for p in ix.PLATFORMS:
            m=c.data.get('|'.join([s,p,c.d]),{}).get('menu')
            found.append(s+p+' '+(evidence.menu(m)[0] if m else '缺完整菜单'))
    return table(found)

@register('month-review',GM,'上一个完整自然月与前月同店对照，缺日不外推')
def monthly(c):
    blocks=[]
    end=date.fromisoformat(c.d).replace(day=1)-timedelta(days=1)
    for _ in range(2):
        rows=[c.rows.get((c.s,c.p,end.replace(day=i).isoformat()),{}) for i in range(1,end.day+1)]
        good=[r for r in rows if all(r.get(k)!=None for k in ('orders','income'))]
        need(good,'缺整月报表 '+end.isoformat()[:7])
        blocks.append(f"{end:%Y-%m} 覆盖 {len(good)}/{end.day} 天，"+'，'.join(name+' '+evidence.num(ix.total(r.get(k) for r in good)) for name,k in [('单量','orders'),('收入','income'),('毛利','profit'),('推广','spend')]))
        end=end.replace(day=1)-timedelta(days=1)
    c.source('月度经营日报')
    return '；'.join(reversed(blocks))+'。按覆盖日汇总，非结算月'

@register('qwai-phone-health',TECH,'对比两次匿名心跳，区分设备、扫描与上报，不读正文或重启',{'设备已绑定':True,'连接':'在线','扫描前':1,'扫描后':2,'上报前':1,'上报后':2})
def phone(c):
    v=c.v
    need(v['设备已绑定'],'先核绑定设备')
    return v['连接']+'，'+table([k+('推进' if v[k+'后']>v[k+'前'] else '未推进，请核实采样间隔') for k in ('扫描','上报')])+'。私聊实际收发需单独核实'

@register('notify-audit',TECH,'只读统计企微群机器人送达回执、未确认发送与本地汇总归档，不补发不重发')
def notify_audit(c):
    def read_jsonl(rel):
        path=c.root/'outputs'/rel
        if not path.is_file():return []
        rows=[]
        for line in path.read_text(errors='replace').splitlines():
            try:
                obj=json.loads(line)
                if isinstance(obj,dict):rows.append(obj)
            except ValueError:pass
        return rows
    sent=read_jsonl('ops_notify/'+c.d+'.jsonl')
    digest=read_jsonl('ops_digest/'+c.d+'.jsonl')
    need(sent or digest,'缺指定日企微通知与汇总归档记录')
    if sent:c.source('企微通知发送记录')
    if digest:c.source('企微汇总归档记录')
    ok=sum(1 for r in sent if r.get('delivered') is True)
    unconfirmed=len(sent)-ok
    heads={}
    for r in sent:
        head=re.sub(r'https?://\S+','',str(r.get('text','')).splitlines()[0] if r.get('text') else '').strip()[:36] or '无标题'
        heads[head]=heads.get(head,0)+1
    dups=[(k,n) for k,n in heads.items() if n>1]
    parts=[f'{c.d} 企微记录 {len(sent)} 条，成功回执 {ok} 条，未确认或失败 {unconfirmed} 条']
    if digest:parts.append(f'本地汇总归档 {len(digest)} 条（归档不等同企微送达）')
    if dups:parts.append('重复提醒 ' + '、'.join(f'{k}({n}次)' for k,n in dups[:5]))
    else:parts.append('未见完全同标题重复发送')
    return '；'.join(parts)+'。私聊与回放估算另计'

@register('hub-handoff',GM,'只取本店最新版本、状态及下一步，不接管他人任务')
def handoff(c):
    c.source('中枢任务版本')
    return table([f"{c.h.tv.name(t)} 第 {t['rev']} 版 · {c.h.tv.label(t)}" for t in c.h.latest(c.db) if t['scope']==c.s and t['kind']=='task' and not c.h.tv.system(t)][:12])

BUNDLES={
 'new-launch':(PRODUCT,'上架前核对目标菜单、文案、图片、标价和新品草案，后续复查实际菜单及首周销量','menu-collect dish-copy dish-photo campaign-price menu-create'),
 'store-launch':(GM,'核对双店差异、餐盒、装修和篮子；主体、证照和权限由老板另行核实','menu-compare packing-fee decor-check basket-price'),
 'store-deep-review':(GM,'同店解释收入变化，交叉核实主餐、投放及顾客线索，缺证据不认定原因','store-diagnosis dish-mix margin-drag promo-review issue-tags store-compare'),
 'campaign-gate':(OPS,'活动与券组合、实付和商家毛利均要核实，未授权不得报名','campaign-list promo-stack basket-price coupon-profit')}
def bundle(c):
    raise Missing('请通过组合核查入口分步执行')
for key,(role,standard,children) in BUNDLES.items():
    register(key,role,standard,{n:ACTIONS[n]['example'] for n in children.split() if ACTIONS[n]['example']})(bundle)
    ACTIONS[key]['children']=children.split()

CHECKS={
    'store-launch':{'主体与证照已核验':True,'地址时段配送已核验':True,'账号权限已核验':True,'套餐与库存已核验':True,'活动资格已核验':True},
    'campaign-gate':{'活动资格已核验':True,'库存与素材已核验':True,'有效至':'2026-12-31','最低毛利':1},
    'new-launch':{'图文已核对':True,'原图使用权已确认':True},
    'store-deep-review':{'同城同店型已核对':True},
}
for key,checks in CHECKS.items():
    ACTIONS[key]['example']['核实项']=checks

def crosscheck(c,key):
    v=c.v
    checks=v['核实项']
    missing=[k for k,x in checks.items() if x is False]
    need(not missing,'待核实 '+'、'.join(missing))
    if key=='new-launch':
        target=c.material['launch']
        need(target['name']==v['dish-copy']['菜名'] and target['cost']==v['campaign-price']['成本'],'新品名称或成本与计划不一致')
        need(amount(target['price'])>=floor_price(v['campaign-price'])[0],'新品标价低于目标毛利要求')
        return '试点限本店本平台。上架后按规格、价格、图片和可售状态回读。保留首售前七天基线，首周逐日看新品份数及其他主餐变化。'
    if key=='store-launch':
        dec=v['decor-check']
        need(dec['当前版本']==dec['目标版本'] and dec['有效至']>=max(c.d,c.h.now()[:10]),'装修版本不同或素材已过期')
        need(evidence.menu(c.material['menu'])[1],'存在菜单异常')
        fee=v['packing-fee']
        need(amount(fee['实际'])==amount(v['basket-price']['餐盒'])==min(amount(fee['封顶']),amount(fee['单价'])*(fee['盒数'] if fee['计费']=='按件' else 1)),'餐盒收费不一致')
        return '现场材料为提交人声明。产品经理核菜单，运营经理复核实际可售范围及资质，老板另审开店权限。'
    if key=='campaign-gate':
        basket,stack,coupon=v['basket-price'],v['promo-stack'],v['coupon-profit']
        a=campaign(c)
        need(checks['有效至']>=max(c.d,c.h.now()[:10]),'活动已过期')
        need(basket['商品金额']==stack['商品金额'] and stack['券额']==coupon['减免']
             and amount(stack['商家券承担'])==amount(coupon['减免'])*amount(coupon['商家比例']),'篮子或券承担金额不一致')
        need(basket['商品金额']>=max(a['threshold'],coupon['门槛']),'样单未同时覆盖两个门槛')
        outcomes=[]
        for base in (amount(a['threshold']),amount(coupon['门槛']),amount(basket['商品金额'])):
            for n in [base-Decimal('.01'),base,base+Decimal('.01')]:
                ac=amount(a['merchant']) if n>=a['threshold'] else 0
                vc=amount(stack['商家券承担']) if n>=coupon['门槛'] else 0
                burden=ac+vc if stack['允许叠加'] else max(ac,vc)
                outcomes.append((n-burden-amount(coupon['成本'])-amount(coupon['其他费用']),n))
        worst,n=min(outcomes)
        need(worst>=amount(checks['最低毛利']),f'样单 {n} 元，最低毛利 {money(worst)} 元，低于要求，停止报名')
        return f'固定成本假设下，最差样单 {n} 元，毛利 {money(worst)} 元。资格、出资、库存或期限变化时停止并重算。'
    a,b=c.daily(),c.daily(c.old)
    return f"同星期收入差额 {a['income']-b['income']:+.2f} 元。先查单量及客单贡献，再按餐段核对投放和顾客线索。对照店同降或异常早于调整时，不能归因于单店调整。下周同日复核。"
