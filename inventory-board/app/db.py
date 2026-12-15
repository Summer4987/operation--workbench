from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from decimal import Decimal
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[1] / "data" / "inventory.sqlite3"
DISABLED_INVENTORY_SKUS = {"CWXXX0004", "LDXXX0005", "LDXXX0006", "LDXXX00011"}
DISABLED_INVENTORY_NAMES = {"打包袋", "熊小小牛排饭-定制无纺布袋-YDC", "熊小小牛排饭-冷冻西兰花（冻）", "熊小小牛排饭-冷冻菠菜（冻）", "冷冻菠菜段", "熊小小牛排饭-冷冻菠菜段（冻）", "熊小小牛排饭-菲力牛排（冻）", "熊小小牛排饭-S里脊（菲力牛排）（冻）", "S里脊（菲力牛排）（冻）"}


@contextmanager
def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# 成都仓 2026-12-15 确认的布局。仅初始化和明确恢复默认时使用。
DEFAULT_LAYOUT = {
    "order": [
        "LDXXX0001", "LDXXX00010", "LDXXX00016", "LDXXX00012", "LDXXX00013", "LDXXX0003", "LDXXX0004",
        "LDXXX0002", "LDXXX0007", "LDXXX00015", "LDXXX00017", "CWXXX0005", "CWXXX0006", "CWXXX0007",
        "CWXXX0001", "CWXXX00010", "CWXXX00011", "LDXXX0009", "CWXXX0009", "LDXXX009", "CWXXX0008",
        "CWXXX0003", "CWXXX0002", "LDXXX0008",
    ],
    "rowStarts": ["CWXXX0001"],
}


def inventory_layout():
    with connect() as conn:
        row = conn.execute("SELECT revision, layout FROM inventory_layout WHERE id=1").fetchone()
        return {**json.loads(row["layout"]), "revision": row["revision"]}


def save_layout(layout, revision):
    with connect() as conn:
        return conn.execute(
            "UPDATE inventory_layout SET layout=?, revision=revision+1 WHERE id=1 AND revision=?",
            (json.dumps(layout), revision),
        ).rowcount == 1


