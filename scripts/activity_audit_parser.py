#!/usr/bin/env python3
"""双平台活动巡检纯只读解析、到期预警与变更 Diff 引擎（无浏览器依赖、无平台写入）。

严守脱敏与执行边界：
- 仅处理聚合后的门店活动配置与平台活动数据摘要，绝不保存账号、登录态、token 或顾客隐私。
- 仅作只读巡检与分析输入，绝不发起任何平台修改操作。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

STANDARD_STORES: tuple[str, ...] = (
    "万松园",
    "中关村",
    "丽泽",
    "五一广场",
    "光谷",
    "双井",
    "安贞",
    "望京",
    "清河",
    "滨江",
    "金融街",
    "万象城",
    "保利中心",
    "朝阳门",
    "金融城",
    "银泰城",
)

DIRECT_STORES: frozenset[str] = frozenset({"朝阳门", "银泰城", "万象城", "金融城", "保利中心"})

# 平台原始门店名关键词 -> 内部标准门店名（与 hub/insights.py STORES 完全一致）
STORE_ALIASES: tuple[tuple[str, str], ...] = (
    ("雅宝", "朝阳门"),
    ("朝阳门", "朝阳门"),
    ("利康金桥", "中关村"),
    ("吉祥美食城", "中关村"),
    ("中关村", "中关村"),
    ("川湘府", "清河"),
    ("清河", "清河"),
    ("万松园", "万松园"),
    ("丽泽", "丽泽"),
    ("五一广场", "五一广场"),
    ("光谷", "光谷"),
    ("双井", "双井"),
    ("安贞", "安贞"),
    ("望京", "望京"),
    ("滨江", "滨江"),
    ("金融街", "金融街"),
    ("万象城", "万象城"),
    ("保利中心", "保利中心"),
    ("金融城", "金融城"),
    ("银泰城", "银泰城"),
)

DATE_RE = re.compile(r"(\d{4})[-/.](\d{2})[-/.](\d{2})")
MONEY_RE = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?")


def normalize_store_name(raw: str) -> str:
    """将双平台门店全称或简称标准化为 16 个标准店名之一；未匹配返回空串。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    for keyword, canonical in STORE_ALIASES:
        if keyword in text:
            return canonical
    stripped = text.rstrip("店").strip()
    return stripped if stripped in STANDARD_STORES else ""


def parse_number(text: Any) -> float | None:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip().replace(",", "").replace("¥", "").replace("￥", "").replace("元", "")
    if not s or s in {"-", "--", "暂无", "暂无数据"}:
        return None
    is_pct = s.endswith("%")
    if is_pct:
        s = s[:-1].strip()
    m = MONEY_RE.search(s)
    if not m:
        return None
    try:
        val = float(m.group(0))
        return round(val / 100.0, 6) if is_pct else round(val, 4)
    except ValueError:
        return None


def parse_date_range(text: str) -> tuple[str | None, str | None, bool]:
    """从日期文本中提取 (start_date, end_date, auto_renew)。"""
    s = str(text or "")
    auto_renew = ("自动延期" in s) or ("长期有效" in s)
    dates = [f"{y}-{m}-{d}" for y, m, d in DATE_RE.findall(s)]
    if len(dates) >= 2:
        return dates[0], dates[1], auto_renew
    if len(dates) == 1:
        if "长期有效" in s:
            return dates[0], None, True
        return dates[0], dates[0], auto_renew
    return None, None, auto_renew


def days_until(end_date: str | None, ref_day: str) -> int | None:
    if not end_date or not ref_day:
        return None
    try:
        d_end = date.fromisoformat(end_date)
        d_ref = date.fromisoformat(ref_day)
    except ValueError:
        return None
    return (d_end - d_ref).days


