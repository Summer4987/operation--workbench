"""Read the five direct shops from the dedicated, signed-in Pospal Chrome."""
from __future__ import annotations

import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

PORT = 9224
PROFILE = Path.home() / "Library/Application Support/xiong-pospal"
DASHBOARD = "https://beta6.pospal.cn/Dashboard/Catering"
SHANGHAI = timezone(timedelta(hours=8))
DIRECT = ("保利中心店", "朝阳门店", "金融城店", "万象城店", "银泰城店")


def shop_ids(options):
    shops = {}
    for title, identifier in options:
        match = re.fullmatch(r"熊小小牛排饭[（(](?:北京)?(.+?)[）)]", title)
        if match and match[1] in DIRECT:
            if match[1] in shops or not identifier.isdigit():
                raise ValueError("银豹门店身份不唯一")
            shops[match[1]] = identifier
    if set(shops) != set(DIRECT) or len(set(shops.values())) != len(DIRECT):
        raise ValueError("银豹直营门店不完整")
    return shops


# The same read-only summary query as the dashboard's single-store day selector.
QUERY = """async ({shops, date, range}) => {
  const read = async ([store, id]) => {
    const r = await fetch('/Dashboard/LoadCateringBusinessSummary', {
      method:'POST', signal:AbortSignal.timeout(6500), redirect:'error',
      headers:{'X-Requested-With':'XMLHttpRequest'},
      body:new URLSearchParams({'userIds[]':id,beginDateTime:date,endDateTime:date+' 23:59:59',rangeEnum:range})
    });
    if (!r.ok) throw Error('summary');
    const data = await r.json();
    if (!data.successed || !data.view) throw Error('summary');
    const doc = new DOMParser().parseFromString(data.view, 'text/html');
    const fields = {};
    for (const row of doc.querySelectorAll('.bussinessItem-left')) {
      const label = row.querySelector('.subtitle').firstChild.textContent.trim();
      fields[label] = row.querySelector('p').textContent.trim().replaceAll(',', '');
    }
    return [store, fields['营业实收(元)'], fields['订单总数(笔)']];
  };
  return Promise.all(Object.entries(shops).map(read));
}"""


def parse_rows(rows):
    result = []
    for store, income, orders in rows:
        if not re.fullmatch(r"-?\d+(?:\.\d{1,2})?", income or "") or not (orders or "").isdigit():
            raise ValueError("银豹金额或单量缺失")
        result.append(dict(store=store, income=float(income), orders=int(orders), source="pospal"))
    if sorted(row["store"] for row in result) != sorted(DIRECT):
        raise ValueError("银豹未覆盖五家直营店")
    return result


def dashboard(page):
    url = urlsplit(page.url)
    return (url.scheme == 'https' and re.fullmatch(r'beta\d+\.pospal\.cn', url.hostname or '')
            and url.path.lower() == '/dashboard/catering')


def collect():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        endpoint = f"http://127.0.0.1:{PORT}"
        try:
            browser = pw.chromium.connect_over_cdp(endpoint, timeout=2500)
        except Exception:
            if not PROFILE.is_dir():
                raise
            subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={PROFILE}",
                            f"--remote-debugging-port={PORT}", "--no-first-run", DASHBOARD], check=True, timeout=5)
            time.sleep(3)
            browser = pw.chromium.connect_over_cdp(endpoint, timeout=4000)
        context = browser.contexts[0]
        page = next((p for p in context.pages if dashboard(p)), None)
        if not page:
            if any(urlsplit(p.url).path.lower() == '/account/signin' for p in context.pages):
                return {"status": "login"}
            page = context.new_page()
            page.goto(DASHBOARD, wait_until="domcontentloaded", timeout=10000)
        if not dashboard(page):
            return {"status": "login"}
        options = page.locator('li[title*="熊小小"][optionvalue]')
        options.first.wait_for(state="attached", timeout=5000)
        shops = shop_ids(options.evaluate_all("els=>els.map(e=>[e.title,e.getAttribute('optionvalue')])"))
        today = datetime.now(SHANGHAI).date()
        def read(offset):
            day = (today - timedelta(days=offset)).isoformat()
            rows = page.evaluate(QUERY, {"shops": shops, "date": day, "range": str(10 + offset)})
            return {"date": day, "stores": parse_rows(rows)}
        result = dict(status="ok", today=read(0), generated_at=datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"))
        try:
            result["yesterday"] = read(1)
        except Exception:
            result["yesterday"] = {"status": "unavailable"}
        return result


def snapshot():
    try:
        return collect()
    except Exception as error:
        # Never send browser session information or response bodies to the public feed.
        print(f"银豹本轮未能核齐直营店，保留独立的双平台数据 ({type(error).__name__})")
        return {"status": "unavailable"}
