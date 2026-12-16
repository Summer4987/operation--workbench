"""Personal daily todos, WeChat candidate triage, and 10:00 private push."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import time

import memo
from memory import ROOT
import store

DAY = dt.timedelta(days=1)
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

clean = store.clean
date_of = store.date_of

TODO_QUERY_RE = re.compile(
    r"待办|日程|行程|安排了什么|有什么安排|有什么事|今天做什么|明天做什么|忘记处理|遗漏"
)
EXPLICIT_REMINDER_RE = re.compile(r"提醒我|设置.{0,6}提醒|定个.{0,4}闹钟|记得.{0,3}要")
CANCELLED_RE = re.compile(r"取消|不用了|不去啦|已完成|快递|明天到[。？ ]*$|我操|你妈的|记得呀")


def terms(q: str) -> list[str]:
    explicit = re.search(r"(?:查记忆|回忆|微信记录|极米记得)[：: ]+(.+)", q)
    if explicit:
        return [explicit[1].strip()]
    words = re.findall(r"(?:跟|和|给)(.{2,12}?)(?:谈|聊|说|约|定|报)", q)
    words += re.findall("价格|报价|合同|供应商|答应|承诺|发票|还款|订票", q)
    return list(dict.fromkeys(words))


def wechat(root: Path | None = None):
    base = root or ROOT
    inbox = base / "inbox.db"
    if not inbox.is_file():
        return
    with sqlite3.connect(inbox.as_uri() + "?mode=ro", uri=True) as db:
        for stamp, raw in db.execute(
            "SELECT stamp,record FROM scans ORDER BY stamp DESC,rowid DESC LIMIT 60"
        ):
            yield dt.date.fromisoformat(stamp[:10]), json.loads(raw)


def hub():
    return json.loads(
        subprocess.run(
            [str(Path.home() / "bin/xiong-hub")],
            input='{"action":"列表"}',
            text=True,
            capture_output=True,
            timeout=4,
            check=True,
        ).stdout
    )


def _fetch_jimi_reminders(target: dt.date, today: dt.date, root: Path) -> tuple[list[dict], bool]:
    """Fetch only explicit Jimi reminders & incomplete Jimi todos (no casual speech)."""
    days = (today - 6 * DAY, today)
    items: list[dict] = []
    seen_keys: list[str] = []
    seen_norm: set[str] = set()
    ok = True

    def add_reminder(raw_text: str):
        raw_text = clean(raw_text)
        if not raw_text or store.SECRET_RE.search(raw_text):
            return
        rk = store.reminder_key(raw_text)
        if rk and store.is_reminder_done(rk, root=root):
            return
        if len(rk) >= 5 and any(rk in prev or prev in rk for prev in seen_keys):
            return
        label = store.condense_jimi_reminder(raw_text)
        norm = re.sub(r"\W", "", label)
        if not norm or norm in seen_norm:
            return
        seen_norm.add(norm)
        if len(rk) >= 5:
            seen_keys.append(rk)
        items.append({"label": label, "ref_key": rk or norm})

    def timeout(*_args):
        raise TimeoutError()

    prev_handler = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(18)
    try:
        h = memo.connect()
        for x in memo.fetch(h, "todos", *days):
            if x.get("done"):
                continue
            due = x.get("due_at_ms")
            title = clean(x.get("title"))
            if not title:
                continue
            when = (
                dt.datetime.fromtimestamp(int(due) / 1000).date()
                if due
                else date_of(title, dt.date.fromisoformat(x["date"]))
            )
            if when == target or (not when and target == today):
                add_reminder(title)

        queries = [
            ("memories", ""),
            ("transcripts", "提醒"),
            ("transcripts", "明天" if target >= today else "今天"),
            ("transcripts", "今天"),
            ("transcripts", "明早"),
            ("transcripts", "后天"),
            ("transcripts", f"{target.day}号"),
        ]
        for scene, key in queries:
            for x in memo.fetch(h, scene, days[0], today, key):
                text = clean(x.get("text"))
                if not text or CANCELLED_RE.search(text):
                    continue
                if not EXPLICIT_REMINDER_RE.search(text):
                    continue
                item_date = dt.date.fromisoformat(x["date"])
                if date_of(text, item_date) == target:
                    add_reminder(text)
    except Exception:
        ok = False
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)

    return items, ok


def _answer_history(q: str, today: dt.date, keys: list[str], root: Path) -> str:
    days = (today - 6 * DAY, today)
    groups: dict[str, list[str]] = {}
    notes: list[str] = []
    seen: set[str] = set()

    def add(group: str, text: str):
        text = clean(text)
        k = re.sub(r"\W", "", text)
        if not k or k in seen or store.SECRET_RE.search(text):
            return
        seen.add(k)
        groups.setdefault(group, []).append(text[:90])

    def matches(s: str) -> bool:
        return any(k in s for k in keys) if keys else bool(re.search("答应|承诺|价格|报价|约定", s))

    try:
        for date, item in wechat(root=root):
            for title, body in item.get("chats") or []:
                for line in body.splitlines():
                    if matches(title) and re.search("价格|报价|元|块钱|合同|约|答应", line):
                        add("微信记录", f"{date:%m月%d日} {store.clean_source_name(title)}：{line}")
                    elif matches(line):
                        add("微信记录", f"{date:%m月%d日} {line}")
    except Exception:
        notes.append("微信记录暂未查全")

    try:
        for x in hub():
            if x.get("systemWork") or x.get("status") == "已作废":
                continue
            title = clean(x.get("scope")) + " " + clean(x.get("displayTitle") or x.get("title"))
            content = clean(x.get("content"))
            if matches(title + content):
                add("经营中枢", f"{title} {content}".strip())
    except Exception:
        notes.append("经营中枢暂未查全")

    def timeout(*_args):
        raise TimeoutError()

    prev_handler = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(18)
    try:
        h = memo.connect()
        word = keys[0] if keys else "答应"
        for scene, key in (("memories", keys[0] if keys else ""), ("transcripts", word)):
            start = today - 30 * DAY if key else days[0]
            for x in memo.fetch(h, scene, start, today, key):
                text = clean(x.get("text"))
                if matches(text):
                    d = dt.date.fromisoformat(x["date"])
                    add("极米记录", f"{d:%m月%d日} {text}")
    except Exception:
        notes.append("极米记得暂未连上")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)

    out = ["【记忆查询】"]
    if not groups:
        out.extend(["", "未查到明确匹配的历史记录。"])
    else:
        for name, items in groups.items():
            out.append("")
            out.append(f"{name}（{len(items)}）")
            out.extend(f"· {v}" for v in items[:6])
            if len(items) > 6:
                out.append(f"另有 {len(items) - 6} 条未展开")
    if notes:
        out.extend(["", "注：" + "，".join(notes)])
    return "\n".join(out)[:1550]


def _confirmed_wechat_for(target: dt.date, today: dt.date, root: Path) -> list[dict]:
    rows = store.list_items("confirmed", root=root)
    result: list[dict] = []
    target_iso = target.isoformat()
    today_iso = today.isoformat()
    for row in rows:
        due = row["due_date"] or ""
        if target == today:
            if not due or due <= today_iso:
                label = row["title"]
                if due and due < today_iso:
                    d = dt.date.fromisoformat(due)
                    tag = f"{d.month}月{d.day}日"
                    if tag not in label:
                        label = f"{label}（原定{tag}）"
                result.append({"item_id": row["id"], "label": label})
        else:
            if due == target_iso:
                result.append({"item_id": row["id"], "label": row["title"]})
    return result


def answer(q: str, today: dt.date, root: Path | None = None) -> str:
    base = root or ROOT

    # 1. Candidate review / triage / completion commands
    triage_reply = store.apply_triage(q, today, root=base)
    if triage_reply is not None:
        return triage_reply

    # 2. History / memory search
    keys = terms(q)
    if keys or re.search("上次|之前|昨天.*说|查记忆|回忆|微信记录|极米记得", q):
        return _answer_history(q, today, keys, root=base)

    # 3. If not a daily todo/schedule query, return empty so hub.mjs can fall through
    if q and not TODO_QUERY_RE.search(q):
        return ""

    target = date_of(q, today) or today
    store.sync_from_inbox(today, root=base)

    jimi_items, jimi_ok = _fetch_jimi_reminders(target, today, root=base)
    wechat_items = _confirmed_wechat_for(target, today, root=base)
    pending_count = len(store.list_items("pending", root=base))

    header = (
        f"【今日待办 · {today.month}月{today.day}日】"
        if target == today
        else f"【{target.month}月{target.day}日待办】"
    )
    out = [header]
    slots: list[dict] = []
    num = 0

    if jimi_items:
        out.append("")
        out.append("📌 极米提醒")
        for item in jimi_items[:8]:
            num += 1
            out.append(f"{num}. {item['label']}")
            slots.append({"kind": "jimi", "item_id": 0, "ref_key": item["ref_key"], "label": item["label"]})

    if wechat_items:
        out.append("")
        out.append("✅ 微信待办")
        for item in wechat_items[:12]:
            num += 1
            out.append(f"{num}. {item['label']}")
            slots.append({"kind": "wechat", "item_id": item["item_id"], "ref_key": "", "label": item["label"]})
        if len(wechat_items) > 12:
            out.append(f"另有 {len(wechat_items) - 12} 条待办未展开")

    if slots:
        store.save_slots("todo", slots, root=base)
    else:
        out.append("")
        out.append("今天暂无已确认待办。" if target == today else f"{target.month}月{target.day}日暂无已确认待办。")

    footer: list[str] = []
    if slots:
        footer.append("回复「完成 编号」可销项")
    if pending_count:
        footer.append(f"另有 {pending_count} 条微信候选未确认，回复「核对」查看")
    if not jimi_ok:
        footer.append("注：极米记得本次暂未连上")

    if footer:
        out.append("")
        out.append("—")
        out.extend(footer)

    return "\n".join(out)[:1550]


def push_review(today: dt.date, root: Path | None = None) -> bool:
    """Fast private push of newly scanned WeChat candidate checklist."""
    import ops_notify

    base = root or ROOT
    pending = store.list_items("pending", root=base)
    if not pending:
        return False
    text = store.format_review_list(today, root=base, is_new_scan=True)
    folder = base / "review-receipts"
    return bool(ops_notify.private_todo(text, folder))


def push(now: dt.datetime, root: Path | None = None):
    import ops_notify
    import ops_wechat

    base = root or ROOT
    if now.hour != 10 or now.minute >= 15:
        return
    marker = base / (now.date().isoformat() + ".state")
    if marker.exists():
        return
    text = answer("今天有什么待办", now.date(), root=base)
    folder = base / "private-receipts"
    with marker.open("x") as f:
        f.write("pending")
    for attempt in range(3):
        if ops_notify.private_todo(text, folder):
            break
        if attempt < 2:
            time.sleep(45)
    else:
        marker.write_text("not queued")
        sys.exit(1)
    marker.write_text("submitted, receipt unknown")

    def receipt(body, channel, ok, status):
        if body == ops_notify.notify_text.clean(text):
            marker.write_text(status)

    for _ in range(12):
        time.sleep(5)
        ops_wechat.reconcile(folder, receipt, lambda *args: None)
        if not list(folder.glob("*.pending")):
            break


if __name__ == "__main__":
    os.umask(0o077)
    now = dt.datetime.now()
    if sys.argv[1:] == ["--send"]:
        push(now)
    elif sys.argv[1:] == ["--review"]:
        print(store.format_review_list(now.date()))
    else:
        q = sys.stdin.read().strip() if sys.argv[1:] == ["ask"] else "今天有什么待办"
        reply = answer(q, now.date())
        if reply:
            print(reply)