def parse_meituan_hq_manjian(text: str) -> dict[str, dict[str, Any]]:
    """解析美团总部批量「满减活动列表」文本 -> {标准店名: config}。"""
    out: dict[str, dict[str, Any]] = {}
    blocks = re.split(r"门店ID:\s*\d+", text or "")
    # 按行定位每个“熊小小牛排饭”及其前后信息
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if "熊小小牛排饭" not in ln:
            continue
        store = normalize_store_name(ln)
        if not store:
            continue
        # 向前找最多 6 行里的 “X减Y”
        tiers: list[str] = []
        for j in range(max(0, i - 6), i):
            if re.fullmatch(r"\d+(?:\.\d+)?减\d+(?:\.\d+)?", lines[j]):
                tiers.append(lines[j])
        # 向后找日期和流量助手
        date_line = ""
        flow_helper = None
        for j in range(i + 1, min(len(lines), i + 7)):
            if "熊小小牛排饭" in lines[j]:
                break
            if DATE_RE.search(lines[j]) and not date_line:
                date_line = lines[j]
            if lines[j] in {"是", "否"} and flow_helper is None:
                flow_helper = lines[j] == "是"
        start_d, end_d, auto_renew = parse_date_range(date_line)
        out[store] = {
            "summary": " | ".join(f"满{t}" for t in tiers) if tiers else "已配置满减",
            "tiers": tiers,
            "start_date": start_d,
            "end_date": end_d,
            "auto_renew": auto_renew,
            "flow_helper": flow_helper,
        }
    return out


def parse_meituan_hq_delivery(text: str) -> dict[str, dict[str, Any]]:
    """解析美团总部批量「减配送费活动列表」文本 -> {标准店名: config}。"""
    out: dict[str, dict[str, Any]] = {}
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if "熊小小牛排饭" not in ln:
            continue
        store = normalize_store_name(ln)
        if not store:
            continue
        amount_line = ""
        for j in range(max(0, i - 4), i):
            if "配送费" in lines[j] and ("减" in lines[j] or "元" in lines[j]):
                amount_line = lines[j]
                break
        date_line = ""
        for j in range(i + 1, min(len(lines), i + 6)):
            if "熊小小牛排饭" in lines[j]:
                break
            if DATE_RE.search(lines[j]):
                date_line = lines[j]
                break
        start_d, end_d, auto_renew = parse_date_range(date_line)
        amt = parse_number(amount_line)
        out[store] = {
            "summary": amount_line or "已配置减配送费",
            "discount_amount": amt,
            "start_date": start_d,
            "end_date": end_d,
            "auto_renew": auto_renew,
        }
    return out


def parse_meituan_hq_shenquan2(text: str) -> dict[str, dict[str, Any]]:
    """解析美团总部「升级神券 2.0」活动详情文本（可合并多页）-> {标准店名: config}。"""
    out: dict[str, dict[str, Any]] = {}
    # 按商户行切分：商户ID + 熊小小牛排饭...
    pattern = re.compile(r"(\d{7,10})\s+(熊小小牛排饭[^\n]+)")
    matches = list(pattern.finditer(text or ""))
    for idx, m in enumerate(matches):
        store = normalize_store_name(m.group(2))
        if not store:
            continue
        seg_start = m.end()
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        seg = text[seg_start:seg_end]
        topup_m = re.search(r"追补[：:]\s*(\d+(?:\.\d+)?)元", seg)
        new_m = re.search(r"门店新客[：:]\s*(\d+(?:\.\d+)?)元", seg)
        topup = float(topup_m.group(1)) if topup_m else 0.0
        new_topup = float(new_m.group(1)) if new_m else 0.0
        # 是否支持自取神券：看 “未开启/已开启” 后紧跟的 “是/否”
        pickup_m = re.search(r"(?:未开启|已开启)\s+(是|否)", seg)
        supports_pickup = (pickup_m.group(1) == "是") if pickup_m else False
        parts = ["基础商补5-22元(9档)"]
        if topup > 0:
            parts.append(f"全时段追补{topup:g}元")
        if new_topup > 0:
            parts.append(f"新客追补{new_topup:g}元")
        if topup == 0 and new_topup == 0:
            parts.append("无追补")
        if supports_pickup:
            parts.append("支持自取神券")
        out[store] = {
            "summary": "，".join(parts),
            "base_range": "5-22元",
            "topup": topup,
            "new_customer_topup": new_topup,
            "supports_pickup": supports_pickup,
            "end_date": "2028-12-31",
            "auto_renew": False,
        }
    return out


