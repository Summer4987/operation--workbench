#!/usr/bin/env python3
"""Sync daily direct-store ratings from the morning dashboard snapshot into a Feishu spreadsheet.

Read-only with respect to delivery platforms: never opens browsers or re-scrapes platforms.
Overwrites the matched date row at most once per calendar day after the morning dashboard updates.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib import error as url_error
from urllib import parse as url_parse
from urllib import request as url_request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
CODE_ROOT = Path(__file__).resolve().parents[1]
OPERATION_ROOT = Path(os.environ.get("OPERATION_ROOT") or CODE_ROOT).expanduser().resolve()
DEFAULT_SECRETS_FILE = Path.home() / "Library" / "Application Support" / "xiong-operation" / "secrets.env"
FEISHU_API_BASE = os.environ.get("FEISHU_API_BASE", "https://open.feishu.cn").rstrip("/")

EXCEL_EPOCH = date(1899, 12, 30)


class FeishuRatingSyncError(RuntimeError):
    """Raised when Feishu API access, sheet parsing, or verification fails."""


def _now() -> datetime:
    return datetime.now(TZ)


def _load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
                val = val[1:-1]
            if key:
                values[key] = val
    except OSError:
        return {}
    return values


def _secret_env(name: str) -> str:
    direct = os.environ.get(name, "").strip()
    if direct:
        return direct
    secrets_path = Path(os.environ.get("XIONG_SECRETS_FILE") or DEFAULT_SECRETS_FILE).expanduser()
    return _load_env_file(secrets_path).get(name, "").strip()


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    candidates = [config_path] if config_path else [
        OPERATION_ROOT / "config" / "feishu_direct_rating_sync.json",
        CODE_ROOT / "config" / "feishu_direct_rating_sync.json",
    ]
    base: dict[str, Any] = {
        "wiki_token": "SFpAwszEqimeuhkfZs6cOrhfnCh",
        "sheet_id": "y3cx9E",
        "sheet_title": "月均评分排名20%",
        "date_mode": "target_date",
        "morning_window": {
            "start_hhmm": "08:00",
            "partial_flush_hhmm": "10:45",
            "end_hhmm": "11:30",
        },
        "platform_aliases": {
            "美团": ["美团", "美团外卖"],
            "饿了么": ["淘宝闪购", "饿了么"],
        },
    }
    for candidate in candidates:
        if candidate and candidate.exists():
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base.update(loaded)
                break
    for env_key, cfg_key in (
        ("FEISHU_RATING_WIKI_TOKEN", "wiki_token"),
        ("FEISHU_RATING_SPREADSHEET_TOKEN", "spreadsheet_token"),
        ("FEISHU_RATING_SHEET_ID", "sheet_id"),
        ("FEISHU_RATING_SHEET_TITLE", "sheet_title"),
        ("FEISHU_RATING_DATE_MODE", "date_mode"),
    ):
        val = os.environ.get(env_key, "").strip()
        if val:
            base[cfg_key] = val
    return base


def _api_json(method: str, path: str, access_token: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    api_base = os.environ.get("FEISHU_API_BASE", FEISHU_API_BASE).rstrip("/")
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    req = url_request.Request(f"{api_base}{path}", data=body, headers=headers, method=method)
    try:
        with url_request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except url_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise FeishuRatingSyncError(f"飞书 API HTTP {exc.code}: {detail[:400]}") from exc
    except (url_error.URLError, TimeoutError) as exc:
        raise FeishuRatingSyncError(f"飞书 API 网络失败：{exc}") from exc
    if not isinstance(result, dict) or int(result.get("code", 0) or 0) != 0:
        raise FeishuRatingSyncError(f"飞书 API 返回失败：{json.dumps(result, ensure_ascii=False)[:400]}")
    return result


def get_tenant_access_token() -> str:
    configured = _secret_env("FEISHU_TENANT_ACCESS_TOKEN")
    if configured:
        return configured
    app_id = _secret_env("FEISHU_APP_ID")
    app_secret = _secret_env("FEISHU_APP_SECRET")
    if not app_id or not app_secret:
        raise FeishuRatingSyncError("未配置 FEISHU_APP_ID / FEISHU_APP_SECRET，无法访问飞书云文档")
    payload = _api_json(
        "POST",
        "/open-apis/auth/v3/tenant_access_token/internal",
        "",
        {"app_id": app_id, "app_secret": app_secret},
    )
    token = str(payload.get("tenant_access_token") or (payload.get("data") or {}).get("tenant_access_token") or "")
    if not token:
        raise FeishuRatingSyncError("飞书鉴权失败：未返回 tenant_access_token")
    return token


def resolve_spreadsheet_token(access_token: str, config: dict[str, Any]) -> tuple[str, str]:
    configured = str(config.get("spreadsheet_token") or "").strip()
    if configured:
        return configured, ""
    wiki_token = str(config.get("wiki_token") or "").strip()
    if not wiki_token:
        raise FeishuRatingSyncError("未配置目标飞书文档 wiki_token 或 spreadsheet_token")
    payload = _api_json(
        "GET",
        f"/open-apis/wiki/v2/spaces/get_node?{url_parse.urlencode({'token': wiki_token})}",
        access_token,
    )
    node = ((payload.get("data") or {}).get("node")) or (payload.get("data") or {})
    obj_token = str(node.get("obj_token") or node.get("objToken") or "").strip()
    obj_type = str(node.get("obj_type") or node.get("objType") or "").strip()
    title = str(node.get("title") or "").strip()
    if not obj_token or (obj_type and obj_type not in {"sheet", "spreadsheet"}):
        raise FeishuRatingSyncError(f"目标飞书节点不是电子表格（obj_type={obj_type or 'unknown'}）")
    return obj_token, title


def resolve_sheet_meta(access_token: str, spreadsheet_token: str, config: dict[str, Any]) -> dict[str, str]:
    payload = _api_json(
        "GET",
        f"/open-apis/sheets/v2/spreadsheets/{url_parse.quote(spreadsheet_token, safe='')}/metainfo",
        access_token,
    )
    data = payload.get("data") or {}
    spreadsheet_title = str((data.get("properties") or {}).get("title") or "")
    wanted_id = str(config.get("sheet_id") or "").strip()
    wanted_title = str(config.get("sheet_title") or "").strip()
    sheets = data.get("sheets") or []
    for sheet in sheets:
        sid = str(sheet.get("sheetId") or sheet.get("sheet_id") or "")
        title = str(sheet.get("title") or "")
        if wanted_id and sid == wanted_id:
            return {"spreadsheet_title": spreadsheet_title, "sheet_id": sid, "sheet_title": title}
    for sheet in sheets:
        sid = str(sheet.get("sheetId") or sheet.get("sheet_id") or "")
        title = str(sheet.get("title") or "")
        if wanted_title and title.strip() == wanted_title:
            return {"spreadsheet_title": spreadsheet_title, "sheet_id": sid, "sheet_title": title}
    raise FeishuRatingSyncError(f"未在飞书文档中找到目标工作表（sheet_id={wanted_id}, title={wanted_title}）")


def check_edit_permission(access_token: str, spreadsheet_token: str) -> bool:
    payload = _api_json(
        "GET",
        f"/open-apis/drive/v1/permissions/{url_parse.quote(spreadsheet_token, safe='')}/members/auth?type=sheet&action=edit",
        access_token,
    )
    return bool(((payload.get("data") or {}).get("auth_result")))


def col_index_to_letter(col_index: int) -> str:
    """Convert 1-based column index to Excel column letter (1->A, 2->B, 27->AA)."""
    if col_index < 1:
        raise ValueError("col_index must be >= 1")
    chars: list[str] = []
    n = col_index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _normalize_text(value: Any) -> str:
    return re.sub(r"[\s（）()·._-]", "", str(value or "")).lower()


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(str(item))
        return "".join(parts).strip()
    return str(value).strip()


def parse_sheet_date(value: Any, *, default_year: int) -> str | None:
    """Parse a date cell (FormattedValue string or Excel serial number) into YYYY-MM-DD."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and 30000 <= float(value) <= 70000:
        return (EXCEL_EPOCH + timedelta(days=int(round(float(value))))).isoformat()
    text = _cell_text(value)
    if not text:
        return None
    m = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$", text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2})月(\d{1,2})日?$", text)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        try:
            return date(default_year, mo, d).isoformat()
        except ValueError:
            return None
    return None


