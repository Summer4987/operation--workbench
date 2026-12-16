"""Persistent personal todo & candidate triage store under DailyMemory."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from memory import ROOT

DAY = dt.timedelta(days=1)

NOISE_SOURCES = (
    "熊小小助手",
    "熊小小工作助手",
    "通知助手",
    "微信团队",
    "微信支付",
    "文件传输助手",
)

SECRET_RE = re.compile(r"验证码|密码|密钥|Bearer |https?://", re.I)

CN_NUM = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def db_path(root: Path | None = None) -> Path:
    return (root or ROOT) / "todos.db"


def clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def date_of(text: str, base: dt.date) -> dt.date | None:
    text = str(text or "")
    match = re.search(r"(?:(20\d\d)[年-])?(\d{1,2})[月-](\d{1,2})[日号]?", text)
    if match:
        try:
            return dt.date(int(match[1] or base.year), int(match[2]), int(match[3]))
        except ValueError:
            return None
    for pattern, delta in (
        ("昨天|昨晚", -1),
        ("后天", 2),
        ("明天|明早|明晚|明上午|明下午", 1),
        ("今天|今晚|今早", 0),
    ):
        if re.search(pattern, text):
            return base + delta * DAY
    return None


def is_noise_source(source: str) -> bool:
    s = clean(source)
    return any(name in s for name in NOISE_SOURCES)


def clean_source_name(source: str) -> str:
    s = clean(source)
    s = re.sub(r"[&＆!！]+$", "", s).strip()
    s = re.sub(r"^熊小小(?:牛排饭)?[-—_ ]+", "", s).strip()
    s = re.sub(r"[（(]\d+[）)]$", "", s).strip()
    return s


def replace_relative_dates(text: str, scan_date: dt.date) -> str:
    def _rep(match):
        word = match.group(0)
        offset = {"今天": 0, "今早": 0, "今晚": 0, "明天": 1, "明早": 1, "明晚": 1, "后天": 2}.get(word)
        if offset is None:
            return word
        target = scan_date + offset * DAY
        return f"{target.month}月{target.day}日"

    return re.sub(r"明天|明早|明晚|后天", _rep, text)


def _source_mentioned(source: str, text: str) -> bool:
    if not source:
        return True
    if source in text:
        return True
    # Check meaningful chunks of group names (e.g. "嘉禾米业" in "嘉禾米业送货群")
    parts = [p for p in re.split(r"[-—_/ ·]+", source) if len(p) >= 2]
    for part in parts:
        core = re.sub(r"(?:送货|工作|沟通|服务|通知)?群$", "", part)
        if len(core) >= 2 and core in text:
            return True
    return False


def condense_wechat_todo(source: str, task: str, scan_date: dt.date) -> tuple[str, str]:
    who = clean_source_name(source)
    body = clean(task)
    body = replace_relative_dates(body, scan_date)
    body = body.rstrip("。！？;；")
    if who and not _source_mentioned(who, body):
        title = f"{body}（{who}）"
    else:
        title = body
    return who, title[:48]


def condense_wechat_reply(who_raw: str, summary: str, scan_date: dt.date) -> tuple[str, str]:
    who = clean_source_name(who_raw)
    text = clean(summary)
    # Remove parenthetical chat details and multi-turn back-and-forth chatter
    text = re.sub(r"[（(][^（）()]{0,80}[）)]", "", text)
    text = re.split(r"[，,；;。](?:我方回|对方说|尚未确认|目前还未|暂时还没)", text)[0]
    text = re.sub(r"^对方(?:询问|问|发消息问|咨询|催问|确认)[：:]?", "", text).strip()
    text = replace_relative_dates(text, scan_date).rstrip("。！？，,；;")
    if not text:
        text = "确认未决事项"
    if not re.match(r"^(?:确认|回复|跟进|处理|沟通)", text):
        text = "确认" + text
    prefix = f"回复{who}：" if who else "回复："
    title = (prefix + text)[:48]
    return who, title


def condense_jimi_reminder(text: str) -> str:
    raw = clean(text)
    # Extract clock time if present
    time_tag = ""
    tm = re.search(r"(上午|早上|明早|今早|中午|下午|晚上|明晚|今晚)?\s*(\d{1,2})\s*[:：点时]\s*(半|\d{1,2})?\s*分?", raw)
    if tm:
        period, hour_s, minute_s = tm.group(1) or "", tm.group(2), tm.group(3)
        hour = int(hour_s)
        minute = 30 if minute_s == "半" else int(minute_s or 0)
        if period in ("下午", "晚上", "明晚", "今晚") and 1 <= hour < 12:
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            time_tag = f"{hour:02d}:{minute:02d}"

    body = raw
    # Strip reminder boilerplate and date/time lead-ins
    body = re.sub(
        r"^(?:帮我|请)?(?:设置|设定|定|建|加|记)?(?:一个|一下)?(?:提醒事项|提醒|待办事项|待办|日程|闹钟)[：:，, ]*",
        "",
        body,
    )
    body = re.sub(
        r"(?:今天|明天|后天|今早|明早|今晚|明晚)?\s*(?:上午|早上|中午|下午|晚上)?\s*(?:\d{1,2}\s*[:：点时]\s*(?:半|\d{1,2})?\s*分?)?\s*(?:提醒我|记得要|记得)",
        "",
        body,
    )
    body = re.sub(
        r"^(?:今天|明天|后天|今早|明早|今晚|明晚)?\s*(?:上午|早上|中午|下午|晚上)?\s*(?:\d{1,2}\s*[:：点时]\s*(?:半|\d{1,2})?\s*分?)\s*",
        "",
        body,
    )
    body = re.sub(r"^[，,：:、 ]+|(?:问题)?[。！？，,；; ]+$", "", body).strip()
    if not body:
        body = raw.rstrip("。！？")
    body = body[:44]
    return f"{time_tag} {body}" if time_tag else body


def reminder_key(text: str) -> str:
    cleaned = re.sub(
        r"[^一-龥0-9a-zA-Z]|提醒我|事项|设置|处理|问题|明天|今天|上午|下午|晚上|早上|一个|待办|的",
        "",
        clean(text),
    )
    return cleaned.lower()


def item_fingerprint(source_kind: str, who: str, title: str) -> str:
    norm = re.sub(r"[^一-龥0-9a-zA-Z]", "", f"{who}|{title}".lower())
    return hashlib.sha256(f"{source_kind}:{norm}".encode()).hexdigest()[:24]


def open_db(root: Path | None = None) -> sqlite3.Connection:
    base = root or ROOT
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = db_path(base)
    conn = sqlite3.connect(path, timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT UNIQUE NOT NULL,
            source TEXT NOT NULL,
            who TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            raw_source TEXT NOT NULL DEFAULT '',
            raw_task TEXT NOT NULL DEFAULT '',
            due_date TEXT NOT NULL DEFAULT '',
            scan_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ingested_scans (
            scan_key TEXT PRIMARY KEY,
            ingested_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS prompt_slots (
            mode TEXT NOT NULL,
            slot INTEGER NOT NULL,
            kind TEXT NOT NULL,
            item_id INTEGER NOT NULL DEFAULT 0,
            ref_key TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL DEFAULT '',
            shown_at TEXT NOT NULL,
            PRIMARY KEY (mode, slot)
        );
        CREATE TABLE IF NOT EXISTS done_reminders (
            ref_key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            done_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    return conn


def _now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def ingest_summary(
    scan_key: str,
    stamp: str,
    summary: dict | None,
    root: Path | None = None,
) -> list[dict]:
    """Ingest a WeChat scan summary into todos.db.

    If summary carries MacBook-reviewed `decisions` (`reviewed_on_mac=True`),
    records them directly with their chosen status ('confirmed'/'done'/'ignored')
    and returns only newly added 'pending' items (empty when fully reviewed on Mac).
    """
    if not summary:
        return []
    reviewed_on_mac = bool(summary.get("reviewed_on_mac"))
    decisions = summary.get("decisions") if reviewed_on_mac else None
    todos = summary.get("todos") or []
    replies = summary.get("replies") or []
    if not reviewed_on_mac and not todos and not replies:
        return []

    scan_date = dt.date.fromisoformat(str(stamp)[:10])
    now = _now_iso()
    added_pending: list[dict] = []

    with open_db(root) as db:
        if scan_key and db.execute(
            "SELECT 1 FROM ingested_scans WHERE scan_key=?", (scan_key,)
        ).fetchone():
            return []

        if reviewed_on_mac and isinstance(decisions, list):
            for x in decisions:
                status = x.get("status")
                if status not in ("confirmed", "done", "ignored", "pending"):
                    status = "pending"
                source_kind = x.get("kind") or "wechat_todo"
                raw_src = clean(x.get("raw_source") or x.get("source"))
                raw_task = clean(x.get("raw_task") or x.get("title"))
                title = clean(x.get("title"))
                who = clean_source_name(x.get("source") or raw_src)
                due = clean(x.get("due_date"))
                if not title or is_noise_source(raw_src) or SECRET_RE.search(raw_src + " " + title):
                    continue
                fp = item_fingerprint(source_kind, who, raw_task or title)
                existing = db.execute("SELECT id, status FROM items WHERE fingerprint=?", (fp,)).fetchone()
                if existing:
                    db.execute(
                        "UPDATE items SET title=?, due_date=?, status=?, updated_at=? WHERE id=?",
                        (title[:48], due, status, now, existing["id"]),
                    )
                else:
                    cur = db.execute(
                        """INSERT OR IGNORE INTO items
                           (fingerprint, source, who, title, raw_source, raw_task, due_date, scan_date, status, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (fp, source_kind, who, title[:48], raw_src, raw_task, due, scan_date.isoformat(), status, now, now),
                    )
                    if cur.rowcount and status == "pending":
                        row = db.execute("SELECT * FROM items WHERE id=?", (cur.lastrowid,)).fetchone()
                        if row:
                            added_pending.append(dict(row))
            if scan_key:
                db.execute(
                    "INSERT OR IGNORE INTO ingested_scans (scan_key, ingested_at) VALUES (?, ?)",
                    (scan_key, now),
                )
            db.commit()
            return added_pending

        candidates: list[tuple[str, str, str, str, str, str]] = []
        for x in todos:
            raw_src = clean(x.get("source"))
            raw_task = clean(x.get("task"))
            if not raw_task or is_noise_source(raw_src) or SECRET_RE.search(raw_src + " " + raw_task):
                continue
            deadline = clean(x.get("deadline"))
            when = date_of(deadline, scan_date) or date_of(raw_task, scan_date)
            who, title = condense_wechat_todo(raw_src, raw_task, scan_date)
            candidates.append((
                "wechat_todo",
                who,
                title,
                raw_src,
                raw_task,
                when.isoformat() if when else "",
            ))

        for x in replies:
            raw_who = clean(x.get("who"))
            raw_sum = clean(x.get("summary"))
            if not raw_sum or is_noise_source(raw_who) or SECRET_RE.search(raw_who + " " + raw_sum):
                continue
            who, title = condense_wechat_reply(raw_who, raw_sum, scan_date)
            candidates.append((
                "wechat_reply",
                who,
                title,
                raw_who,
                raw_sum,
                "",
            ))

        for source_kind, who, title, raw_src, raw_task, due in candidates:
            fp = item_fingerprint(source_kind, who, raw_task or title)
            cur = db.execute(
                """INSERT OR IGNORE INTO items
                   (fingerprint, source, who, title, raw_source, raw_task, due_date, scan_date, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                (fp, source_kind, who, title, raw_src, raw_task, due, scan_date.isoformat(), now, now),
            )
            if cur.rowcount:
                row = db.execute("SELECT * FROM items WHERE id=?", (cur.lastrowid,)).fetchone()
                if row:
                    added_pending.append(dict(row))

        if scan_key:
            db.execute(
                "INSERT OR IGNORE INTO ingested_scans (scan_key, ingested_at) VALUES (?, ?)",
                (scan_key, now),
            )
        db.commit()
    return added_pending


def sync_from_inbox(today: dt.date, root: Path | None = None) -> list[dict]:
    """Ensure recent inbox.db scans (last 3 days) are ingested into todos.db."""
    base = root or ROOT
    inbox = base / "inbox.db"
    if not inbox.is_file():
        return []
    cutoff = (today - 3 * DAY).isoformat()
    added: list[dict] = []
    with sqlite3.connect(inbox.as_uri() + "?mode=ro", uri=True) as src:
        rows = src.execute(
            "SELECT id, stamp, record FROM scans WHERE substr(stamp,1,10) >= ? ORDER BY stamp ASC, rowid ASC",
            (cutoff,),
        ).fetchall()
    for scan_key, stamp, raw in rows:
        record = json.loads(raw)
        summary = record.get("summary") or {}
        if summary:
            added.extend(ingest_summary(scan_key, stamp, summary, root=base))
    return added


def list_items(status: str, root: Path | None = None) -> list[dict]:
    with open_db(root) as db:
        rows = db.execute(
            "SELECT * FROM items WHERE status=? ORDER BY scan_date DESC, id ASC",
            (status,),
        ).fetchall()
        return [dict(r) for r in rows]


def is_reminder_done(ref_key: str, root: Path | None = None) -> bool:
    if not ref_key:
        return False
    with open_db(root) as db:
        rows = db.execute("SELECT ref_key FROM done_reminders").fetchall()
    for r in rows:
        prev = r["ref_key"]
        if prev == ref_key or (len(prev) >= 5 and len(ref_key) >= 5 and (prev in ref_key or ref_key in prev)):
            return True
    return False


def save_slots(mode: str, entries: list[dict], root: Path | None = None) -> None:
    """Persist currently displayed 1..N slot mapping for 'review' or 'todo'."""
    now = _now_iso()
    with open_db(root) as db:
        db.execute("DELETE FROM prompt_slots WHERE mode=?", (mode,))
        for idx, entry in enumerate(entries, start=1):
            db.execute(
                """INSERT INTO prompt_slots (mode, slot, kind, item_id, ref_key, label, shown_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    mode,
                    idx,
                    entry["kind"],
                    int(entry.get("item_id") or 0),
                    entry.get("ref_key") or "",
                    entry.get("label") or "",
                    now,
                ),
            )
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_mode', ?)", (mode,))
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_shown_at', ?)", (now,))
        db.commit()


