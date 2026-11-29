#!/usr/bin/env python3
"""淘宝闪购任务前置检查：把商家版门店切换器切到“全国”。

所有会打开淘宝闪购商家后台的任务开始前都先跑这一步（预算另有更严格的
ensure_eleme_headquarters_context.py，会额外核对 16 家门店）。
全国范围的首屏经常是一片空白，这是正常的：这里只看切换器上显示的范围，
不等首页内容加载；推广页和侧边栏进入的其它页面不受白屏影响。

退出码：0 已是全国；66 需要人工登录/验证；71 切换失败。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eleme_browser_lock import browser_lock, port_of  # noqa: E402
from ensure_eleme_headquarters_context import (  # noqa: E402
    GROUP_ID,
    NEUTRAL_CONTEXT_URL,
    PIVOT_SHOP_ID,
    choose_context,
    has_visible_switcher,
)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "outputs" / "eleme_context" / "latest.json"
NATIONWIDE_LABEL = "熊小小牛排饭pokebear（全国）"
AUTH_MARKERS = ("请先登录", "请重新登录", "需要重新登录", "登录已失效", "登录已过期", "扫码登录",
                "拖动滑块", "请完成安全验证", "请输入验证码", "身份核实")


def selected_scopes(page) -> list[str]:
    labels = page.locator('div[class*="shopSwitcher"]:visible').all_inner_texts()
    # 展开的下拉里也有“全国”选项，只取每个切换器的第一行（当前选中项）。
    return [label.split("\n", 1)[0].split("|", 1)[0].strip() for label in labels]


def is_nationwide(page) -> bool:
    return NATIONWIDE_LABEL.casefold() in [scope.casefold() for scope in selected_scopes(page)]


def auth_reason(page) -> str:
    parts = urlsplit(page.url)
    if re.search(r"/(?:login|signin)(?:/|$)", parts.path) or (parts.hostname or "").startswith("login"):
        return f"淘宝闪购商家后台需要重新登录（{parts.hostname}{parts.path}）"
    try:
        text = page.evaluate("() => document.body ? document.body.innerText.slice(0, 2400) : ''")
    except Exception:
        return ""
    hit = next((marker for marker in AUTH_MARKERS if marker in text), "")
    return f"淘宝闪购商家后台出现“{hit}”，需要人工处理" if hit else ""


def wait_for(page, check, seconds: float) -> bool:
    for _ in range(int(seconds * 4)):
        try:
            if check():
                return True
        except Exception:
            pass
        page.wait_for_timeout(250)
    return False


def open_shell(page) -> None:
    """回到带切换器的商家后台外壳；白屏也没关系，只等切换器出现。"""
    if urlsplit(page.url).hostname == "melody.shop.ele.me" and has_visible_switcher(page):
        return
    page.goto(NEUTRAL_CONTEXT_URL, wait_until="domcontentloaded", timeout=45_000)
    wait_for(page, lambda: has_visible_switcher(page), 20)


def ensure(page, force_refresh: bool) -> dict:
    last_error = ""
    for attempt in range(1, 4):
        try:
            open_shell(page)
            reason = auth_reason(page)
            if reason:
                return {"ok": False, "auth": True, "error": reason, "attempts": attempt}
            if is_nationwide(page) and not force_refresh:
                return {"ok": True, "changed": False, "attempts": attempt}
            if force_refresh:
                # 只点“全部”不会刷新机构令牌：先进一家店再回全国（与预算校准相同）。
                choose_context(page, f"{GROUP_ID}__RC_CASCADER_SPLIT__{PIVOT_SHOP_ID}", None)
                wait_for(page, lambda: not is_nationwide(page), 8)
            choose_context(page, f"{GROUP_ID}__RC_CASCADER_SPLIT__{GROUP_ID}", None)
            if wait_for(page, lambda: is_nationwide(page), 15):
                return {"ok": True, "changed": True, "attempts": attempt}
            last_error = "已选择全国，但切换器显示：" + "、".join(selected_scopes(page))
        except Exception as exc:  # 页面卡住、切换器没加载等：回到外壳重来
            last_error = str(exc).splitlines()[0][:300]
            reason = auth_reason(page)
            if reason:
                return {"ok": False, "auth": True, "error": reason, "attempts": attempt}
        try:
            page.goto(NEUTRAL_CONTEXT_URL, wait_until="domcontentloaded", timeout=45_000)
        except Exception:
            pass
    return {"ok": False, "auth": False, "error": last_error or "未能切换到全国", "attempts": 3}


def guard_port(debug_url: str, force_refresh: bool) -> dict:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(debug_url)
        if not browser.contexts:
            raise RuntimeError("Chrome 没有可用的浏览器上下文")
        context = browser.contexts[0]
        pages = [p for p in context.pages if "melody.shop.ele.me" in p.url]
        page = next((p for p in pages if has_visible_switcher(p)), pages[0] if pages else None) or context.new_page()
        result = ensure(page, force_refresh)
        result["scope"] = selected_scopes(page)
        browser.close()  # 只断开调试连接，不关闭 Chrome
        return result


def reachable(debug_url: str) -> bool:
    try:
        with build_opener(ProxyHandler({})).open(debug_url.rstrip("/") + "/json/version", timeout=3) as response:
            return response.status == 200
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="淘宝闪购任务前置：切换到全国门店范围")
    # 9222 是日常总部 Chrome（预算、实时采集），9223 是淘宝闪购独立 Chrome（订单毛利等）；两者的切换器各自独立。
    parser.add_argument("--debug-url", action="append",
                        help="可重复；默认检查 ELEME_CDP_DEBUG_URL，或 9222 与 9223 中正在运行的")
    parser.add_argument("--force-refresh", action="store_true", help="即使已是全国，也先进一家店再切回全国（刷新机构令牌）")
    parser.add_argument("--caller", default="", help="调用方任务名，只用于记录")
    args = parser.parse_args()
    urls = args.debug_url or ([os.environ["ELEME_CDP_DEBUG_URL"]] if os.environ.get("ELEME_CDP_DEBUG_URL")
                              else ["http://127.0.0.1:9222", "http://127.0.0.1:9223"])
    result: dict = {"checkedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "caller": args.caller, "browsers": {}}
    for url in urls:
        if not reachable(url):
            result["browsers"][url] = {"ok": None, "skipped": "Chrome 未运行"}
            continue
        try:
            # 与淘宝闪购调价等任务共用浏览器锁，避免两个任务同时操作同一个 Chrome。
            with browser_lock(port_of(url), f"切换全国（{args.caller or '前置检查'}）", wait_seconds=240):
                result["browsers"][url] = guard_port(url, args.force_refresh)
        except Exception as exc:
            result["browsers"][url] = {"ok": False, "auth": False, "error": str(exc).splitlines()[0][:300]}
    checked = [r for r in result["browsers"].values() if r.get("ok") is not None]
    result["ok"] = bool(checked) and all(r.get("ok") for r in checked)
    result["auth"] = any(r.get("auth") for r in checked)
    if not checked:
        result["error"] = "没有正在运行的淘宝闪购 Chrome"
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    if result["ok"]:
        return 0
    return 66 if result["auth"] else 71


if __name__ == "__main__":
    raise SystemExit(main())