def init_db() -> None:
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS inventory_layout (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, layout TEXT NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO inventory_layout VALUES (1, 1, ?)", (json.dumps(DEFAULT_LAYOUT),))
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                sku TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                spec TEXT DEFAULT '',
                unit TEXT DEFAULT '',
                warehouse TEXT DEFAULT '',
                unit_cost REAL DEFAULT 0,
                warning_threshold REAL DEFAULT 10,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS import_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_hash TEXT NOT NULL UNIQUE,
                filename TEXT NOT NULL,
                movement_type TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual_upload',
                status TEXT NOT NULL,
                line_count INTEGER DEFAULT 0,
                message TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                import_file_id INTEGER NOT NULL,
                row_key TEXT NOT NULL UNIQUE,
                movement_type TEXT NOT NULL,
                sku TEXT NOT NULL,
                name TEXT NOT NULL,
                spec TEXT DEFAULT '',
                unit TEXT DEFAULT '',
                warehouse TEXT DEFAULT '',
                address TEXT DEFAULT '',
                store_name TEXT DEFAULT '',
                quantity REAL NOT NULL,
                signed_quantity REAL NOT NULL,
                document_date TEXT DEFAULT '',
                source_row INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(import_file_id) REFERENCES import_files(id)
            );

            DROP TRIGGER IF EXISTS ignore_disabled_inventory_product_insert;
            CREATE TRIGGER ignore_disabled_inventory_product_insert
            BEFORE INSERT ON products
            WHEN NEW.sku IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              OR NEW.name IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            BEGIN
                SELECT RAISE(IGNORE);
            END;

            DROP TRIGGER IF EXISTS ignore_disabled_inventory_product_update;
            CREATE TRIGGER ignore_disabled_inventory_product_update
            BEFORE UPDATE ON products
            WHEN NEW.sku IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              OR NEW.name IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            BEGIN
                SELECT RAISE(IGNORE);
            END;
            """
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(products)").fetchall()}
        if "unit_cost" not in columns:
            conn.execute("ALTER TABLE products ADD COLUMN unit_cost REAL DEFAULT 0")
        if "lead_days" not in columns:
            conn.execute("ALTER TABLE products ADD COLUMN lead_days INTEGER NOT NULL DEFAULT 7")
        import_columns = {row["name"] for row in conn.execute("PRAGMA table_info(import_files)").fetchall()}
        if "source" not in import_columns:
            conn.execute("ALTER TABLE import_files ADD COLUMN source TEXT NOT NULL DEFAULT 'manual_upload'")
        movement_columns = {row["name"] for row in conn.execute("PRAGMA table_info(movements)").fetchall()}
        if "address" not in movement_columns:
            conn.execute("ALTER TABLE movements ADD COLUMN address TEXT DEFAULT ''")
        if "store_name" not in movement_columns:
            conn.execute("ALTER TABLE movements ADD COLUMN store_name TEXT DEFAULT ''")
        prune_disabled_inventory_products(conn)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def upsert_product(
    conn: sqlite3.Connection,
    *,
    sku: str,
    name: str,
    spec: str = "",
    unit: str = "",
    warehouse: str = "",
    unit_cost: float | int | str = 0,
    update_name: bool = False,
) -> None:
    if _is_disabled_inventory_product(sku=sku, name=name):
        prune_disabled_inventory_products(conn)
        return
    if sku in {"LDXXX0003", "LDXXX00013"}:
        spec = "15kg/箱"
    existing = conn.execute("SELECT sku, name, spec, unit, warehouse, unit_cost FROM products WHERE sku = ?", (sku,)).fetchone()
    parsed_cost = _to_float(unit_cost)
    if existing:
        conn.execute(
            """
            UPDATE products
            SET name = CASE WHEN ? OR name = '' OR name = sku THEN COALESCE(NULLIF(?, ''), name) ELSE name END,
                spec = CASE WHEN sku IN ('LDXXX0003', 'LDXXX00013') OR spec = '' THEN COALESCE(NULLIF(?, ''), spec) ELSE spec END,
                unit = CASE WHEN unit = '' THEN COALESCE(NULLIF(?, ''), unit) ELSE unit END,
                warehouse = CASE WHEN warehouse = '' THEN COALESCE(NULLIF(?, ''), warehouse) ELSE warehouse END,
                unit_cost = CASE WHEN ? > 0 THEN ? ELSE unit_cost END,
                updated_at = ?
            WHERE sku = ?
            """,
            (update_name, name, spec, unit, warehouse, parsed_cost, parsed_cost, now_iso(), sku),
        )
        return

    conn.execute(
        """
        INSERT INTO products (sku, name, spec, unit, warehouse, unit_cost, warning_threshold, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 10, ?)
        """,
        (sku, name or sku, spec, unit, warehouse, parsed_cost, now_iso()),
    )


def create_import(
    conn: sqlite3.Connection,
    *,
    file_hash: str,
    filename: str,
    movement_type: str,
    source: str = "manual_upload",
) -> int | None:
    if conn.execute("SELECT 1 FROM import_files WHERE file_hash = ?", (file_hash,)).fetchone():
        return None
    cursor = conn.execute(
        """
        INSERT INTO import_files (file_hash, filename, movement_type, source, status, created_at)
        VALUES (?, ?, ?, ?, 'processing', ?)
        """,
        (file_hash, filename, movement_type, source, now_iso()),
    )
    return int(cursor.lastrowid)


def finish_import(conn: sqlite3.Connection, import_id: int, *, status: str, line_count: int, message: str = "") -> None:
    conn.execute(
        "UPDATE import_files SET status = ?, line_count = ?, message = ? WHERE id = ?",
        (status, line_count, message, import_id),
    )


def _delivery_totals(conn, today):
    # Use complete Shanghai business days, including days with no shipments.
    rows = conn.execute("""
        WITH shipments AS (
            SELECT m.sku, m.quantity, COALESCE(NULLIF(m.document_date,''), substr(m.created_at,1,10)) AS day,
                   TRIM(COALESCE(m.store_name,'')) NOT IN ('','未识别门店') AS identified
            FROM movements m JOIN import_files f ON f.id=m.import_file_id
            WHERE m.movement_type='outbound' AND f.status='success'
              AND f.source IN ('cloud_order','manual_upload','manual_screenshot_outbound')
              AND f.message NOT LIKE '%盘点%' AND f.message NOT LIKE '%调整%'
              AND m.signed_quantity < 0 AND m.quantity > 0
              AND m.id NOT IN (
                  SELECT CAST(substr(r.row_key, instr(r.row_key, ':restore:') + 9) AS INTEGER)
                  FROM movements r JOIN import_files c ON c.id=r.import_file_id
                  WHERE c.source='order_cancellation' AND c.status='success' AND instr(r.row_key, ':restore:')>0
              )
        )
        SELECT sku, SUM(CASE WHEN identified AND day>=? THEN quantity ELSE 0 END) AS week,
               SUM(CASE WHEN identified THEN quantity ELSE 0 END) AS month,
               SUM(CASE WHEN NOT identified THEN quantity ELSE 0 END) AS excluded
        FROM shipments WHERE day>=? AND day<? GROUP BY sku
    """, tuple((today - timedelta(days=n)).isoformat() for n in (7, 30, 0)))
    return {row['sku']: row for row in rows}


def _forecast(item, totals, today):
    week, month, excluded = (totals[k] for k in ('week', 'month', 'excluded')) if totals else (0, 0, 0)
    # Combine fractions before flooring so exact whole days don't lose a day to rounding.
    daily = (Fraction(str(week)) * 2 / 7 + Fraction(str(month)) * 3 / 30) / 5
    stock = max(Fraction(str(item['balance'])), 0)
    days = stock // (daily * 6 / 5) if daily else None
    lead = item.pop('lead_days')
    enabled = item['warning_threshold'] != -1
    def date_after(n):
        return (today + timedelta(days=n)).isoformat() if n <= (date.max - today).days else None
    return dict(week=week, month=month, excluded=excluded, daily=float(daily),
                through=date_after(-1), lead_days=lead, safe_days=days, enabled=enabled,
                due=enabled and days is not None and days <= lead,
                runout=date_after(stock // daily) if daily else None,
                reorder=date_after(max(0, days - lead)) if enabled and daily else None)


def set_lead_days(sku: str, days: int) -> bool:
    with connect() as conn:
        return conn.execute("UPDATE products SET lead_days=? WHERE sku=?", (days, sku)).rowcount == 1


def inventory_summary(*, forecast=False) -> list[dict]:
    with connect() as conn:
        if forecast:
            conn.execute("BEGIN")
            today = datetime.now(timezone(timedelta(hours=8))).date()
            totals = _delivery_totals(conn, today)
        rows = conn.execute(
            """
            SELECT
                p.sku,
                p.name,
                p.spec,
                p.unit,
                p.warehouse,
                p.unit_cost,
                p.warning_threshold, p.lead_days,
                COALESCE(SUM(m.signed_quantity), 0) AS balance,
                COALESCE(SUM(m.signed_quantity), 0) * COALESCE(p.unit_cost, 0) AS inventory_value,
                MAX(CASE WHEN m.movement_type = 'inbound' THEN m.created_at END) AS last_inbound_at,
                MAX(CASE WHEN m.movement_type = 'outbound' THEN m.created_at END) AS last_outbound_at
            FROM products p
            LEFT JOIN movements m ON m.sku = p.sku
            WHERE p.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              AND p.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            GROUP BY p.sku
            ORDER BY
                CASE
                    WHEN p.sku LIKE 'LD%' THEN 0
                    WHEN p.sku LIKE 'CW%' THEN 1
                    ELSE 2
                END,
                CAST(substr(p.sku, -4) AS INTEGER),
                p.sku
            """
        ).fetchall()
    items = [dict(row) for row in rows]
    for item in items:
        if forecast:
            item["forecast"] = _forecast(item, totals.get(item["sku"]), today)
        else:
            item.pop("lead_days")
    return items


def inventory_warning_items(skus: list[str] | set[str] | tuple[str, ...]) -> list[dict]:
    clean_skus = sorted(
        {str(sku).strip() for sku in skus if str(sku).strip() and str(sku).strip() not in DISABLED_INVENTORY_SKUS}
    )
    if not clean_skus:
        return []
    placeholders = ",".join("?" for _ in clean_skus)
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT
                p.sku,
                p.name,
                p.spec,
                p.unit,
                p.warehouse,
                p.warning_threshold,
                COALESCE(SUM(m.signed_quantity), 0) AS balance
            FROM products p
            LEFT JOIN movements m ON m.sku = p.sku
            WHERE p.sku IN ({placeholders})
              AND p.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              AND p.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            GROUP BY p.sku
            HAVING balance <= p.warning_threshold
            ORDER BY balance ASC, p.sku
            """,
            clean_skus,
        ).fetchall()
    return [dict(row) for row in rows]


