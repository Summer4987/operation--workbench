"""Readable task summaries. Keep the original delivery and version history intact."""
import re

SCOPE = '熊小小 AI 经营中枢'
# Reviewed pre-classification titles only. New tasks always carry an explicit flag.
LEGACY = {
    '经营报表覆盖和财务口径补齐':'已暂缓 · 财务系统建设',
    '第一期交付与验收':'搭建任务中心',
    '第二期 · 门店档案和经营决策':'记录各店情况和经营决定',
    '第三期 · 主动诊断和经验沉淀':'自动发现异常并记录处理办法',
    '第四期 · 经营驾驶舱和模型协作':'接入经营看板和多个 AI',
    '第五至八期 · 岗位协作与老板工作台':'把门店调查和待办放在一起',
    '内核持续进化与版本回退':'检查系统更新并保留旧版',
    '跨 AI 共享企业记忆和任务':'换个 AI 也能接着做',
    '日常对话沉淀经营记忆':'记住日常对话中的经营要求',
    '调查后主动汇报':'调查结束后自动发报告',
    '企微一句话管理中枢':'在企微里查任务、安排工作',
    '自动领取与深入调查':'自动调查门店异常',
    '双平台推广策略学习与回放验证':'回看美团和淘宝闪购的调价效果',
    '企微手机端新版私聊收发验证':'测试手机企微能否收到回复',
}
WORDS = {'待领取':'待安排','待接手':'等人接手','待修改':'需要修改','进行中':'正在处理',
         '待验收':'等你确认','已验收':'已完成','系统已完成':'系统已完成'}


def system(t):
    if t.get('kind')=='task' and t.get('scope')=='内核改进' and t.get('improvement'):
        return True
    return (t.get('kind')=='task' and t.get('scope')==SCOPE and not t.get('signal')
            and t.get('systemWork', t.get('title') in LEGACY) is True)


def deferred(t):
    return system(t) and t['title']=='经营报表覆盖和财务口径补齐'


def label(t):
    if t.get('signal') and t.get('feedback'):
        if t['status']=='待修改':
            return 'AI 补查排队中'
        if t['status']=='进行中' and t.get('holder')=='经营调查员':
            return 'AI 正在补查'
        if t['status']=='待验收':
            return '已补答，等你确认'
        if t['status']=='待接手':
            return '补查需跟进'
    if deferred(t):
        return '已暂缓'
    if system(t):
        return {'待验收':'等待系统验证','待领取':'尚未开始','已验收':'已完成'}.get(t['status'],WORDS.get(t['status'],t['status']))
    return WORDS.get(t['status'],t['status'])


def name(t):
    if t.get('improvement'):
        return t['title'].removesuffix(' '+t['improvement'][:5])
    if system(t):
        return LEGACY.get(t['title'],t['title'])
    return {'经营报表覆盖和财务口径补齐':'核对各店报表，补齐算净利润需要的成本',
            '美团 · 核查下单环节和单量差异':'美团 · 查下单页变化和两张报表的订单差异',
            '美团 · 单日订单和下单率同时下降':'美团 · 订单少了，下单率也降了'}.get(t['title'],t['title'])


