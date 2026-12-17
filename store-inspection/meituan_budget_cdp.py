from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
from datetime import datetime, timezone, timedelta
import os
import re
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import urlopen

from one_click_meituan_balance import URL as MEITUAN_PROMO_FALLBACK_URL
from one_click_meituan_balance import recent_meituan_promo_url


ROOT = Path(__file__).resolve().parent
WORKING_NODE = "/Users/summer/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node"
if Path(WORKING_NODE).exists():
    os.environ.setdefault("PLAYWRIGHT_NODEJS_PATH", WORKING_NODE)

from playwright.sync_api import sync_playwright

WORKSPACE = Path(os.environ.get("OPERATION_ROOT") or ROOT.parent)
sys.path.insert(0, str(ROOT.parent / "scripts"))
if WORKSPACE != ROOT.parent:
    sys.path.insert(1, str(WORKSPACE / "scripts"))
from direct_meituan_browser import connect_cdp_browser, connect_store_browser
import platform_auth_guard as auth_guard
import platform_account_access as account_access
PREVIEW_PATH = WORKSPACE / "outputs" / "promo_budget_preview" / "latest.json"
LOG_DIR = WORKSPACE / "outputs" / "meituan_budget_automation"
EVIDENCE_DIR = WORKSPACE / "outputs" / "meituan_budget_automation" / "evidence"
DIRECT_PROMO_URL_CACHE_PATH = LOG_DIR / "direct_promo_urls.json"
DIRECT_MEITUAN_CONFIG_PATH = WORKSPACE / "config" / "direct_meituan_accounts.json"
MAC_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

INPUT_RETRY_ATTEMPTS = int(os.environ.get("MEITUAN_BUDGET_INPUT_RETRY_ATTEMPTS", "3"))
STORE_RETRY_ATTEMPTS = int(os.environ.get("MEITUAN_BUDGET_STORE_RETRY_ATTEMPTS", "2"))
PROMO_ENTRY_LOAD_TIMEOUT_SECONDS = int(os.environ.get("MEITUAN_PROMO_ENTRY_LOAD_TIMEOUT_SECONDS", "90"))
STORE_HARD_TIMEOUT_SECONDS = int(os.environ.get("MEITUAN_BUDGET_STORE_HARD_TIMEOUT_SECONDS", "240"))

WM_POI_IDS = {
    "第3档口": "30703865",
    "川湘府": "32346101",
    "金融街": "31264210",
    "光谷": "33283802",
    "双井": "32949755",
    "丽泽": "32914406",
    "第13档口": "32914406",
    "保利中心": "32022526",
    "安贞": "28944820",
    "五一广场": "32744963",
    "望京": "33766612",
    "滨江": "34062471",
    "万松园": "34570503",
    "雅宝": "5650880",
    "朝阳门": "5650880",
    "B2档口": "5650880",
}


def load_direct_meituan_accounts() -> dict[str, dict]:
    if not DIRECT_MEITUAN_CONFIG_PATH.exists():
        return {}
    payload = json.loads(DIRECT_MEITUAN_CONFIG_PATH.read_text(encoding="utf-8"))
    return {
        str(account.get("id")): account
        for account in payload.get("accounts", [])
        if account.get("id") and account.get("enabled", True)
    }


def cdp_available(debug_port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{debug_port}/json/version", timeout=2) as response:
            return response.status == 200
    except (URLError, OSError):
        return False
    except Exception:
        return False


TASK_CONTROLS_PATH = WORKSPACE / "config" / "promo_budget_task_controls.json"


def task_control(task: dict) -> dict:
    controls = json.loads(TASK_CONTROLS_PATH.read_text(encoding="utf-8"))
    for store, control in controls.get("meituanStores", {}).items():
        if task.get("sourceStore") == store or (
            task.get("directMeituanAccountId") and task.get("directMeituanAccountId") == control.get("directAccountId")
        ) or task.get("keyword") in control.get("keywords", []):
            return control
    return {}


def task_paused(task: dict, date: str = "") -> bool:
    control = task_control(task)
    date = date or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    paused_from = control.get("pausedFrom") or (control.get("dinnerPausedFrom") if task.get("period") == "晚餐" else None)
    return bool(paused_from and date >= paused_from)


class PromotionRestricted(RuntimeError):
    pass


RESTRICTION_VISIBLE_TEXT_JS = r"""root => {
    const result = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
        const parent = node.parentElement;
        if (!parent || parent.closest('script,style,noscript,template,[hidden],[aria-hidden="true"]')) continue;
        const value = node.textContent.trim();
        if (!value) continue;
        let visible = true;
        for (let element = parent; element; element = element.parentElement) {
            const style = getComputedStyle(element);
            if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse') {
                visible = false; break;
            }
        }
        if (!visible) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        if (Array.from(range.getClientRects()).some(r => r.width > 0 && r.height > 0)) result.push(value);
    }
    return result.join('\n');
}"""


def promotion_restriction_text(page) -> str:
    """Read rendered UI text only, excluding injected scripts and hidden IM frames."""
    texts = []
    for frame in page.frames:
        try:
            if frame.parent_frame is not None and not frame.frame_element().is_visible():
                continue
            texts.append(frame.locator("body").evaluate(RESTRICTION_VISIBLE_TEXT_JS, timeout=10000))
        except Exception:
            continue
    return "\n".join(text for text in texts if text)


def check_promotion_restriction(text: str) -> None:
    for line in text.splitlines():
        line = line.strip()
        # Defensive filtering for exception strings: source comments are not UI state.
        if line.startswith(("//", "/*", "*")):
            continue
        for token in ("限流", "推广受限", "限制推广", "访问过于频繁", "访问频繁", "操作过于频繁", "请求过于频繁", "Too Many Requests", "HTTP 429", "HTTP ERROR 429"):
            if token == "限流" and re.search(r"(?:未|没有|无|不)(?:被)?限流", line):
                continue
            if token in line:
                raise PromotionRestricted(f"按用户规则跳过限流门店：页面提示{token}")


def load_tasks(period: str) -> list[dict]:
    payload = json.loads(PREVIEW_PATH.read_text(encoding="utf-8"))
    key = "meituan_dinner" if period == "晚餐" else "meituan_lunch"
    return [item for item in payload.get(key, []) if item.get("status") == "auto" and not task_paused({**item, "period": period})]


def resolve_period(period: str) -> str:
    if period in {"午餐", "晚餐"}:
        return period
    return "午餐" if time.localtime().tm_hour < 15 else "晚餐"


def wm_poi_id(task: dict) -> str:
    configured = str(task.get("wmPoiId") or task.get("wm_poi_id") or "").strip()
    if configured:
        return configured
    joined = " ".join(str(task.get(key, "")) for key in ["keyword", "store", "sourceStore"])
    for keyword, value in WM_POI_IDS.items():
        if keyword in joined:
            return value
    raise RuntimeError(f"没有门店 wmPoiId：{joined}")


def wm_poi_id_from_url(raw_url: str) -> str | None:
    candidates = [raw_url]
    fragment = urlsplit(raw_url).fragment
    if fragment:
        candidates.append(fragment)
    for candidate in candidates:
        query = dict(parse_qsl(urlsplit(candidate).query, keep_blank_values=True))
        value = query.get("wmPoiId")
        if value:
            return value
    return None


def assert_promo_page_targets_task(page, task: dict) -> None:
    """Reject stale promo pages before their budget can be trusted or saved."""
    if task.get("directMeituanAccountId"):
        return
    expected = wm_poi_id(task)
    routes = [page.url, *(frame.url for frame in page.frames)]
    actual_ids = {value for route in routes if (value := wm_poi_id_from_url(route))}
    if expected not in actual_ids:
        raise RuntimeError(
            f"推广页面门店身份不一致：目标 wmPoiId={expected}，"
            f"当前页面 wmPoiId={','.join(sorted(actual_ids)) or '未识别'}"
        )


def url_for_store(base_url: str, wm_id: str) -> str:
    parts = urlsplit(base_url)
    if "waimaieapp.meituan.com" in parts.fragment:
        inner = urlsplit(parts.fragment)
        inner_query = dict(parse_qsl(inner.query, keep_blank_values=True))
        inner_query["wmPoiId"] = wm_id
        inner_url = urlunsplit((inner.scheme, inner.netloc, inner.path, urlencode(inner_query), inner.fragment or "/index"))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, inner_url))
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["wmPoiId"] = wm_id
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), "/index"))