def get_slots(mode: str, root: Path | None = None) -> list[dict]:
    with open_db(root) as db:
        rows = db.execute(
            "SELECT * FROM prompt_slots WHERE mode=? ORDER BY slot ASC", (mode,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_last_mode(root: Path | None = None) -> str:
    with open_db(root) as db:
        row = db.execute("SELECT value FROM meta WHERE key='last_mode'").fetchone()
        return row["value"] if row else ""


def format_review_list(today: dt.date, root: Path | None = None, is_new_scan: bool = False) -> str:
    pending = list_items("pending", root=root)
    if not pending:
        return "当前没有待核对的微信候选事项。"
    entries = [
        dict(kind="wechat", item_id=item["id"], ref_key="", label=item["title"])
        for item in pending
    ]
    save_slots("review", entries, root=root)

    header = f"【微信待办核对 · {today.month}月{today.day}日】"
    intro = (
        "刚扫描到以下候选事项，确认后才会进入每日待办："
        if is_new_scan
        else f"当前有 {len(pending)} 条微信候选待确认，确认后才会进入每日待办："
    )
    lines = [header, intro, ""]
    for idx, item in enumerate(pending, start=1):
        lines.append(f"{idx}. {item['title']}")
    lines.extend([
        "",
        "—",
        "直接回复编号即可处理：",
        "· 留 1 3（加入待办）",
        "· 完成 2（标记已完成）",
        "· 忽略 4（不是待办）",
        "也可混合回复，如「1 3 保留，2 已完成，其余忽略」",
    ])
    return "\n".join(lines)


def _extract_nums(segment: str) -> list[int]:
    # Normalize Chinese digits like 一二三四五六七八九十
    s = segment
    # Handle 11..19 like 十一 -> 11
    s = re.sub(r"十([一二三四五六七八九])", lambda m: str(10 + CN_NUM[m.group(1)]), s)
    for ch, val in CN_NUM.items():
        s = s.replace(ch, f" {val} ")
    nums: list[int] = []
    # Ranges: 1-3, 1到3, 1至3, 1~3
    for m in re.finditer(r"(\d{1,2})\s*[-~～到至]\s*(\d{1,2})", s):
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= b <= 50:
            nums.extend(range(a, b + 1))
    s_no_range = re.sub(r"\d{1,2}\s*[-~～到至]\s*\d{1,2}", " ", s)
    for m in re.finditer(r"\d{1,2}", s_no_range):
        v = int(m.group(0))
        if 1 <= v <= 50:
            nums.append(v)
    return list(dict.fromkeys(nums))


ACTION_RULES = [
    ("confirmed", re.compile(r"还没完成|没完成|未完成|没办完|没搞定|没处理|还没处理")),
    ("done", re.compile(r"已完成|完成了|完成|办完了?|搞定了?|做好了?|已处理|已解决|已回复|已办|销项")),
    ("ignored", re.compile(r"不是待办|不是真待办|非待办|不算|不用管|不需要|忽略|删掉|删除|去掉|不要|取消|跳过|排除")),
    ("confirmed", re.compile(r"加入待办|进待办|真待办|是真的|是待办|只保留|只留|只要|保留|确认|(?<!保)留(?![意言下])")),
]


def _detect_action(clause: str) -> str | None:
    for action, pattern in ACTION_RULES:
        if pattern.search(clause):
            return action
    return None


def _count_distinct_actions(clause: str) -> int:
    found = set()
    for action, pattern in ACTION_RULES:
        if pattern.search(clause):
            found.add(action)
    return len(found)


SUB_TRIAGE_RE = re.compile(
    r"(?:(?:只?留|保留|确认|加入待办|加入|忽略|删掉?|删除|不要|去掉|取消|已完成|完成了?|办完了?|搞定了?|做好了?|已处理|销项)(?:了)?\s*[0-9一二三四五六七八九十、和与及\-~～到至 ]+"
    r"|[0-9一二三四五六七八九十、和与及\-~～到至 ]+(?:号|项)?\s*(?:只?留|保留|确认|是真的|是待办|加入待办|加入|还没完成|没完成|未完成|忽略|不是待办|删掉?|删除|不要|去掉|取消|已完成|完成了?|办完了?|搞定了?|做好了?|已处理))"
)


def parse_triage_command(text: str) -> dict | None:
    """Parse natural-language review / completion replies.

    Returns None if text is not a triage/review/completion command.
    Otherwise returns dict with keys:
      - type: 'show_review' | 'apply'
      - ops: list of (action, nums_or_all) where action in ('confirmed','done','ignored')
      - remainder_action: optional action for '其余/其他/剩下' or '只留'
      - explicit_mode: 'review' | 'todo' | ''
    """
    raw = clean(text)
    if not raw:
        return None

    # Explicit show review commands
    if re.fullmatch(
        r"(?:请|帮我)?(?:查看|看看|看下|打开)?(?:微信)?(?:待办)?(?:核对|待确认|候选|待核对)(?:一下|清单|列表|待办|事项)?[？?。!]?",
        raw,
    ):
        return {"type": "show_review"}

    # Questions or lookup requests are not triage mutations
    if re.search(r"什么|哪些|哪几|吗[？?]?$|[？?]|怎么|查一下|查记忆|回忆|上次|微信记录|极米记得", raw):
        return None

    # Split into clauses by Chinese/English punctuation or line breaks
    clauses = [c.strip() for c in re.split(r"[，,；;。！？!\n]+", raw) if c.strip()]
    ops: list[tuple[str, list[int] | str]] = []
    remainder_action: str | None = None
    explicit_mode = ""

    if re.search(r"核对|候选|待确认|真待办|保留|只留|(?<!保)留(?![意言下])|忽略|不是待办", raw):
        explicit_mode = "review"
    elif re.search(r"待办", raw) and re.search(r"完成|办完|搞定|销项", raw):
        explicit_mode = "todo"

    for clause in clauses:
        # "其余忽略" / "其他不要" / "剩下的都完成了"
        if re.search(r"其余|其他|其它|剩下|剩余", clause):
            act = _detect_action(clause)
            if act:
                remainder_action = act
                continue

        # "全部保留" / "全忽略" / "都完成了"
        if re.search(r"全部|全都|全|都", clause) and not _extract_nums(clause):
            act = _detect_action(clause)
            if act:
                ops.append((act, "all"))
                continue

        # Support inline multi-action without punctuation: "1保留 2完成 3忽略" or "留1 3 2完成"
        if _count_distinct_actions(clause) >= 2:
            sub_matches = list(SUB_TRIAGE_RE.finditer(clause))
            if sub_matches:
                for m in sub_matches:
                    seg = m.group(0)
                    s_nums = _extract_nums(seg)
                    s_act = _detect_action(seg)
                    if s_nums and s_act:
                        ops.append((s_act, s_nums))
                        if re.search(r"只(?:留|保留|要|有)", seg) and s_act == "confirmed":
                            remainder_action = "ignored"
                continue

        # Single action clause: "只留 1 3" / "1和3是真的" / "2已完成"
        only_keep = bool(re.search(r"只(?:留|保留|要|有)", clause))
        nums = _extract_nums(clause)
        act = _detect_action(clause)
        if nums and act:
            ops.append((act, nums))
            if only_keep and act == "confirmed":
                remainder_action = "ignored"
            continue

    if not ops and not remainder_action:
        return None
    return {
        "type": "apply",
        "ops": ops,
        "remainder_action": remainder_action,
        "explicit_mode": explicit_mode,
    }


def apply_triage(text: str, today: dt.date, root: Path | None = None) -> str | None:
    """Handle review or completion reply. Returns reply text, or None if not a valid command."""
    cmd = parse_triage_command(text)
    if not cmd:
        return None
    if cmd["type"] == "show_review":
        sync_from_inbox(today, root=root)
        return format_review_list(today, root=root, is_new_scan=False)

    # Determine which slot table to apply against
    last_mode = get_last_mode(root=root)
    mode = cmd["explicit_mode"] or last_mode
    slots = get_slots(mode, root=root) if mode else []
    if not slots:
        # Fallback: try the other mode if only one has active slots
        alt = "todo" if mode == "review" else "review"
        alt_slots = get_slots(alt, root=root)
        if alt_slots:
            mode = alt
            slots = alt_slots

    if not slots:
        # If there are pending items even without slots saved yet, offer review
        pending = list_items("pending", root=root)
        if pending and cmd["explicit_mode"] == "review":
            return format_review_list(today, root=root, is_new_scan=False)
        return None

    slot_map = {s["slot"]: s for s in slots}
    valid_max = max(slot_map)

    assignments: dict[int, str] = {}
    invalid: list[int] = []
    for action, target in cmd["ops"]:
        if target == "all":
            for num in slot_map:
                assignments[num] = action
        else:
            for num in target:
                if num in slot_map:
                    assignments[num] = action
                else:
                    invalid.append(num)

    if cmd["remainder_action"]:
        for num in slot_map:
            if num not in assignments:
                assignments[num] = cmd["remainder_action"]

    if not assignments and invalid:
        return f"当前清单只有 1–{valid_max} 号，没有第 {'、'.join(map(str, invalid))} 项。回复「核对」或「今日待办」可重新查看编号。"
    if not assignments:
        return None

    now = _now_iso()
    buckets: dict[str, list[str]] = {"confirmed": [], "done": [], "ignored": []}
    with open_db(root) as db:
        for num in sorted(assignments):
            action = assignments[num]
            entry = slot_map[num]
            label = entry["label"]
            if entry["kind"] == "wechat":
                db.execute(
                    "UPDATE items SET status=?, updated_at=? WHERE id=?",
                    (action, now, entry["item_id"]),
                )
                buckets[action].append(label)
            elif entry["kind"] == "jimi":
                if action in ("done", "ignored") and entry["ref_key"]:
                    db.execute(
                        "INSERT OR REPLACE INTO done_reminders (ref_key, label, done_at) VALUES (?, ?, ?)",
                        (entry["ref_key"], label, now),
                    )
                    buckets[action].append(label)
                elif action == "confirmed":
                    buckets["confirmed"].append(label)
        db.commit()

    lines = ["已更新待办：" if mode == "todo" else "已更新待办核对："]
    sections = [
        ("confirmed", "✅ 加入待办"),
        ("done", "☑️ 已完成"),
        ("ignored", "✖️ 已忽略"),
    ]
    for key, title in sections:
        if buckets[key]:
            lines.append("")
            lines.append(f"{title}（{len(buckets[key])}）")
            lines.extend(f"· {lbl}" for lbl in buckets[key])

    if invalid:
        lines.append("")
        lines.append(f"注：第 {'、'.join(map(str, invalid))} 项超出当前范围（1–{valid_max}），已跳过。")

    pending_left = list_items("pending", root=root)
    confirmed_now = list_items("confirmed", root=root)
    lines.append("")
    lines.append("—")
    if pending_left:
        lines.append(f"还有 {len(pending_left)} 条微信候选未核对，回复「核对」继续查看")
    else:
        lines.append(f"微信候选已全部核对完成，当前已确认待办 {len(confirmed_now)} 条")
    return "\n".join(lines)