def parse_meituan_hq_simple_stores(text: str, label_pattern: str) -> dict[str, dict[str, Any]]:
    """解析美团总部「门店新客立减 / 优惠券」等列表文本 -> {标准店名: config}。"""
    out: dict[str, dict[str, Any]] = {}
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if "熊小小牛排饭" not in ln:
            continue
        store = normalize_store_name(ln)
        if not store:
            continue
        desc = ""
        for j in range(max(0, i - 4), min(len(lines), i + 5)):
            if re.search(label_pattern, lines[j]):
                desc = lines[j]
                break
        date_line = ""
        for j in range(i + 1, min(len(lines), i + 8)):
            if "熊小小牛排饭" in lines[j]:
                break
            if DATE_RE.search(lines[j]):
                date_line = lines[j]
                break
        start_d, end_d, auto_renew = parse_date_range(date_line)
        out[store] = {
            "summary": desc or "已配置",
            "start_date": start_d,
            "end_date": end_d,
            "auto_renew": auto_renew,
        }
    return out


def parse_meituan_direct_self_table(
    table_text: str,
    delivery_detail: str = "",
    manjian_detail: str = "",
) -> dict[str, Any]:
    """解析美团直营单店「我的活动 → 自营销活动」主表及详情。"""
    configs: dict[str, Any] = {"other": []}
    lines = [ln.strip() for ln in (table_text or "").splitlines() if ln.strip()]
    joined = "\n".join(lines)

    # 满减
    mj_m = re.search(r"满减活动\s+([^\n]+)", joined)
    mj_summary = mj_m.group(1).strip() if mj_m else ""
    mj_start, mj_end, mj_auto = parse_date_range(manjian_detail)
    if mj_summary:
        configs["manjian"] = {
            "summary": mj_summary,
            "start_date": mj_start,
            "end_date": mj_end,
            "auto_renew": mj_auto,
        }

    # 减配送费
    dl_m = re.search(r"减配送费\s+(配送费[^\n]+)", joined)
    dl_summary = dl_m.group(1).strip() if dl_m else ""
    dl_start, dl_end, dl_auto = parse_date_range(delivery_detail)
    plat_m = re.search(r"美团承担[¥￥]?\s*(\d+(?:\.\d+)?)", delivery_detail or "")
    merch_m = re.search(r"商家承担[¥￥]?\s*(\d+(?:\.\d+)?)", delivery_detail or "")
    if dl_summary:
        item: dict[str, Any] = {
            "summary": dl_summary,
            "discount_amount": parse_number(dl_summary),
            "start_date": dl_start,
            "end_date": dl_end,
            "auto_renew": dl_auto,
        }
        if plat_m and merch_m:
            item["platform_cost"] = float(plat_m.group(1))
            item["merchant_cost"] = float(merch_m.group(1))
            item["summary"] = f"{dl_summary}（商补{item['merchant_cost']:g}/美补{item['platform_cost']:g}）"
        configs["delivery_discount"] = item

    # 折扣商品数量
    dc_m = re.search(r"折扣商品\s+(\d+)个现有活动", joined)
    if dc_m:
        cnt = int(dc_m.group(1))
        configs["product_discount"] = {"count": cnt, "summary": f"{cnt}个进行中折扣商品"}

    return configs


