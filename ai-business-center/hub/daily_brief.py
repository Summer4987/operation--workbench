"""Owner-only daily brief. Redacted review/chat excerpts stay strictly on owner-authenticated views."""
import hashlib
import json
import re
from promotion import DIRECT, STORES
from datetime import date, datetime, timedelta

# First 5 rules are high-priority food-safety / health / spoilage / undercooked issues.
URGENT_COUNT = 5
RULES = [
    ('异物|塑料|铁丝|玻璃|虫子|头发|钢丝|苍蝇|毛发', '疑似异物', '核对顾客图片、同批次原料与包装，跟进食安售后'),
    ('没熟|不熟|夹生|生肉|不像全熟|不是全熟|有生味|腥味|血水|寄生虫', '疑似未熟或生熟争议', '核实出餐记录、加热过程和顾客后续反馈'),
    ('吃.*拉肚子|吃.*肚子疼|吃坏|食物中毒|呕吐|腹泻', '顾客反映食用后不适', '核实同批次记录和顾客后续反馈'),
    ('发霉|变质|馊了|臭了|臭腥|发臭|有异味|酸了|坏了', '疑似变质或异味', '核查同批食材和储存记录'),
    ('食安售后|食安理赔', '食安售后', '优先核对原图与凭证，跟进食安售后处理结果'),
    ('不新鲜|熟过头|发黑|发软|一碰就碎|碎了|烂了|僵尸肉', '食材新鲜度或品质问题', '检查到货批次、切配和报损记录'),
    ('咬不动|太硬|嚼不动|很柴|太柴|偏柴|柴了', '口感偏硬或偏柴', '核对肉品批次、切法和加热时长'),
    ('餐具.*不配|没给餐具|没有餐具|少.*餐具|漏.*餐具', '餐具缺失', '核对餐具选项和打包记录'),
    ('少送|漏送|没给送|漏放|少了一|送错|漏发|少了份|温泉蛋呢|少了.*个|漏了', '漏送或错送', '核对装袋清单、补送或退款结果'),
    ('没找到外卖|没收到餐|没拿到|丢餐|外卖丢了|放错地方', '丢餐或未找到外卖', '核查骑手送达照片、放置位置和补救结果'),
    ('这么慢|没出餐|等了.*分钟|配送超时|送餐超时|出餐超时|送达超时|没送到|送这么早', '出餐或配送时效问题', '查出餐时间、骑手交接和配送节点'),
    ('怎么不是|描述不符|和图片不一样|图文不符|量.*小|分量少|份量少', '商品与预期不符或分量问题', '核对出品标准、克重和商品页说明'),
    ('凉透|冷了|凉了|冷掉|凉掉|是冷的|是凉的|纯冷|凉的|没热|没有打热|跟冻过|冷藏|不会凉吗', '餐品温度低', '核查加热流程及出餐到送达时长'),
    ('太咸|有点咸|齁咸|没味道|太淡|不好吃|难吃|太油|油腻', '口味问题', '检查腌制、调味用量及出品复核'),
    ('洒了|撒了|包装破|漏汤|打不开|垃圾包装|盖子', '包装破损或体验差', '检查封口、包材质量和配送交接'),
    ('投诉|差评|赔偿|退款|退单|售后', '售后争议', '查清顾客诉求与处理结果'),
]

FOODS = ('牛油果', '牛排', '牛肉', '牛五花', '鸡肉', '温泉蛋', '溏心蛋', '鸡蛋', '米饭', '虾', '三文鱼', '土豆泥', '小番茄', '菠菜', '酱料', '酱汁')
MEDIA_MARKERS = ('[附件消息]', '[特殊消息')
SYSTEM_CARD_PREFIXES = ('我要咨询以下订单', '我要开发票', '订单备注修改了', '用户已修改订单信息')
AUTO_BOILERPLATE = ('进群领专享优惠券', '诚意邀请您对本次订单做出评价', 'AI自动回复', '此消息由智能机器人发出')
GREETING_ONLY = re.compile(r'^[，,。！!~\s]*(?:您好|你好|亲|您好亲|你好亲|宝|在的|好的|好的亲|稍等一下亲?)[，,。！!~\s]*$')
PREORDER_TEMP_NOISE = re.compile(r'(?:冷|凉)了不好吃')


