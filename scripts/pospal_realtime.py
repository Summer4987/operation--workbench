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


# External channel breakdown comes from 外卖汇总, not the all-channel card.
CHANNEL_QUERY = """async ({shops, date}) => {
  const read = async ([store, id]) => {
    const response = await fetch('/Eshop/LoadOrderSourceSummary', {
      method:'POST', signal:AbortSignal.timeout(6500), redirect:'error',
      headers:{'X-Requested-With':'XMLHttpRequest'},
      body:new URLSearchParams({'userIds[]':id,beginDateTime:date+' 00:00:00',endDateTime:date+' 23:59:59'})
    });
    if (!response.ok) throw Error('channel');
    const data = await response.json();
    if (!data.successed || !data.contentView) throw Error('channel');
    const doc = new DOMParser().parseFromString(data.contentView, 'text/html');
    const channels = Array.from(doc.querySelectorAll('.part.money'), section=>{
      const fields = {};
      for (const row of section.querySelectorAll('tbody tr')) {
        const [label, count, amount] = Array.from(row.cells, cell=>cell.textContent.trim().replaceAll(',', ''));
        if (label === '商品销售') fields.orders = count;
        if (label === '商家实收') fields.income = amount;
      }
      return [section.querySelector('.title strong').textContent.trim(), fields.orders, fields.income];
    });
    return [store, channels];
  };
  const results = await Promise.allSettled(Object.entries(shops).map(read));
  return results.filter(r=>r.status==='fulfilled').map(r=>r.value);
}"""


def channel_metrics(rows):
    names = {"美团外卖": "美团", "美团": "美团", "饿了么": "饿了么", "淘宝闪购": "饿了么"}
    result = {}
    for label, orders, income in rows:
        key = names.get(label)
        if not key:
            continue
        if key in result:
            result[key] = None  # ambiguous source, do not double-count
            continue
        result[key] = {}
        if (orders or "").isdigit():
            result[key]["orders"] = int(orders)
        if re.fullmatch(r"-?\d+(?:\.\d{1,2})?", income or ""):
            result[key]["income"] = float(income)
    return {key: value for key, value in result.items() if value}


def dashboard(page):
    url = urlsplit(page.url)
    return (url.scheme == 'https' and re.fullmatch(r'beta\d+\.pospal\.cn', url.hostname or '')
            and url.path.lower() == '/dashboard/catering')


def signin(page):
    url = urlsplit(page.url)
    return url.scheme == "https" and url.netloc == "beta6.pospal.cn" and url.path.lower() == "/account/signin"


def resume_saved_login(page):
    """Use the existing form once per signed-out session. Never extract credentials."""
    if not signin(page):
        return False
    try:
        button = page.locator("#submitLoginBtn")
        button.wait_for(state="visible", timeout=3000)
        ready = button.evaluate(r"""button => {
          if (location.origin !== 'https://beta6.pospal.cn' ||
              location.pathname.toLowerCase() !== '/account/signin' ||
              sessionStorage.getItem('xiongLoginAttempt')) return false;
          const visible = e => e && e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
          const filled = selector => {
            const e = document.querySelector(selector);
            return visible(e) && !e.disabled && !!e.value.trim();
          };
          if (!filled('#txt_userName') || !filled('#txt_password[type=password]') ||
              visible(document.querySelector('#txt_cashierJobName')) ||
              /验证码|安全验证|滑块|验证失败|密码错误|账号已锁/.test(document.body.innerText) ||
              [...document.querySelectorAll('iframe:not([src^="https://advertsystem.pospal.cn/"]), [id*="captcha" i]')].some(visible) ||
              !/^登\s*录$/.test(button.innerText.trim())) return false;
          sessionStorage.setItem('xiongLoginAttempt', '1');
          return true;
        }""")
        if not ready:
            return False
        button.click(timeout=2500)
        page.wait_for_url(re.compile(r"^https://beta6\.pospal\.cn/Dashboard/Catering(?:[?#].*)?$", re.I),
                          wait_until="domcontentloaded", timeout=12000)
        return bool(dashboard(page))
    except Exception:
        return False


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
            page = next((p for p in context.pages if signin(p)), None)
            if not page:
                page = context.new_page()
                page.goto(DASHBOARD, wait_until="domcontentloaded", timeout=10000)
            if signin(page) and not resume_saved_login(page):
                return {"status": "login"}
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
        page.evaluate("sessionStorage.removeItem('xiongLoginAttempt')")
        try:
            channels = dict(page.evaluate(CHANNEL_QUERY, {"shops": shops, "date": today.strftime("%Y.%m.%d")}))
            for row in result["today"]["stores"]:
                row["platforms"] = channel_metrics(channels.get(row["store"], []))
        except Exception:
            print("银豹外卖汇总暂缺，保留全渠道实收与单量")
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