def parse_meituan_activity_data(text: str) -> dict[str, Any]:
    """解析美团「活动中心 → 活动数据」页面文本（单店或总部汇总通用）。"""
    s = text or ""
    date_m = re.search(r"已选时间[：:]\s*(\d{4}-\d{2}-\d{2})", s)
    biz_date = date_m.group(1) if date_m else None

    def grab_metric(label: str) -> float | None:
        m = re.search(rf"{re.escape(label)}\s*\n\s*([0-9,]+(?:\.[0-9]+)?%?)", s)
        return parse_number(m.group(1)) if m else None

    orders = grab_metric("活动订单")
    merchant_cost = grab_metric("商家活动成本")
    activity_rate = grab_metric("活动力度")
    roi = grab_metric("投入产出比")
    revenue = grab_metric("活动营业额")
    aov = grab_metric("活动客单价")

    # 解析「各类型活动商家成本」拆项
    breakdown: list[dict[str, Any]] = []
    sec_m = re.search(r"各类型活动商家成本\s*\n(.*?)(?:新老客商家成本|活动效果分析|$)", s, re.S)
    if sec_m:
        sec_lines = [ln.strip() for ln in sec_m.group(1).splitlines() if ln.strip()]
        idx = 0
        while idx + 2 < len(sec_lines):
            name = sec_lines[idx].strip('"“”')
            cost_val = parse_number(sec_lines[idx + 1])
            share_val = parse_number(sec_lines[idx + 2])
            if cost_val is not None and share_val is not None and "%" in sec_lines[idx + 2]:
                breakdown.append(
                    {
                        "name": name,
                        "merchant_cost": round(cost_val, 2),
                        "cost_share": round(share_val, 4),
                    }
                )
                idx += 3
            else:
                idx += 1

    # 补充解析「活动明细」表格里的单量与单均商家成本
    detail_map: dict[str, dict[str, float]] = {}
    for m in re.finditer(
        r"^\d+\t([^\t\n]+)\t(\d+)\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t([0-9.]+)\t[^\t\n]*\t[^\t\n]*\t[^\t\n]*\t([0-9.]+)",
        s,
        re.M,
    ):
        aname = m.group(1).strip().strip('"“”')
        detail_map[aname] = {
            "orders": int(m.group(2)),
            "merchant_cost": float(m.group(3)),
            "avg_cost": float(m.group(4)),
        }
    for item in breakdown:
        # 统一减配送费名称匹配
        match_key = "减配送费" if "统一立减" in item["name"] else item["name"]
        if match_key in detail_map:
            item["orders"] = detail_map[match_key]["orders"]
            item["avg_cost"] = detail_map[match_key]["avg_cost"]

    avg_merchant_cost = round(merchant_cost / orders, 2) if (merchant_cost is not None and orders and orders > 0) else None
    return {
        "date": biz_date,
        "orders": int(orders) if orders is not None else None,
        "merchant_cost": round(merchant_cost, 2) if merchant_cost is not None else None,
        "activity_rate": round(activity_rate, 4) if activity_rate is not None else None,
        "roi": round(roi, 2) if roi is not None else None,
        "revenue": round(revenue, 2) if revenue is not None else None,
        "aov": round(aov, 2) if aov is not None else None,
        "avg_merchant_cost": avg_merchant_cost,
        "breakdown": breakdown,
    }


def parse_eleme_store_activity_list(text: str) -> dict[str, dict[str, Any]]:
    """解析淘宝闪购「我的活动 → 批量管理（按门店查看）」列表（适用于减配送费/店铺满减/新客/关注有礼）。

    仅保留「生效中」记录，自动忽略「已暂停」历史记录（若同店无生效中则留空）。
    """
    out: dict[str, dict[str, Any]] = {}
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if "熊小小牛排饭" not in ln:
            continue
        store = normalize_store_name(ln)
        if not store:
            continue
        # 向后扫描直到下一家门店
        seg: list[str] = []
        for j in range(i + 1, min(len(lines), i + 12)):
            if "熊小小牛排饭" in lines[j]:
                break
            seg.append(lines[j])
        seg_text = "\n".join(seg)
        if "生效中" not in seg_text:
            continue
        # 规则行：跳过城市/门店ID行，取状态前的规则描述
        rule_parts: list[str] = []
        date_line = ""
        for item in seg:
            if "门店ID" in item or item in {"生效中", "每天", "全天", "查看详情"}:
                continue
            if DATE_RE.search(item):
                date_line = item
                continue
            if len(rule_parts) < 2:
                rule_parts.append(item)
        start_d, end_d, auto_renew = parse_date_range(date_line)
        out[store] = {
            "summary": "；".join(rule_parts) if rule_parts else "生效中",
            "start_date": start_d,
            "end_date": end_d,
            "auto_renew": auto_renew,
        }
    return out


