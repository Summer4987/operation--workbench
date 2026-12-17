"""Independent read-only promotion watchdog. Use only local receipts, never submit bids."""
import fcntl
import json
if __package__:
    from . import operating_scope as scope
else:
    import operating_scope as scope
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path.home() / 'Library/Application Support'
ROOT = BASE / 'xiong-operation/production'
FILES = {'美团': ('xiong-dianjin-fleet-test','fleet-public-status.json','id'),
         '淘宝闪购': ('xiong-eleme-fleet','eleme-fleet-status.json','shopId')}


def load(path):
    try:
        row=json.loads(path.read_text())
        return row if isinstance(row,dict) else {}
    except (ValueError,OSError):
        return {}


def verified_lunch_recovery(row, state, snap, identity, start, at):
    """A verified intraday adjustment can resolve risk, never replace an opening receipt."""
    label = snap.get('bidScope')
    captured = snap.get('capturedAt')
    bid = snap.get('bid')
    result = state.get('fleetResult') or {}
    if not (
        row.get('bound') is True and row.get('storeName') == snap.get('storeName') and snap.get('storeName')
        and row.get('status') == row.get('promotionStatus') == snap.get('status') == 'running'
        and row.get('pending') == 0 and not row.get('openingPending')
        and row.get('state') not in ('error', 'blocked', 'reconcile')
        and state.get('state') not in ('error', 'blocked', 'reconcile')
        and result.get('ok') is True and not result.get('cancelled') and not row.get('cancelled')
        and row.get('resultAt') == result.get('at')
        and isinstance(label, str) and '午餐时段' in label
        and all(snap.get(k) for k in ('accountId', 'storeId', 'planId'))
        and (state.get('grant') or {}).get('identity') == identity
        and type(bid) is int and bid > 0 and row.get('bid') == bid
        and type(captured) is int and row.get('snapshotAt') == captured
        and type(snap.get('dataUpdatedAt')) is int and start <= snap['dataUpdatedAt'] <= at
        and at - snap['dataUpdatedAt'] <= 900000
        and start <= captured <= at and at - captured <= 900000
        and type(result.get('at')) is int and captured <= result['at'] <= at
    ):
        return False
    ledger = (state.get('ledgers') or {}).get(identity + '|' + label) or {}
    adjusted = ledger.get('lastAdjustmentAt')
    if ledger.get('pending') or type(adjusted) is not int or not start <= adjusted <= result['at']:
        return False
    # The ledger is stamped immediately before the verified event. A later
    # submission without a matching readback must never reuse an older event.
    event = next((x for x in reversed(state.get('logs') or [])
                  if isinstance(x, dict) and x.get('type') == 'verified'), {})
    return (event.get('opening') is False and not event.get('simulation')
            and event.get('scope') == label and event.get('after') == bid
            and type(event.get('at')) is int and adjusted <= event['at'] <= result['at']
            and event['at'] - adjusted <= 5000)


def inspect(base,platform,now):
    directory,file,field=FILES[platform]
    folder=base/directory
    day=str(now.date())
    at=int(now.timestamp()*1000)
    doc=load(folder/file)
    rows=doc.get('stores')
    result=dict(active=0,paused=0,confirmed=0,resumed=[],missing=[],failed=[],problem='')
    ids=[str(s.get(field,'')) for s in rows if isinstance(s,dict)] if isinstance(rows,list) else []
    if (doc.get('day')!=day or type(doc.get('generatedAt'))!=int or
        not -5000<=at-doc['generatedAt']<=420000 or doc.get('error') or
        len(ids)!=16 or len(set(ids))!=16 or not all(i.isalnum() for i in ids) or
        (platform=='淘宝闪购' and doc.get('mode')!='live') or
        (platform=='美团' and (not doc.get('on') or doc.get('readOnly')))):
        result['problem']='调价中断或全国十六店数据未核实'
        return result
    for row in rows:
        if scope.paused('mt' if platform=='美团' else 'el',row):
            result['paused']+=1
            continue
        result['active']+=1
        name=str(row.get('name','未命名'))[:28]
        if (row.get('state') in ('reconcile','error','blocked') or row.get('status') in ('error','pending','offline')
            or row.get('pending')) and not (not row.get('pending') and row.get('state')!='reconcile' and (row.get('cancelled') or '已取消本轮（调价目标）' in str(row.get('message','')))):
            result['failed'].append(name)
        minute = now.hour * 60 + now.minute
        if 600 <= minute < 795:
            meal = 'lunch'
            win_start = int(now.replace(hour=10, minute=0, second=0, microsecond=0).timestamp() * 1000)
        elif minute >= 990:
            meal = 'dinner'
            win_start = int(now.replace(hour=16, minute=30, second=0, microsecond=0).timestamp() * 1000)
        else:
            continue
        state=load(folder/('state-'+str(row[field])+'.json'))
        snap=state.get('lastSnapshot') or {}
        key='|'.join(str(snap.get(k,'')) for k in ('accountId','storeId','planId'))+'|'+day+'|'+meal
        receipt=(state.get('openingBids') or {}).get(key) or {}
        if (platform == '美团' and meal == 'lunch' and snap.get('day') == day
            and key not in (state.get('openingBids') or {})
            and verified_lunch_recovery(row, state, snap, key.rsplit('|', 1)[0],
                                        win_start + 30 * 60000, at)):
            result['resumed'].append(name)
            continue
        resumed=state.get('resumedDinner') or {}
        if (meal=='dinner' and platform=='淘宝闪购' and resumed.get('key')==key and snap.get('day')==day
            and str(snap.get('storeId'))==str(row[field]) and snap.get('status')=='running'
            and type(resumed.get('at'))==int and int(now.replace(hour=17,minute=5,second=0,microsecond=0).timestamp()*1000)<=resumed['at']<=at
            and not row.get('pending') and not row.get('openingPending') and not receipt):
            result['resumed'].append(name)
            continue
        if (snap.get('day')==day and type(receipt.get('bid'))==int and receipt.get('target')==receipt['bid']
            and type(receipt.get('at'))==int and win_start<=receipt['at']<=at
            and not row.get('pending') and not row.get('openingPending')):
            result['confirmed']+=1
        else:
            result['missing'].append(name)
    if platform=='淘宝闪购':
        result['engineWarning']=any(k.startswith(day+'|dinner|pending') for k in load(folder/'notified.json'))
    return result


