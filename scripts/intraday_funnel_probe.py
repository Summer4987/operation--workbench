#!/usr/bin/env python3
"""On-demand read-only intraday traffic funnel probe (impressions / visit rate / order rate).

STRICT POLICY:
- Never runs on healthy/normal stores. Only invoked on-demand for a single store suffering a sharp intraday drop.
- Strictly read-only. Never modifies bids, budgets, activities, or menus.
- Shares Meituan account locks via platform_account_access and immediately yields if busy or verification-blocked.
- Never bypasses CAPTCHA/slider verification.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CST = timezone(timedelta(hours=8))
DAILY_LIMIT = 12
DEFAULT_COOLDOWN_MINUTES = 60

sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "business-report-dashboard"))

IMPRESSION_KEYS = [
    "exposure_num", "exposure_cnt", "expose_cnt", "expose_num", "exposure_uv", "expose_uv",
    "exposureCount", "exposureCnt", "exposeCount", "impressions", "impression_cnt",
    "exposureUserCnt", "pv", "曝光人数", "曝光次数", "曝光量",
]
VISIT_KEYS = [
    "visit_num", "visit_cnt", "visit_uv", "inshop_uv", "inShopUv", "shop_visit_cnt",
    "visitCount", "visitCnt", "enterShopUv", "inShopCnt", "进店人数", "进店次数", "进店量",
]
VISIT_RATE_KEYS = [
    "visit_rate", "visit_conversion", "visitRate", "inshop_rate", "inShopRate",
    "enterShopRate", "click_rate", "clickRate", "进店转化率", "进店率",
]
ORDER_KEYS = [
    "order_uv", "pay_uv", "valid_ord_cnt", "validOrderCount", "orderCount", "order_cnt",
    "orders", "下单人数", "有效订单",
]
ORDER_RATE_KEYS = [
    "order_rate", "order_conversion", "orderRate", "pay_rate", "payRate",
    "tradeRate", "orderConvRate", "下单转化率", "下单率",
]
STORE_KEYS = [
    "shopName", "shop_name", "storeName", "store_name", "poiName", "wmPoiName", "name", "门店名称", "门店",
]

MEITUAN_BIZDATA_URL = "https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/bizdata/business"
ELEME_STORE_ANALYSIS_URL = (
    "https://melody.shop.ele.me/app/chain/93331264/store-analysis"
    "#app.chainshop.store-analysis?path=1&otherParams=%7B%22needShopList%22%3A%22%22%2C%22isCheckAll%22%3Afalse%7D"
)


def now_cst() -> datetime:
    return datetime.now(CST)


def clean_store(name: str) -> str:
    s = str(name or "").strip()
    return "丽泽" if s == "丽泽门店" else s.removesuffix("店")


def parse_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("￥", "").replace("¥", "")
    if not text or text in ("-", "--", "—", "null", "None"):
        return None
    is_pct = text.endswith("%")
    if is_pct:
        text = text[:-1].strip()
    try:
        n = float(text)
    except ValueError:
        return None
    return n / 100.0 if is_pct else n


def normalize_rate(value: Any) -> float | None:
    n = parse_number(value)
    if n is None or n < 0:
        return None
    if n > 1.0 and n <= 100.0:
        n = n / 100.0
    if 0.0 <= n <= 1.0:
        return round(n, 4)
    return None


def _pick_key(item: dict[str, Any], keys: list[str], *, as_rate: bool = False) -> float | None:
    lowered = {str(k).lower(): v for k, v in item.items()}
    for k in keys:
        val = item.get(k) if k in item else lowered.get(k.lower())
        if val is not None:
            out = normalize_rate(val) if as_rate else parse_number(val)
            if out is not None:
                return out
    return None


def _store_matches(raw_name: str, target_store: str) -> bool:
    t = clean_store(target_store)
    r = clean_store(raw_name)
    if not t or not r:
        return False
    if r == t or t in r:
        return True
    # Special Meituan direct store alias for 朝阳门
    if t == "朝阳门" and "雅宝" in r:
        return True
    return False


def extract_funnel_from_json(payload: Any, store: str) -> dict[str, Any] | None:
    """Walk an intercepted platform JSON payload and extract funnel metrics for the single target store."""
    best: dict[str, Any] | None = None
    best_score = 0

    def visit(node: Any) -> None:
        nonlocal best, best_score
        if isinstance(node, list):
            for x in node:
                visit(x)
            return
        if not isinstance(node, dict):
            return
        raw_name = ""
        for k in STORE_KEYS:
            if node.get(k):
                raw_name = str(node[k])
                break
        if raw_name and _store_matches(raw_name, store):
            impressions = _pick_key(node, IMPRESSION_KEYS)
            visits = _pick_key(node, VISIT_KEYS)
            visit_rate = _pick_key(node, VISIT_RATE_KEYS, as_rate=True)
            orders = _pick_key(node, ORDER_KEYS)
            order_rate = _pick_key(node, ORDER_RATE_KEYS, as_rate=True)
            if visit_rate is None and impressions and impressions > 0 and visits is not None and visits <= impressions:
                visit_rate = round(visits / impressions, 4)
            if order_rate is None and visits and visits > 0 and orders is not None and orders <= visits:
                order_rate = round(orders / visits, 4)
            score = sum(x is not None for x in (impressions, visits, visit_rate, order_rate))
            if score > best_score:
                best_score = score
                best = {
                    "impressions": int(round(impressions)) if impressions is not None else None,
                    "visits": int(round(visits)) if visits is not None else None,
                    "visit_rate": visit_rate,
                    "orders": int(round(orders)) if orders is not None else None,
                    "order_rate": order_rate,
                }
        for v in node.values():
            if isinstance(v, (dict, list)):
                visit(v)

    visit(payload)
    return best if best_score >= 2 else None


def extract_funnel_from_text(text: str) -> dict[str, Any] | None:
    """Fallback parser for a single store's visible KPI text on Meituan/Eleme traffic overview."""
    if not text:
        return None

    def find_int(labels: list[str]) -> int | None:
        for lbl in labels:
            m = re.search(rf"{lbl}\s*[:：]?\s*([0-9][0-9,]*)", text)
            if m:
                n = parse_number(m.group(1))
                if n is not None:
                    return int(round(n))
        return None

    def find_rate(labels: list[str]) -> float | None:
        for lbl in labels:
            m = re.search(rf"{lbl}\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?%)", text)
            if m:
                r = normalize_rate(m.group(1))
                if r is not None:
                    return r
        return None

    impressions = find_int(["曝光人数", "曝光次数", "曝光量"])
    visits = find_int(["进店人数", "进店次数"])
    visit_rate = find_rate(["进店转化率", "进店率"])
    orders = find_int(["下单人数", "有效订单"])
    order_rate = find_rate(["下单转化率", "下单率"])
    if visit_rate is None and impressions and impressions > 0 and visits is not None and visits <= impressions:
        visit_rate = round(visits / impressions, 4)
    if order_rate is None and visits and visits > 0 and orders is not None and orders <= visits:
        order_rate = round(orders / visits, 4)
    if sum(x is not None for x in (impressions, visits, visit_rate, order_rate)) < 2:
        return None
    return {
        "impressions": impressions,
        "visits": visits,
        "visit_rate": visit_rate,
        "orders": orders,
        "order_rate": order_rate,
    }