def _is_disabled_inventory_product(*, sku: str, name: str = "") -> bool:
    clean_sku = str(sku or "").strip()
    clean_name = str(name or "").strip()
    return clean_sku in DISABLED_INVENTORY_SKUS or clean_name in DISABLED_INVENTORY_NAMES


def prune_disabled_inventory_products(conn: sqlite3.Connection) -> None:
    sku_placeholders = ",".join("?" for _ in DISABLED_INVENTORY_SKUS)
    name_placeholders = ",".join("?" for _ in DISABLED_INVENTORY_NAMES)
    params = [*sorted(DISABLED_INVENTORY_SKUS), *sorted(DISABLED_INVENTORY_NAMES)]
    conn.execute(
        f"""
        DELETE FROM products
        WHERE sku IN ({sku_placeholders})
           OR name IN ({name_placeholders})
        """,
        params,
    )


def recent_imports(limit: int = 20) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, filename, movement_type, source, status, line_count, message, created_at
            FROM import_files
            WHERE filename NOT LIKE '%打包袋%'
              AND filename NOT LIKE '%CWXXX0004%'
              AND filename NOT LIKE '%冷冻西兰花%'
              AND filename NOT LIKE '%LDXXX0005%'
              AND message NOT LIKE '%打包袋%'
              AND message NOT LIKE '%CWXXX0004%'
              AND message NOT LIKE '%冷冻西兰花%'
              AND message NOT LIKE '%LDXXX0005%'
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def recent_movements(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                movements.movement_type,
                movements.sku,
                movements.name,
                movements.quantity,
                movements.unit,
                movements.store_name,
                movements.document_date,
                import_files.filename,
                movements.created_at
            FROM movements
            JOIN import_files ON import_files.id = movements.import_file_id
            WHERE movements.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              AND movements.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            ORDER BY movements.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def delivery_months() -> list[str]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT substr(created_at, 1, 7) AS month
            FROM movements
            WHERE movement_type = 'outbound'
              AND created_at != ''
              AND sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              AND name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            ORDER BY month DESC
            """
        ).fetchall()
    return [row["month"] for row in rows if row["month"]]


def store_delivery_summary(month: str | None = None) -> list[dict]:
    params = []
    month_filter = ""
    if month:
        month_filter = "AND substr(m.created_at, 1, 7) = ?"
        params.append(month)

    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT
                COALESCE(NULLIF(m.store_name, ''), '未识别门店') AS store_name,
                COALESCE(NULLIF(m.document_date, ''), substr(m.created_at, 1, 10)) AS delivery_date,
                m.sku,
                p.name AS product_name,
                p.unit,
                SUM(m.quantity) AS quantity
            FROM movements m
            LEFT JOIN products p ON p.sku = m.sku
            WHERE m.movement_type = 'outbound'
            AND m.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
            AND m.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            {month_filter}
            GROUP BY store_name, delivery_date, m.sku
            ORDER BY
                CASE store_name
                    WHEN '银泰城店' THEN 1
                    WHEN '万象城店' THEN 2
                    WHEN '金融城店' THEN 3
                    WHEN '保利中心店' THEN 4
                    ELSE 9
                END,
                delivery_date DESC,
                CASE
                    WHEN m.sku LIKE 'LD%' THEN 0
                    WHEN m.sku LIKE 'CW%' THEN 1
                    ELSE 2
                END,
                CAST(substr(m.sku, -4) AS INTEGER),
                m.sku
            """,
            params,
        ).fetchall()

    stores: dict[str, dict] = {}
    for row in rows:
        item = dict(row)
        store_name = item.pop("store_name")
        delivery_date = item.pop("delivery_date") or "未注明日期"
        store = stores.setdefault(store_name, {"items": {}, "dates": {}})
        sku = item["sku"]
        existing = store["items"].setdefault(
            sku,
            {
                "sku": sku,
                "product_name": item["product_name"],
                "unit": item["unit"],
                "quantity": 0,
            },
        )
        existing["quantity"] += item["quantity"] or 0
        store["dates"][delivery_date] = store["dates"].get(delivery_date, 0) + (item["quantity"] or 0)

    result = []
    for store_name, payload in stores.items():
        dates = [
            {"date": date, "quantity": quantity}
            for date, quantity in sorted(payload["dates"].items(), reverse=True)
        ]
        result.append({"store_name": store_name, "items": list(payload["items"].values()), "dates": dates})
    return result


