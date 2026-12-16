"""Read-only role assignments for recurring signals. No platform writes or owner approvals."""
import hashlib
import json
from datetime import datetime

import center
import daily_brief
import hub
import intraday
import intraday_funnel
import promotion
import store_advisor


def read(root,stamp,closed_platforms=None):
    at=datetime.fromisoformat(stamp)
    brief=daily_brief.read(root,stamp[:10])
    brief['promotion']=promotion.read(root.parent.parent,at)
    brief['recap']=promotion.recap(root,root.parent.parent,at)
    folder=root/'outputs/realtime_order_income'
    brief['changes']=[intraday.scan(folder,at,brief['promotion'],direct,closed_platforms=closed_platforms) for direct in (False,True)]
    closed={s for g in brief['changes'] for s in g.get('closedStores',[])}
    for r in brief['promotion'].values():
        if not r or not closed:
            continue
        for x in r['rows']:
            if x['name'] in closed:
                x.update(label='暂停营业',gap=None)
        active=[x for x in r['rows'] if x.get('gap') is not None]
        r.update(count=len(active),spend=sum(x['spend'] for x in active) if active else None,
                 plan=sum(x['plan'] for x in active) if active else None)
    return brief


def sources(b,*,display=False):
    for g in b['changes']:
        if g.get('reviewOnly') and not display:
            continue
        for a in g['alerts']:
            if a['risk']:
                yield (b['today'],'当日波动',a['name'],'双平台','运营经理'),a
    for k in ('direct','franchise','chat'):
        for a in b[k].get('rows',[]):
            yield (b['day'],'客诉' if k=='chat' else '中差评',a['store'],a['platform'],
                   '运营经理、产品经理' if a['urgent'] or a['food'] else '运营经理'),a
    recap=b['recap']
    reports=recap['reports'] if recap else b['promotion']
    for p,r in reports.items():
        for a in r.get('rows',[]):
            if a.get('gap') is None or (abs(a['gap'])<500 and a['label'] in ('正常','接近计划')):
                continue
            meal=recap['meal'] if recap else ('lunch' if r['at']<'16:00' else 'dinner')
            yield ((recap or {}).get('day',b['today']),('午餐' if meal=='lunch' else '晚餐')+'推广',
                   a['name'],p,'推广经理'),a