def redact(text, limit=0):
    s = str(text or '')
    s = re.sub(r'(?<!\d)1[3-9]\d{9}(?!\d)', '[手机号]', s)
    s = re.sub(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[邮箱]', s)
    s = re.sub(r'(?<!\d)\d{10,}(?!\d)', '[编号]', s)
    s = re.sub(r'(?<![A-Za-z0-9])[0-9A-HJ-NPQRTUWXY]{15,20}(?![A-Za-z0-9])', '[税号]', s)
    s = re.sub(r'\s+', ' ', s).strip()
    if limit and len(s) > limit:
        return s[:limit - 1].rstrip() + '…'
    return s


def is_media(text):
    s = (text or '').strip()
    return any(s.startswith(m) for m in MEDIA_MARKERS)


def is_system_card(text):
    s = (text or '').strip()
    if not s:
        return True
    if any(s.startswith(p) for p in SYSTEM_CARD_PREFIXES):
        return True
    if '税号' in s and '抬头' in s:
        return True
    return False


def extract_order_dish(msgs):
    for m in msgs:
        if m.get('role') != 'customer':
            continue
        lines = [line.strip() for line in (m.get('content') or '').splitlines() if line.strip()]
        if len(lines) >= 2 and lines[0].startswith('我要咨询以下订单'):
            cand = lines[1]
            if not re.match(r'^(?:共\d+件|订单编号|下单时间|已完成|骑手|配送)', cand):
                return redact(cand, 40)
    return ''


def strip_preorder_noise(text):
    s = (text or '').strip()
    if re.search(r'(?:我要热的|包装好一点|麻烦.*热|请.*热)', s):
        s = PREORDER_TEMP_NOISE.sub('', s)
    return s


def summarize_turns(lines, limit=320):
    out = []
    for raw in lines:
        s = redact(raw)
        if not s or (out and out[-1] == s):
            continue
        out.append(s)
    joined = ' / '.join(out)
    if len(joined) > limit:
        return joined[:limit - 1].rstrip(' /') + '…'
    return joined


def ref_id(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:10]


def classify(text):
    found = [(i, label, check) for i, (pat, label, check) in enumerate(RULES) if re.search(pat, text)]
    food = next((x for x in FOODS if x in text), '')
    if '塑料' in text and found and found[0][0] == 0:
        found[0] = (0, '顾客反映疑似有塑料', found[0][2])
    return dict(urgent=any(i < URGENT_COUNT for i, _, _ in found), food=food,
                topic='、'.join(x[1] for x in found[:3]),
                check=found[0][2] if found else '查看原评价和附图')


def reviews(data, day):
    info = data['review_summary']
    if info['used_date'] != day or info['status'] != 'ready':
        return {}
    rows = []
    seen = set()
    count = 0
    for store, item in info['stores'].items():
        if item['date'] != day:
            continue
        for platform, v in item['platforms'].items():
            if v['status'] != 'ready' or len(v['bad_reviews']) != v['negative_count']:
                continue
            count += 1
            for x in v['bad_reviews']:
                key = (platform, store, x['review_id'])
                if key in seen:
                    continue
                if not key[-1] or x['date'] != day or float(x['rating']) not in (1, 2, 3):
                    return {}
                seen.add(key)
                raw = x.get('content') or ''
                clean = redact(raw, 500)
                rows.append(dict(
                    store=store,
                    platform=platform.replace('饿了么', '淘宝闪购'),
                    stars=int(float(x['rating'])),
                    reply=x.get('replied') if isinstance(x.get('replied'), bool) else None,
                    blocked='已拦截评分' in str(x.get('appeal_status')),
                    content=clean,
                    ref=ref_id(*key),
                    **classify(clean),
                ))
    return dict(count=count, rows=rows, at=info['collected_at'][:16])


def complaints(data, day):
    if data['target_date'] != day:
        return {}
    rows = []
    count = 0
    seen = set()
    for s in data['scopes'].values():
        if s['date'] != day or s['status'] != 'ready' or not s['list_complete']:
            continue
        count += 1
        for a in s['sessions']:
            key = (s['store'], s['platform'], a['id'])
            if key in seen or a.get('group'):
                continue
            seen.add(key)
            msgs = [m for m in a['messages'] if m['on_target_date']]
            has_media = any(is_media(m.get('content')) for m in msgs)
            customer_clean = [
                m['content'] for m in msgs
                if m['role'] == 'customer' and not is_system_card(m.get('content')) and not is_media(m.get('content'))
            ]
            if not customer_clean:
                continue
            classify_text = '\n'.join(strip_preorder_noise(c) for c in customer_clean)
            issue = classify(classify_text)
            if not issue['topic']:
                continue
            first = next(
                (i for i, m in enumerate(msgs)
                 if m['role'] == 'customer'
                 and not is_system_card(m.get('content'))
                 and not is_media(m.get('content'))
                 and classify(strip_preorder_noise(m.get('content')))['topic']),
                len(msgs),
            )
            answers = [m for m in msgs[first + 1:] if m['role'] == 'merchant']
            all_merchant = [m for m in msgs if m['role'] == 'merchant']
            text = ' '.join(m.get('content', '') for m in (answers or all_merchant))
            state = next(
                (label for pat, label in [
                    ('已同意退单', '已同意退单'),
                    ('食安理赔|食无忧', '已提示申请理赔'),
                    ('申请.*退款|餐品的?钱退给|给你退一下', '已协商退款'),
                ] if re.search(pat, text)),
                None,
            )
            reply = state or ('有门店回复' if any(m.get('reply_type') == '门店回复' for m in answers) else '仅见自动回复' if answers else '未见后续回复')
            human_replies = [
                m['content'] for m in (answers or all_merchant)
                if m.get('reply_type') == '门店回复'
                and not is_media(m.get('content'))
                and not any(b in (m.get('content') or '') for b in AUTO_BOILERPLATE)
            ]
            substantive = [r for r in human_replies if not GREETING_ONLY.match(r) and '小店已打烊' not in r]
            merchant_summary = summarize_turns(substantive or human_replies, 260)
            dish = extract_order_dish(msgs)
            rows.append(dict(
                store=s['store'],
                platform=s['platform'],
                response=reply,
                customer=summarize_turns(customer_clean, 360),
                merchant=merchant_summary,
                dish=dish,
                hasMedia=has_media,
                ref=ref_id(*key),
                **issue,
            ))
    return dict(count=count, rows=sorted(rows, key=lambda x: not x['urgent']), at=data['generated_at'][:16])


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