def parse_eleme_redpacket_extra(text: str) -> dict[str, dict[str, Any]]:
    """解析淘宝闪购「爆单红包 → 活动管理 → 追加出资管理」列表（可合并多页）。

    仅保留「生效中」记录，自动忽略「已结束」「待确认」「已驳回」等记录；
    支持单店同时生效多条追加（如固定追加 + 智能追加）并自动按活动ID去重。
    """
    raw_by_store: dict[str, list[dict[str, Any]]] = {}
    seen_keys: set[tuple[Any, ...]] = set()
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]

    for i, ln in enumerate(lines):
        if "熊小小牛排饭" not in ln:
            continue
        store = normalize_store_name(ln)
        if not store:
            continue
        seg: list[str] = []
        for j in range(i + 1, min(len(lines), i + 24)):
            if "熊小小牛排饭" in lines[j]:
                break
            seg.append(lines[j])
        if "生效中" not in seg:
            continue

        status_idx = seg.index("生效中")
        before_status = seg[:status_idx]
        after_status = seg[status_idx + 1 :]

        # 活动ID（仅用于多页去重，不写入脱敏快照）
        act_id = ""
        for item in before_status:
            m_id = re.search(r"活动ID\s*(\d+)", item)
            if m_id:
                act_id = m_id.group(1)
                break

        kind = "智能追加" if "智能追加" in before_status else ("固定追加" if "固定追加" in before_status else "追加出资")

        general_amt: float | None = None
        is_max = False
        new_amt: float | None = None
        ratio: str | None = None

        for idx, item in enumerate(before_status):
            if item == "通用" and idx + 1 < len(before_status):
                nxt = before_status[idx + 1]
                m_amt = re.search(r"(最高)?\s*(\d+(?:\.\d+)?)\s*元", nxt)
                if m_amt:
                    is_max = bool(m_amt.group(1))
                    general_amt = float(m_amt.group(2))
            elif item.startswith("通用") and general_amt is None:
                m_amt = re.search(r"通用\s*(最高)?\s*(\d+(?:\.\d+)?)\s*元", item)
                if m_amt:
                    is_max = bool(m_amt.group(1))
                    general_amt = float(m_amt.group(2))

            m_new = re.search(r"(?:门店)?新客\s*(?:最高\s*)?(\d+(?:\.\d+)?)\s*元", item)
            if m_new:
                new_amt = float(m_new.group(1))

            m_ratio = re.search(r"商家追加[：:]\s*平台补贴\s*=\s*([0-9.]+)\s*[:：]\s*([0-9.]+)", item)
            if m_ratio:
                ratio = f"{m_ratio.group(1)}:{m_ratio.group(2)}"

        date_line = ""
        for item in after_status:
            if DATE_RE.search(item):
                date_line = item
                break
        start_d, end_d, auto_renew = parse_date_range(date_line)

        dedup_key = (store, act_id) if act_id else (store, kind, general_amt, is_max, new_amt, ratio, start_d, end_d)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        # 生成简洁稳定的单条摘要
        if kind == "智能追加":
            pieces: list[str] = []
            if general_amt is not None:
                prefix = "智能最高" if is_max else "智能通用"
                pieces.append(f"{prefix}{general_amt:g}元")
            if new_amt is not None:
                pieces.append(f"新客{new_amt:g}元")
            label = "+".join(pieces) if pieces else "智能追加"
            if ratio:
                label += f"({ratio})"
        else:
            pieces = []
            if general_amt is not None:
                pieces.append(f"通用{general_amt:g}元")
            if new_amt is not None:
                pieces.append(f"新客{new_amt:g}元")
            label = ("固定" + "+".join(pieces)) if pieces else kind
            if ratio:
                label += f"({ratio})"

        raw_by_store.setdefault(store, []).append(
            {
                "kind": kind,
                "label": label,
                "general_amount": general_amt,
                "is_max": is_max,
                "new_customer_amount": new_amt,
                "ratio": ratio,
                "start_date": start_d,
                "end_date": end_d,
                "auto_renew": auto_renew,
            }
        )

    out: dict[str, dict[str, Any]] = {}
    for store, entries in raw_by_store.items():
        entries.sort(
            key=lambda e: (
                0 if e["kind"] == "智能追加" else 1,
                -(e["general_amount"] or 0.0),
                -(e["new_customer_amount"] or 0.0),
                e["end_date"] or "",
            )
        )
        starts = [e["start_date"] for e in entries if e.get("start_date")]
        ends = [e["end_date"] for e in entries if e.get("end_date")]
        smart_max = max((e["general_amount"] for e in entries if e["kind"] == "智能追加" and e["general_amount"] is not None), default=0.0)
        fixed_gen = round(sum((e["general_amount"] or 0.0) for e in entries if e["kind"] != "智能追加"), 2)
        new_extra = round(sum((e["new_customer_amount"] or 0.0) for e in entries), 2)
        max_total = round(sum((e["general_amount"] or 0.0) + (e["new_customer_amount"] or 0.0) for e in entries), 2)
        out[store] = {
            "summary": "；".join(e["label"] for e in entries),
            "smart_max": round(smart_max, 2),
            "fixed_general": fixed_gen,
            "new_customer_extra": new_extra,
            "max_total_amount": max_total,
            "start_date": min(starts) if starts else None,
            "end_date": min(ends) if ends else None,
            "auto_renew": all(e["auto_renew"] for e in entries) if entries else False,
            "entries": entries,
        }
    return out