def headquarters_promo_bridge_url(wm_id: str) -> str:
    inner = f"https://waimaieapp.meituan.com/ad/v1/rpc?wmPoiId={wm_id}&_source=PC#/index"
    return f"https://e.waimai.meituan.com/#{inner}"


def page_text(page) -> str:
    texts: list[str] = []
    for frame in page.frames:
        try:
            texts.append(frame.locator("body").inner_text(timeout=10000))
        except Exception:
            pass
    return "\n".join(text for text in texts if text)


def classify_failure(message: str) -> str:
    body = str(message or "")
    if "今日已消耗" in body and "超过目标预算" in body:
        return "spent_exceeds_target"
    if "请输入0-0元" in body or "0-0元" in body or ("预算已耗尽" in body and "输入金额过高" in body):
        return "platform_budget_locked"
    if any(token in body for token in ("未登录", "登录", "验证码", "安全验证", "UNAUTHORIZED")):
        return "auth_block"
    if any(token in body for token in ("未能打开点金推广内层页面", "没有可见的点金推广入口", "进入点金推广后没有预算区域")):
        return "direct_promo_url_missing" if "直营美团账号" in body else "dianjin_entry_missing"
    if any(token in body for token in ("输入框未变为目标预算", "预算弹窗没有可见可编辑", "确定按钮禁用")):
        return "input_sync_failed" if "输入框" in body else "confirm_disabled"
    if any(token in body for token in ("未打开预算设置弹窗", "预算区域不可编辑", "预算弹窗没有确定按钮")):
        return "page_structure_changed"
    if "没有门店 wmPoiId" in body or "未找到直营美团账号配置" in body:
        return "store_mapping"
    if "timeout" in body.lower() or "超时" in body:
        return "timeout"
    return "execution_failed"


@contextmanager
def store_hard_timeout(task: dict):
    """Stop one stuck store from preventing every later store from running."""
    seconds = max(0, STORE_HARD_TIMEOUT_SECONDS)
    if seconds == 0 or not hasattr(signal, "SIGALRM"):
        yield
        return
    previous_handler = signal.getsignal(signal.SIGALRM)

    def raise_timeout(_signum, _frame):
        keyword = task.get("keyword") or task.get("store") or "未知门店"
        raise TimeoutError(f"单店执行超时：{keyword}，超过 {seconds} 秒")

    signal.signal(signal.SIGALRM, raise_timeout)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_handler)


def store_slug(task: dict) -> str:
    raw = str(task.get("keyword") or task.get("store") or task.get("sourceStore") or "store")
    slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "_", raw).strip("_")
    return slug or "store"


def save_failure_evidence(page, task: dict, stage: str) -> dict:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    prefix = EVIDENCE_DIR / f"{stamp}_{store_slug(task)}_{stage}"
    evidence = {
        "stage": stage,
        "text_path": "",
        "screenshot_path": "",
        "url": "",
    }
    try:
        evidence["url"] = page.url
    except Exception:
        pass
    try:
        text_path = prefix.with_suffix(".txt")
        text_path.write_text(page_text(page), encoding="utf-8")
        evidence["text_path"] = str(text_path.relative_to(WORKSPACE))
    except Exception:
        pass
    try:
        shot_path = prefix.with_suffix(".png")
        page.screenshot(path=str(shot_path), full_page=True, timeout=10000)
        evidence["screenshot_path"] = str(shot_path.relative_to(WORKSPACE))
    except Exception:
        pass
    return evidence


def read_budget(page) -> float | None:
    text = page_text(page)
    patterns = [
        r"(?:推广预算|每日预算)\s*(?:预算已耗尽|已消耗\s*\d+%)?\s*(\d+(?:\.\d+)?)\s*元",
        r"(?:推广预算|每日预算).*?\n(\d+(?:\.\d+)?)\n元",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.S)
        if match:
            return float(match.group(1))
    return None


def parse_money(value: str) -> float | None:
    text = str(value or "").replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def parse_current_day_spend(text: str, today_mmdd: str | None = None) -> float | None:
    """Read spend only when Meituan's live card is stamped with today's date."""
    expected_date = today_mmdd or time.strftime("%m-%d")
    date_match = re.search(r"今日\s+(\d{2}-\d{2})(?:\s+\d{1,2}:\d{2})?\s+更新", text)
    if not date_match or date_match.group(1) != expected_date:
        return None
    spend_match = re.search(r"推广花费\s*([0-9][0-9,.]*(?:\.\d+)?)\s*元", text, re.S)
    if not spend_match:
        return None
    return parse_money(spend_match.group(1))


def read_today_spend(page) -> float | None:
    return parse_current_day_spend(page_text(page))


def spent_exceeds_target_message(spend: float, target: float, current_budget: float | None) -> str:
    budget_text = f"{current_budget:g}元" if current_budget is not None else "当前页面预算"
    return f"今日已消耗{spend:g}元，超过目标预算{target:g}元；平台不允许下调到目标值，保留{budget_text}。"


def spent_exceeds_target(page, target: float) -> tuple[bool, float | None]:
    spend = read_today_spend(page)
    return bool(spend is not None and spend > target), spend


def wait_budget(page, *, timeout_seconds: int = 15) -> float | None:
    last_value = None
    for _ in range(timeout_seconds):
        value = read_budget(page)
        if value and value > 0:
            return value
        last_value = value
        time.sleep(1)
    return last_value


def setting_snapshot(page) -> dict:
    # The merchant shell contains no CPC controls. Inspect its loaded iframe;
    # a navigating/detached frame is temporary and must not abort the store.
    snapshots = []
    for frame in page.frames:
        try:
            snapshots.append(frame.evaluate(
"""() => {
            const text = document.body.innerText || '';
            const wrappers = [...document.querySelectorAll('.isomor-cpc-fresh-right-wrapper, [class*=right-wrapper]')]
                .map((el) => {
                    const rect = el.getBoundingClientRect();
                    return {
                        text: (el.innerText || '').trim(),
                        width: rect.width,
                        height: rect.height,
                        cursor: getComputedStyle(el).cursor,
                    };
                })
                .filter((item) => item.width > 0 && item.height > 0);
            const rangeMatch = text.match(/当前最终出价范围为\\s*([0-9.]+)~([0-9.]+)元/);
            return {
                text,
                wrappers,
                rangeMin: rangeMatch ? Number(rangeMatch[1]) : null,
                rangeMax: rangeMatch ? Number(rangeMatch[2]) : null,
            };
        }"""
            ))
        except Exception:
            continue
    return next((item for item in snapshots if item.get("wrappers")), snapshots[0] if snapshots else {})


def wait_setting_ready(page, *, timeout_seconds: int = 35) -> dict:
    last_snapshot = {}
    for _ in range(timeout_seconds):
        last_snapshot = setting_snapshot(page)
        budget = read_budget(page)
        range_max = last_snapshot.get("rangeMax")
        has_clickable_budget = any(
            ("预算" in wrapper.get("text", "") or "元" in wrapper.get("text", ""))
            and wrapper.get("cursor") == "pointer"
            for wrapper in last_snapshot.get("wrappers", [])
        )
        if budget and budget > 0 and has_clickable_budget:
            return last_snapshot
        if range_max and range_max > 0 and has_clickable_budget:
            return last_snapshot
        time.sleep(1)
    return last_snapshot


def click_visible_text(page, label: str) -> bool:
    for frame in page.frames:
        locator = frame.get_by_text(label)
        for index in range(locator.count()):
            item = locator.nth(index)
            try:
                if item.is_visible():
                    item.click(timeout=5000)
                    return True
            except Exception:
                pass
    return False


