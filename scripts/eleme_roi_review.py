"""Read-only Taobao Instant Commerce review on the dedicated Mac mini browser."""
from __future__ import annotations

import argparse
import os
import re
import socket
import sys
from datetime import datetime, timedelta
from pathlib import Path

from meituan_roi_review import TZ, atomic_json, estimate, now, numeric, publish, read_json, save_review, summarize

URL = "http://127.0.0.1:9223"
PROMO = "https://r.ele.me/doujin-isv-manage/index.html?__path__=eleCpcChain/oldBranch"
PLATFORM = "淘宝闪购"


def name(value):
    return {"丽泽门店": "丽泽", "第2号档口利康金桥美食城": "中关村",
            "第4号档口川湘府美食城店": "清河"}.get(value, value.removesuffix("店"))


def promotion(text, store, at):
    title = re.search(r"[（(]([^（）()]+)[)）]", text.splitlines()[0])
    stamp = re.search(r"更新于\s*(\d\d-\d\d \d\d:\d\d)", text)
    if not title or name(title[1]) != store or not stamp:
        raise ValueError("推广门店或时间不符")
    updated = datetime.strptime(f"{at.year}-{stamp[1]}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    if updated.date() != at.date() or not 0 <= (at-updated).total_seconds() <= 1200:
        raise ValueError("推广数据过期")
    visits = re.search(r"进店提升数\s*([\d,]+)次\s*昨日全天\s*([\d,]+)次", text)
    spend = re.search(r"推广消费\s*([\d,.]+)元\s*昨日全天\s*([\d,.]+)元", text)
    if not visits or not spend:
        raise ValueError("推广指标不完整")
    return [dict(promo_visits=int(visits[i].replace(",", "")), spend=numeric(spend[i]),
                 promotion_updated_at=updated.isoformat(timespec="minutes")) for i in (1, 2)]


def advance(page, frame, previous):
    nxt = frame.locator(".ant-pagination-next:not(.ant-pagination-disabled):visible")
    if not nxt.count():
        return False
    nxt.first.click()
    for _ in range(50):
        rows = frame.locator("tr.ant-table-row")
        if rows.count() and rows.first.inner_text() != previous and not frame.locator(".ant-spin-spinning").count():
            return True
        page.wait_for_timeout(150)
    raise RuntimeError("翻页未完成")


def business(page, rt, day):
    page.goto(rt.ELEME_URL, wait_until="commit")
    for _ in range(80):
        frame = next((f for f in page.frames if f.locator("tr.ant-table-row").count()
                      and f.get_by_text("门店列表", exact=True).count()), None)
        if frame:
            break
        page.wait_for_timeout(250)
    if not frame:
        raise RuntimeError("实时门店列表未加载")
    result = {}
    for _ in range(6):
        rt.require_eleme_nationwide_context(page)
        stamp = re.search(r"(\d\d-\d\d \d\d:\d\d:\d\d) 更新", frame.locator("body").inner_text())
        if not stamp or stamp[1][:5] != day[5:]:
            raise RuntimeError("实时日期不符")
        updated = datetime.fromisoformat(day + stamp[1][5:]).replace(tzinfo=TZ)
        if not 0 <= (now()-updated).total_seconds() <= 1200:
            raise RuntimeError("实时数据已过期")
        headers = frame.locator("thead").first.locator("th").all_inner_texts()
        keys = [headers.index(k) for k in ("预计收入", "有效订单量", "下单转化率")]
        rows = frame.locator("tr.ant-table-row")
        for sid, cells in rows.evaluate_all("rs=>rs.map(r=>[r.dataset.rowKey,[...r.cells].map(c=>c.innerText)])"):
            inc, orders, rate = [cells[i].strip().split("\n")[0] for i in keys]
            if sid in result:
                raise RuntimeError("实时门店重复")
            result[sid] = dict(income=numeric(inc), orders=numeric(orders),
                               conversion_rate=float(rate[:-1])/100 if re.fullmatch(r"[\d.]+%", rate) else None,
                               income_source="今日实时", income_updated_at=updated.isoformat(timespec="seconds"))
        if not advance(page, frame, rows.first.inner_text()):
            break
    rt.require_eleme_nationwide_context(page)
    return result


def report_key(response, sid):
    if "method=findTotalReport" not in response.url or response.request.method != "POST":
        return None
    q = response.request.post_data_json["params"]["params"][1]
    day = q.get("reportStartDate")
    if (q.get("shopIds") == [int(sid)] and q.get("reportEndDate") == day
            and q.get("reportTypeEnum") == "ALL"):
        return day
    return None


def matches(values, reports, day):
    for i, value in enumerate(values):
        data = reports.get(str(day-timedelta(days=i)), {})
        if data.get("cost") != value["spend"] or data.get("click") != value["promo_visits"]:
            return False
    return True


def ads(page, stores):
    page.goto(PROMO, wait_until="commit")
    page.get_by_text("熊小小牛排饭pokebear（全国）", exact=True).first.wait_for()
    rows = page.locator("tr.ant-table-row")
    rows.first.wait_for()
    result = {}
    for _ in range(6):
        for row in rows.all():
            sid = re.search(r"ID[：:]\s*(\d+)", row.inner_text())[1]
            if sid not in stores or sid in result:
                raise RuntimeError("推广门店清单不符")
            reports = {}
            def capture(response):
                key = report_key(response, sid)
                if key:
                    reports[key] = response
            page.on("response", capture)
            row.get_by_text("查看数据", exact=True).click()
            modal = page.locator(".ant-modal:visible")
            modal.wait_for()
            try:
                for _ in range(50):
                    if len(reports) >= 2:
                        break
                    page.wait_for_timeout(180)
                data = {key: res.json().get("result", {}).get("data") or {}
                        for key, res in reports.items() if res.ok}
                for _ in range(12):
                    try:
                        values = promotion(modal.inner_text(), stores[sid], now())
                        if matches(values, data, now().date()):
                            result[sid] = values
                            break
                        page.wait_for_timeout(250)
                    except (ValueError, IndexError):
                        page.wait_for_timeout(250)
            finally:
                page.remove_listener("response", capture)
                modal.locator(".ant-modal-close").click()
                modal.wait_for(state="hidden")
        if not advance(page, page, rows.first.inner_text()):
            break
    return result


def daily(root, day):
    result = {}
    for filename in ("latest", "direct-latest"):
        data = read_json(root/f"business-report-dashboard/data/{filename}.json")
        for r in data.get("records", []):
            if r["date"] == day and r["platform"] == "饿了么":
                store = name(r["store"])
                if store in result:
                    raise RuntimeError("日报门店重复")
                result[store] = dict(income=numeric(r["income"]), orders=numeric(r["orders"]),
                                     conversion_rate=numeric(r["order_conversion"]), income_source="昨日全天日报",
                                     income_updated_at=data["generated_at"])
    return result


def collect(root):
    os.environ["OPERATION_ROOT"] = str(root)
    from eleme_browser_lock import browser_lock
    from eleme_nationwide_guard import guard_port
    import operating_scope as scope
    from playwright.sync_api import sync_playwright
    import realtime_order_income as rt
    with browser_lock("9223", "淘宝闪购推广复盘", wait_seconds=300):
        if not guard_port(URL, False).get("ok"):
            raise RuntimeError("全国范围未确认")
        fleet = read_json(root/"outputs/eleme_bid_fleet/latest.json")
        day = now().date()
        stores = {str(r["shopId"]): name(r["name"]) for r in fleet["stores"]}
        paused_sids = {str(r["shopId"]) for r in fleet["stores"] if scope.paused("el", r)}
        if fleet["day"] != str(day) or len(stores) != 16 or len(set(stores.values())) != 16:
            raise RuntimeError("当日推广门店清单不完整")
        with sync_playwright() as pw:
            context = pw.chromium.connect_over_cdp(URL).contexts[0]
            page = context.new_page()
            page.set_default_timeout(16000)
            try:
                live = business(page, rt, str(day))
                promo = ads(page, stores)
            finally:
                page.close()
        if now().date() != day:
            raise RuntimeError("采集跨日")
    yesterday = daily(root, str(day-timedelta(days=1)))
    for index in (1, 0):
        date = str(day-timedelta(days=index))
        items = []
        for sid, store in stores.items():
            fields = yesterday.get(store) if index else live.get(sid)
            row = dict(store=store, date=date, platform=PLATFORM, collected_at=now().isoformat(timespec="seconds"))
            if sid in paused_sids:
                row["paused"] = True
            if sid in promo:
                row.update(promo[sid][index])
            if fields:
                row.update(fields)
            items.append(estimate(row))
        yield dict(date=date, generated_at=now().isoformat(timespec="seconds"), platform=PLATFORM,
                   status="finished", period="全天" if index else "实时", items=items)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-root", required=True, type=Path)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin" or "mini" not in socket.gethostname().lower():
        parser.error("只允许在 Mac mini 执行")
    output = args.runtime_root/"outputs/eleme_roi"
    if not args.publish:
        output = output/"probe"
    previous, current = collect(args.runtime_root)
    if all(r["status"] != "failed" for r in previous["items"]):
        previous["summary"] = summarize(previous["items"])
        previous["status"] = "ok" if not previous["summary"]["excluded_count"] else "partial"
        atomic_json(output / (previous["date"]+".json"), previous)
    save_review(output, current)
    for review in (previous, current):
        print(review["date"], review.get("summary"), [r["store"] for r in review["items"] if r["status"] == "failed"])
    if args.publish:
        publish(output, "eleme_roi")
    return 2 if current["summary"]["failed_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
