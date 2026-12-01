#!/usr/bin/env python3
"""Force Eleme's daily Chrome session back to the headquarters/all-store context."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs" / "dianjin_automation"
LATEST_OUTPUT = OUTPUT_DIR / "eleme_headquarters_context_latest.json"
GROUP_ID = "93331264"
PIVOT_SHOP_ID = "524321320"
PIVOT_SCOPE = "熊小小牛排饭POKEBEAR(万象城店)"
NATIONWIDE_SCOPE = "熊小小牛排饭pokebear（全国）"
NEUTRAL_CONTEXT_URL = "https://melody.shop.ele.me/app"
PROMOTION_URL = (
    "https://r.ele.me/doujin-isv-manage/index.html?__path__=eleCpcChain/oldBranch"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--debug-url",
        default=os.environ.get("ELEME_CDP_DEBUG_URL", "http://127.0.0.1:9222"),
    )
    parser.add_argument("--preview", required=True, help="预算执行预览 JSON")
    parser.add_argument("--wait-ms", type=int, default=5_000)
    parser.add_argument("--output", default=str(LATEST_OUTPUT))
    return parser.parse_args()


def expected_shop_ids(preview_path: Path) -> list[str]:
    payload = json.loads(preview_path.read_text(encoding="utf-8"))
    ids = {
        str(item.get("shopId") or "").strip()
        for item in payload.get("rows") or []
        if str(item.get("shopId") or "").strip()
    }
    if not ids:
        raise RuntimeError(f"预算预览没有 shopId：{preview_path}")
    return sorted(ids)


def visible_locator(locator):
    for index in range(locator.count()):
        candidate = locator.nth(index)
        if candidate.is_visible():
            return candidate
    return None


def has_visible_switcher(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => Array.from(document.querySelectorAll('div[class*="shopSwitcher"]'))
                  .some((element) => {
                    const rect = element.getBoundingClientRect();
                    const style = getComputedStyle(element);
                    return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
                  })"""
            )
        )
    except Exception:
        return False


def selected_scopes(page) -> list[str]:
    labels = page.locator('div[class*="shopSwitcher"]:visible').all_inner_texts()
    return [label.split("\n", 1)[0].split("|", 1)[0].strip() for label in labels]


def wait_for_scope(page, expected: str) -> None:
    # The switcher can change scope while the dashboard stays on a generic route.
    current: list[str] = []
    for _ in range(60):
        current = selected_scopes(page)
        if expected.casefold() in {label.casefold() for label in current}:
            return
        page.wait_for_timeout(500)
    raise RuntimeError(f"门店切换未确认：期望{expected}，当前{'、'.join(current) or '未显示'}")


def open_switcher(page):
    groups = page.locator(f'li[data-value="{GROUP_ID}"], li[data-value$="/BRAND_ROOT:{GROUP_ID}"]')
    switcher = page.locator('div[class*="shopSwitcher"]:visible').first
    menu = page.locator('[class*="orgTreePopup"]:visible')
    switcher.wait_for(state="visible", timeout=45_000)
    # The shell can show the trigger before its click handler is attached.
    # Retry the click only while the dropdown is closed.
    for _ in range(2):
        group = visible_locator(groups)
        if group is not None:
            return group
        if menu.count() == 0:
            switcher.click()
        for _ in range(25):
            page.wait_for_timeout(200)
            group = visible_locator(groups)
            if group is not None:
                return group
    raise RuntimeError(f"门店切换器未加载全国集团：{GROUP_ID}")


def choose_context(page, value: str, expected_url_pattern: str | re.Pattern[str] | None) -> None:
    group = open_switcher(page)
    # The cascader can reopen on another legal entity/region. Select the
    # nationwide group in the left column first so its store options are
    # actually populated in the right column.
    group_value = group.get_attribute("data-value")
    group.click()
    page.wait_for_timeout(700)
    if group_value != GROUP_ID:
        target_id = value.rsplit("__RC_CASCADER_SPLIT__", 1)[-1]
        if target_id == GROUP_ID:
            # Brand children are populated asynchronously; a fixed 700ms delay
            # can falsely report a missing nationwide option on a valid account.
            option = None
            for _ in range(25):
                option = visible_locator(page.locator(f'li[data-value="{group_value}__RC_CASCADER_SPLIT__{group_value}:all"]'))
                if option is not None:
                    break
                page.wait_for_timeout(200)
        else:
            option = visible_locator(page.locator(f'li[data-value$="/SHOP:{target_id}"]'))
            regions = page.locator('li[data-value]').evaluate_all(
                "els => els.map(x => x.getAttribute('data-value')).filter(v => /\\/BRANCH:\\d+$/.test(v))"
            )
            for region in regions:
                if option is not None:
                    break
                page.locator(f'li[data-value="{region}"]').click()
                page.wait_for_timeout(700)
                option = visible_locator(page.locator(f'li[data-value$="/SHOP:{target_id}"]'))
    else:
        option = visible_locator(page.locator(f'li[data-value="{value}"]'))
    if option is None:
        raise RuntimeError(f"门店切换器没有找到上下文：{value}")
    option.click()
    # Third-party assets can keep the full load event pending after the
    # business document and selected route are ready. Callers still validate
    # the selected organization and required business data before using it.
    if expected_url_pattern is not None:
        page.wait_for_url(expected_url_pattern, wait_until="domcontentloaded", timeout=30_000)
    page.wait_for_timeout(1_500)