def dismiss_common_modals(page) -> None:
    # Close informational prompts in both the merchant shell and promo iframe.
    # Never click confirmation, enrolment, payment or security actions.
    for frame in page.frames:
        for label in ("稍后处理", "我知道了", "知道了", "已知悉"):
            try:
                locator = frame.get_by_text(label, exact=True)
                for index in range(min(locator.count(), 4)):
                    item = locator.nth(index)
                    if item.is_visible():
                        item.click(timeout=1500)
            except Exception:
                continue
        try:
            frame.evaluate(r"""() => {
                for (const modal of document.querySelectorAll('.roo-modal, [role="dialog"]')) {
                    const text = modal.innerText || '';
                    if (!text.includes('不准时出餐订单可豁免')) continue;
                    const cancel = [...modal.querySelectorAll('button, [role="button"]')]
                        .find(el => (el.innerText || '').replace(/\s/g, '') === '取消');
                    if (cancel) cancel.click();
                }
            }""")
        except Exception:
            pass


def task_store_aliases(task: dict) -> list[str]:
    aliases: list[str] = []
    for key in ("keyword", "store", "sourceStore"):
        value = str(task.get(key) or "").strip()
        if value:
            aliases.append(value)
    joined = " ".join(aliases)
    for suffix in ("店", "门店", "档口", "美食城"):
        for value in list(aliases):
            trimmed = value.replace(suffix, "").strip()
            if len(trimmed) >= 2:
                aliases.append(trimmed)
    for keyword in WM_POI_IDS:
        if keyword in joined:
            aliases.append(keyword)
    return list(dict.fromkeys(alias for alias in aliases if alias))


def select_headquarters_store(page, task: dict) -> str:
    aliases = task_store_aliases(task)
    if not aliases:
        raise RuntimeError("总部美团账号缺少可匹配的分门店关键词")
    close_budget_modal(page)
    hide_promo_invitation_overlay(page)
    dismiss_common_modals(page)
    selector = page.locator(".current-poi_31GHxd").first
    if selector.count() == 0:
        raise RuntimeError("总部美团页面没有找到“全部门店”选择器")
    current = ""
    try:
        current = selector.inner_text(timeout=3000).strip()
    except Exception:
        pass
    if current and any(alias in current for alias in aliases):
        return current
    selector.click(timeout=8000)
    # Meituan changes the popup placement class with the available viewport
    # (for example ``bottom`` became ``bottom-end``).  The stable container
    # class is ``roo-popup``; tying store discovery to the placement class
    # makes a healthy account look as if it has no stores.
    items = page.locator(".roo-popup li")
    for _ in range(20):
        if items.count() > 0:
            break
        time.sleep(0.5)
    available: list[str] = []
    for index in range(items.count()):
        item = items.nth(index)
        text = item.inner_text(timeout=3000).strip()
        available.append(text)
        if "全部门店" not in text and any(alias in text for alias in aliases):
            item.click(timeout=8000)
            for _ in range(20):
                time.sleep(0.5)
                try:
                    current = selector.inner_text(timeout=3000).strip()
                except Exception:
                    current = ""
                if current and any(alias in current for alias in aliases):
                    return current
            raise RuntimeError(f"点击门店 {text} 后，页面没有确认切换到目标门店")
    raise RuntimeError("总部美团门店下拉里没有匹配项：" + " / ".join(aliases) + "；可选：" + "；".join(available[:12]))


def open_headquarters_budget_page(context, task: dict):
    page = next((item for item in context.pages if item.url.startswith("https://e.waimai.meituan.com/")), None)
    created_page = page is None
    if page is None:
        page = context.new_page()
    page.goto("https://e.waimai.meituan.com/", wait_until="domcontentloaded", timeout=30000)
    time.sleep(5)
    selected = select_headquarters_store(page, task)
    dismiss_common_modals(page)
    for _ in range(20):
        if "门店推广" in page_text(page):
            break
        time.sleep(0.5)
    if "门店推广" not in page_text(page):
        raise RuntimeError(f"总部账号已切到分门店 {selected}，但页面没有出现门店推广入口")
    existing_pages = set(context.pages)
    if not click_visible_text(page, "门店推广"):
        raise RuntimeError(f"总部账号已切到分门店 {selected}，但点击门店推广失败")
    expected_wm_id = wm_poi_id(task)
    bridge_attempted = False
    for attempt in range(40):
        time.sleep(0.5)
        for candidate in reversed(context.pages):
            # A matching store id in an old tab does not refresh its auth token.
            # Only this navigation or a newly opened popup belongs to this task.
            if candidate is not page and candidate in existing_pages:
                continue
            promo_url = recent_promo_url_from_page(candidate)
            if promo_url and f"wmPoiId={expected_wm_id}" in promo_url:
                return candidate, candidate is not page, promo_url
        landing_url = recent_promo_landing_url_from_page(page)
        if landing_url:
            return page, created_page, landing_url
        routes = [page.url, *(frame.url for frame in page.frames)]
        reached_pc_bridge = any("waimaieapp.meituan.com/ad/v1/pc" in route for route in routes)
        if not bridge_attempted and (reached_pc_bridge or attempt >= 3):
            page.goto(
                headquarters_promo_bridge_url(expected_wm_id),
                wait_until="domcontentloaded",
                timeout=30000,
            )
            bridge_attempted = True
    raise RuntimeError(f"总部账号已切到分门店 {selected}，但门店推广预算页没有加载")


def hide_promo_invitation_overlay(page) -> None:
    """Hide only the marketing invitation locally, without accepting or declining it."""
    for frame in page.frames:
        frame.evaluate("""() => {
            // This image-only promotion invitation contains just “去看看”.
            // Restrict suppression to its known wrapper; preserve budget and
            // security dialogs and do not accept the promoted product.
            for (const invitation of document.querySelectorAll('.plant-type-modal-wrapper')) {
                if ((invitation.innerText || '').trim() !== '去看看') continue;
                const overlay = invitation.closest('.roo-modal.backdrop');
                if (overlay) overlay.style.setProperty('display', 'none', 'important');
            }
            for (const overlay of document.querySelectorAll('[class*="backdrop_"]')) {
                const text = overlay.innerText || '';
                if (text.includes('站外推广活动邀请您参加')
                    && text.includes('放弃资格') && text.includes('立即领取')) {
                    overlay.style.setProperty('display', 'none', 'important');
                }
            }
        }""")


def enter_dianjin(page, *, skip_when_restricted: bool = False) -> None:
    text = ""
    # The headquarters promo iframe can remain blank while its parent shell
    # completes the login handshake. Reloading during that window restarts the
    # handshake and turns a slow load into a persistent white page.
    for _ in range(PROMO_ENTRY_LOAD_TIMEOUT_SECONDS):
        text = page_text(page)
        if skip_when_restricted:
            check_promotion_restriction(promotion_restriction_text(page))
        if "点金推广" in text or ("推广设置" in text and ("推广预算" in text or "每日预算" in text)):
            break
        time.sleep(1)
    if "推广设置" in text and ("推广预算" in text or "每日预算" in text):
        return
    hide_promo_invitation_overlay(page)
    dismiss_common_modals(page)
    if not click_visible_text(page, "点金推广"):
        # New promo home also exposes the product through a hover submenu.
        for frame in page.frames:
            try:
                menu = frame.get_by_text("曝光进店", exact=True).first
                if menu.is_visible():
                    menu.hover(timeout=3000)
            except Exception:
                continue
        dismiss_common_modals(page)
        if not click_visible_text(page, "点金推广"):
            raise RuntimeError("没有可见的点金推广入口")
    for _ in range(15):
        time.sleep(1)
        text = page_text(page)
        if skip_when_restricted:
            check_promotion_restriction(promotion_restriction_text(page))
        if "推广设置" in text and ("推广预算" in text or "每日预算" in text):
            return
    raise RuntimeError("进入点金推广后没有预算区域")


def promo_navigation_url(target_url: str) -> str:
    """Open promo inner routes through the Meituan merchant shell.

    The authenticated ``waimaieapp`` route is an iframe route. Meituan can
    leave it as a blank page when it is opened as a top-level document, while
    the same route renders normally inside ``e.waimai.meituan.com``.
    """
    if target_url.startswith("https://waimaieapp.meituan.com/"):
        return f"https://e.waimai.meituan.com/#{target_url}"
    return target_url


