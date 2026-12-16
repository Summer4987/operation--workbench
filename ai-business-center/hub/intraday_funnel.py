"""On-demand intraday traffic funnel bridge for the AI Operations Hub.

Only triggers for stores with a sharp intraday drop. Healthy/normal stores are never probed.
"""
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys
from pathlib import Path

CST = timezone(timedelta(hours=8))
SHARP_ORDER_DROP = 8
SHARP_INCOME_DROP = 250.0
SHARP_PCT_DROP = 30.0
AUTO_COOLDOWN_MINUTES = 60
MANUAL_COOLDOWN_MINUTES = 15
DAILY_LIMIT = 12


def qualifies_for_probe(alert, comparison_rows=None):
    """Return True ONLY when an active operating store drops sharply enough to justify an on-demand page probe."""
    if not isinstance(alert, dict) or not alert.get('risk'):
        return False
    if alert.get('zero') or alert.get('closed'):
        return False
    orders = alert.get('orders')
    income = alert.get('income')
    if orders is not None and orders <= -SHARP_ORDER_DROP:
        return True
    if income is not None and income <= -SHARP_INCOME_DROP:
        return True
    if orders is not None and orders <= -5 and comparison_rows:
        name = alert.get('name')
        row = next((r for r in comparison_rows if r and r[0] == name), None)
        if row and row[2] and row[2] > 0:
            drop_pct = (row[2] - row[1]) * 100.0 / row[2]
            if drop_pct >= SHARP_PCT_DROP:
                return True
    return False


def load_day(root, day):
    path = Path(root) / 'outputs/intraday_funnel' / f'{day}.json'
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict) and doc.get('date') == day:
            return doc
    except (OSError, ValueError):
        pass
    return {'date': day, 'attempts': 0, 'items': {}}


def get_item(root, day, store, platform):
    doc = load_day(root, day)
    return (doc.get('items') or {}).get(f'{store}|{platform}')


def format_live_clue(item, yesterday_channel=None):
    """Summarize an on-demand live funnel capture against yesterday's baseline."""
    if not isinstance(item, dict):
        return None
    status = item.get('status')
    at = str(item.get('captured_at') or '')[11:16]
    if status == 'pending':
        return f'盘中流量核查中（{at} 已按需发起，请稍候刷新）'
    if status != 'ok':
        return None
    parts = []
    if item.get('impressions') is not None:
        parts.append(f"曝光 {item['impressions']:,}")
    if item.get('visit_rate') is not None:
        base_vc = ((yesterday_channel or {}).get('day') or {}).get('visit_conversion')
        cmp_txt = f"(昨{base_vc*100:.1f}%)" if base_vc is not None else ''
        parts.append(f"进店率 {item['visit_rate']*100:.1f}%{cmp_txt}")
    if item.get('order_rate') is not None:
        base_oc = ((yesterday_channel or {}).get('day') or {}).get('order_conversion')
        cmp_txt = f"(昨{base_oc*100:.1f}%)" if base_oc is not None else ''
        parts.append(f"下单率 {item['order_rate']*100:.1f}%{cmp_txt}")
    if not parts:
        return None
    verdict = ''
    base_day = (yesterday_channel or {}).get('day') or {}
    vc_drop = (item.get('visit_rate') is not None and base_day.get('visit_conversion') is not None
               and item['visit_rate'] <= base_day['visit_conversion'] - 0.015)
    oc_drop = (item.get('order_rate') is not None and base_day.get('order_conversion') is not None
               and item['order_rate'] <= base_day['order_conversion'] - 0.02)
    if oc_drop and not vc_drop:
        verdict = ' → 主要是进店后下单转化偏低，先查活动门槛与主餐可售'
    elif vc_drop and not oc_drop:
        verdict = ' → 主要是进店率偏低，先查曝光位、首图和减配/神券展示'
    elif vc_drop and oc_drop:
        verdict = ' → 进店与下单转化均弱于昨日，优先核对活动与配送时效'
    return f"盘中实测({at})：{' · '.join(parts)}{verdict}"


def _script_path(root):
    # Support both hub-release/ai-business-center/hub and production/scripts layouts
    candidates = [
        Path(__file__).resolve().parents[2] / 'scripts/intraday_funnel_probe.py',
        Path(root) / 'scripts/intraday_funnel_probe.py',
    ]
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


def _python_bin(root):
    venv = Path(root) / 'business-report-dashboard/.venv/bin/python'
    return str(venv) if venv.exists() else sys.executable


def trigger_probe(root, store, platform, stamp, *, manual=False, spawn=None):
    """Trigger a single-store on-demand funnel probe in background with strict cooldown and hours guard."""
    now = datetime.fromisoformat(stamp)
    day = stamp[:10]
    hm = now.hour * 60 + now.minute
    if not manual and not (10 * 60 + 45 <= hm <= 20 * 60 + 15):
        return {'triggered': False, 'status': 'outside_hours', 'note': '非盘中营业时段，跳过自动采集'}

    doc = load_day(root, day)
    if int(doc.get('attempts', 0)) >= DAILY_LIMIT:
        return {'triggered': False, 'status': 'rate_limited', 'note': f'今日按需采集已达 {DAILY_LIMIT} 次上限'}

    cooldown = MANUAL_COOLDOWN_MINUTES if manual else AUTO_COOLDOWN_MINUTES
    existing = (doc.get('items') or {}).get(f'{store}|{platform}')
    if existing and existing.get('captured_at'):
        try:
            prev = datetime.fromisoformat(existing['captured_at'])
            age = (now.replace(tzinfo=None) - prev.replace(tzinfo=None)).total_seconds()
            if age < cooldown * 60 and existing.get('status') in ('ok', 'pending'):
                return {'triggered': False, 'status': 'cooldown', 'item': existing,
                        'note': f'{cooldown} 分钟内已有核查记录，直接沿用最新读数'}
        except ValueError:
            pass

    script = _script_path(root)
    if not script.exists():
        return {'triggered': False, 'status': 'missing_script', 'note': '未找到盘中按需采集脚本'}

    cmd = [
        _python_bin(root),
        str(script),
        '--store', store,
        '--platform', platform,
        '--root', str(root),
        '--cooldown', str(cooldown),
        '--reason', '老板手动单店盘中核查' if manual else '大幅跌量自动按需触发',
    ]
    if manual:
        cmd.append('--allow-after-hours')
    if spawn:
        spawn(cmd)
    else:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return {'triggered': True, 'status': 'queued', 'store': store, 'platform': platform,
            'note': f'已派运营经理针对「{store} · {platform}」单独采集盘中曝光与转化率，约 15 秒后刷新可见。'}


def auto_trigger_for_brief(root, brief, stamp, *, spawn=None):
    """At most ONE sharp-drop store per worker tick is probed automatically. Normal stores are untouched."""
    for g in brief.get('changes') or []:
        if g.get('stale') or g.get('closed') or g.get('reviewOnly'):
            continue
        comp_rows = (g.get('comparisons') or [{}])[0].get('rows') if g.get('comparisons') else g.get('rows')
        for a in g.get('alerts') or []:
            if not qualifies_for_probe(a, comp_rows):
                continue
            plat = ((a.get('opsFeedback') or {}).get('platform')
                    or a.get('independentPlatform')
                    or ('淘宝闪购' if '淘宝闪购' in a.get('reason', '') and '美团' not in a.get('reason', '') else '美团'))
            res = trigger_probe(root, a['name'], plat, stamp, manual=False, spawn=spawn)
            if res.get('triggered'):
                return res
    return None
