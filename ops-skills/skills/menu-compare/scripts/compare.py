"""Compare two single-store UTF-8 CSV exports offline, without guessing missing items."""
import argparse
import csv
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation


def load(path):
    groups = defaultdict(list)
    stores = set()
    required = '平台 店号 商品号 规格号 标准名 规格 折后价 状态'.split()
    with open(path, encoding='utf-8-sig', newline='') as src:
        rows = csv.DictReader(src)
        if not set(required) <= set(rows.fieldnames or []) or len(set(rows.fieldnames)) != len(rows.fieldnames):
            raise ValueError('检查表头，要求 ' + '、'.join(required))
        for i, row in enumerate(rows, 2):
            if None in row or any(not (row[k] or '').strip() for k in required[:6]):
                raise ValueError(f'第{i}行列数或标识不完整')
            item = {k: (row[k] or '').strip() for k in required}
            stores.add((item['平台'], item['店号']))
            if item['折后价']:
                try:
                    price = Decimal(item['折后价'])
                    if not price.is_finite() or not 0 <= price <= 999999 or price != price.quantize(Decimal('.01')):
                        raise ValueError
                    item['折后价'] = format(price, '.2f')
                except (ValueError, InvalidOperation):
                    raise ValueError(f'第{i}行折后价应为非负元金额，未知留空') from None
            groups[item['标准名'], item['规格']].append(item)
    if len(stores) != 1:
        raise ValueError('每份文件必须恰有一个平台的一家店')
    return groups


def compare(left, right):
    for key in sorted(left.keys() | right.keys()):
        a, b = left.get(key, []), right.get(key, [])
        if max(len(a), len(b)) > 1:
            flags = ['歧义']
        elif not a or not b:
            flags = ['仅左表' if a else '仅右表']
        else:
            flags = [k + ('未知' if not a[0][k] or not b[0][k] else '不同')
                     for k in ['折后价', '状态'] if not a[0][k] or a[0][k] != b[0][k]]
        yield dict(标准名=key[0], 规格=key[1], 结果=flags or ['已比字段一致'], 左=a, 右=b)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('left')
    parser.add_argument('right')
    args = parser.parse_args()
    print(json.dumps(list(compare(load(args.left), load(args.right))), ensure_ascii=False, indent=2))
