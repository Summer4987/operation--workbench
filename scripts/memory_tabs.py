"""内存守护专用。只处理总部和直营浏览器的空白页、闲置报表及重复只读页。"""
from __future__ import annotations

import json
import re
import socket
import sys
from urllib.parse import urlsplit

from cleanup_chrome_tabs import active_browser_tasks, authentication_tab, load_direct_ports, read_json
from eleme_browser_lock import browser_lock

REPORT = "waimaieapp.meituan.com"
BLOCK = re.compile(r"验证|登录|登陆|安全检查|人机|扫码|captcha|verify|login|challenge", re.I)


def candidates(tabs):
    # 第一页、不同路由、未知页面、推广和淘宝页面始终保留。
    pages = [t for t in tabs if t.get("type") == "page"]
    if any(authentication_tab(t["url"], t["title"]) or BLOCK.search(t["title"] + " " + t["url"])
           for t in pages):
        return []
    seen = set()
    result = []
    for index, t in enumerate(pages):
        url = t["url"]
        a = urlsplit(url)
        report = a.scheme == "https" and a.hostname == REPORT and a.path == "/bizdata_pc/report/download"
        business = (a.scheme == "https" and a.hostname == "e.waimai.meituan.com"
                    and a.fragment.split("?")[0] == "https://waimaieapp.meituan.com/igate/bizdata/business")
        if index and (url in ("about:blank", "chrome://newtab/") or report or (business and url in seen)):
            result.append(t["id"])
        seen.add(url)
    return result


# 保留前台、加载中、近期打开、编辑中、存在验证或弹窗的页面。
IDLE = """() => document.hidden && document.readyState === 'complete'
    && performance.now() - (performance.getEntriesByType('visibility-state').at(-1)?.startTime || 0) >= 600000
    && !document.hasFocus()
    && !document.querySelector('textarea,[contenteditable=true],input[type=password],dialog[open],[role=dialog],video,audio')
    && !Array.from(document.querySelectorAll('input')).some(i => i.value !== i.defaultValue || i.checked !== i.defaultChecked)
    && !/验证|登录|登陆|扫码|安全检查|下载中|导出中|生成中|captcha|challenge/i.test(document.body.innerText)"""


def inspect_port(port, dry):
    endpoint = f"http://127.0.0.1:{port}"
    def snapshot():
        return read_json(endpoint + "/json/list")
    tabs = snapshot()
    targets = candidates(tabs)
    if not targets:
        return 0
    from playwright.sync_api import sync_playwright
    count = 0
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint, timeout=4000)
        for context in browser.contexts:
            for page in list(context.pages):
                if not any(t["id"] in targets and t["url"] == page.url for t in tabs):
                    continue
                session = context.new_cdp_session(page)
                try:
                    tid = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
                finally:
                    session.detach()
                if tid not in targets or any(BLOCK.search(f.url) or not f.evaluate(IDLE) for f in page.frames):
                    continue
                if active_browser_tasks():
                    return count
                latest = snapshot()
                if tid in candidates(latest) and any(t["id"] == tid and t["url"] == page.url for t in latest):
                    if not dry:
                        page.close()
                    count += 1
    return count


def scan(dry):
    if "mini" not in socket.gethostname().lower():
        return {"count": 0, "deferred": ["仅生产主机运行"]}
    count = 0
    deferred = []
    for port in [9222, *load_direct_ports()]:
        if port == 9223:
            continue
        if active_browser_tasks():
            deferred.append("任务执行中")
            break
        try:
            with browser_lock(str(port), "内存守护", wait_seconds=0):
                count += inspect_port(port, dry)
        except Exception as exc:
            deferred.append(f"{port} {type(exc).__name__}")
    return {"count": count, "deferred": deferred}


if __name__ == "__main__":
    print(json.dumps(scan("--apply" not in sys.argv), ensure_ascii=False))