def _parse_proof_channels(detail):
    blocks={}
    cur=None
    for line in detail.splitlines():
        m=re.match(r'^(美团|淘宝闪购)　\d{4}-\d\d-\d\d 与 \d{4}-\d\d-\d\d',line)
        if m:
            cur=m[1]
            blocks[cur]=[]
        elif cur and not line.startswith(('Codex ','Antigravity ')):
            blocks[cur].append(line)
    out={}
    for p,lines in blocks.items():
        text='\n'.join(lines)
        info={}
        m=re.search(r'订单变化 ([+-]?\d+(?:\.\d+)?) 单，收入变化 ([+-]?[\d,.]+) 元',text)
        if m:
            info['orders']=float(m[1])
            info['income']=float(m[2].replace(',',''))
        m=re.search(r'单均收入变化 ([+-]?[\d,.]+) 元',text)
        if m:
            info['unit']=float(m[1].replace(',',''))
        m=re.search(r'新客下单率 ([\d.]+% → [\d.]+%)（([^）]+)）',text)
        if m:
            info['new_rate']=(m[1],m[2])
        m=re.search(r'老客下单率 ([\d.]+% → [\d.]+%)（([^）]+)）',text)
        if m:
            info['old_rate']=(m[1],m[2])
        m=re.search(r'新客约 (\d+ → \d+ 人)，老客约 (\d+ → \d+ 人)',text)
        if m:
            info['new_visits'],info['old_visits']=m[1],m[2]
        m=re.search(r'推广进店 (\d+ → \d+)，平均每次推广进店花费 ([\d.]+ → [\d.]+ 元)',text)
        if m:
            info['promo_visits'],info['promo_cost']=m[1],m[2]
        m=re.search(r'每次推广进店贵了 (\d+%)',text)
        if m:
            info['promo_up']=m[1]
        m=re.search(r'在(标有门店新客|未标新客|全店该平台)的订单记录里，「([^」]+)」从 (\d+) ([笔份])变为 (\d+) [笔份]',text)
        if m:
            info['dish']=dict(sample=m[1],name=m[2],before=m[3],unit=m[4],after=m[5])
        m=re.search(r'其中 17 点以后从 (\d+) 笔降至 (\d+) 笔',text)
        if m:
            info['dinner']=(m[1],m[2])
        m=re.search(r'未标新客全部有效订单，17 点后 (\d+) → (\d+) 笔',text)
        if m and 'dinner' not in info and int(m[2])<int(m[1]):
            info['evening_all']=(m[1],m[2])
        m=re.search(r'(美团|淘宝闪购)同款全店销量反向变化（([+-]\d+) 份）',text)
        if m:
            info['other_dish']=(m[1],m[2])
        out[p]=info
    return out