def _dinner_budget_summary(root, day):
    """Read today's dinner budget submission receipt (read-only)."""
    if not root:
        return "", True
    root = Path(root)
    doc = load(root / "outputs/promo_budget_result/latest_晚餐.json")
    if not (doc.get("period") == "晚餐" and str(doc.get("generated_at", "")).startswith(day)):
        alt = load(root / "outputs/promo_budget_result/latest.json")
        if alt.get("period") == "晚餐" and str(alt.get("generated_at", "")).startswith(day):
            doc = alt
        else:
            return "晚餐推广预算状态待核对，请查看正式看板。", False
    platforms = doc.get("platforms") or {}
    parts = []
    all_ok = True
    for key, label in (("meituan", "美团"), ("eleme", "淘宝闪购")):
        info = platforms.get(key) or {}
        total = int(info.get("total") or 0)
        succ = int(info.get("success_count") or 0)
        failed = int(info.get("failed_count") or 0)
        skipped = int(info.get("skipped_count") or 0)
        if total <= 0 or failed > 0 or succ + failed != total:
            all_ok = False
            failed_names = info.get("failed_stores") or []
            tail = f"（失败：{'、'.join(failed_names[:4])}）" if failed_names else ""
            parts.append(f"{label} {succ}/{total} 失败{failed}{tail}")
        elif skipped > 0:
            all_ok = False
            parts.append(f"{label} {succ - skipped}/{total}（跳过{skipped}）")
        else:
            parts.append(f"{label} {succ}/{total}")
    if all_ok and parts:
        return f"全部成功（{'，'.join(parts)}，已提交并读回）。", True
    return f"存在异常：{'；'.join(parts)}，请立即核对。", False


def _dinner_balance_summary(root, day):
    """Read today's dinner balance snapshot if available (read-only)."""
    if not root:
        return [], True
    root = Path(root)
    doc = load(root / "outputs/bid_funds" / f"{day}-dinner.json")
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if not isinstance(rows, dict) or not rows:
        return [], True
    at_ms = doc.get("at")
    stamp = datetime.fromtimestamp(at_ms / 1000).strftime("%H:%M") if isinstance(at_ms, (int, float)) and at_ms > 0 else ""
    short_lines, unverified = [], []
    sortable = []
    for key, row in rows.items():
        if not isinstance(row, dict) or row.get("autoFunded"):
            continue
        plat = "美团" if str(key).startswith("mt:") else "淘宝闪购"
        store = scope.name(row.get("name", ""))
        need = row.get("need") or 0
        if not store or need <= 0:
            continue
        status = row.get("status") or ""
        val = row.get("value")
        if status == "已用尽":
            sortable.append((0, -need, f"• {plat}·{store}：余额已用尽 / 计划还需 {need/100:.2f}元"))
        elif status == "偏低" and isinstance(val, (int, float)):
            sortable.append((1, val - need, f"• {plat}·{store}：余额 {val/100:.2f}元 / 计划还需 {need/100:.2f}元"))
        elif status == "待核实":
            unverified.append(f"• {plat}·{store}：余额待核实（计划还需 {need/100:.2f}元）")
    sortable.sort()
    short_lines = [line for _, _, line in sortable]
    tail = f"数据截至 {stamp}，已排除自动充值店" if stamp else "已排除自动充值店"
    lines = ["【晚餐推广余额】"]
    if short_lines or unverified:
        if short_lines:
            lines.append("以下门店余额不足当天晚餐计划，请及时补充")
            lines.extend(short_lines)
        if unverified:
            lines.append("以下门店余额读数待核实")
            lines.extend(unverified)
        lines.append(f"其余门店余额充足（{tail}）。")
        return lines, False
    lines.append(f"双平台推广余额充足，无需补充（{tail}）。")
    return lines, True