def _output_path(root: Path, day: str) -> Path:
    return root / "outputs/intraday_funnel" / f"{day}.json"


def load_day_doc(root: Path, day: str) -> dict[str, Any]:
    path = _output_path(root, day)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and doc.get("date") == day:
            doc.setdefault("items", {})
            doc.setdefault("attempts", 0)
            return doc
    except (OSError, ValueError):
        pass
    return {"date": day, "attempts": 0, "items": {}}


def save_day_doc(root: Path, doc: dict[str, Any]) -> None:
    path = _output_path(root, doc["date"])
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(doc, ensure_ascii=False, indent=2)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(raw, encoding="utf-8")
    tmp.replace(path)
    latest = path.parent / "latest.json"
    tmp_latest = latest.with_suffix(f".{os.getpid()}.tmp")
    tmp_latest.write_text(raw, encoding="utf-8")
    tmp_latest.replace(latest)


def resolve_meituan_port(root: Path, store: str) -> int:
    cfg_path = root / "config/direct_meituan_accounts.json"
    if cfg_path.exists():
        try:
            accounts = json.loads(cfg_path.read_text(encoding="utf-8")).get("accounts") or []
            for acc in accounts:
                stores = [clean_store(x) for x in (acc.get("stores") or [])]
                if clean_store(store) in stores and acc.get("debug_port"):
                    return int(acc["debug_port"])
        except (OSError, ValueError, TypeError):
            pass
    return 9222