def extract_shop_ids(page) -> set[str]:
    ids: set[str] = set()
    for text in page.locator("tbody tr").all_inner_texts():
        ids.update(re.findall(r"ID[：:]\s*(\d+)", text))
    return ids


def clear_store_search(page) -> None:
    candidates = page.locator('input[placeholder*="门店"], input[placeholder*="搜索"]')
    search = visible_locator(candidates)
    if search is None:
        return
    search.fill("")
    search.press("Enter")
    page.wait_for_timeout(1_500)


def wait_for_store_rows(page, previous: set[str] | None = None) -> set[str]:
    # Pagination selection changes before the asynchronous table request ends.
    # A fixed two-second sleep can read page one twice and falsely report 10/16.
    current: set[str] = set()
    for _ in range(30):
        current = extract_shop_ids(page)
        loading = page.locator('.ant-spin-spinning').count() > 0
        if current and not loading and (previous is None or current != previous):
            return current
        page.wait_for_timeout(500)
    raise RuntimeError("门店列表加载超时，未确认翻页后的门店数据，拒绝执行预算")


def collect_all_shop_ids(page) -> set[str]:
    clear_store_search(page)
    first_page_ids = wait_for_store_rows(page)
    page_two = visible_locator(page.locator(".ant-pagination-item-2"))
    if page_two is None:
        return first_page_ids
    page_two.click()
    try:
        second_page_ids = wait_for_store_rows(page, first_page_ids)
    finally:
        page_one = visible_locator(page.locator(".ant-pagination-item-1"))
        if page_one is not None:
            page_one.click()
            page.wait_for_timeout(800)
    return first_page_ids | second_page_ids


def write_result(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    output_path = Path(args.output)
    expected = expected_shop_ids(Path(args.preview))
    result: dict[str, Any] = {
        "ok": False,
        "checkedAt": datetime.now().astimezone().isoformat(),
        "debugUrl": args.debug_url,
        "expectedCount": len(expected),
        "expectedShopIds": expected,
    }
    helper = None
    helper_owned = False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(args.debug_url)
            if not browser.contexts:
                raise RuntimeError("日常 Chrome 没有可用浏览器上下文")
            context = browser.contexts[0]
            helper = next(
                (
                    page
                    for page in context.pages
                    if "melody.shop.ele.me/app/" in page.url and has_visible_switcher(page)
                ),
                None,
            )
            if helper is None:
                helper = next(
                    (page for page in context.pages if "melody.shop.ele.me" in page.url),
                    None,
                )
                if helper is None:
                    helper = context.new_page()
                    helper_owned = True
                # A stale chain/shop URL can render “无效店铺” without the
                # switcher. The neutral app entry restores the account-level
                # selector before we choose the nationwide group.
                helper.goto(NEUTRAL_CONTEXT_URL, wait_until="domcontentloaded", timeout=90_000)
                helper.wait_for_timeout(args.wait_ms)

            # A no-op click on “全部” does not refresh Eleme's organization token.
            # Force a real transition through one store, then return to headquarters.
            choose_context(
                helper,
                f"{GROUP_ID}__RC_CASCADER_SPLIT__{PIVOT_SHOP_ID}",
                None,
            )
            wait_for_scope(helper, PIVOT_SCOPE)
            choose_context(
                helper,
                f"{GROUP_ID}__RC_CASCADER_SPLIT__{GROUP_ID}",
                None,
            )
            wait_for_scope(helper, NATIONWIDE_SCOPE)

            promotion = next(
                (page for page in context.pages if "doujin-isv-manage/index.html" in page.url),
                None,
            )
            if promotion is None:
                promotion = context.new_page()
            promotion.goto(PROMOTION_URL, wait_until="domcontentloaded", timeout=90_000)
            promotion.wait_for_timeout(args.wait_ms)
            body = promotion.locator("body").inner_text()
            if "系统被限流" in body:
                raise RuntimeError("完成单店→全部校准后，旧批量页仍返回系统被限流")
            if "未登录" in body or "/login" in promotion.url:
                raise RuntimeError("完成总部上下文校准后，旧批量页显示未登录")

            actual = sorted(collect_all_shop_ids(promotion))
            missing = sorted(set(expected) - set(actual))
            if missing:
                raise RuntimeError(
                    f"旧批量页门店不完整：期望 {len(expected)} 家，实际匹配 "
                    f"{len(set(expected) & set(actual))} 家，缺少 {','.join(missing)}"
                )

            result.update(
                ok=True,
                actualCount=len(actual),
                actualShopIds=actual,
                missingShopIds=[],
                message=f"总部上下文校准成功，旧批量页已核对 {len(expected)} 家门店",
            )
            browser.close()
    except Exception as exc:
        result.update(error=str(exc))
    finally:
        if helper is not None and helper_owned:
            try:
                helper.close()
            except Exception:
                pass
        write_result(output_path, result)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 71


if __name__ == "__main__":
    sys.exit(main())
