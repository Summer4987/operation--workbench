"""Optional delivery through the 熊小小BOT WeCom account (phone robot on the Mac mini).

The Mac mini exposes a local relay that is tunnelled to this server's loopback
(QWAI_NOTIFY_URL, e.g. http://127.0.0.1:28877). The relay queues the text or file
for the robot to post in QWAI_NOTIFY_TARGET (the 订单通知⚠️ group).

The existing group-bot webhook stays in place:
- kinds listed in QWAI_LEGACY_KINDS keep a parallel copy in the old group (backup);
- every other kind goes to the old group only when the robot relay is not
  configured or refuses/fails, so a phone, Mac mini or Codex outage never drops
  a notification.
The same file is used by daily-order and inventory-board.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import re
from urllib import request as url_request

WAREHOUSE_GROUP = "熊小小牛排饭-易代仓仓储配送群"
DEFAULT_LEGACY_KINDS = frozenset({"daily_order_submit", "daily_order_digest", "wechat_group_order", "wechat_addon_order", "wechat_daily_digest"})


def order_routing_active() -> bool:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat() >= "2026-12-18"


def enabled() -> bool:
    return all(os.environ.get(key, "").strip() for key in ("QWAI_NOTIFY_URL", "QWAI_NOTIFY_TOKEN", "QWAI_NOTIFY_TARGET"))


def legacy_kinds() -> frozenset[str]:
    raw = os.environ.get("QWAI_LEGACY_KINDS")
    if raw is None:
        return DEFAULT_LEGACY_KINDS
    return frozenset(kind.strip() for kind in raw.split(",") if kind.strip())


def keep_legacy(kind: str) -> bool:
    """True when the old group-bot webhook must still send this kind."""
    return not enabled() or kind in legacy_kinds()


def _post(payload: dict) -> bool:
    url = os.environ["QWAI_NOTIFY_URL"].strip().rstrip("/") + "/send"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = url_request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + os.environ["QWAI_NOTIFY_TOKEN"].strip(),
    })
    opener = url_request.build_opener(url_request.ProxyHandler({}))
    with opener.open(req, timeout=5) as response:
        data = json.loads(response.read() or b"{}")
    return bool(isinstance(data, dict) and data.get("ok"))


def send_text(kind: str, text: str) -> bool:
    if kind == "daily_order_digest" or not enabled() or not str(text or "").strip():
        return False
    target = os.environ["QWAI_NOTIFY_TARGET"].strip()
    if target == WAREHOUSE_GROUP:
        return False
    try:
        return _post({"target": target, "kind": kind, "text": str(text)})
    except Exception:
        return False


def send_file(kind: str, url: str, name: str) -> bool:
    if not enabled() or not url or not name:
        return False
    target = os.environ["QWAI_NOTIFY_TARGET"].strip()
    if kind == "daily_order_digest":
        if not re.fullmatch(r"熊小小订单模板_[0-9]{8}_1530[.]xlsx", name):
            return False
        target = WAREHOUSE_GROUP
    elif target == WAREHOUSE_GROUP:
        return False
    try:
        return _post({"target": target, "kind": kind, "file_url": url, "file_name": name})
    except Exception:
        return False