def _probe_via_cdp(root: Path, store: str, platform: str, timeout_sec: int = 35) -> dict[str, Any]:
    """Read-only CDP capture for ONE target store on ONE platform."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return {"status": "unavailable", "note": f"当前环境缺少 Playwright：{exc}"}

    port = resolve_meituan_port(root, store) if platform == "美团" else 9222
    url = MEITUAN_BIZDATA_URL if platform == "美团" else ELEME_STORE_ANALYSIS_URL
    captured: list[dict[str, Any]] = []
    auth_blocked = False

    def run_browser() -> dict[str, Any]:
        nonlocal auth_blocked
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=8000)
            except Exception as exc:
                return {"status": "unavailable", "note": f"未连接到本地 Chrome({port})，跳过按需采集：{exc}"}
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.new_page()

            def on_response(resp) -> None:
                nonlocal auth_blocked
                try:
                    u = resp.url
                    if platform == "美团" and "/gw/bizdata/" not in u:
                        return
                    if platform == "淘宝闪购" and "proteinStandardQuery" not in u and "store" not in u.lower():
                        return
                    ctype = (resp.headers or {}).get("content-type", "")
                    if "json" not in ctype and "javascript" not in ctype:
                        return
                    body = resp.text()
                    if any(k in body for k in ("_____tmd_____/punish", "x5sec", "滑块验证", "安全验证")):
                        auth_blocked = True
                        return
                    data = json.loads(body)
                    hit = extract_funnel_from_json(data, store)
                    if hit:
                        captured.append(hit)
                except Exception:
                    return

            page.on("response", on_response)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=min(timeout_sec * 1000, 25000))
                deadline = time.time() + min(timeout_sec, 18)
                while time.time() < deadline and not captured and not auth_blocked:
                    time.sleep(0.6)
                if auth_blocked:
                    return {"status": "auth_blocked", "note": f"{platform}触发安全验证，已立即停止采集（不自动绕过）"}
                if captured:
                    return {"status": "ok", "source": "api", **captured[-1]}
                # Fallback: inspect visible text for single-store accounts (e.g. Meituan direct standalone accounts)
                body_text = ""
                for frame in page.frames:
                    try:
                        txt = frame.inner_text("body", timeout=2000)
                        if clean_store(store) in txt or (clean_store(store) == "朝阳门" and "雅宝" in txt):
                            body_text = txt
                            break
                    except Exception:
                        continue
                hit = extract_funnel_from_text(body_text)
                if hit:
                    return {"status": "ok", "source": "page", **hit}
                return {"status": "no_funnel_fields", "note": f"{platform}盘中页未暴露目标门店实时曝光/转化字段，保留昨日漏斗基线"}
            except Exception as exc:
                return {"status": "error", "note": f"按需采集未完成：{str(exc)[:140]}"}
            finally:
                try:
                    page.close()
                except Exception:
                    pass

    if platform == "美团":
        try:
            import platform_account_access as account_access
            coord = account_access.Coordinator(root / "outputs/account_access")
            account = account_access.HEADQUARTERS if port == 9222 else account_access.for_port(port)
            with coord.acquire(account, f"intraday-funnel:{clean_store(store)}", priority="normal", wait_seconds=5):
                return run_browser()
        except Exception as exc:
            code = getattr(exc, "code", "")
            if code == "auth_block":
                return {"status": "auth_blocked", "note": "美团账号处于安全验证保护期，已跳过按需采集"}
            if code == "queue_busy":
                return {"status": "busy", "note": "美团账号正由龙虾调价或其他任务占用，本轮跳过按需采集"}
            return {"status": "error", "note": f"账号锁不可用：{str(exc)[:120]}"}
    return run_browser()


def run_probe(
    root: Path,
    store: str,
    platform: str,
    *,
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES,
    allow_after_hours: bool = False,
    reason: str = "大幅跌量自动按需触发",
    dry_run: bool = False,
) -> dict[str, Any]:
    now = now_cst()
    day = now.date().isoformat()
    store = clean_store(store)
    key = f"{store}|{platform}"
    doc = load_day_doc(root, day)
    existing = doc["items"].get(key)

    if not allow_after_hours:
        hm = now.hour * 60 + now.minute
        if not (10 * 60 + 45 <= hm <= 20 * 60 + 30):
            return {"status": "outside_hours", "store": store, "platform": platform, "note": "非营业盘中时段（10:45–20:30），不采集盘中页面"}

    if existing and existing.get("captured_at"):
        try:
            prev_t = datetime.fromisoformat(existing["captured_at"])
            if (now - prev_t).total_seconds() < cooldown_minutes * 60 and existing.get("status") in ("ok", "pending", "no_funnel_fields"):
                return {**existing, "cached": True}
        except ValueError:
            pass

    if doc.get("attempts", 0) >= DAILY_LIMIT:
        return {"status": "rate_limited", "store": store, "platform": platform, "note": f"今日按需盘中采集已达上限（{DAILY_LIMIT} 次），不再继续采集"}

    if dry_run:
        return {"status": "dry_run", "store": store, "platform": platform, "note": "dry-run 校验通过"}

    doc["attempts"] = int(doc.get("attempts", 0)) + 1
    doc["items"][key] = {
        "store": store,
        "platform": platform,
        "status": "pending",
        "captured_at": now.isoformat(timespec="seconds"),
        "reason": reason,
        "note": "正在按需核查盘中流量漏斗…",
    }
    save_day_doc(root, doc)

    res = _probe_via_cdp(root, store, platform)
    item = {
        "store": store,
        "platform": platform,
        "captured_at": now_cst().isoformat(timespec="seconds"),
        "reason": reason,
        **res,
    }
    doc = load_day_doc(root, day)
    doc["items"][key] = item
    save_day_doc(root, doc)
    return item


def main() -> int:
    parser = argparse.ArgumentParser(description="On-demand read-only intraday funnel probe for a single sharply declining store.")
    parser.add_argument("--store", required=True, help="Target store name, e.g. 滨江")
    parser.add_argument("--platform", required=True, choices=["美团", "淘宝闪购"])
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--cooldown", type=int, default=DEFAULT_COOLDOWN_MINUTES)
    parser.add_argument("--reason", default="大幅跌量按需采集")
    parser.add_argument("--allow-after-hours", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = run_probe(
        Path(args.root),
        args.store,
        args.platform,
        cooldown_minutes=args.cooldown,
        allow_after_hours=args.allow_after_hours,
        reason=args.reason,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