def enter_dianjin_with_recovery(page, target_url: str, *, skip_when_restricted: bool = False) -> None:
    errors: list[str] = []
    recovery_url = promo_navigation_url(target_url)
    for attempt in range(3):
        try:
            if skip_when_restricted:
                enter_dianjin(page, skip_when_restricted=True)
            else:
                enter_dianjin(page)
            return
        except PromotionRestricted:
            raise
        except Exception as exc:
            if skip_when_restricted:
                check_promotion_restriction(str(exc))
            errors.append(str(exc))
            if attempt >= 2:
                break
            if page.url != recovery_url:
                page.goto(recovery_url, wait_until="domcontentloaded", timeout=30000)
            elif attempt == 0:
                page.reload(wait_until="domcontentloaded", timeout=30000)
            else:
                page.goto(recovery_url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(8)
    raise RuntimeError("没有可见的点金推广入口；重试后仍失败：" + "；".join(errors[-2:]))


def open_budget_modal(page) -> None:
    hide_promo_invitation_overlay(page)
    suppress_click_blocking_overlays(page)
    dismiss_budget_onboarding(page)
    suppress_click_blocking_overlays(page)

    def opened() -> bool:
        for frame in page.frames:
            try:
                if (
                    frame.get_by_text("预算设置").count() > 0
                    and frame.locator('input[type="number"]').count() > 0
                    and confirm_button_locator(page) is not None
                ):
                    return True
            except Exception:
                continue
        return False

    def try_dom_click(selector: str) -> bool:
        for frame in page.frames:
            try:
                count = frame.locator(selector).count()
            except Exception:
                continue
            for index in range(count):
                item = frame.locator(selector).nth(index)
                try:
                    if not item.is_visible():
                        continue
                    item.click(timeout=3000)
                    time.sleep(1)
                    if opened():
                        return True
                except Exception:
                    continue
        return False

    def budget_click_boxes() -> list[dict]:
        boxes: list[dict] = []
        for frame in page.frames:
            try:
                frame_boxes = frame.evaluate(
                    """() => {
                        const visible = (el) => {
                            const rect = el.getBoundingClientRect();
                            const style = getComputedStyle(el);
                            return rect.width > 0 && rect.height > 0
                                && style.display !== 'none'
                                && style.visibility !== 'hidden';
                        };
                        const boxes = [];
                        const lines = [
                            ...document.querySelectorAll(
                                '.isomor-cpc-fresh-budget-line, .isomor-cpc-fresh-budget-lines, [class*=budget]'
                            )
                        ];
                        for (const line of lines) {
                            const text = (line.innerText || '').trim();
                            if (!/(推广预算|每日预算|预算已耗尽|已消耗)/.test(text)) {
                                continue;
                            }
                            const candidates = [
                                ...line.querySelectorAll(
                                    '.isomor-cpc-fresh-right-wrapper, [class*=right-wrapper], [class*=cursor], [class*=arrow], [class*=action]'
                                )
                            ].filter(visible);
                            const target = candidates[0] || line;
                            if (!visible(target)) {
                                continue;
                            }
                            const rect = target.getBoundingClientRect();
                            boxes.push({x: rect.x, y: rect.y, w: rect.width, h: rect.height});
                        }
                        return boxes;
                    }"""
                )
            except Exception:
                continue
            boxes.extend(frame_boxes or [])
        return boxes

    if opened():
        return

    if opened():
        return

    for selector in [
        ".isomor-cpc-fresh-budget-number",
        ".isomor-cpc-fresh-used-wrapper",
        ".isomor-cpc-fresh-right-wrapper.isomor-cpc-cursor",
        ".isomor-cpc-fresh-budget-line .r2x-text",
    ]:
        suppress_click_blocking_overlays(page)
        if try_dom_click(selector):
            return

    for _ in range(4):
        for box in budget_click_boxes():
            page.mouse.click(box["x"] + box["w"] / 2, box["y"] + box["h"] / 2)
            time.sleep(1)
            if opened():
                return

    for label in ["推广预算", "每日预算"]:
        for frame in page.frames:
            locator = frame.get_by_text(label)
            for index in range(locator.count()):
                item = locator.nth(index)
                try:
                    if not item.is_visible():
                        continue
                    box = item.bounding_box()
                    if not box:
                        continue
                    for dx in [20, 120, 250, 340]:
                        page.mouse.click(box["x"] + dx, box["y"] + 8)
                        time.sleep(1)
                        if opened():
                            return
                except Exception:
                    pass
    raise RuntimeError("未打开预算设置弹窗，可能当前门店预算区域不可编辑")


def budget_input_locator(page):
    scored_candidates = []
    for frame in page.frames:
        try:
            candidates = frame.evaluate(
                """() => [...document.querySelectorAll('input[type="number"]')]
                    .map((el, index) => {
                        const rect = el.getBoundingClientRect();
                        const style = getComputedStyle(el);
                        const visible = rect.width > 0 && rect.height > 0
                            && style.display !== 'none'
                            && style.visibility !== 'hidden'
                            && !el.disabled
                            && !el.readOnly;
                        let text = '';
                        let node = el;
                        for (let depth = 0; node && depth < 8; depth += 1, node = node.parentElement) {
                            text += '\\n' + (node.innerText || '');
                        }
                        const dialog = el.closest('[role=dialog], [class*=dialog], [class*=modal], [class*=popover]');
                        const dialogText = dialog ? (dialog.innerText || '') : '';
                        const placeholder = el.getAttribute('placeholder') || '';
                        let score = 0;
                        if (dialogText.includes('预算设置')) score += 100;
                        if (dialogText.includes('预算')) score += 40;
                        if (text.includes('预算设置')) score += 60;
                        if (text.includes('推广预算') || text.includes('每日预算')) score += 30;
                        if (placeholder.includes('预算') || placeholder.includes('金额')) score += 20;
                        if (visible) score += 10;
                        return {index, visible, score, text, dialogText, placeholder};
                    })
                    .filter((item) => item.visible)
                    .sort((a, b) => b.score - a.score)"""
            )
        except Exception:
            continue
        for item in candidates:
            scored_candidates.append((int(item.get("score", 0)), frame, int(item["index"])))
    if not scored_candidates:
        raise RuntimeError("预算弹窗没有可见可编辑的数字输入框")
    scored_candidates.sort(key=lambda item: item[0], reverse=True)
    _, frame, index = scored_candidates[0]
    return frame.locator('input[type="number"]').nth(index)


def set_budget_input(input_box, value: str) -> tuple[str, str]:
    before = input_box.input_value(timeout=3000)
    input_box.click(timeout=3000)
    input_box.fill("")
    input_box.type(value, delay=35)
    input_box.evaluate(
        """(el, value) => {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) {
                setter.call(el, value);
            } else {
                el.value = value;
            }
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
            el.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true, key: 'Enter'}));
            el.blur();
        }""",
        value,
    )
    time.sleep(0.8)
    after = input_box.input_value(timeout=3000)
    return before, after


def close_budget_modal(page) -> None:
    # Escape does not dismiss Meituan's budget dialog. Use its own Cancel;
    # leaving it open blocks the next store selector and reuses stale form state.
    for frame in page.frames:
        try:
            dialogs = frame.locator('[role="dialog"], .roo-modal, [class*="modal"], [class*="dialog"]')
            for index in range(dialogs.count()):
                dialog = dialogs.nth(index)
                if not dialog.is_visible() or "预算设置" not in dialog.inner_text(timeout=1000):
                    continue
                cancel = dialog.get_by_text("取消", exact=True)
                for i in range(cancel.count()):
                    if cancel.nth(i).is_visible():
                        cancel.nth(i).click(timeout=3000)
                        time.sleep(0.3)
                        return
        except Exception:
            continue
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass


def trigger_form_dirty(page, input_box, value: str) -> None:
    try:
        input_box.evaluate(
            """(el, value) => {
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
                if (setter) setter.call(el, value);
                else el.value = value;
                for (const eventName of ['input', 'change', 'keyup', 'blur']) {
                    el.dispatchEvent(new Event(eventName, {bubbles: true}));
                }
            }""",
            value,
        )
    except Exception:
        pass
    try:
        radios = page.locator('input[type="radio"]')
        if radios.count() >= 2:
            first_checked = None
            for index in range(radios.count()):
                radio = radios.nth(index)
                if radio.is_checked(timeout=1000):
                    first_checked = index
                    break
            toggle_index = 1 if first_checked == 0 else 0
            radios.nth(toggle_index).click(force=True, timeout=2000)
            time.sleep(0.4)
            if first_checked is not None:
                radios.nth(first_checked).click(force=True, timeout=2000)
    except Exception:
        pass


def fill_budget_with_recovery(page, target: float) -> tuple[str, str, int]:
    value = str(int(target) if target.is_integer() else target)
    before = ""
    after = ""
    for attempt in range(1, INPUT_RETRY_ATTEMPTS + 1):
        input_box = budget_input_locator(page)
        try:
            before, after = set_budget_input(input_box, value)
        except Exception:
            before, after = "", ""
        if after and abs(float(after) - target) <= 0.01:
            return before, after, attempt
        trigger_form_dirty(page, input_box, value)
        time.sleep(0.8)
        try:
            after = input_box.input_value(timeout=3000)
            if after and abs(float(after) - target) <= 0.01:
                return before, after, attempt
        except Exception:
            pass
        if attempt < INPUT_RETRY_ATTEMPTS:
            close_budget_modal(page)
            time.sleep(1)
            open_budget_modal(page)
    raise RuntimeError(f"输入框未变为目标预算：{after or before}")


def confirm_button_locator(page):
    locator_specs = [
        # October 2026 budget v2 uses 保存设置 instead of 确定.
        lambda frame: frame.get_by_role("button", name=re.compile(r"^\s*保存设置\s*$")),
        lambda frame: frame.get_by_text("保存设置", exact=True),
        lambda frame: frame.get_by_role("button", name=re.compile(r"^\s*确定\s*$")),
        lambda frame: frame.get_by_text("确定", exact=True),
    ]
    for frame in page.frames:
        for locator_for in locator_specs:
            try:
                locator = locator_for(frame)
                count = locator.count()
            except Exception:
                continue
            for index in range(count):
                item = locator.nth(index)
                try:
                    if item.is_visible():
                        return item
                except Exception:
                    continue
    return None


def confirm_button_enabled(locator) -> bool:
    try:
        return locator.is_enabled(timeout=3000)
    except Exception:
        return True


def suppress_click_blocking_overlays(page) -> None:
    for frame in page.frames:
        try:
            frame.evaluate(
                """() => {
                    const selectors = [
                        '#J-imframe',
                        'iframe[name="J-imframe"]',
                        'iframe[id*="im" i]',
                        '[class*="im" i]',
                        '[class*="chat" i]',
                        '[class*="float" i]',
                        '[class*="service" i]'
                    ];
                    for (const selector of selectors) {
                        for (const el of document.querySelectorAll(selector)) {
                            const rect = el.getBoundingClientRect();
                            const style = getComputedStyle(el);
                            const fixed = style.position === 'fixed' || style.position === 'sticky';
                            const floating = fixed || Number(style.zIndex || 0) >= 1000;
                            if (rect.width > 0 && rect.height > 0 && floating) {
                                el.style.pointerEvents = 'none';
                                if (el.tagName === 'IFRAME') el.style.display = 'none';
                            }
                        }
                    }
                    // Operational-message drawers can cover the budget row even
                    // though the row remains visible in the DOM. Hide only the
                    // floating container locally; do not clear the message.
                    for (const el of document.querySelectorAll('body *')) {
                        const text = (el.innerText || '').trim();
                        if (!(text.includes('全部清除') && text.includes('消息已折叠'))) continue;
                        const rect = el.getBoundingClientRect();
                        const style = getComputedStyle(el);
                        const floating = style.position === 'fixed'
                            || style.position === 'absolute'
                            || Number(style.zIndex || 0) >= 100;
                        if (rect.width > 0 && rect.height > 0 && floating) {
                            el.style.pointerEvents = 'none';
                            el.style.visibility = 'hidden';
                        }
                    }
                }"""
            )
        except Exception:
            continue


def dismiss_budget_onboarding(page) -> bool:
    """Dismiss Meituan's first-use budget tour when it covers the budget row."""
    dismissed = False
    for _ in range(8):
        changed = False
        for frame in page.frames:
            try:
                action = frame.evaluate(
                    """() => {
                        const visible = (el) => {
                            const rect = el.getBoundingClientRect();
                            const style = getComputedStyle(el);
                            return rect.width > 0 && rect.height > 0
                                && style.display !== 'none'
                                && style.visibility !== 'hidden';
                        };
                        const hints = [...document.querySelectorAll('body *')].filter((el) => {
                            if (!visible(el)) return false;
                            const text = (el.innerText || '').trim();
                            return text.includes('此处填写您的每日预算')
                                || text.includes('保持流量稳定')
                                || (text.includes('下一步') && text.includes('每日预算'));
                        });
                        if (!hints.length) return '';
                        const hint = hints.sort((a, b) => {
                            const ar = a.getBoundingClientRect();
                            const br = b.getBoundingClientRect();
                            return ar.width * ar.height - br.width * br.height;
                        })[0];
                        let root = hint;
                        for (let depth = 0; root && depth < 8; depth += 1, root = root.parentElement) {
                            const close = [...root.querySelectorAll('button, [role=button], [class*=close], [class*=skip]')]
                                .find((el) => visible(el) && /^(×|关闭|跳过|我知道了)$/.test((el.innerText || el.getAttribute('aria-label') || '').trim()));
                            if (close) { close.click(); return 'close'; }
                        }
                        const next = [...document.querySelectorAll('button, [role=button]')]
                            .find((el) => visible(el) && /^(下一步|完成|我知道了)$/.test((el.innerText || '').trim()));
                        if (next) { next.click(); return 'next'; }
                        return '';
                    }"""
                )
            except Exception:
                continue
            if action:
                dismissed = True
                changed = True
                time.sleep(0.7)
                break
        if not changed:
            break
    return dismissed


def click_confirm_button(page, locator) -> str:
    suppress_click_blocking_overlays(page)
    try:
        locator.click(timeout=5000)
        return "普通点击确定"
    except Exception as first_exc:
        suppress_click_blocking_overlays(page)
        try:
            locator.click(timeout=5000, force=True)
            return f"强制点击确定（普通点击失败：{first_exc}）"
        except Exception:
            try:
                locator.evaluate("(el) => el.click()")
                return f"DOM 点击确定（普通点击失败：{first_exc}）"
            except Exception as dom_exc:
                raise RuntimeError(f"确定按钮点击失败：{first_exc}；DOM 兜底失败：{dom_exc}") from dom_exc


def read_committed_budget_after_save(page, target_url: str) -> float | None:
    try:
        close_budget_modal(page)
    except Exception:
        pass
    try:
        page.reload(wait_until="domcontentloaded", timeout=30000)
    except Exception:
        page.goto(promo_navigation_url(target_url), wait_until="domcontentloaded", timeout=30000)
    time.sleep(5)
    enter_dianjin_with_recovery(page, target_url)
    wait_setting_ready(page)
    return wait_budget(page)


def prepare_budget_form(page, target: float, target_url: str) -> tuple[str, str, int]:
    for attempt in range(2):
        open_budget_modal(page)
        values = fill_budget_with_recovery(page, target)
        button = confirm_button_locator(page)
        if button is None:
            raise RuntimeError("预算弹窗没有确定按钮")
        if confirm_button_enabled(button):
            return values
        compact = re.sub(r"\s+", "", page_text(page))
        if "0-0元" not in compact:
            raise RuntimeError("确定按钮禁用，目标预算未通过平台校验")
        if attempt == 0:
            close_budget_modal(page)
            page.reload(wait_until="domcontentloaded", timeout=30000)
            time.sleep(5)
            enter_dianjin_with_recovery(page, target_url)
            wait_setting_ready(page)
        else:
            raise RuntimeError("平台预算锁定：刷新并重新打开后仍提示请输入0-0元；需复核平台限制，不能判定为预算耗尽")
    raise RuntimeError("预算表单校验失败")


def confirm_budget_with_recovery(page, target: float, target_url: str = "") -> tuple[float | None, str]:
    confirm_button = confirm_button_locator(page)
    if confirm_button is None:
        raise RuntimeError("预算弹窗没有确定按钮")
    if not confirm_button_enabled(confirm_button):
        input_box = budget_input_locator(page)
        value = str(int(target) if target.is_integer() else target)
        trigger_form_dirty(page, input_box, value)
        time.sleep(1)
        confirm_button = confirm_button_locator(page) or confirm_button
    if not confirm_button_enabled(confirm_button):
        final_budget = read_budget(page)
        if final_budget is not None and abs(final_budget - target) <= 0.01:
            close_budget_modal(page)
            return final_budget, "确定按钮禁用，页面预算已是目标值"
        body = page_text(page)
        compact = body.replace(" ", "")
        if "请输入0-0元" in compact or ("输入金额过高" in compact and "0-0元" in compact):
            close_budget_modal(page)
            raise RuntimeError(
                f"平台预算锁定：预算弹窗限制请输入0-0元，无法自动设置目标预算 {target:g}；"
                f"当前页面预算={final_budget}"
            )
        raise RuntimeError(f"确定按钮禁用，且页面预算={final_budget}，目标={target}")
    click_message = click_confirm_button(page, confirm_button)
    time.sleep(3)
    if target_url:
        final_budget = read_committed_budget_after_save(page, target_url)
        return final_budget, f"已保存并刷新后读回确认，{click_message}"
    final_budget = read_budget(page)
    return final_budget, f"已保存并读回确认，{click_message}"


def execute_task(context, base_url: str, task: dict, *, commit: bool, preflight: bool = False) -> dict:
    if task_paused(task):
        return {"store": task.get("store"), "keyword": task.get("keyword"), "ok": True,
                "skipped": True, "failure_type": "user_paused", "message": task_control(task).get("reason")}
    control = task_control(task)
    skip_restricted = control.get("skipWhenRestricted", False)
    date = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    fixed_lunch_budget = task.get("period") == "午餐" and control.get("lunchBudgetFrom") and date >= control["lunchBudgetFrom"]
    requested_target = float(
        control["lunchBudget"]
        if fixed_lunch_budget
        else task.get("requestedTargetBudget", task["targetBudget"])
    )
    if not math.isfinite(requested_target) or requested_target <= 0:
        raise ValueError("目标预算必须是有效的正数")
    # Meituan CPC daily budgets have a 50 yuan platform minimum. Apply the
    # effective cap before preflight, spend checks, save and read-back alike.
    target = max(50.0, requested_target)
    try:
        wm_id = wm_poi_id(task)
    except RuntimeError:
        if not task.get("directMeituanAccountId"):
            raise
        wm_id = wm_poi_id_from_url(base_url)
        if not wm_id:
            wm_id = ""
    page = None
    created_page = False
    if not task.get("directMeituanAccountId"):
        # The token/acctId in a headquarters promo URL is tied to the currently
        # selected store. Reusing the previous store's authenticated URL and
        # replacing only wmPoiId can read or save the wrong store. Always switch
        # through the headquarters selector for every task and every retry.
        page, created_page, base_url = open_headquarters_budget_page(context, task)
        created_page = False
    target_url = url_for_store(base_url, wm_id) if wm_id else base_url
    if wm_id:
        for candidate in context.pages:
            urls = [candidate.url, *(frame.url for frame in candidate.frames)]
            if any(f"wmPoiId={wm_id}" in url for url in urls):
                text = page_text(candidate)
                if "推广设置" in text or "点金推广" in text:
                    page = candidate
                    break
    if page is None:
        page = context.new_page()
        created_page = True
    record = {
        "store": task.get("store"),
        "keyword": task.get("keyword"),
        "wmPoiId": wm_id,
        "directMeituanAccountId": task.get("directMeituanAccountId") or "",
        "targetBudget": target,
        "requestedTargetBudget": requested_target,
        "minimumBudgetApplied": target != requested_target,
        "ok": False,
    }
    try:
        close_budget_modal(page)
        if created_page:
            page.goto(promo_navigation_url(target_url), wait_until="domcontentloaded", timeout=30000)
            time.sleep(5)
        if skip_restricted:
            enter_dianjin_with_recovery(page, target_url, skip_when_restricted=True)
        else:
            enter_dianjin_with_recovery(page, target_url)
        ready = wait_setting_ready(page)
        if skip_restricted:
            check_promotion_restriction(promotion_restriction_text(page))
        if read_budget(page) in {None, 0} and ready.get("rangeMax") in {None, 0}:
            page.reload(wait_until="domcontentloaded", timeout=30000)
            time.sleep(5)
            enter_dianjin_with_recovery(page, target_url)
            wait_setting_ready(page)
        assert_promo_page_targets_task(page, task)
        record["beforeBudget"] = wait_budget(page)
        if preflight:
            try:
                open_budget_modal(page)
                input_box = budget_input_locator(page)
                record["beforeInput"] = input_box.input_value(timeout=3000)
                if confirm_button_locator(page) is None:
                    raise RuntimeError("预算弹窗没有确定按钮")
                if record["beforeBudget"] is None or abs(record["beforeBudget"] - target) > 0.01:
                    blocked, _ = spent_exceeds_target(page, target)
                    if not blocked:
                        prepare_budget_form(page, target, target_url)
            except Exception as exc:
                raise RuntimeError(f"预算前预检失败：{exc}") from exc
            finally:
                close_budget_modal(page)
            record["ok"] = True
            record["message"] = "预算前预检通过：点金页、预算弹窗和输入框可用，未保存修改"
            return record
        if not commit:
            record["ok"] = True
            record["message"] = "预览模式：已打开门店并读取当前预算，未保存修改"
            return record
        if record["beforeBudget"] is not None and abs(record["beforeBudget"] - target) <= 0.01:
            record["afterBudget"] = record["beforeBudget"]
            record["ok"] = True
            record["message"] = "页面预算已是目标值，无需重复保存"
            return record
        spend_blocked, today_spend = spent_exceeds_target(page, target)
        if spend_blocked:
            record["todaySpend"] = today_spend
            record["afterBudget"] = record["beforeBudget"]
            record["ok"] = True
            record["skipped"] = True
            record["failure_type"] = "spent_exceeds_target"
            record["message"] = spent_exceeds_target_message(float(today_spend), target, record["beforeBudget"])
            return record
        try:
            open_budget_modal(page)
        except RuntimeError:
            page.reload(wait_until="domcontentloaded", timeout=30000)
            time.sleep(5)
            enter_dianjin_with_recovery(page, target_url)
            wait_setting_ready(page)
            open_budget_modal(page)
        record["beforeInput"], record["afterInput"], record["inputAttempts"] = prepare_budget_form(page, target, target_url)
        final_budget, message = confirm_budget_with_recovery(page, target, target_url)
        assert_promo_page_targets_task(page, task)
        record["afterBudget"] = final_budget
        if final_budget is None or abs(final_budget - target) > 0.01:
            spend_blocked, today_spend = spent_exceeds_target(page, target)
            if spend_blocked:
                record["todaySpend"] = today_spend
                record["ok"] = True
                record["skipped"] = True
                record["failure_type"] = "spent_exceeds_target"
                record["message"] = spent_exceeds_target_message(float(today_spend), target, final_budget)
                return record
            raise RuntimeError(f"保存后预算={final_budget}，目标={target}")
        record["ok"] = True
        record["message"] = message
    except Exception as exc:
        record["error"] = str(exc)
        record["failure_type"] = classify_failure(str(exc))
        if skip_restricted:
            try:
                check_promotion_restriction(str(exc))
            except PromotionRestricted as restriction:
                exc = restriction
        if isinstance(exc, PromotionRestricted) and skip_restricted:
            record.update(ok=True, skipped=True, failure_type="promotion_restricted",
                          message=f"{task.get('keyword')}仍显示限流，按用户要求跳过，继续其他门店。")
        if record["failure_type"] == "platform_budget_locked":
            record["skipped"] = not preflight
            record["message"] = "平台表单限制 0-0 元，本次未保存；需复核平台状态，不能判定为预算耗尽。"
        if page is not None:
            record["evidence"] = save_failure_evidence(page, task, record["failure_type"])
    finally:
        if page is not None:
            close_budget_modal(page)
        if created_page:
            try:
                page.close()
            except Exception:
                pass
    return record


@account_access.serialized(lambda context, base_url, task, **kwargs: account_access.for_task(task))
def execute_task_with_store_retries(context, base_url: str, task: dict, *, commit: bool, preflight: bool) -> dict:
    attempts = max(2, STORE_RETRY_ATTEMPTS) if preflight or commit else 1
    last_record: dict | None = None
    probe = SimpleNamespace(url="", context=context)
    if not task.get('directMeituanAccountId'):
        auth_guard.begin_page_attempt(probe)
    for attempt in range(1, attempts + 1):
        try:
            if not task.get('directMeituanAccountId'):
                auth_guard.require_access('美团')
            with store_hard_timeout(task):
                record = execute_task(context, base_url, task, commit=commit, preflight=preflight)
        except Exception as exc:
            record = dict(store=task.get('store'), keyword=task.get('keyword'),
                          targetBudget=task.get('targetBudget'),
                          directMeituanAccountId=task.get('directMeituanAccountId') or '',
                          ok=False, error=str(exc), failure_type=classify_failure(str(exc)))
        record["attempt"] = attempt
        last_record = record
        if not task.get('directMeituanAccountId'):
            challenge = auth_guard.current_meituan_challenge(probe)
            if challenge is not None:
                auth_guard.block('美团', '美团预算执行遇到安全验证', challenge.url)
                try:
                    challenge.bring_to_front()
                except Exception:
                    pass
                if not record.get('ok'):
                    record.update(failure_type='auth_block', error='美团安全验证等待人工处理，停止总部门店自动重试。')
        if record.get("ok"):
            return record
        if record.get("failure_type") == "auth_block" and not task.get('directMeituanAccountId'):
            auth_guard.block('美团', str(record.get('error') or '美团预算遇到安全验证'))
        if record.get("failure_type") in {"auth_block", "store_mapping", "page_structure_changed", "platform_budget_locked"}:
            return record
        print(f"门店级重试：{task.get('keyword')} 第 {attempt}/{attempts} 次失败：{record.get('error')}", flush=True)
        if attempt < attempts:
            time.sleep(5)
    return last_record or {"ok": False, "error": "未执行", "failure_type": "execution_failed"}


def context_for_task(
    playwright,
    contexts: dict[str, object],
    launched_contexts: list[object],
    task: dict,
    direct_accounts: dict[str, dict],
    *,
    allow_recovery: bool = False,
):
    account_id = task.get("directMeituanAccountId") or ""
    if not account_id:
        debug_port = int(os.environ.get("MEITUAN_HEADQUARTERS_DEBUG_PORT", "9222"))
        endpoint = f"http://127.0.0.1:{debug_port}"
        if endpoint not in contexts:
            if not cdp_available(debug_port):
                raise RuntimeError(f"总部美团账号 CDP 端口不可用：{debug_port}")
            browser = connect_cdp_browser(playwright, endpoint, recover_stalled=allow_recovery)
            contexts[endpoint] = browser.contexts[0] if browser.contexts else browser.new_context()
        return contexts[endpoint]

    account = direct_accounts.get(account_id)
    if not account:
        raise RuntimeError(f"未找到直营美团账号配置：{account_id}")
    debug_port = account.get("debug_port")
    if not debug_port:
        raise RuntimeError(f"直营美团账号未配置 debug_port：{account_id}")
    endpoint = f"http://127.0.0.1:{int(debug_port)}"
    if endpoint not in contexts:
        browser = connect_store_browser(playwright, account, allow_recovery=allow_recovery)
        contexts[endpoint] = browser.contexts[0] if browser.contexts else browser.new_context()
    return contexts[endpoint]


def recent_promo_url_from_context(context) -> str | None:
    for page in reversed(context.pages):
        candidates = [page.url]
        candidates.extend(frame.url for frame in page.frames)
        for candidate in candidates:
            if is_budget_promo_url(candidate):
                return candidate
    return None


def recent_authenticated_budget_url_from_context(context) -> str | None:
    for page in reversed(context.pages):
        candidates = [page.url]
        candidates.extend(frame.url for frame in page.frames)
        for candidate in candidates:
            if is_budget_promo_url(candidate) and "token=" in candidate and "acctId=" in candidate:
                return candidate
    return None


def recent_promo_url_from_page(page) -> str | None:
    candidates = [page.url]
    candidates.extend(frame.url for frame in page.frames)
    for candidate in candidates:
        if is_budget_promo_url(candidate):
            return candidate
    return None


def recent_promo_landing_url_from_page(page) -> str | None:
    candidates = [page.url]
    candidates.extend(frame.url for frame in page.frames)
    for candidate in candidates:
        if "waimaieapp.meituan.com/ad/v1/rpc" in candidate and "isomor_recharge" not in candidate:
            return candidate
    return None


def is_budget_promo_url(candidate: str) -> bool:
    if "waimaieapp.meituan.com/ad/v1/rpc" not in candidate or "isomor_recharge" in candidate:
        return False
    return "isomor_cpc" in candidate or ("token=" in candidate and "acctId=" in candidate)


def configured_meituan_promo_url() -> str | None:
    value = os.environ.get("MEITUAN_PROMO_BASE_URL", "").strip()
    return value or None


def resolve_default_base_url() -> str:
    return configured_meituan_promo_url() or recent_meituan_promo_url() or MEITUAN_PROMO_FALLBACK_URL


def load_direct_promo_url_cache() -> dict[str, str]:
    try:
        payload = json.loads(DIRECT_PROMO_URL_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    urls = payload.get("urls") if isinstance(payload, dict) else {}
    return urls if isinstance(urls, dict) else {}


def save_direct_promo_url_cache(account_id: str, promo_url: str) -> None:
    if not account_id or not promo_url:
        return
    urls = load_direct_promo_url_cache()
    urls[account_id] = promo_url
    DIRECT_PROMO_URL_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    DIRECT_PROMO_URL_CACHE_PATH.write_text(
        json.dumps(
            {
                "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "urls": urls,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def open_direct_promo_url(context, account: dict) -> str:
    account_id = str(account.get("id") or "")
    page = context.new_page()
    try:
        page_url = ((account.get("pages") or {}).get("promo_balance")) or ""
        if page_url:
            page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
            for _ in range(30):
                time.sleep(1)
                promo_url = recent_promo_url_from_page(page) or recent_promo_url_from_context(context)
                if promo_url:
                    save_direct_promo_url_cache(account_id, promo_url)
                    return promo_url
        home_url = ((account.get("pages") or {}).get("home")) or "https://e.waimai.meituan.com/"
        for _ in range(2):
            page.goto(home_url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(6)
            click_visible_text(page, "门店推广")
            for _ in range(18):
                time.sleep(1)
                promo_url = recent_promo_url_from_context(context)
                if promo_url:
                    save_direct_promo_url_cache(account_id, promo_url)
                    return promo_url
            page.reload(wait_until="domcontentloaded", timeout=30000)
    finally:
        try:
            page.close()
        except Exception:
            pass
    raise RuntimeError(f"直营美团账号未能打开点金推广内层页面：{account.get('id')}")


def base_url_for_task(default_base_url: str, task: dict, direct_accounts: dict[str, dict], context=None) -> str:
    account_id = task.get("directMeituanAccountId") or ""
    if not account_id:
        if context is not None:
            return recent_promo_url_from_context(context) or default_base_url
        return default_base_url
    account = direct_accounts.get(account_id)
    if context is not None:
        cached_url = recent_promo_url_from_context(context) or load_direct_promo_url_cache().get(account_id)
        if cached_url:
            return cached_url
        try:
            return open_direct_promo_url(context, account or {})
        except Exception:
            page_url = ((account or {}).get("pages") or {}).get("promo_balance")
            if page_url:
                return page_url
            raise
    page_url = ((account or {}).get("pages") or {}).get("promo_balance")
    if not page_url:
        raise RuntimeError(f"直营美团账号未配置 promo_balance 页面：{account_id}")
    return page_url


def write_run_log(output: Path, period: str, requested_period: str, mode: str, results: list[dict], *, partial: bool, preflight: bool = False) -> None:
    output.write_text(
        json.dumps(
            {
                "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "period": period,
                "requestedPeriod": requested_period,
                "mode": mode,
                "preflight": preflight,
                "partial": partial,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def write_preflight_result(output: Path, period: str, results: list[dict]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "period": period,
                "successfulKeywords": [item.get("keyword") for item in results if item.get("ok") and item.get("keyword")],
                "failed": [
                    {
                        "keyword": item.get("keyword"),
                        "store": item.get("store"),
                        "failure_type": item.get("failure_type") or "execution_failed",
                        "error": item.get("error") or item.get("message") or "",
                    }
                    for item in results
                    if not item.get("ok") and not item.get("skipped")
                ],
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )


@contextmanager
def headquarters_batch_access(tasks):
    has_headquarters_tasks = any(not task.get("directMeituanAccountId") for task in tasks)
    if not account_access.production_enabled() or not has_headquarters_tasks:
        yield
        return

    wait_seconds = max(0, int(os.environ.get("MEITUAN_BUDGET_BATCH_LOCK_WAIT_SECONDS", "300")))
    print(
        f"获取美团总部账号批次锁，最多等待 {wait_seconds} 秒；获取后本批门店串行完成。",
        flush=True,
    )
    with account_access.Coordinator().lease(
        account_access.HEADQUARTERS,
        wait_seconds=wait_seconds,
        priority="budget",
    ):
        print("已取得美团总部账号批次锁。", flush=True)
        yield


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--period", default="auto", choices=["auto", "午餐", "晚餐"])
    parser.add_argument("--mode", default="commit", choices=["preview", "commit"])
    parser.add_argument("--limit", default="all", help="执行数量；默认 all。预览时可用 1 快速验证。")
    parser.add_argument("--stores", default="", help="只执行指定门店关键词，逗号分隔，例如：第3档口,川湘府")
    parser.add_argument("--preflight", action="store_true", help="正式提交前只读预检：打开点金页、预算弹窗和输入框，但不保存。")
    parser.add_argument("--preflight-result-output", default="", help="把预检通过/失败门店写入指定 JSON，供整批任务隔离失败门店。")
    parser.add_argument("--override-budget", type=int, default=0, help="受控单店临时预算覆盖（元，50~500），仅限 --stores 精确匹配唯一1店，不修改模板配置。")
    parser.add_argument("--result-json", default="", help="可选：把本次执行结果写入指定 JSON 文件供受控执行器精确读取。")
    args = parser.parse_args()
    os.environ["MEITUAN_ACCOUNT_PRIORITY"] = "budget"
    period = resolve_period(args.period)
    commit = args.mode == "commit" and not args.preflight

    direct_accounts = load_direct_meituan_accounts()

    tasks = load_tasks(period)
    if args.stores.strip():
        keywords = [item.strip() for item in args.stores.split(",") if item.strip()]
        tasks = [
            task for task in tasks
            if any(keyword in " ".join(str(task.get(key, "")) for key in ["keyword", "store", "sourceStore"]) for keyword in keywords)
        ]
        if not tasks:
            raise RuntimeError(f"没有匹配到指定门店：{args.stores}")
    if args.override_budget:
        if not (50 <= args.override_budget <= 500):
            raise RuntimeError(f"--override-budget 超出 50~500 元安全范围：{args.override_budget}")
        if not args.stores.strip() or len(tasks) != 1:
            raise RuntimeError(f"--override-budget 仅允许在 --stores 精确匹配唯一 1 家门店时使用（当前匹配 {len(tasks)} 家）")
        tasks[0] = dict(tasks[0], targetBudget=args.override_budget)
    if args.limit != "all":
        try:
            limit = int(args.limit)
        except ValueError as exc:
            raise RuntimeError("--limit 必须是 all 或正整数") from exc
        if limit < 1:
            raise RuntimeError("--limit 必须是 all 或正整数")
        tasks = tasks[:limit]
    base_url = resolve_default_base_url()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    output = LOG_DIR / f"meituan_cdp_{period}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    partial_output = output.with_suffix(".partial.json")
    results = []
    with sync_playwright() as playwright:
        contexts: dict[str, object] = {}
        launched_contexts: list[object] = []
        try:
            try:
                with headquarters_batch_access(tasks):
                    for task in tasks:
                        try:
                            account_id = task.get("directMeituanAccountId") or ""
                            if not account_id:
                                auth_guard.require_access("美团")
                            account_label = f" [{account_id}]" if account_id else ""
                            print(f"{task.get('keyword')} -> {task.get('targetBudget')} ({args.mode}){account_label}", flush=True)
                            with store_hard_timeout(task):
                                context = context_for_task(
                                    playwright, contexts, launched_contexts, task, direct_accounts,
                                    allow_recovery=args.preflight,
                                )
                                task_base_url = base_url_for_task(base_url, task, direct_accounts, context)
                            result = execute_task_with_store_retries(context, task_base_url, task, commit=commit, preflight=args.preflight)
                            results.append(result)
                            if not result.get("ok"):
                                print(
                                    f"失败：{task.get('keyword')}：{result.get('failure_type') or 'execution_failed'}：{result.get('error')}",
                                    flush=True,
                                )
                        except Exception as exc:
                            if not task.get("directMeituanAccountId") and auth_guard.is_auth_failure(exc):
                                auth_guard.block("美团", str(exc))
                            results.append({
                                "store": task.get("store"),
                                "keyword": task.get("keyword"),
                                "directMeituanAccountId": task.get("directMeituanAccountId") or "",
                                "targetBudget": task.get("targetBudget"),
                                "ok": False,
                                "error": str(exc),
                                "failure_type": classify_failure(str(exc)),
                            })
                            print(f"失败：{task.get('keyword')}：{exc}", flush=True)
                        finally:
                            write_run_log(partial_output, period, args.period, args.mode, results, partial=True, preflight=args.preflight)
                            if args.preflight_result_output:
                                write_preflight_result(Path(args.preflight_result_output).expanduser(), period, results)
            except account_access.AccountAccessError as exc:
                failure_type = getattr(exc, "code", "coordination_error")
                message = f"美团总部账号批次锁未取得，本批未执行：{exc}"
                print(message, flush=True)
                for task in tasks:
                    results.append({
                        "store": task.get("store"),
                        "keyword": task.get("keyword"),
                        "directMeituanAccountId": task.get("directMeituanAccountId") or "",
                        "targetBudget": task.get("targetBudget"),
                        "ok": False,
                        "error": message,
                        "failure_type": failure_type,
                    })
                write_run_log(partial_output, period, args.period, args.mode, results, partial=True, preflight=args.preflight)
                if args.preflight_result_output:
                    write_preflight_result(Path(args.preflight_result_output).expanduser(), period, results)
        finally:
            for context in launched_contexts:
                try:
                    context.close()
                except Exception:
                    pass

    write_run_log(output, period, args.period, args.mode, results, partial=False, preflight=args.preflight)
    if args.result_json:
        write_run_log(Path(args.result_json).expanduser(), period, args.period, args.mode, results, partial=False, preflight=args.preflight)
    if args.preflight_result_output:
        write_preflight_result(Path(args.preflight_result_output).expanduser(), period, results)
    ok_count = sum(1 for item in results if item.get("ok"))
    skipped_count = sum(1 for item in results if item.get("skipped"))
    fail_count = sum(1 for item in results if not item.get("ok") and not item.get("skipped"))
    print(f"美团预算执行日志：{output}")
    if skipped_count:
        print(f"任务数：{len(results)}，成功：{ok_count}，跳过：{skipped_count}，失败：{fail_count}")
    else:
        print(f"任务数：{len(results)}，成功：{ok_count}，失败：{fail_count}")
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