def parse_sheet_layout(
    rows: list[list[Any]],
    platform_aliases: dict[str, list[str]],
    *,
    default_year: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Parse Row 1 (store headers, merged pairs), Row 2 (platform headers), and Col A (dates)."""
    if len(rows) < 3:
        raise FeishuRatingSyncError("目标工作表行数不足，无法识别门店评分表头")
    row1 = rows[0] if len(rows) > 0 else []
    row2 = rows[1] if len(rows) > 1 else []
    max_cols = max(len(row1), len(row2))

    alias_to_platform: dict[str, str] = {}
    for canonical, aliases in platform_aliases.items():
        for alias in [canonical, *aliases]:
            alias_to_platform[_normalize_text(alias)] = canonical

    columns: list[dict[str, Any]] = []
    current_store = ""
    for idx in range(max_cols):
        raw_store = _cell_text(row1[idx]) if idx < len(row1) else ""
        if raw_store:
            current_store = raw_store
        raw_plat = _cell_text(row2[idx]) if idx < len(row2) else ""
        canonical_plat = alias_to_platform.get(_normalize_text(raw_plat), "")
        if current_store and canonical_plat:
            columns.append(
                {
                    "col_index": idx + 1,
                    "col_letter": col_index_to_letter(idx + 1),
                    "store": current_store,
                    "platform": canonical_plat,
                    "header_platform": raw_plat,
                }
            )
    if not columns:
        raise FeishuRatingSyncError("未能从表头第 1–2 行识别到任何门店和平台列")

    date_rows: dict[str, int] = {}
    for row_num in range(3, len(rows) + 1):
        row = rows[row_num - 1]
        first_cell = row[0] if row else None
        parsed = parse_sheet_date(first_cell, default_year=default_year)
        if parsed and parsed not in date_rows:
            date_rows[parsed] = row_num
    return columns, date_rows


def _match_dashboard_store(sheet_store: str, dashboard_stores: dict[str, Any]) -> str:
    if sheet_store in dashboard_stores:
        return sheet_store
    target = _normalize_text(sheet_store)
    for name in dashboard_stores:
        norm = _normalize_text(name)
        if norm == target or (norm and target and (norm in target or target in norm)):
            return name
    return ""


def load_direct_review_summary(data_path: Path | None = None) -> dict[str, Any]:
    path = data_path or (OPERATION_ROOT / "business-report-dashboard" / "data" / "direct-latest.json")
    if not path.exists():
        raise FeishuRatingSyncError(f"未找到直营店看板数据文件：{path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    summary = payload.get("review_summary")
    if not isinstance(summary, dict) or summary.get("source") != "review_pages":
        raise FeishuRatingSyncError("直营店看板缺少有效的 review_pages 评分数据")
    return summary


def resolve_row_date(review_summary: dict[str, Any], date_mode: str) -> tuple[str, str]:
    collected_at = str(review_summary.get("collected_at") or "").strip()
    collected_day = collected_at[:10] if len(collected_at) >= 10 else ""
    target_date = str(review_summary.get("target_date") or review_summary.get("used_date") or "").strip()
    if date_mode == "collected_date":
        row_date = collected_day or target_date
    else:
        row_date = target_date or collected_day
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", row_date):
        raise FeishuRatingSyncError(f"无法解析写入日期（date_mode={date_mode}, collected_at={collected_at}, target_date={target_date}）")
    return row_date, collected_day


def build_cell_plan(
    columns: list[dict[str, Any]],
    row_num: int,
    existing_row: list[Any],
    review_summary: dict[str, Any],
    *,
    require_fresh_day: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    dashboard_stores = review_summary.get("stores") or {}
    ready_cells: list[dict[str, Any]] = []
    missing_cells: list[dict[str, Any]] = []
    for col in columns:
        col_idx = col["col_index"]
        current_val = existing_row[col_idx - 1] if col_idx - 1 < len(existing_row) else None
        matched_store = _match_dashboard_store(col["store"], dashboard_stores)
        detail = ((dashboard_stores.get(matched_store) or {}).get("platforms") or {}).get(col["platform"]) or {}
        raw_score = detail.get("current_rating")
        rating_status = str(detail.get("rating_status") or "")
        rating_collected_day = str(detail.get("rating_collected_at") or detail.get("collected_at") or "")[:10]

        score: float | None = None
        try:
            if raw_score is not None:
                val = float(raw_score)
                if 0 < val <= 5:
                    score = round(val, 2)
        except (TypeError, ValueError):
            score = None

        is_fresh = (not require_fresh_day) or (rating_collected_day == require_fresh_day)
        cell_ref = f"{col['col_letter']}{row_num}"
        if score is not None and rating_status == "ready" and is_fresh:
            ready_cells.append(
                {
                    "cell": cell_ref,
                    "col_index": col_idx,
                    "col_letter": col["col_letter"],
                    "store": col["store"],
                    "dashboard_store": matched_store,
                    "platform": col["platform"],
                    "header_platform": col["header_platform"],
                    "old_value": current_val,
                    "new_value": score,
                    "rating_collected_at": str(detail.get("rating_collected_at") or ""),
                }
            )
        else:
            reason = "评分未采集"
            if score is None:
                reason = "缺少有效评分"
            elif rating_status != "ready":
                reason = f"评分状态非就绪({rating_status or 'missing'})"
            elif not is_fresh:
                reason = f"评分采集日期为 {rating_collected_day or '未知'}，非当日 {require_fresh_day}"
            missing_cells.append(
                {
                    "cell": cell_ref,
                    "store": col["store"],
                    "platform": col["platform"],
                    "header_platform": col["header_platform"],
                    "old_value": current_val,
                    "reason": reason,
                }
            )
    return ready_cells, missing_cells


def write_and_verify_cells(
    access_token: str,
    spreadsheet_token: str,
    sheet_id: str,
    row_num: int,
    cells: list[dict[str, Any]],
) -> None:
    if not cells:
        return
    value_ranges = [
        {"range": f"{sheet_id}!{item['cell']}:{item['cell']}", "values": [[item["new_value"]]]}
        for item in cells
    ]
    _api_json(
        "POST",
        f"/open-apis/sheets/v2/spreadsheets/{url_parse.quote(spreadsheet_token, safe='')}/values_batch_update",
        access_token,
        {"valueRanges": value_ranges},
    )
    min_col = min(item["col_index"] for item in cells)
    max_col = max(item["col_index"] for item in cells)
    verify_range = f"{sheet_id}!{col_index_to_letter(min_col)}{row_num}:{col_index_to_letter(max_col)}{row_num}"
    payload = _api_json(
        "GET",
        f"/open-apis/sheets/v2/spreadsheets/{url_parse.quote(spreadsheet_token, safe='')}/values/{url_parse.quote(verify_range, safe='')}?valueRenderOption=UnformattedValue",
        access_token,
    )
    vr = (payload.get("data") or {}).get("valueRange") or (payload.get("data") or {}).get("value_range") or {}
    values = (vr.get("values") or [[]])[0]
    for item in cells:
        offset = item["col_index"] - min_col
        actual = values[offset] if offset < len(values) else None
        try:
            actual_num = float(actual)
        except (TypeError, ValueError):
            raise FeishuRatingSyncError(
                f"飞书写入后读回校验失败：{item['store']} {item['header_platform']}({item['cell']}) 期望 {item['new_value']}，读回 {actual!r}"
            )
        if abs(actual_num - float(item["new_value"])) > 1e-6:
            raise FeishuRatingSyncError(
                f"飞书写入后读回校验失败：{item['store']} {item['header_platform']}({item['cell']}) 期望 {item['new_value']}，读回 {actual_num}"
            )


def _state_dir() -> Path:
    return OPERATION_ROOT / "outputs" / "feishu_direct_rating_sync"


def _load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"synced_days": {}, "synced_row_dates": {}}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("synced_days", {})
            data.setdefault("synced_row_dates", {})
            return data
    except (OSError, ValueError):
        pass
    return {"synced_days": {}, "synced_row_dates": {}}


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@contextlib.contextmanager
def _sync_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(0)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _notify_ops(conclusion: str, reason: str, next_step: str) -> None:
    runner = OPERATION_ROOT / "scripts" / "ops_notify.py"
    if not runner.exists():
        return
    stamp = _now().strftime("%Y-%m-%d %H:%M")
    text = "\n".join(
        [
            f"【飞书直营店评分同步】",
            f"结论：{conclusion}",
            f"原因：{reason}",
            f"下一步：{next_step}",
            f"时间：{stamp}",
        ]
    )
    try:
        subprocess.run([sys.executable, str(runner), text], cwd=OPERATION_ROOT, timeout=15)
    except Exception:
        pass


def _hhmm_to_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":", 1)
    return int(h) * 60 + int(m)


def run_sync(
    *,
    commit: bool = False,
    scheduled: bool = False,
    force: bool = False,
    now: datetime | None = None,
    config_path: Path | None = None,
    data_path: Path | None = None,
    state_path: Path | None = None,
) -> dict[str, Any]:
    now = now or _now()
    today = now.date().isoformat()
    config = load_config(config_path)
    out_dir = _state_dir()
    state_file = state_path or (out_dir / "state.json")
    latest_file = state_file.parent / "latest.json"
    state = _load_state(state_file)

    if scheduled:
        window = config.get("morning_window") or {}
        now_mins = now.hour * 60 + now.minute
        start_mins = _hhmm_to_minutes(str(window.get("start_hhmm") or "08:00"))
        end_mins = _hhmm_to_minutes(str(window.get("end_hhmm") or "11:30"))
        if now_mins < start_mins or now_mins > end_mins:
            return {"status": "outside_window", "today": today, "checked_at": now.isoformat(timespec="seconds")}

    if (scheduled or commit) and not force:
        existing_today = (state.get("synced_days") or {}).get(today)
        if isinstance(existing_today, dict) and existing_today.get("status") == "success":
            return {
                "status": "already_synced",
                "today": today,
                "row_date": existing_today.get("row_date", ""),
                "synced_at": existing_today.get("synced_at", ""),
                "message": "今日上午已完成直营店评分飞书同步，不重复覆盖。",
            }

    review_summary = load_direct_review_summary(data_path)
    row_date, collected_day = resolve_row_date(review_summary, str(config.get("date_mode") or "target_date"))

    if scheduled and collected_day != today:
        return {
            "status": "waiting_dashboard",
            "today": today,
            "collected_day": collected_day,
            "row_date": row_date,
            "message": f"上午看板评分尚未更新到今日（当前最新采集日：{collected_day or '无'}），等待更新后再同步。",
        }

    if (scheduled or commit) and not force:
        existing_row_sync = (state.get("synced_row_dates") or {}).get(row_date)
        if isinstance(existing_row_sync, dict) and existing_row_sync.get("status") == "success":
            return {
                "status": "already_synced",
                "today": today,
                "row_date": row_date,
                "synced_at": existing_row_sync.get("synced_at", ""),
                "message": f"{row_date} 行已同步过，不重复覆盖。",
            }

    access_token = get_tenant_access_token()
    spreadsheet_token, wiki_title = resolve_spreadsheet_token(access_token, config)
    meta = resolve_sheet_meta(access_token, spreadsheet_token, config)
    sheet_id = meta["sheet_id"]
    can_edit = check_edit_permission(access_token, spreadsheet_token)

    values_payload = _api_json(
        "GET",
        f"/open-apis/sheets/v2/spreadsheets/{url_parse.quote(spreadsheet_token, safe='')}/values/{url_parse.quote(f'{sheet_id}!A1:Z45', safe='')}?valueRenderOption=FormattedValue",
        access_token,
    )
    vr = (values_payload.get("data") or {}).get("valueRange") or (values_payload.get("data") or {}).get("value_range") or {}
    rows = vr.get("values") or []
    columns, date_rows = parse_sheet_layout(
        rows,
        config.get("platform_aliases") or {"美团": ["美团"], "饿了么": ["淘宝闪购", "饿了么"]},
        default_year=int(row_date[:4]),
    )
    if row_date not in date_rows:
        raise FeishuRatingSyncError(
            f"飞书表格「{meta.get('spreadsheet_title') or wiki_title} / {meta['sheet_title']}」中未找到日期行 {row_date}（跨月请更新配置中的飞书文档链接）"
        )
    row_num = date_rows[row_date]
    existing_row = rows[row_num - 1] if row_num - 1 < len(rows) else []

    ready_cells, missing_cells = build_cell_plan(
        columns,
        row_num,
        existing_row,
        review_summary,
        require_fresh_day=today if scheduled else "",
    )

    if scheduled and missing_cells:
        window = config.get("morning_window") or {}
        flush_mins = _hhmm_to_minutes(str(window.get("partial_flush_hhmm") or "10:45"))
        if now.hour * 60 + now.minute < flush_mins:
            return {
                "status": "waiting_partial",
                "today": today,
                "row_date": row_date,
                "row_num": row_num,
                "ready_count": len(ready_cells),
                "missing_count": len(missing_cells),
                "missing": missing_cells,
                "message": "部分直营店评分尚未更新完毕，等待上午采集完成后一次性写入。",
            }

    if not ready_cells:
        raise FeishuRatingSyncError(f"日期 {row_date} 没有可写入的就绪直营店评分")

    result: dict[str, Any] = {
        "status": "preview",
        "mode": "scheduled" if scheduled else ("commit" if commit else "preview"),
        "today": today,
        "collected_day": collected_day,
        "row_date": row_date,
        "row_num": row_num,
        "spreadsheet_title": meta.get("spreadsheet_title") or wiki_title,
        "sheet_id": sheet_id,
        "sheet_title": meta.get("sheet_title") or "",
        "can_edit": can_edit,
        "ready_cells": ready_cells,
        "missing_cells": missing_cells,
        "checked_at": now.isoformat(timespec="seconds"),
    }

    if not (commit or scheduled):
        return result

    if not can_edit:
        raise FeishuRatingSyncError(
            f"飞书应用没有文档「{result['spreadsheet_title']}」的可编辑权限，请先在飞书文档分享中添加应用「熊小小AI看板库存同步」为可编辑。"
        )

    write_and_verify_cells(access_token, spreadsheet_token, sheet_id, row_num, ready_cells)

    synced_at = _now().isoformat(timespec="seconds")
    result["status"] = "success"
    result["synced_at"] = synced_at

    summary_entry = {
        "status": "success",
        "today": today,
        "row_date": row_date,
        "row_num": row_num,
        "spreadsheet_title": result["spreadsheet_title"],
        "sheet_id": sheet_id,
        "written_count": len(ready_cells),
        "missing_count": len(missing_cells),
        "synced_at": synced_at,
    }
    state.setdefault("synced_days", {})[today] = summary_entry
    state.setdefault("synced_row_dates", {})[row_date] = summary_entry
    _atomic_write_json(state_file, state)
    _atomic_write_json(latest_file, result)

    if scheduled and missing_cells:
        missing_names = "、".join(f"{m['store']}{m['header_platform']}" for m in missing_cells)
        _notify_ops(
            f"{row_date} 直营店评分已部分同步飞书（写入 {len(ready_cells)} 项，跳过 {len(missing_cells)} 项）",
            f"部分门店当日评分未就绪：{missing_names}，已保留表格原值未覆写。",
            "如需补录缺失项，待看板评分恢复后手工执行一次覆盖同步。",
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="将上午看板直营店评分同步到飞书表格（只读本地快照，不重复抓平台）")
    parser.add_argument("--commit", action="store_true", help="真实写入飞书并读回校验（默认只预览不写入）")
    parser.add_argument("--scheduled", action="store_true", help="定时模式：仅在上午窗口等待今日快照就绪后覆盖一次")
    parser.add_argument("--force", action="store_true", help="忽略当日已同步标记，强制重新覆盖写入一次")
    parser.add_argument("--config", type=Path, help="可选：自定义配置文件路径")
    parser.add_argument("--data", type=Path, help="可选：自定义 direct-latest.json 路径")
    args = parser.parse_args(argv)

    lock_file = _state_dir() / "sync.lock"
    with _sync_lock(lock_file):
        try:
            result = run_sync(
                commit=args.commit,
                scheduled=args.scheduled,
                force=args.force,
                config_path=args.config,
                data_path=args.data,
            )
        except Exception as exc:
            err_msg = str(exc)
            print(json.dumps({"status": "error", "error": err_msg}, ensure_ascii=False, indent=2), file=sys.stderr)
            if args.scheduled:
                # Notify at most once per day for the same failure message.
                state_file = _state_dir() / "state.json"
                state = _load_state(state_file)
                today = _now().date().isoformat()
                last_err = (state.get("last_notified_error") or {})
                if last_err.get("day") != today or last_err.get("message") != err_msg:
                    _notify_ops(
                        "今日直营店评分自动录入飞书失败",
                        err_msg,
                        "请检查飞书文档编辑权限、当月文档配置或上午评价采集结果。",
                    )
                    state["last_notified_error"] = {"day": today, "message": err_msg}
                    _atomic_write_json(state_file, state)
            return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
