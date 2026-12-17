"""Mirror the priority card in business-recap.js, using only local report data."""
import insights as ix


def load(root, today, stores):
    reports=ix.load(root/'outputs/business_recap/latest.json').get('reports')
    if not isinstance(reports,list):
        return []
    days=(ix.shift(today,-1),today)
    selected={}
    for report in reports:
        if not isinstance(report,dict) or report.get('day') not in days:
            continue
        day,period=report['day'],report.get('period')
        rows=report.get('stores')
        if period not in ('午间','晚间','全天') or not isinstance(rows,list):
            continue
        # The card uses down[0] in report order, not the first three movers.
        row=next((r for r in rows if isinstance(r,dict) and (ix.number(r.get('diff')) or 0)<0),None)
        if not row or row.get('store') not in stores or not isinstance(row.get('parts'),list):
            continue
        parts={p['platform']:ix.number(p.get('diff')) for p in row['parts']
               if isinstance(p,dict) and p.get('platform') in ix.PLATFORMS}
        diff=ix.number(row['diff'])
        if ix.total(parts.get(p) for p in ix.PLATFORMS)!=diff:
            continue
        s=row['store']
        key=(day,s)
        evidence=f"{period}较上周同期少 {abs(diff):g} 单（"+'、'.join(f'{p} {parts[p]:+g} 单' for p in ix.PLATFORMS)+'）'
        if key not in selected:
            selected[key]=dict(day=day,store=s,platform=min(parts,key=parts.get),code='recap',
                               title=f'经营复盘优先排查 · {day}',priority=2,evidence=evidence,
                               check='运营经理核查双平台订单下降原因，完整日报到齐后给出改善建议，次日复查')
        else:
            selected[key]['evidence']+='。'+evidence
    return list(selected.values())


def merge(board, rows, priorities):
    for a in priorities:
        s,p,d=a['store'],a['platform'],a['day']
        if d!=board['day'] or ix.closed(rows,s,d):
            continue
        if any(rows.get((s,p,day),{}).get(k) is None
               for day in (d,ix.shift(d,-7)) for k in ('orders','income')):
            continue
        existing=next((r for r in board['alerts'] if r['store']==s and r['platform']==p
                       and r['code'] in ('orders','conversion')),None)
        if existing:
            existing['evidence']='经营复盘优先排查：'+a['evidence']+'。'+existing['evidence']
            existing['recap']=True
        else:
            board['alerts'].append(dict(a,recap=True))