def identify(key,a):
    # One active ticket per store, channel and issue. A changed reading replaces its conclusion.
    identity=key+(a.get('ref') or a.get('food',''),a.get('topic',''))
    key_id=hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()[:16]
    facts={k:v for k,v in a.items() if k not in (
        'at','assignment','response','reply','blocked','stars',
        'content','customer','merchant','dish','hasMedia','ref',
    )}
    token=hashlib.sha256(json.dumps(facts,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key_id,token


def solve(key,a):
    day,kind,store,p,role=key
    if kind=='当日波动':
        checks=a.get('checks',[])
        if any('未标新客且' in x for x in checks):
            return a['reason']+' '.join(x for x in checks if '有效订单' in x or '未标新客且' in x), '优先对照其他主餐的复购入口和优惠，暂不据此调整全店价格。下一轮继续核对各平台缺口。'
        if checks:
            return a['reason']+checks[0], '下一轮对比同平台新增订单，分辨缺口持续扩大还是已回升。'
        verify='下一轮核对该平台能否恢复接单。' if a['zero'] else '下一轮复查订单和收入缺口是否收窄。'
        return a['reason'],a['action']+verify
    if kind in ('客诉','中差评'):
        has_text=bool(a.get('content') or a.get('customer'))
        fallback='低分评价（请看原评价内容）' if has_text else '低分评价无文字（仅打分或附图）'
        finding=(a['food']+' · ' if a['food'] else '')+(a['topic'] or fallback)
        if a['urgent']:
            follow='优先留存凭证并核对同批次记录，跟进顾客处理结果。'
        elif '延误' in finding or '时效' in finding:
            follow='分清出餐和配送用时，按超时环节调整高峰交接。'
        elif '漏送' in finding or '餐具' in finding:
            follow='在封袋前逐项复点，下一班复核同类反馈。'
        elif '新鲜度' in finding or '品质' in finding:
            follow='对照同批次门店，复查切配时间和报损记录。'
        elif '丢餐' in finding:
            follow='核实骑手送达照片与放餐位置，确认补救进展。'
        else:
            follow='核实顾客诉求和处理结果，次日回查是否再发生。'
        if not a['topic'] and has_text:
            return finding,'对照上方原评价核实出品或配送环节，确认回复与处理结果，次日回查是否再发生。'
        return finding,a['check']+'。'+follow
    label=a['label']
    if label in ('缺盘中记录','盘中记录提前结束'):
        return a.get('phase') or '当餐没有有效盘中调价记录。','先查手动推广计划是否在运行、是否暂停或受限，再核对读数。不能据此判断出价偏低。'
    if label=='余额耗尽':
        return '当餐余额耗尽，不能用停花判断出价效果。','核对耗尽时间和余额恢复情况，下餐开场前再检查。'
    if '封顶' in label:
        if a['gap']<0:
            return '已到出价上限，消耗仍落后于预算。','优先查可投时长与曝光机会，避免继续追价。'
        return f"盘中曾触顶加价，后段补量偏快导致最终超预算 ¥{a['gap']/100:.2f}。",'下餐缩小后段加价步长，避免追量过度。'
    if '不增' in label:
        return '连续多轮消耗没有增加。','核对计划状态、余额和数据更新时间，恢复后再评估出价。'
    if '反向' in label:
        return '餐内多次反向调价导致节奏抖动。','回看调价后新增消耗，评估是否延长观察间隔。'
    if '缺口扩大' in label:
        return '加价后消耗差距仍在扩大。','先查有效投放时长和加价后的流量，下一餐对照同段消耗。'
    if a.get('phase'):
        return a['phase'],('回查偏慢开始时的出价和投放状态，下餐在同一时点复查。' if a['gap']<0 else '核对是否过早消耗，下一餐在相同时段复查余量。')
    edits_txt=f"（餐内调价 {a['edits']} 次）" if a.get('edits') else ''
    bid_txt=f"（当前出价 ¥{a['bid']/100:.2f}）" if a.get('bid') else ''
    if a['gap']<0:
        return f"实际消耗低于预算 ¥{abs(a['gap'])/100:.2f}{bid_txt}{edits_txt}，可能开场出价偏保守或时段流量偏弱。",'核对开场与当前时段出价、可投覆盖范围，必要时微调开场价。'
    return f"实际消耗超出预算 ¥{a['gap']/100:.2f}{bid_txt}{edits_txt}，前半段节奏偏快或点击成本偏高。",'核对是否过早烧完预算，下餐前半段放缓节奏、保留高峰余量。'


def _enrich_promo_reasons(brief):
    """Ensure every over-budget or under-budget store has an immediate AI promo reason & plan."""
    recap=brief.get('recap')
    for container,meal_tag in ((recap.get('reports') if recap else None, (recap or {}).get('meal','lunch')),
                               (brief.get('promotion'), 'live')):
        if not isinstance(container,dict):
            continue
        for plat,rep in container.items():
            if not isinstance(rep,dict):
                continue
            for row in rep.get('rows') or []:
                gap=row.get('gap')
                if gap is None:
                    continue
                if abs(gap)<500 and row.get('label') in ('正常','接近计划'):
                    continue
                if row.get('assignment'):
                    row['aiReason']=row['assignment'].get('finding','')
                    row['aiPlan']=row['assignment'].get('plan','')
                else:
                    finding,plan=solve((brief.get('today',''),'推广',row.get('name',''),plat,'推广经理'),row)
                    row['aiReason']=finding
                    row['aiPlan']=plan


def _enrich_ops_feedback(brief,board,root=None):
    """Attach concise Ops Manager baseline + on-demand live funnel feedback to intraday declining stores."""
    profiles={p['store']:p for p in (board.get('profiles') or [])}
    series=board.get('storeSeries') or {}
    promo=brief.get('promotion') or {}
    today=brief.get('today','')
    for g in brief.get('changes') or []:
        comp_rows=(g.get('comparisons') or [{}])[0].get('rows') if g.get('comparisons') else g.get('rows')
        for a in g.get('alerts') or []:
            if not a.get('risk'):
                continue
            name=a.get('name','')
            # Guess primary declining platform
            reason=a.get('reason','')
            plat=a.get('independentPlatform') or ('美团' if '美团' in reason and '淘宝闪购' not in reason else '淘宝闪购' if '淘宝闪购' in reason and '美团' not in reason else '美团')
            clues=[]
            prof=profiles.get(name)
            ch=next((c for c in (prof or {}).get('channels',[]) if c.get('name')==plat),None)
            # 0. On-demand live funnel capture (only collected for sharply declining stores)
            live_item=intraday_funnel.get_item(root,today,name,plat) if (root and today) else None
            live_clue=intraday_funnel.format_live_clue(live_item,ch) if live_item else None
            if live_clue:
                clues.append(live_clue)
            # 1. Promo spend check
            prow=next((r for r in (promo.get(plat) or {}).get('rows',[]) if r.get('name')==name),None)
            if prow:
                if prow.get('label') in ('已暂停','暂停巡检'):
                    clues.append(f'{plat}推广当前{prow["label"]}')
                elif prow.get('gap') is not None and prow['gap']<=-500:
                    clues.append(f'{plat}实时推广消耗落后预算 ¥{abs(prow["gap"])/100:.0f}（曝光可能偏弱）')
                elif prow.get('gap') is not None and prow['gap']>=500:
                    clues.append(f'{plat}推广消耗超预算 ¥{prow["gap"]/100:.0f} 但单量反降（优先查转化）')
                elif prow.get('gap') is not None:
                    clues.append(f'{plat}推广消耗正常跟进')
            # 2. Yesterday funnel baseline (impressions / visit / order conversion)
            if ch and not live_clue:
                day_m,wk_m=ch.get('day') or {},ch.get('week') or {}
                imp0,imp1=wk_m.get('impressions'),day_m.get('impressions')
                vc0,vc1=wk_m.get('visit_conversion'),day_m.get('visit_conversion')
                oc0,oc1=wk_m.get('order_conversion'),day_m.get('order_conversion')
                weak=[]
                if imp0 and imp1 and imp1<imp0*0.9:
                    weak.append(f'曝光偏弱({(imp1/imp0-1)*100:+.0f}%)')
                if vc0 and vc1 and vc1<vc0-0.01:
                    weak.append(f'进店率偏低({vc1*100:.1f}%)')
                if oc0 and oc1 and oc1<oc0-0.015:
                    weak.append(f'下单率偏低({oc1*100:.1f}%)')
                if weak:
                    clues.append('参考昨日漏斗：'+'、'.join(weak))
                elif oc1 is not None and vc1 is not None:
                    clues.append(f'昨日基线：进店率 {vc1*100:.1f}%、下单率 {oc1*100:.1f}%')
            # 3. Activity change clue
            act_diffs=(((series.get(name) or {}).get(plat) or {}).get('activity') or {}).get('diffs') or []
            if act_diffs:
                clues.append('近期活动变动：'+act_diffs[0].get('activity',''))
            eligible=intraday_funnel.qualifies_for_probe(a,comp_rows)
            if live_item and live_item.get('status')=='ok':
                note='已针对该异常跌量门店完成按需盘中实测（正常门店不触发盘中采集）。'
            elif live_item and live_item.get('status') in ('auth_blocked','busy','no_funnel_fields','unavailable'):
                note=live_item.get('note') or '本次按需采集未返回盘中漏斗字段，已保留昨日基线。'
            elif eligible:
                note='已达大幅跌量线，支持针对这家店按需采集盘中实时曝光与转化率（正常门店不采集）。'
            else:
                note='未达大幅跌量线，按规则不采集盘中页面，以上结合实时消耗与昨日漏斗基线判断。'
            a['opsFeedback']={
                'platform':plat,
                'clues':clues,
                'note':note,
                'probeEligible':eligible,
                'liveStatus':(live_item or {}).get('status',''),
            }


def process(db,root,stamp):
    closed_platforms=store_advisor.detect_closed_platforms(hub.latest(db),stamp[:10])
    brief=read(root,stamp,closed_platforms=closed_platforms) if closed_platforms else read(root,stamp)
    records=center.read(db,'role-orders',{})
    changed=False
    for key,a in sources(brief):
        ident,token=identify(key,a)
        old=records.get(ident,{})
        if old.get('token')==token:
            continue
        day,kind,store,platform,role=key
        finding,plan=solve(key,a)
        records[ident]=dict(id=ident,token=token,day=day,kind=kind,store=store,platform=platform,
                            role=role,at=stamp,checks=a.get('checks',[]),rev=old.get('rev',0)+1,finding=finding,plan=plan)
        changed=True
    if changed:
        with db:
            center.write(db,'role-orders',records)
    # On-demand intraday funnel probe: strictly only for sharply declining stores, max 1 per tick.
    try:
        intraday_funnel.auto_trigger_for_brief(root,brief,stamp)
    except Exception:
        pass


def view(db,root,stamp):
    closed_platforms=store_advisor.detect_closed_platforms(hub.latest(db),stamp[:10])
    b=read(root,stamp,closed_platforms=closed_platforms) if closed_platforms else read(root,stamp)
    records=center.read(db,'role-orders',{})
    active={}
    for key,a in sources(b,display=True):
        ident,token=identify(key,a)
        work=records.get(ident,{})
        if token==work.get('token'):
            active[ident]=work
            a['assignment']=work
    _enrich_promo_reasons(b)
    board=center.read(db,'board',{})
    _enrich_ops_feedback(b,board,root)
    b['assignments']=list(active.values())
    return b
