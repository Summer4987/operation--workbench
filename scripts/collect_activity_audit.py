#!/usr/bin/env python3
"""双平台（美团 / 淘宝闪购）门店活动只读巡检采集器。

仅在 Mac mini 生产主机运行（通过已有 Chrome CDP 会话做 100% 只读巡检）：
- 绝不执行任何创建、修改、保存、删除、作废、延期、报名或退出操作。
- 默认避开午/晚推广调价高峰（10:00-13:15、16:15-20:15）。
- 淘宝闪购严格持 eleme_browser_lock 并核对“熊小小牛排饭pokebear（全国）”范围。
- 产出脱敏只读快照 outputs/activity_audit/days/<昨日>.json 与 latest.json，供 AI 运营经理分析使用。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("OPERATION_ROOT") or Path(__file__).resolve().parents[1])
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import activity_audit_parser as parser_mod  # noqa: E402
from eleme_browser_lock import browser_lock  # noqa: E402

TZ_SHANGHAI = timezone(timedelta(hours=8))
OUTPUT_DIR = ROOT / "outputs" / "activity_audit"
DAYS_DIR = OUTPUT_DIR / "days"
LATEST_PATH = OUTPUT_DIR / "latest.json"
NOTIFY_SCRIPT = ROOT / "scripts" / "ops_notify.py"

MEITUAN_HQ_PORT = 9222
ELEME_PORT = 9223
MEITUAN_DIRECT_PORTS: tuple[tuple[int, str], ...] = (
    (19223, "朝阳门"),
    (19224, "银泰城"),
    (19225, "万象城"),
    (19226, "金融城"),
)

MEITUAN_MY_URL = "https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/wmactpc/my"
MEITUAN_DATA_URL = "https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/wmact/pc/actData.html"
ELEME_MY_URL = "https://melody.shop.ele.me/app/chain/93331264/activity__plantform#app.chainshop.activity.plantform"
ELEME_HOME_URL = "https://melody.shop.ele.me/app/chain/93331264/activity__self#app.chainshop.activity.self"
ELEME_DASH_URL = "https://melody.shop.ele.me/app/chain/93331264/dashboard#app.chainshop.dashboard"
ELEME_NATIONWIDE_LABEL = "熊小小牛排饭pokebear（全国）"

AUTH_MARKERS = (
    "账号登录",
    "验证码登录",
    "安全验证",
    "扫码登录",
    "拖动滑块",
    "请先登录",
    "请重新登录",
    "登录已失效",
    "身份核实",
)


def now_shanghai() -> datetime:
    return datetime.now(TZ_SHANGHAI)


def is_peak_window(dt: datetime) -> bool:
    hm = dt.hour * 60 + dt.minute
    return (10 * 60 <= hm <= 13 * 60 + 15) or (16 * 60 + 15 <= hm <= 20 * 60 + 15)


def check_auth_block(page) -> str:
    url = page.url or ""
    if "verify.meituan.com" in url or "/login" in url:
        return f"需要人工登录或验证（{url[:80]}）"
    try:
        sample = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 1500)")
    except Exception:
        return ""
    for marker in AUTH_MARKERS:
        if marker in sample:
            return f"页面出现“{marker}”，已停止只读采集"
    return ""


def _open_meituan_frame(page, url: str, frame_substr: str, ready_token: str, wait_rounds: int = 28):
    page.goto("about:blank")
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    for _ in range(wait_rounds):
        page.wait_for_timeout(400)
        reason = check_auth_block(page)
        if reason:
            raise RuntimeError(reason)
        for f in page.frames:
            if f != page.main_frame and frame_substr in f.url:
                try:
                    t = f.evaluate("() => (document.body ? document.body.innerText : '')")
                    if ready_token in t:
                        page.wait_for_timeout(700)
                        return f
                except Exception:
                    pass
    return None


def _select_all_hq_stores(page, bf) -> None:
    txt = bf.evaluate("() => (document.body ? document.body.innerText : '')")
    if "已选12个门店" in txt:
        return
    bf.locator("text=去修改").first.click(timeout=3000)
    page.wait_for_timeout(1800)
    bf.locator('label:has-text("全选")').first.click(timeout=2000)
    page.wait_for_timeout(700)
    bf.locator('button:has-text("确定")').last.click(timeout=2000)
    page.wait_for_timeout(3000)


def collect_meituan_hq(biz_date: str, config_date: str) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    from playwright.sync_api import sync_playwright
    from meituan_headquarters_context import ensure_headquarters_scope

    errors: list[str] = []
    hq_summary: dict[str, Any] = {}
    per_store: dict[str, dict[str, Any]] = {}

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{MEITUAN_HQ_PORT}")
        ctx = browser.contexts[0]
        page = ctx.new_page()
        try:
            # 0. 先确保 9222 处于“全部门店”总部上下文（避免被前置单店任务停留在某分店）
            ensure_headquarters_scope(page)
            # 1. 总部自营销批量明细：满减、减配送费、门店新客立减、优惠券、1对1急送
            texts: dict[str, str] = {}
            for atype in ("满减活动", "减配送费", "门店新客立减", "优惠券", "1对1急送"):
                try:
                    bf = _open_meituan_frame(page, MEITUAN_MY_URL, "wmact/pc/batch/my.html", "自营销活动")
                    if not bf:
                        errors.append(f"美团总部未加载批量活动页（{atype}）")
                        continue
                    _select_all_hq_stores(page, bf)
                    bf.locator(f"tr:has-text('{atype}')").first.locator("text=批量管理").first.click(timeout=4000)
                    page.wait_for_timeout(4500)
                    af = next(
                        (f for f in page.frames if f != page.main_frame and "waimaieapp.meituan.com" in f.url and "imChat" not in f.url),
                        None,
                    )
                    if af:
                        texts[atype] = af.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                except Exception as exc:
                    errors.append(f"美团总部自营销({atype})读取失败：{str(exc).splitlines()[0][:120]}")

            mj_map = parser_mod.parse_meituan_hq_manjian(texts.get("满减活动", ""))
            dl_map = parser_mod.parse_meituan_hq_delivery(texts.get("减配送费", ""))
            nc_map = parser_mod.parse_meituan_hq_simple_stores(texts.get("门店新客立减", ""), r"新客立减")
            cp_map = parser_mod.parse_meituan_hq_simple_stores(texts.get("优惠券", ""), r"满[¥￥]?\d+减|收藏有礼")

            # 1对1急送全局批次解析
            qd_text = texts.get("1对1急送", "")
            qd_cfg = None
            if "1对1急送" in qd_text and "进行中" in qd_text:
                s_d, e_d, ar = parser_mod.parse_date_range(qd_text)
                qd_cfg = {"summary": "1对1急送1元（金额>35元生效）", "start_date": s_d, "end_date": e_d, "auto_renew": ar}

            # 2. 总部流量活动：升级神券 2.0（第 1、2 页）
            sq2_text = ""
            try:
                bf = _open_meituan_frame(page, MEITUAN_MY_URL, "wmact/pc/batch/my.html", "自营销活动")
                if bf:
                    bf.locator("text=流量活动").first.click(timeout=3000)
                    page.wait_for_timeout(3500)
                    row = bf.locator("tbody tr:has-text('2.0-连锁')").first
                    if row.count() > 0:
                        row.locator("text=查看详情").first.click(timeout=3000)
                        page.wait_for_timeout(4500)
                        cf = next((f for f in page.frames if f != page.main_frame and "shen_member_upgrade" in f.url), None)
                        if cf:
                            sq2_text = cf.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                            try:
                                p2 = cf.locator('li.ant-pagination-item-2, li:text-is("2"), button:text-is("2")').last
                                if p2.count() > 0 and p2.is_visible(timeout=800):
                                    p2.click(timeout=2000)
                                    page.wait_for_timeout(2500)
                                    sq2_text += "\n" + cf.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                            except Exception:
                                pass
            except Exception as exc:
                errors.append(f"美团总部升级神券2.0读取失败：{str(exc).splitlines()[0][:120]}")
            sq2_map = parser_mod.parse_meituan_hq_shenquan2(sq2_text)

            # 3. 总部昨日「活动数据」汇总
            try:
                df = _open_meituan_frame(page, MEITUAN_DATA_URL, "wmact/pc/actData.html", "活动概览")
                if df:
                    hq_summary = parser_mod.parse_meituan_activity_data(
                        df.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                    )
            except Exception as exc:
                errors.append(f"美团总部活动数据读取失败：{str(exc).splitlines()[0][:120]}")

            hq_stores = sorted(set(mj_map) | set(dl_map) | set(sq2_map))
            for store in hq_stores:
                cfgs: dict[str, Any] = {}
                if store in mj_map:
                    cfgs["manjian"] = mj_map[store]
                if store in dl_map:
                    cfgs["delivery_discount"] = dl_map[store]
                if store in sq2_map:
                    cfgs["platform_voucher"] = sq2_map[store]
                if store in nc_map:
                    cfgs["new_customer"] = nc_map[store]
                if store in cp_map:
                    cfgs["coupon"] = cp_map[store]
                if qd_cfg:
                    cfgs["quick_delivery"] = dict(qd_cfg)
                per_store[store] = {
                    "store": store,
                    "platform": "美团",
                    "source": "meituan_hq",
                    "date": biz_date,
                    "config_date": config_date,
                    "status": "ok",
                    "configs": cfgs,
                    "performance": None,  # 总部活动数据为12店汇总，不张冠李戴到单店
                }
        except Exception as exc:
            errors.append(f"美团总部采集异常：{str(exc).splitlines()[0][:160]}")
        finally:
            page.close()
            browser.close()

    return list(per_store.values()), hq_summary, errors


def collect_meituan_direct(biz_date: str, config_date: str) -> tuple[list[dict[str, Any]], list[str]]:
    from playwright.sync_api import sync_playwright

    rows: list[dict[str, Any]] = []
    errors: list[str] = []

    for port, store in MEITUAN_DIRECT_PORTS:
        with sync_playwright() as p:
            try:
                browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            except Exception as exc:
                errors.append(f"美团直营{store}(端口{port})连接失败：{str(exc).splitlines()[0][:100]}")
                continue
            ctx = browser.contexts[0]
            page = ctx.new_page()
            try:
                mf = _open_meituan_frame(page, MEITUAN_MY_URL, "wmact/pc/my.html", "自营销活动")
                if not mf:
                    errors.append(f"美团直营{store}未加载我的活动页")
                    continue
                table_text = mf.evaluate("() => (document.body ? document.body.innerText : '').trim()")

                # 减配送费详情
                dl_detail = ""
                try:
                    mf = _open_meituan_frame(page, MEITUAN_MY_URL, "wmact/pc/my.html", "自营销活动")
                    if mf and mf.locator("tr:has-text('减配送费')").count() > 0:
                        mf.locator("tr:has-text('减配送费')").first.locator("text=详情").first.click(timeout=3000)
                        page.wait_for_timeout(2800)
                        dl_detail = mf.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                except Exception:
                    pass

                # 满减详情
                mj_detail = ""
                try:
                    mf = _open_meituan_frame(page, MEITUAN_MY_URL, "wmact/pc/my.html", "自营销活动")
                    if mf and mf.locator("tr:has-text('满减活动')").count() > 0:
                        mf.locator("tr:has-text('满减活动')").first.locator("text=详情").first.click(timeout=3000)
                        page.wait_for_timeout(2800)
                        mj_detail = mf.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                except Exception:
                    pass

                cfgs = parser_mod.parse_meituan_direct_self_table(table_text, dl_detail, mj_detail)

                # 单店昨日「活动数据」（精确到单店分活动类型成本！）
                perf = None
                try:
                    df = _open_meituan_frame(page, MEITUAN_DATA_URL, "wmact/pc/actData.html", "活动概览")
                    if df:
                        perf = parser_mod.parse_meituan_activity_data(
                            df.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                        )
                except Exception as exc:
                    errors.append(f"美团直营{store}活动数据读取失败：{str(exc).splitlines()[0][:120]}")

                rows.append(
                    {
                        "store": store,
                        "platform": "美团",
                        "source": "meituan_direct",
                        "date": biz_date,
                        "config_date": config_date,
                        "status": "ok",
                        "configs": cfgs,
                        "performance": perf,
                    }
                )
            except Exception as exc:
                errors.append(f"美团直营{store}采集异常：{str(exc).splitlines()[0][:150]}")
            finally:
                page.close()
                browser.close()
    return rows, errors


def collect_eleme_all(biz_date: str, config_date: str) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    from playwright.sync_api import sync_playwright

    errors: list[str] = []
    ele_summary: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []

    # 1. 先按项目铁律跑全国门店范围守卫（在锁外或复用锁机制）
    guard = ROOT / "scripts" / "eleme_nationwide_guard.py"
    if guard.exists():
        res = subprocess.run(
            [sys.executable, str(guard), "--debug-url", f"http://127.0.0.1:{ELEME_PORT}", "--caller", "活动巡检"],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if res.returncode != 0:
            errors.append(f"淘宝闪购全国守卫未通过(退出码{res.returncode})，已停止淘宝闪购采集")
            return rows, ele_summary, errors

    with browser_lock(ELEME_PORT, "双平台活动只读巡检", wait_seconds=120):
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{ELEME_PORT}")
            ctx = browser.contexts[0]
            page = ctx.new_page()
            try:
                page.goto(ELEME_MY_URL, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(4500)
                reason = check_auth_block(page)
                if reason:
                    errors.append(f"淘宝闪购：{reason}")
                    return rows, ele_summary, errors

                # 二次核对全国范围
                scopes = page.locator('div[class*="shopSwitcher"]:visible').all_inner_texts()
                if not any(ELEME_NATIONWIDE_LABEL.casefold() in s.casefold() for s in scopes):
                    errors.append("淘宝闪购切换器未处于全国范围，已中止读取")
                    return rows, ele_summary, errors

                def grab_tool_pages(tool_name: str) -> str:
                    mf = next((f for f in page.frames if "marketing-self-pc.faas.ele.me" in f.url), None)
                    if not mf:
                        return ""
                    if "/my-activity" not in mf.url:
                        mf.goto("https://marketing-self-pc.faas.ele.me/my-activity?isVersionPage=NEW", wait_until="domcontentloaded", timeout=25000)
                        page.wait_for_timeout(3500)
                    row = mf.locator(f"tr:has-text('{tool_name}')").first
                    if row.count() == 0:
                        return ""
                    row.locator("text=批量管理").first.click(timeout=5000)
                    page.wait_for_timeout(4000)
                    chunks = [mf.evaluate("() => (document.body ? document.body.innerText : '').trim()")]
                    for _ in range(3):
                        nxt = mf.locator('li.ant-pagination-next:not(.ant-pagination-disabled), button:has-text("下一页"):not([disabled])').first
                        if nxt.count() > 0 and nxt.is_visible(timeout=500) and nxt.is_enabled(timeout=500):
                            nxt.click(timeout=2000)
                            page.wait_for_timeout(2000)
                            t2 = mf.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                            if t2 and t2 != chunks[-1]:
                                chunks.append(t2)
                            else:
                                break
                        else:
                            break
                    return "\n".join(chunks)

                dl_map = parser_mod.parse_eleme_store_activity_list(grab_tool_pages("减配送费"))
                mj_map = parser_mod.parse_eleme_store_activity_list(grab_tool_pages("店铺满减"))
                nc_map = parser_mod.parse_eleme_store_activity_list(grab_tool_pages("门店新客立减"))
                fl_map = parser_mod.parse_eleme_store_activity_list(grab_tool_pages("关注有礼"))

                # 读取「爆单红包 → 活动管理 → 追加出资管理」（固定追加 / 智能追加，严格只读）
                extra_map: dict[str, dict[str, Any]] = {}
                for attempt in range(2):
                    try:
                        page.goto(ELEME_HOME_URL, wait_until="domcontentloaded", timeout=30000)
                        page.wait_for_timeout(4000)
                        hf = next((f for f in page.frames if "napos-activity-pc.faas.ele.me" in f.url), None)
                        if not hf:
                            raise RuntimeError("未加载淘宝营销首页框架")
                        hf.locator("text=爆单红包").first.click(timeout=6000, force=True)
                        bf = None
                        for _ in range(24):
                            page.wait_for_timeout(500)
                            bf = next((f for f in page.frames if "alsc-uni-melody-merchant.faas.ele.me" in f.url), None)
                            if bf:
                                try:
                                    t = bf.evaluate("() => (document.body ? document.body.innerText : '')")
                                    if "活动管理" in t:
                                        break
                                except Exception:
                                    pass
                        if not bf:
                            raise RuntimeError("未加载爆单红包详情框架")
                        try:
                            guide = bf.locator("button:has-text('我知道了')").first
                            if guide.count() > 0 and guide.is_visible(timeout=1200):
                                guide.click(timeout=2000, force=True)
                                page.wait_for_timeout(600)
                        except Exception:
                            pass
                        bf.locator("text=活动管理").first.click(timeout=5000, force=True)
                        page.wait_for_timeout(2000)
                        bf.locator("text=追加出资管理").first.click(timeout=5000, force=True)
                        page.wait_for_timeout(3500)

                        # 优先按「活动状态 = 生效中」筛选（按钮文本带空格「查 询」），失败时仍翻页读取兜底
                        try:
                            st_box = bf.locator(".ant-select-selector:has-text('请选择活动状态')").first
                            if st_box.count() > 0:
                                st_box.click(timeout=3000, force=True)
                                page.wait_for_timeout(600)
                                bf.locator(".ant-select-item-option-content:text-is('生效中')").first.click(timeout=3000, force=True)
                                page.wait_for_timeout(500)
                                qbtn = bf.locator("button:has-text('查 询'), button.ant-btn-primary:has-text('查')").first
                                if qbtn.count() > 0:
                                    qbtn.click(timeout=3000, force=True)
                                    page.wait_for_timeout(3000)
                        except Exception:
                            pass

                        chunks = [bf.evaluate("() => (document.body ? document.body.innerText : '').trim()")]
                        for _ in range(4):
                            nxt = bf.locator('li.ant-pagination-next:not(.ant-pagination-disabled)').first
                            if nxt.count() > 0 and nxt.is_visible(timeout=500):
                                nxt.click(timeout=2500, force=True)
                                page.wait_for_timeout(2200)
                                t2 = bf.evaluate("() => (document.body ? document.body.innerText : '').trim()")
                                if t2 and t2 != chunks[-1]:
                                    chunks.append(t2)
                                else:
                                    break
                            else:
                                break
                        extra_map = parser_mod.parse_eleme_redpacket_extra("\n".join(chunks))
                        break
                    except Exception as exc:
                        if attempt == 0:
                            page.wait_for_timeout(1500)
                            continue
                        errors.append(f"淘宝闪购爆单红包追加出资读取失败：{str(exc).splitlines()[0][:120]}")

                # 读取昨日全国「营销效果」（遇偶发网络切换自动重试 1 次）
                for attempt in range(2):
                    try:
                        page.goto(ELEME_DASH_URL, wait_until="domcontentloaded", timeout=25000)
                        page.wait_for_timeout(3000)
                        page.locator("text=营销中心").first.click(timeout=3000, force=True)
                        page.wait_for_timeout(1200)
                        page.locator("text=营销效果").last.click(timeout=3000, force=True)
                        page.wait_for_timeout(4500)
                        ef = next((f for f in page.frames if "melody-stats-next.ele.me" in f.url and "activity-data" in f.url), None)
                        if ef:
                            ele_summary = parser_mod.parse_eleme_marketing_effect(
                                ef.evaluate("() => (document.body ? document.body.innerText : '').trim()"),
                                year_hint=int(biz_date[:4]),
                            )
                        break
                    except Exception as exc:
                        if attempt == 0:
                            page.wait_for_timeout(1500)
                            continue
                        errors.append(f"淘宝闪购营销效果读取失败：{str(exc).splitlines()[0][:120]}")

                for store in parser_mod.STANDARD_STORES:
                    cfgs: dict[str, Any] = {}
                    if store in mj_map:
                        cfgs["manjian"] = mj_map[store]
                    if store in dl_map:
                        cfgs["delivery_discount"] = dl_map[store]
                    if store in nc_map:
                        cfgs["new_customer"] = nc_map[store]
                    if store in fl_map:
                        cfgs["coupon"] = fl_map[store]
                    # 阶梯爆涨红包 5921412 当前覆盖全品牌 16 店，至 2026-12-31
                    cfgs["platform_voucher"] = {
                        "summary": "爆单红包·阶梯爆涨(9档商补5-22元，与满减/特价同享)",
                        "end_date": "2026-12-31",
                        "auto_renew": False,
                    }
                    if store in extra_map:
                        cfgs["platform_voucher_extra"] = extra_map[store]
                    rows.append(
                        {
                            "store": store,
                            "platform": "淘宝闪购",
                            "source": "eleme_chain",
                            "date": biz_date,
                            "config_date": config_date,
                            "status": "ok" if (store in mj_map or store in dl_map) else "partial",
                            "configs": cfgs,
                            "performance": None,  # 营销效果为全国16店汇总，不张冠李戴到单店
                        }
                    )
            except Exception as exc:
                errors.append(f"淘宝闪购采集异常：{str(exc).splitlines()[0][:160]}")
            finally:
                try:
                    page.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass

    return rows, ele_summary, errors


def load_previous_day_doc(biz_date: str) -> dict[str, Any] | None:
    """优先读取早于 biz_date 的最近一日快照作为变更对比基准，避免同日补采拿半成品做 diff。"""
    if DAYS_DIR.exists():
        candidates = sorted(
            (p for p in DAYS_DIR.glob("*.json") if p.stem < biz_date),
            reverse=True,
        )
        for path in candidates:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
    if LATEST_PATH.exists():
        try:
            doc = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
            if doc.get("date") != biz_date:
                return doc
        except Exception:
            pass
    return None


def merge_existing_platform_data(
    biz_date: str,
    *,
    keep_platforms: set[str],
    all_rows: list[dict[str, Any]],
    platform_summary: dict[str, Any],
) -> None:
    """单平台补采时保留同日已成功采集的另一平台数据，不覆盖既有快照。"""
    day_path = DAYS_DIR / f"{biz_date}.json"
    if not keep_platforms or not day_path.exists():
        return
    try:
        existing = json.loads(day_path.read_text(encoding="utf-8"))
    except Exception:
        return
    if existing.get("date") != biz_date:
        return
    kept_rows = [r for r in existing.get("rows", []) if r.get("platform") in keep_platforms]
    if kept_rows:
        if "美团" in keep_platforms:
            all_rows[:0] = kept_rows
        else:
            all_rows.extend(kept_rows)
    existing_summary = existing.get("platform_summary") or {}
    if "美团" in keep_platforms and "美团总部12店" in existing_summary and "美团总部12店" not in platform_summary:
        platform_summary["美团总部12店"] = existing_summary["美团总部12店"]
    if "淘宝闪购" in keep_platforms and "淘宝闪购全国16店" in existing_summary and "淘宝闪购全国16店" not in platform_summary:
        platform_summary["淘宝闪购全国16店"] = existing_summary["淘宝闪购全国16店"]


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def maybe_notify_p0(doc: dict[str, Any]) -> None:
    p0 = [w for w in doc.get("warnings", []) if w.get("level") == "P0"]
    missing = []
    for r in doc.get("rows", []):
        cfgs = r.get("configs") or {}
        if not cfgs.get("manjian") or not cfgs.get("delivery_discount"):
            missing.append(f"{r.get('store')}{r.get('platform')}核心活动缺失")
    errors = doc.get("errors") or []
    if not (p0 or missing or errors) or not NOTIFY_SCRIPT.exists():
        return
    reasons = [w["message"] for w in p0[:5]] + missing[:5] + [f"采集异常：{e}" for e in errors[:3]]
    lines = [
        f"结论：门店活动巡检发现异常（即将到期 {len(p0)} 项、核心活动缺失 {len(missing)} 项、采集异常 {len(errors)} 项）。",
        "原因：" + "；".join(reasons[:8]),
        "下一步：请在 AI 工作台「门店活动」核对各门店状态并确认是否需要调整，系统未自动改动任何线上活动。",
        f"时间：{doc.get('captured_at', '')[:16].replace('T', ' ')}",
    ]
    subprocess.run(
        [sys.executable, str(NOTIFY_SCRIPT), "--title", "【门店活动巡检异常】请及时核对", "--body", "\n".join(lines)],
        check=False,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="双平台门店活动只读巡检采集器（严禁写平台）")
    ap.add_argument("--allow-peak", action="store_true", help="允许在午/晚推广高峰运行（默认拒绝）")
    ap.add_argument("--meituan-only", action="store_true", help="仅采集美团")
    ap.add_argument("--eleme-only", action="store_true", help="仅采集淘宝闪购")
    ap.add_argument("--dry-run", action="store_true", help="只打印摘要，不写输出文件、不通知")
    ap.add_argument("--no-notify", action="store_true", help="不发送 P0 到期提醒")
    args = ap.parse_args()

    now = now_shanghai()
    if is_peak_window(now) and not args.allow_peak:
        print(f"当前北京时间 {now.strftime('%H:%M')} 处于午/晚推广调价高峰，默认跳过活动巡检以避免冲突。")
        return 0

    config_date = now.date().isoformat()
    biz_date = (now.date() - timedelta(days=1)).isoformat()
    captured_at = now.isoformat(timespec="seconds")

    prev_doc = load_previous_day_doc(biz_date)

    all_rows: list[dict[str, Any]] = []
    platform_summary: dict[str, Any] = {}
    errors: list[str] = []

    if not args.eleme_only:
        hq_rows, hq_sum, hq_err = collect_meituan_hq(biz_date, config_date)
        all_rows.extend(hq_rows)
        if hq_sum:
            platform_summary["美团总部12店"] = hq_sum
        errors.extend(hq_err)

        dir_rows, dir_err = collect_meituan_direct(biz_date, config_date)
        all_rows.extend(dir_rows)
        errors.extend(dir_err)

    if not args.meituan_only:
        ele_rows, ele_sum, ele_err = collect_eleme_all(biz_date, config_date)
        all_rows.extend(ele_rows)
        if ele_sum:
            platform_summary["淘宝闪购全国16店"] = ele_sum
        errors.extend(ele_err)

    if args.eleme_only and not args.meituan_only:
        merge_existing_platform_data(
            biz_date,
            keep_platforms={"美团"},
            all_rows=all_rows,
            platform_summary=platform_summary,
        )
    elif args.meituan_only and not args.eleme_only:
        merge_existing_platform_data(
            biz_date,
            keep_platforms={"淘宝闪购"},
            all_rows=all_rows,
            platform_summary=platform_summary,
        )

    doc = parser_mod.build_audit_document(
        biz_date=biz_date,
        config_date=config_date,
        captured_at=captured_at,
        rows=all_rows,
        platform_summary=platform_summary,
        prev_doc=prev_doc,
        errors=errors,
    )

    print(
        json.dumps(
            {
                "date": doc["date"],
                "config_date": doc["config_date"],
                "status": doc["status"],
                "coverage": doc["coverage"],
                "warnings": len(doc["warnings"]),
                "changes": len(doc["changes"]),
                "errors": doc["errors"],
            },
            ensure_ascii=False,
        )
    )

    if not args.dry_run:
        atomic_write_json(DAYS_DIR / f"{biz_date}.json", doc)
        atomic_write_json(LATEST_PATH, doc)
        if not args.no_notify:
            maybe_notify_p0(doc)

    return 0 if doc["status"] in {"complete", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