def parse_eleme_marketing_effect(text: str, year_hint: int | None = None) -> dict[str, Any]:
    """解析淘宝闪购「营销中心 → 营销效果」页面文本（全国汇总或单店）。"""
    s = text or ""
    year = year_hint or datetime.now().year
    date_m = re.search(r"已选时间[：:]\s*(\d{2})-(\d{2})", s)
    biz_date = f"{year:04d}-{date_m.group(1)}-{date_m.group(2)}" if date_m else None

    def grab(label: str) -> float | None:
        m = re.search(rf"{re.escape(label)}\s*\n\s*([0-9,]+(?:\.[0-9]+)?%?)", s)
        return parse_number(m.group(1)) if m else None

    orders = grab("活动订单量")
    merchant_cost = grab("商家活动成本")
    customer_paid = grab("活动顾客实付")
    aov = grab("活动客单价")
    roi = grab("投入产出比")
    activity_rate = grab("营销力度")

    # 商家/平台成本占比
    plat_m = re.search(r"平台成本[\s\S]{0,60}?[¥￥]([0-9,]+(?:\.[0-9]+)?)", s)
    # 更稳妥匹配 “活动总成本构成” 区块里两个 ￥金额
    platform_cost = None
    cost_sec = re.search(r"活动总成本构成([\s\S]{0,220}?)新老客商家成本", s)
    if cost_sec:
        amounts = re.findall(r"[¥￥]([0-9,]+(?:\.[0-9]+)?)", cost_sec.group(1))
        # 格式：￥商家成本, 单均￥x, ￥平台成本, 单均￥y
        if len(amounts) >= 3:
            platform_cost = parse_number(amounts[2])
    elif plat_m:
        platform_cost = parse_number(plat_m.group(1))

    # 解析「各类活动商家成本」拆项
    breakdown: list[dict[str, Any]] = []
    sec = re.search(r"各类活动商家成本([\s\S]*?)(?:活动效果分析|$)", s)
    if sec:
        for m in re.finditer(
            r"\d+\s+([^\t\n]+?)\s+([0-9.]+)%\s+[¥￥]([0-9,]+(?:\.[0-9]+)?)\s+单均\s*[¥￥]([0-9,]+(?:\.[0-9]+)?)",
            sec.group(1),
        ):
            breakdown.append(
                {
                    "name": m.group(1).strip(),
                    "cost_share": round(float(m.group(2)) / 100.0, 4),
                    "merchant_cost": round(float(m.group(3).replace(",", "")), 2),
                    "avg_cost": round(float(m.group(4).replace(",", "")), 2),
                }
            )

    avg_merchant_cost = round(merchant_cost / orders, 2) if (merchant_cost is not None and orders and orders > 0) else None
    return {
        "date": biz_date,
        "orders": int(orders) if orders is not None else None,
        "merchant_cost": round(merchant_cost, 2) if merchant_cost is not None else None,
        "platform_cost": round(platform_cost, 2) if platform_cost is not None else None,
        "customer_paid": round(customer_paid, 2) if customer_paid is not None else None,
        "aov": round(aov, 2) if aov is not None else None,
        "roi": round(roi, 2) if roi is not None else None,
        "activity_rate": round(activity_rate, 4) if activity_rate is not None else None,
        "avg_merchant_cost": avg_merchant_cost,
        "breakdown": breakdown,
    }


def evaluate_expirations(configs: dict[str, Any], ref_day: str) -> list[dict[str, Any]]:
    """检查单店配置中已到期或 7 天内即将到期且未开启自动延期的活动。"""
    alerts: list[dict[str, Any]] = []
    label_map = {
        "manjian": "店铺满减",
        "delivery_discount": "减配送费",
        "platform_voucher": "平台大券",
        "platform_voucher_extra": "爆单红包追加出资",
        "new_customer": "门店新客立减",
        "coupon": "优惠券/关注有礼",
        "quick_delivery": "1对1急送",
    }
    for key, label in label_map.items():
        cfg = configs.get(key)
        if not isinstance(cfg, dict):
            continue
        if cfg.get("auto_renew"):
            continue
        end_d = cfg.get("end_date")
        rem = days_until(end_d, ref_day)
        if rem is None:
            continue
        if rem <= 3:
            level = "P0"
        elif rem <= 7:
            level = "P1"
        else:
            continue
        alerts.append(
            {
                "level": level,
                "activity": label,
                "end_date": end_d,
                "days_left": rem,
                "summary": cfg.get("summary", ""),
            }
        )
    return alerts


