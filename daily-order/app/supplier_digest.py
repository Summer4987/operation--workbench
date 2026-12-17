"""Chengdu supplier orders. Never forward free-form notes or group names externally."""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib import request

from . import qwai_notify

CST = timezone(timedelta(hours=8))
PACK = "熊小小牛排饭包材订货群"
KIMCHI = "熊小小牛排饭-美之购-蜀海五丰"
LABELS = {PACK: "颂李包装群", KIMCHI: "辣白菜群"}
PRODUCTS = {
    "CJ-030": (PACK, "小塑料碗", "箱"),
    "CJ-027": (PACK, "玉米淀粉盒", "箱"),
    "CJ-033": (PACK, "餐具", "袋"),
    "CJ-038": (PACK, "餐盒", "箱"),
    "CJ-044": (PACK, "打包袋", "袋"),
    "CJ-015": (KIMCHI, "辣白菜", "箱"),
}
ALIASES = {"餐具": "四件套", "餐盒": "定制餐盒"}


@contextmanager
def submission_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".order.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_window(directory: Path, day: str):
    end = datetime.strptime(day, "%Y-%m-%d").replace(hour=18, tzinfo=CST)
    start = end - timedelta(days=1)
    # Serialize the cutoff with timestamp assignment and publication of new orders.
    with submission_lock(directory):
        paths = [p for date in (start, end) for p in directory.glob(f"DO-{date:%Y%m%d}-*.json")]
        orders = []
        for path in sorted(paths):
            order = json.loads(path.read_text(encoding="utf-8"))
            stamp = datetime.fromisoformat(order["submitted_at"])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=CST)
            if start <= stamp < end:
                orders.append(order)
    return orders


def messages(orders, stores):
    totals = {}
    for order in orders:
        for item in order["items"]:
            sku = item["sku"]
            if sku not in PRODUCTS:
                continue
            group, name, unit = PRODUCTS[sku]
            store = order["store_name"]
            qty = Decimal(str(item["quantity"]))
            if (store not in stores or item["name"] != name or item["unit"] != unit
                    or not qty.is_finite() or qty <= 0):
                raise ValueError("invalid supplier order")
            items = totals.setdefault(group, {}).setdefault(store, {})
            items[sku] = items.get(sku, Decimal(0)) + qty
    result = {}
    for group, rows in totals.items():
        external, backup = [], []
        for store, items in sorted(rows.items()):
            plain, renamed = [], []
            for sku, qty in items.items():
                _, name, unit = PRODUCTS[sku]
                count = format(qty, "f")
                if "." in count:
                    count = count.rstrip("0").rstrip(".")
                plain.append(f"{name} {count}{unit}")
                renamed.append(f"{ALIASES.get(name, name)} {count}{unit}")
            external.append(store + "：" + "、".join(renamed))
            backup.append(store + "：" + "、".join(plain))
        result[group] = (("\n\n" if group == PACK else "\n").join(external),
                         f"【{LABELS[group]}】\n" + "\n".join(backup))
    return result


def _backup(text):
    url = os.environ["DAILY_ORDER_WECHAT_NOTIFY_WEBHOOK"].strip()
    body = json.dumps({"msgtype": "text", "text": {"content": text}}, ensure_ascii=False).encode()
    req = request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with request.urlopen(req, timeout=5) as response:
        return json.load(response).get("errcode") == 0


def deliver(day, groups, directory, now):
    now = now.astimezone(CST)
    if day != now.date().isoformat() or now.hour != 18 or day < "2026-12-18":
        return {"status": "outside_window"}
    if not groups:
        return {"status": "empty"}
    directory.mkdir(parents=True, exist_ok=True)
    results = {}
    for group, (text, backup) in groups.items():
        if group not in LABELS:
            raise ValueError("unknown supplier")
        for channel in ("supplier", "backup"):
            key = ("pack" if group == PACK else "kimchi") + "-" + channel
            marker = directory / f"{day}-{key}"
            # Claim before network I/O. An unknown receipt is not a reason to reorder.
            try:
                marker.touch(exist_ok=False)
            except FileExistsError:
                results[key] = marker.read_text() or "unconfirmed"
                continue
            try:
                if channel == "supplier":
                    ok = qwai_notify.enabled() and qwai_notify._post({
                        "target": group, "kind": "supplier_digest", "day": day, "text": text})
                else:
                    ok = _backup(backup)
                state = ("queued" if channel == "supplier" else "sent") if ok else "unconfirmed"
            except Exception:
                state = "unconfirmed"
            marker.write_text(state)
            results[key] = state
    return {"status": "unconfirmed" if "unconfirmed" in results.values() else "submitted", "results": results}
