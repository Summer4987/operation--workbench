"""Read-only exclusions. Never infer a switch from spend, or closure from one channel."""
import json
from datetime import datetime


def name(value):
    return str(value or '').strip().replace('丽泽门店','丽泽').removesuffix('店')


def paused(tag, row):
    if tag == 'mt':
        return row.get('paused') is True or row.get('status') == 'inspection_paused'
    return row.get('paused') is True or row.get('switchOn') is False


def closed_stores(outputs, day):
    """Use only final, complete store totals. A failed feed is not a zero."""
    folder = outputs / 'realtime_order_income'
    try:
        latest = folder/'latest.json'
        doc = json.loads(latest.read_text()) if latest.exists() else {}
        if doc.get('generated_at','')[:10] != day:
            lines = (folder/(day+'.jsonl')).read_text().splitlines()
            doc = json.loads(lines[-1])
        at = datetime.fromisoformat(doc['generated_at'])
        if str(at.date()) != day or at.hour < 20:
            return set()
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return set()
    result = set()
    try:
        summary = doc['summary']
        stores = doc['stores']
        targets = set(doc['target_stores'])
        if (doc['status']=='ok' and not summary.get('daily_reset') and not summary.get('realtime_anomaly') and len(stores)==len(targets)==11 and
            {name(r['store']) for r in stores}==targets and
            all(summary[k]==0 for k in ('missing_count','income_missing_count','account_out_count')) and
            sum(r['orders'] for r in stores)==summary['total_orders']):
            for r in stores:
                channels = r.get('platforms') or {}
                if (type(r['orders']) is int and r['orders']==0 and
                    all(type((channels.get(p) or {}).get('orders')) is int and channels[p]['orders']==0
                        for p in ('美团','饿了么'))):
                    result.add(name(r['store']))
    except (KeyError, TypeError, AttributeError):
        pass
    try:
        pos = doc['pospal']
        stamp = datetime.fromisoformat(pos['generated_at'])
        stores = pos['today']['stores']
        if (pos['status']=='ok' and pos['today']['date']==day==str(stamp.date()) and
            stamp.hour>=20 and abs((at-stamp).total_seconds())<=300 and len(stores)==5 and
            {name(r['store']) for r in stores}=={'银泰城','万象城','金融城','保利中心','朝阳门'}):
            result.update(name(r['store']) for r in stores if type(r.get('orders')) is int and r['orders']==0)
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return result