def compute_config_diff(
    prev_configs: dict[str, Any] | None,
    curr_configs: dict[str, Any] | None,
) -> list[dict[str, str]]:
    """比较昨日与今日同店同平台活动配置摘要变化（仅对比核心配置项）。"""
    if not prev_configs or not curr_configs:
        return []
    label_map = {
        "manjian": "满减",
        "delivery_discount": "减配送费",
        "product_discount": "折扣商品",
        "platform_voucher": "平台大券",
        "platform_voucher_extra": "爆单红包追加出资",
        "fixed_price": "一口价/超抢手",
        "new_customer": "门店新客立减",
        "coupon": "优惠券/关注有礼",
        "quick_delivery": "1对1急送",
    }
    diffs: list[dict[str, str]] = []
    for key, label in label_map.items():
        old_val = prev_configs.get(key)
        new_val = curr_configs.get(key)
        old_s = old_val.get("summary", "") if isinstance(old_val, dict) else ""
        new_s = new_val.get("summary", "") if isinstance(new_val, dict) else ""
        if old_s != new_s:
            diffs.append({"activity": label, "before": old_s or "无", "after": new_s or "无"})
    return diffs


def build_audit_document(
    biz_date: str,
    config_date: str,
    captured_at: str,
    rows: list[dict[str, Any]],
    platform_summary: dict[str, Any] | None = None,
    prev_doc: dict[str, Any] | None = None,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    """装配最终脱敏只读巡检 JSON 文档，自动计算到期预警与较前日 Diff。"""
    prev_map: dict[tuple[str, str], dict[str, Any]] = {}
    if isinstance(prev_doc, dict):
        for r in prev_doc.get("rows", []):
            if r.get("store") and r.get("platform"):
                prev_map[(r["store"], r["platform"])] = r

    warnings: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    ok_mt_hq = 0
    ok_mt_direct = 0
    ok_ele = 0

    for row in rows:
        store = row["store"]
        plat = row["platform"]
        cfgs = row.get("configs") or {}
        exp = evaluate_expirations(cfgs, config_date)
        row["expiring_soon"] = exp
        for e in exp:
            warnings.append(
                {
                    "level": e["level"],
                    "store": store,
                    "platform": plat,
                    "type": "expiring",
                    "activity": e["activity"],
                    "end_date": e["end_date"],
                    "days_left": e["days_left"],
                    "message": f"{store}{plat}{e['activity']}将于{e['end_date']}到期（剩{e['days_left']}天，未开自动延期）",
                }
            )
        prev_row = prev_map.get((store, plat))
        diffs = compute_config_diff(prev_row.get("configs") if prev_row else None, cfgs)
        row["diff"] = diffs
        for d in diffs:
            changes.append({"store": store, "platform": plat, **d})

        if row.get("status") == "ok":
            if plat == "淘宝闪购":
                ok_ele += 1
            elif row.get("source") == "meituan_direct":
                ok_mt_direct += 1
            else:
                ok_mt_hq += 1

    expected = len(STANDARD_STORES) * 2
    total_ok = ok_mt_hq + ok_mt_direct + ok_ele
    status = "complete" if (total_ok == expected and not errors) else "partial" if total_ok > 0 else "failed"

    return {
        "schema_version": 1,
        "readonly": True,
        "date": biz_date,
        "config_date": config_date,
        "captured_at": captured_at,
        "status": status,
        "coverage": {
            "meituan_hq": ok_mt_hq,
            "meituan_direct": ok_mt_direct,
            "eleme": ok_ele,
            "ok_pairs": total_ok,
            "expected_pairs": expected,
        },
        "platform_summary": platform_summary or {},
        "warnings": warnings,
        "changes": changes,
        "errors": list(errors or []),
        "rows": rows,
    }