def inventory_flow_summary(month: str | None = None, limit: int = 80) -> dict:
    params: list[str] = []
    movement_filter = ""
    if month:
        movement_filter = "AND substr(m.created_at, 1, 7) = ?"
        params.append(month)

    with connect() as conn:
        product_rows = conn.execute(
            f"""
            SELECT
                p.sku,
                p.name,
                p.spec,
                p.unit,
                p.warehouse,
                p.unit_cost,
                COALESCE(SUM(CASE WHEN m.movement_type = 'inbound' {movement_filter} THEN m.quantity ELSE 0 END), 0) AS inbound_quantity,
                COALESCE(SUM(CASE WHEN m.movement_type = 'outbound' {movement_filter} THEN m.quantity ELSE 0 END), 0) AS outbound_quantity,
                COALESCE(SUM(m.signed_quantity), 0) AS current_balance,
                COALESCE(SUM(m.signed_quantity), 0) * COALESCE(p.unit_cost, 0) AS current_value,
                MAX(CASE WHEN m.movement_type = 'inbound' THEN m.created_at END) AS last_inbound_at,
                MAX(CASE WHEN m.movement_type = 'outbound' THEN m.created_at END) AS last_outbound_at
            FROM products p
            LEFT JOIN movements m ON m.sku = p.sku
            WHERE p.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
              AND p.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            GROUP BY p.sku
            HAVING inbound_quantity > 0 OR outbound_quantity > 0 OR current_balance != 0
            ORDER BY outbound_quantity DESC, inbound_quantity DESC, current_value DESC, p.sku
            LIMIT ?
            """,
            [*params, *params, limit],
        ).fetchall()

        store_rows = conn.execute(
            f"""
            SELECT
                m.sku,
                COALESCE(NULLIF(m.store_name, ''), '未识别去向') AS destination,
                SUM(m.quantity) AS quantity
            FROM movements m
            WHERE m.movement_type = 'outbound'
            AND m.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
            AND m.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            {movement_filter}
            GROUP BY m.sku, destination
            ORDER BY m.sku, quantity DESC
            """,
            params,
        ).fetchall()

        recent_rows = conn.execute(
            f"""
            SELECT
                m.movement_type,
                m.sku,
                m.name,
                m.quantity,
                m.unit,
                COALESCE(NULLIF(m.store_name, ''), NULLIF(m.address, ''), '未识别去向') AS destination,
                m.document_date,
                m.created_at,
                f.filename,
                f.source
            FROM movements m
            JOIN import_files f ON f.id = m.import_file_id
            WHERE 1 = 1
            AND m.sku NOT IN ('CWXXX0004', 'LDXXX0005', 'LDXXX0006', 'LDXXX00011')
            AND m.name NOT IN ('打包袋', '熊小小牛排饭-定制无纺布袋-YDC', '熊小小牛排饭-冷冻西兰花（冻）', '熊小小牛排饭-冷冻菠菜（冻）', '冷冻菠菜段', '熊小小牛排饭-冷冻菠菜段（冻）', '熊小小牛排饭-菲力牛排（冻）', '熊小小牛排饭-S里脊（菲力牛排）（冻）', 'S里脊（菲力牛排）（冻）')
            {movement_filter}
            ORDER BY m.id DESC
            LIMIT 40
            """,
            params,
        ).fetchall()

    destinations: dict[str, list[dict]] = {}
    for row in store_rows:
        item = dict(row)
        destinations.setdefault(item["sku"], []).append(
            {
                "destination": item["destination"],
                "quantity": item["quantity"] or 0,
            }
        )

    items = []
    for row in product_rows:
        item = dict(row)
        item["destinations"] = destinations.get(item["sku"], [])[:8]
        items.append(item)

    totals = {
        "inbound_quantity": sum(float(item["inbound_quantity"] or 0) for item in items),
        "outbound_quantity": sum(float(item["outbound_quantity"] or 0) for item in items),
        "current_value": sum(float(item["current_value"] or 0) for item in items),
        "sku_count": len(items),
    }
    return {
        "month": month or "",
        "items": items,
        "recent_movements": [dict(row) for row in recent_rows],
        "totals": totals,
    }


def set_warning_threshold(sku: str, threshold: Decimal) -> bool:
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE products SET warning_threshold = ?, updated_at = ? WHERE sku = ?",
            (float(threshold), now_iso(), sku),
        )
        return cursor.rowcount > 0


def _to_float(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0