def _structured_brief(front,detail):
    if any(k in front for k in (
            '核心回答：','数据拆解：','可行方案：',
            '大盘情况：','问题判断：','病灶在哪：','明确行动建议：',
            '推广排查结论：','分餐段执行：','推广效率对比：',
            '活动核查结论：','活动配置与变化：',
            '趋势结论：','逐日明细：','客单排查：','差评核查：','菜品与时段：')):
        return front
    blocks=[p.strip() for p in front.split('\n\n') if p.strip()]
    if len(blocks)<2:
        return front
    channels=_parse_proof_channels(detail)
    if not channels:
        if len(blocks)==2:
            return f'问题判断：{blocks[0]}\n\n明确行动建议：{blocks[1]}'
        return front
    header=blocks[0] if '对比' in blocks[0] else ''
    paras=blocks[1:] if header else blocks
    focus=next((p for p in ('美团','淘宝闪购') if any('优先查'+p in x for x in paras)),next(iter(channels)))
    other=next((p for p in ('美团','淘宝闪购') if p!=focus and p in channels),None)
    fc=channels.get(focus,{})
    oc=channels.get(other,{}) if other else {}
    out=[]

    # 1. 大盘情况
    macro=[]
    for x in paras:
        m=re.search(r'(美团|淘宝闪购)连续三天低于上周同期。(?:三天少的 (\d+) 单里，前两天占 (\d+) 单，([^。]+))?',x)
        if m:
            if m[2]:
                macro.append(f'{m[1]}连续三天少单（三天共少 {m[2]} 单，前两天占 {m[3]} 单，{m[4]}）')
            else:
                macro.append(f'{m[1]}连续三天低于上周同期')
    if 'orders' in fc and 'income' in fc:
        vol,rev,uc=fc['orders'],fc['income'],fc.get('unit')
        if vol<0<rev:
            extra=f'，靠客单涨了 {uc:.2f} 元，收入反涨 {rev:+,.2f} 元' if uc and uc>0 else f'，收入反涨 {rev:+,.2f} 元'
            macro.append(f'{focus}少了 {abs(vol):g} 单{extra}')
        elif vol>0>rev:
            extra=f'（每单收入 {uc:+.2f} 元）' if uc and uc<0 else ''
            macro.append(f'{focus}多卖了 {vol:g} 单却少收了 {abs(rev):.2f} 元{extra}，客单下降抵消了单量增长')
        else:
            macro.append(f'{focus}订单 {vol:+g} 单，收入 {rev:+,.2f} 元')
    if oc and 'orders' in oc and 'income' in oc:
        macro.append(f'{other}订单 {oc["orders"]:+g} 单（收入 {oc["income"]:+,.2f} 元）')
        if 'orders' in fc:
            net=fc['orders']+oc['orders']
            net_rev=fc['income']+oc['income']
            if net>0:
                macro.append(f'全店合计反倒多 {net:g} 单（收入 {net_rev:+,.2f} 元），大盘没崩')
            elif net==0:
                macro.append(f'两平台刚好抵消，全店单量持平（收入 {net_rev:+,.2f} 元）')
            else:
                macro.append(f'全店合计少 {abs(net):g} 单（收入 {net_rev:+,.2f} 元）')
    if macro:
        out.append('大盘情况：'+'；'.join(macro)+'。')

    # 2. 病灶在哪
    cause_para=next((x for x in paras if '下单率' in x),None)
    if cause_para:
        rates=[]
        if 'new_rate' in fc:
            rates.append(f'新客 {fc["new_rate"][0]}')
        if 'old_rate' in fc:
            rates.append(f'老客 {fc["old_rate"][0]}')
        rate_str=('（'+'，'.join(rates)+'）') if rates else ''
        if '受老客下单率影响' in cause_para or '受新客下单率影响' in cause_para:
            who='老客' if '受老客' in cause_para else '新客'
            vis=fc.get('old_visits' if who=='老客' else 'new_visits')
            share=re.search(r'约占总降幅的 \d+%',cause_para)
            share_s=f'（{share[0]}）' if share else ''
            line=f'{focus}整体下单率下降主要受{who}影响{share_s}：'+'，'.join(rates)+'。'
            if '进店的人更多了' in cause_para and vis:
                line+=f'{who}进店人数反而多了（{vis}）——说明不是没流量，是进店后没下单。'
            elif '进店的人更多了' in cause_para:
                line+=f'{who}进店人数反而多了——说明不是没流量，是进店后没下单。'
            out.append('病灶在哪：'+line)
        elif fc.get('orders',0)>0 and fc.get('income',0)<0 and rates:
            out.append(f'病灶在哪：{focus}转化并未走弱{rate_str}，问题出在客单变低或优惠扣减过多，不是进店转化问题。')
        else:
            out.append('病灶在哪：'+cause_para+(rate_str if rate_str and rate_str not in cause_para else ''))

    # 3. 锁定到具体菜和时段
    dish_para=next((x for x in paras if '「' in x and ('主餐' in x or '订单看' in x)),None)
    if dish_para and 'dish' in fc:
        d=fc['dish']
        who={'标有门店新客':'新客订单','未标新客':'老客（未标新客）订单','全店该平台':'该平台订单'}[d['sample']]
        time_s=''
        if 'dinner' in fc:
            time_s=f'，其中 17 点后晚餐 {fc["dinner"][0]} → {fc["dinner"][1]} 笔'
        elif 'evening_all' in fc:
            time_s=f'，17 点后老客总单 {fc["evening_all"][0]} → {fc["evening_all"][1]} 笔'
        elif '17 点以后' in dish_para:
            time_s='，掉单集中在 17 点后晚餐'
        other_s=''
        if 'other_dish' in fc:
            op,od=fc['other_dish']
            other_s=f'但{op}同款反而多卖了 {od.lstrip("+")} 份——说明菜本身没问题，问题出在{focus}这一侧。'
        elif '先查' in dish_para:
            other_s=dish_para.split('。',1)[-1].strip()
        out.append(f'锁定到具体菜和时段：{who}里降得最多的主餐是「{d["name"]}」（{d["before"]} → {d["after"]} {d["unit"]}{time_s}）。{other_s}')
    elif dish_para:
        out.append('锁定到具体菜和时段：'+dish_para)

    # 4. 明确行动建议
    act_para=next((x for x in reversed(paras) if '优先查' in x or '核对' in x),None)
    if act_para:
        promo_s=''
        if '暂不建议靠加投补单' in act_para and 'promo_visits' in fc:
            up=f'，单次贵了 {fc["promo_up"]}' if fc.get('promo_up') else ''
            promo_s=f'先别加推广出价（推广进店反而 {fc["promo_visits"]}{up}）；'
            act_clean=act_para.replace('推广进店没少，暂不建议靠加投补单。','').strip()
        else:
            act_clean=act_para
        out.append('明确行动建议：'+promo_s+act_clean)

    if not out:
        return front
    return (header+'\n\n' if header else '')+'\n\n'.join(out)


