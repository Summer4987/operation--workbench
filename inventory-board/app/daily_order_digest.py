"""15:00 daily-supply order digest: one Excel for every 日配 order in the last 24 hours.

Window: previous day 15:00 (inclusive) to today 15:00 (exclusive), Beijing time.
Source of truth: successful cloud_order outbound imports, minus orders later cancelled
by scripts/cancel_outbound_order.py ("取消恢复-<原文件名>"). Each order's own workbook is
read back, so the digest carries exactly the rows that were sent to stock.
The digest file is only a notification artefact: it is never imported into inventory.
"""
from __future__ import annotations

import shutil
from collections import OrderedDict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from .db import connect
from .order_generator import OUTPUT_DIR, TEMPLATE_PATH, OrderLine, _generate_outbound_order_from_lines

SHEET = "客户订单填写"
CANCEL_PREFIX = "取消恢复-"


def window(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = (now or datetime.now().astimezone())
    end = now.replace(hour=15, minute=0, second=0, microsecond=0)
    if now < end:
        end -= timedelta(days=1)
    return end - timedelta(days=1), end


def _orders(start: datetime, end: datetime, db_connect=connect) -> list[dict]:
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT id, filename, created_at FROM import_files "
            "WHERE source = 'cloud_order' AND movement_type = 'outbound' AND status = 'success' ORDER BY created_at, id"
        ).fetchall()
        cancelled = {
            str(row[0])[len(CANCEL_PREFIX):]
            for row in conn.execute("SELECT filename FROM import_files WHERE source = 'order_cancellation' AND status = 'success'")
        }
        result = []
        for row in rows:
            created = datetime.fromisoformat(str(row[2]))
            if created.tzinfo is None:
                created = created.astimezone()
            if not (start <= created < end) or row[1] in cancelled:
                continue
            store = conn.execute(
                "SELECT store_name FROM movements WHERE import_file_id = ? AND store_name != '' LIMIT 1", (row[0],)
            ).fetchone()
            result.append({"filename": row[1], "created_at": created, "store_name": store[0] if store else ""})
    return result


def _lines(order: dict, output_dir: Path) -> list[OrderLine]:
    path = output_dir / Path(order["filename"]).name
    if not path.exists():
        raise FileNotFoundError(order["filename"])
    sheet = load_workbook(path, data_only=True, read_only=True)[SHEET]
    lines = []
    for values in sheet.iter_rows(min_row=2, max_col=9, values_only=True):
        sku = str(values[0] or "").strip()
        if not sku:
            break
        quantity = Decimal(str(values[4] or 0))
        if quantity <= 0:
            continue
        lines.append(OrderLine(
            store_name=order["store_name"], sku=sku, product_name=str(values[1] or ""), spec=str(values[2] or ""),
            unit=str(values[3] or ""), warehouse="", quantity=quantity, address=str(values[5] or ""),
            contact=str(values[6] or ""), phone=str(values[7] or ""), source_text="15:00日配汇总"))
    return lines


def build(now: datetime | None = None, output_dir: Path = OUTPUT_DIR, template_path: Path = TEMPLATE_PATH, db_connect=connect,
          source_dir: Path | None = None) -> dict:
    """source_dir: where per-order workbooks live (defaults to output_dir); a different output_dir allows dry runs."""
    start, end = window(now)
    orders = _orders(start, end, db_connect)
    stores: OrderedDict[str, int] = OrderedDict()
    lines: list[OrderLine] = []
    missing = []
    for order in orders:
        try:
            order_lines = _lines(order, source_dir or output_dir)
        except FileNotFoundError:
            missing.append(order["filename"])
            continue
        lines.extend(order_lines)
        name = order["store_name"] or (order_lines[0].address if order_lines else "未知门店")
        stores[name] = stores.get(name, 0) + 1
    period = f"{start:%m/%d %H:%M} – {end:%m/%d %H:%M}"
    if not lines:
        text = f"【日配订单汇总】{period}\n本时段没有日配订单。"
        if missing:
            text += f"\n注意：{len(missing)} 单的原始文件缺失，请人工核对。"
        return {"status": "empty", "text": text, "orders": len(orders), "missing": missing}
    generated = _generate_outbound_order_from_lines(lines, [], template_path, output_dir)
    filename = f"熊小小日配汇总_{end:%Y%m%d}_1500.xlsx"
    final = output_dir / filename
    shutil.move(generated["file"], final)
    text = "\n".join([
        f"【日配订单汇总】{period}",
        f"共 {sum(stores.values())} 单，{len(lines)} 行明细",
        *[f"- {name}：{count} 单" for name, count in stores.items()],
        *( [f"注意：{len(missing)} 单的原始文件缺失，未计入，请人工核对。"] if missing else [] ),
        f"文件：{filename}",
    ])
    return {"status": "ready", "text": text, "file": str(final), "filename": filename,
            "orders": sum(stores.values()), "line_count": len(lines), "missing": missing}