def evaluate(now,reports,state,*,root=None):
    minute=now.hour*60+now.minute
    stamp=int(now.timestamp())
    day=str(now.date())
    messages=[]
    all_confirmed = bool(reports) and all(
        not r['problem'] and not r['failed'] and not r['missing'] and not r.get('resumed')
        for r in reports.values()
    )
    if not state.get('summary') and (1041<=minute<1065 or (1030<=minute<1041 and all_confirmed)):
        blocks=['【晚餐推广就位提醒】']
        budget_text, budget_ok = _dinner_budget_summary(root, day)
        if budget_text:
            blocks.append('【晚餐推广设置】\n' + budget_text)
        fleet_lines = ['【调价与开场就位】']
        fleet_ok = True
        for platform,r in reports.items():
            if r['problem'] or r['failed'] or r['missing']:
                fleet_ok = False
            detail=r['problem'] or f"运行正常，开场已回读 {r['confirmed']}/{r['active']} 家，暂停跳过 {r['paused']} 家"
            if r.get('resumed'):
                detail+='。错过开场，已按现价恢复：'+'、'.join(r['resumed'])
            if r['failed']:
                detail+='。异常待核对：'+'、'.join(r['failed'])
            if r['missing']:
                detail+='。未确认：'+'、'.join(r['missing'])
            fleet_lines.append('• '+platform+'：'+detail)
        blocks.append('\n'.join(fleet_lines))
        bal_lines, bal_ok = _dinner_balance_summary(root, day)
        if bal_lines:
            blocks.append('\n'.join(bal_lines))
        if root:
            if budget_ok and fleet_ok and bal_ok:
                blocks.append('结论：晚餐推广设置成功，双平台调价工作已就位。')
            else:
                blocks.append('结论：存在待处理或未确认项，请及时核对。')
        messages.append('\n\n'.join(blocks))
        state['summary']=stamp
    for platform,r in reports.items():
        key=platform+('午餐' if minute<900 else '晚餐')
        incidents=state.setdefault('incidents',{})
        problem=r['problem']
        if r['failed']:
            problem='请核对出价：'+'、'.join(r['failed'])
        if 1010<=minute<1020 and platform=='淘宝闪购' and r['missing'] and not state.get('warning') and not r.get('engineWarning'):
            messages.append('【淘宝闪购晚餐开场风险】未回读：'+'、'.join(r['missing'])+'。请立即核对是否遗留午餐高价。')
            state['warning']=stamp
        if state.get("summary") and 1041<=minute<1200 and r['missing'] and not problem:
            problem='本餐开场记录未确认：'+'、'.join(r['missing'])
        if 621<=minute<750 and r['missing'] and not problem:
            problem='午餐开场记录未确认：'+'、'.join(r['missing'])
        if problem:
            # A later, unrelated store issue must not prolong an earlier incident.
            scope=sorted(r['failed']) if not r['problem'] and r['failed'] else ['全国']
            old=incidents.get(key)
            if old and not set(old.get('scope',scope)).intersection(scope):
                incidents.pop(key)
            item=incidents.setdefault(key,dict(start=stamp,scope=scope))
            if r['problem']:
                item['interruption']=True
            if 'alert' not in item and stamp-item['start']>=600:
                messages.append(f'【推广故障升级】{key}持续十分钟未核实。{problem}。请立即检查平台实际出价，未确认保存勿重复提交。')
                item['alert']=stamp
        elif key in incidents:
            item=incidents.pop(key)
            item.update(end=stamp,platform=key)
            state.setdefault('history',[]).append(item)
            if item.get('alert') or item.get('interruption'):
                note = ('未确认开场，盘中已回读：' + '、'.join(r['resumed']) + '。'
                        if platform == '美团' and minute < 900 and r.get('resumed')
                        else '开场以逐店回读为准。')
                messages.append(f'【推广巡检恢复】{key}已重新取得完整数据，当前无待核对错误。历时约{(stamp-item["start"])//60}分钟。{note}')
    return messages


def main():
    now=datetime.now()
    m=now.hour*60+now.minute
    if not (603<=m<750 or 993<=m<1200):
        return
    reports={k:inspect(BASE,k,now) for k in FILES}
    if sys.argv[1:]!=['--scheduled']:
        print(json.dumps(reports,ensure_ascii=False))
        return
    folder=ROOT/'outputs/promo_safety'
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        dest=folder/(str(now.date())+'.json')
        state=load(dest)
        messages=evaluate(now,reports,state,root=ROOT)
        state.update(at=now.isoformat(),reports=reports)
        temp=dest.with_suffix('.tmp')
        temp.write_text(json.dumps(state,ensure_ascii=False))
        temp.replace(dest)
        for text in messages:
            subprocess.run([sys.executable,str(ROOT/'scripts/ops_notify.py')],input=text+now.strftime('\n时间：%F %T'),
                           text=True,timeout=45,check=True)


if __name__=='__main__':
    main()