def summary(t):
    if system(t):
        if t.get('verification'):
            return t['verification']
        if t['title']=='企微手机端新版私聊收发验证' and t['status']=='待领取':
            return '服务端已通过测试。还需用手机给熊小小工作助手发「接通情况」，看能否收到回复。'
        return ''
    if t['status']=='待领取':
        goal=t.get('goal','')
        coverage=re.fullmatch(r'(\d+月\d+日)毛利覆盖(\d+)/(\d+)，(\d+)项单量不同，(\d+)项仅收入不同。核实门店覆盖、统计时间和金额口径。补充按平台的商品明细及租金、人工、水电、损耗等实际成本后再核算净利。不得自动修改财务数据。',goal)
        if coverage:
            day,have,total,orders,income=coverage.groups()
            return (f'{day}应有 {total} 份毛利数据，收到 {have} 份。{orders} 份订单数对不上，另有 {income} 份收入对不上。'
                    '先核对门店、统计时间和金额，再补齐各平台商品明细、租金、人工、水电和损耗，最后算净利润。只查账，不改账。')
        mismatch=re.fullmatch(r'关联 T[0-9A-F]+。核对(.+?)美团可售库存、起送门槛、活动叠加与结算页变动。核对日报(\d+)单与毛利表(\d+)单的统计范围、退款、预订单和时点。只读补证，不自动操作平台。',goal)
        if mismatch:
            return (f'日报有 {mismatch[2]} 单，毛利表有 {mismatch[3]} 单。先查退款、预订单和统计时间，'
                    f'再对比 {mismatch[1]}的库存、起送价、优惠和结算页。只查看，不改店铺设置。')
    if not t.get('signal') or t['status'] not in ('待验收','已验收'):
        return ''
    body=t.get('delivery','')
    if '\n\n【分岗核查依据】\n' in body:
        front,detail=body.split('\n\n【分岗核查依据】\n',1)
        return _structured_brief(front,detail)
    if t.get('feedback'):
        return ''
    date=re.search(r'｜(\d{4}-\d\d-\d\d) 对比 (\d{4}-\d\d-\d\d)',body)
    if not date:
        return ''
    def direction(k):
        row=re.search(r'^'+k+r' ([-\d,.]+)%? → ([-\d,.]+)%?$',body,re.M)
        if row:
            try:
                return float(row[2].replace(',',''))-float(row[1].replace(',',''))
            except ValueError:
                return None
    orders,income,rate=map(direction,('订单','收入','下单率'))
    if None in (orders,income):
        return ''
    if orders>0 and income<=0:
        return '新增订单没带来收入增长。先拆开单点和套餐，看顾客实付与商家收入的差距，再评估优惠。'
    if orders<0 and income>=0:
        return '客单提高抵消了订单减少。先复查流失发生在哪个客群，避免用全面降价换单。'
    if orders<0 and rate is not None and rate<0:
        return '订单和进店后的成交率一起下降。先按新老客复查可售、券后价和起送条件，再评估是否加投。'
    if orders<0:
        return '订单和收入一起下滑。对比同平台其他门店，先定位曝光、进店或下单哪个环节流失。'
    if orders>0:
        return '订单和收入一起增长。对照订单毛利和推广费，验证增量能否持续。'
    return '订单持平。核对客单与毛利变化，判断商品组合是否值得保留。'


def plain(text):
    for old,new in [
        ('实时快照 · ','已收到 '),('店平台组合，已覆盖小计','份门店数据（按平台分别统计），合计'),
        ('核对库存、起送和活动门槛','查库存、起送价和优惠条件'),
        ('对照同餐消耗与进店，不自动追加预算','比较同一餐段的推广费和进店人数，不加预算'),
        ('仍需排查，优先复核原单','问题还在，先看上次的调查'),
        ('先核对下单页库存、起送门槛和活动叠加','先查有没有缺货、起送价是否变化、优惠能否一起用'),
        ('报表对齐前保留各自口径','两张报表的数据先分开看'),
        ('确认原因后仅试一项改动，以订单和订单毛利复查，未确认前维持现状','查明原因后一次只改一项，再看订单和毛利有没有改善'),
        ('条诊断提示','项异常提醒'),('差异需核对统计范围，不等于漏单','先核对两张表的统计范围，再判断有没有漏单'),
        ('复盘覆盖','已检查'),('个岗位待补证','个岗位还要补充资料')]:
        text=text.replace(old,new)
    return text


def clock_body(body):
    # Old summaries mixed maintenance and business. Keep the source in the archive.
    body=re.sub(r'待验收 \d+ 项，超时 \d+ 项，跟踪节点待查 \d+ 项。','',body)
    return plain(body.strip()) or '已检查任务进度，最新数量见今日待办。'


def present(t):
    if t['kind']!='task':
        return t
    return dict(t,systemWork=system(t),displayTitle=name(t),displayStatus=label(t))
