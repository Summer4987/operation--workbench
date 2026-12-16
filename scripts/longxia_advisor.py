"""Read-only Meituan adviser. No platform or bid execution imports."""
import argparse
import csv
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

if __package__:
    from . import meituan_lunch_review as meal
else:
    import meituan_lunch_review as meal

BASE = Path.home() / "Library/Application Support"
ROOT = Path(os.environ.get("OPERATION_ROOT", BASE / "xiong-operation/production"))
FLEET = BASE / "xiong-dianjin-fleet-test"
ACTIONS = ["维持观察", "核对推广时段和余额", "核查竞价竞争力", "已到上限，查流量", "核查消耗过快",
           "检查曝光来源", "优化首图和进店率", "核对到手价和下单率", "评估新客定向", "核算推广后毛利", "补齐数据再判断"]
FIELDS = "orders new impressions visit_conversion order_conversion spend visit_cost after_ads".split()


def metrics(now, live):
    stores = meal.load(FLEET / "fleet-public-status.json")["stores"]
    names = [meal.name(s["name"]) for s in stores]
    if len(set(names)) != 16 or len(names) != 16:
        raise ValueError("门店范围异常")
    dates = [(now.date()-timedelta(days=i)).isoformat() for i in range(1, 37)]
    rows = meal.history(ROOT, dates)
    yesterday_orders = {}
    for file in (ROOT / "business-report-dashboard/data").glob("*unified_daily.csv"):
        with file.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                key = r["date"], meal.name(r["store"])
                if r["date"]==dates[0] and r["platform"] in ("美团","饿了么"):
                    yesterday_orders.setdefault(key[1],[]).append((r["platform"], r.get("orders")))
                if key in rows and r["platform"] == "美团":
                    for k in FIELDS[2:5]:
                        if r.get(k):
                            rows[key][k] = float(r[k])
    result = {}
    for i, (n, s) in enumerate(zip(names, stores)):
        receipts = yesterday_orders.get(n,[])
        if not live and len(receipts)==2 and {p for p,v in receipts if v in ('0','0.0')}=={'美团','饿了么'}:
            continue
        if s.get("paused") or s.get("status")=="inspection_paused":
            continue
        prev = [rows.get((d,n), {}) for d in dates[7::7]]
        avg = {}
        for k in FIELDS:
            values = [r[k] for r in prev if r.get(k) is not None]
            if len(values) >= 3:
                avg[k] = round(mean(values), 4)
        y = rows.get((dates[0], n), {})
        result[str(i)] = a = dict(store=n, yesterday={k:y.get(k) for k in FIELDS}, baseline=avg)
        if live:
            age = now.timestamp() - (s.get("snapshotAt") or 0)/1000
            a["today"] = None
            keys = ("spend", "expected", "bid", "maxBid")
            if (s.get("day") == now.date().isoformat() and -5 <= age <= 600
                    and all(isinstance(s.get(k), (int,float)) for k in keys)):
                a["today"] = {k:s[k]/100 for k in keys}
    return result


def run(args, cwd, stdin="", timeout=100):
    env = {k:os.environ[k] for k in ("HOME","USER","PATH","TMPDIR","LANG") if k in os.environ}
    env.update(dict.fromkeys(["HTTPS_PROXY","HTTP_PROXY","ALL_PROXY"], "http://127.0.0.1:7897"))
    env["NO_PROXY"] = "localhost,127.0.0.1,::1"
    with subprocess.Popen(args, cwd=cwd, env=env, start_new_session=True, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
        try:
            out = p.communicate(stdin, timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.communicate()
            raise
        if p.returncode:
            raise RuntimeError("调用失败")
        return out.strip()


usage_sink = None


def token_usage(events):
    for line in events.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "turn.completed":
            usage = event.get("usage")
            if isinstance(usage, dict):
                yield {k:v for k,v in usage.items() if k.endswith("_tokens") and type(v) is int and v>=0}


def invoke(provider, prompt, timeout=100):
    with tempfile.TemporaryDirectory() as tmp:
        if provider == "Codex":
            try:
                subprocess.run([sys.executable, str(ROOT/"scripts/codex_quota.py"), "gate"],
                               check=True, timeout=5, capture_output=True)
            except subprocess.CalledProcessError as exc:
                if exc.returncode == 3:
                    raise RuntimeError("额度用尽")
            output = Path(tmp)/"reply"
            events = run([BASE/"xiong-operation/codex-cli/codex", "exec", "--json", "--ignore-user-config",
                 "--ephemeral", "--skip-git-repo-check", "--disable", "shell_tool",
                 "-s","read-only","-c",'model_reasoning_effort="low"',"-o",output,"-"], tmp, prompt, timeout=timeout)
            if usage_sink is not None:
                usage_sink.extend(token_usage(events))
            return output.read_text()
        agy = Path.home()/".local/bin/agy"
        try:
            run([agy,"login","--status"], tmp, timeout=10)
        except RuntimeError:
            raise RuntimeError("需登录")
        return run([agy,"--model","gemini-4-neon-low","--sandbox","--mode","plan","--disable-slash-commands",
                    "--print-timeout",f"{timeout-5}s","-p",prompt], tmp, timeout=timeout)


def advise(data, live, providers=("Codex","Antigravity")):
    # No store identifiers or free-form platform strings sent to the models.
    inputs = {k:{f:v for f,v in a.items() if f != "store"} for k,a in data.items()}
    prompt = ("美团推广只读分析。禁止使用工具或执行操作。仅返回一个JSON对象，键为全部门店编号字符串，"
              "值为一个最优排查或建议编号整数，示例{\"0\":1,\"1\":0}。不要解释。"
              "baseline为昨日之前五个同星期几的均值，金额元，转化率小数，缺失不算零。"
              "优先看订单变化和毛利，结合曝光、进店和下单转化、新客、推广成本定位。"
              "消耗慢不等于出价低，不得突破上限。"
              + ("本轮优先判断今日累计spend与同期计划expected偏差，今日缺失选10，偏差小维持。"
                 if live else "仅做昨日复盘，不能用全天数据推断分时出价。")
              + json.dumps([dict(enumerate(ACTIONS)),inputs],ensure_ascii=False))
    errors = {}
    for provider in providers:
        try:
            result = json.loads(invoke(provider,prompt))
            if not isinstance(result,dict) or result.keys() != data.keys():
                raise ValueError()
            for k,v in result.items():
                if type(v) != int or not 0 <= v < len(ACTIONS):
                    raise ValueError()
                t = data[k].get("today")
                if live and not t:
                    result[k] = 10
                elif v in (2,3) and t and t["spend"] < t["expected"]:
                    result[k] = 3 if t["bid"] >= t["maxBid"] else 2
                elif v in (2,3,4) and (not t or v != 4 or t["spend"] <= t["expected"]):
                    result[k] = 0
                if not live and data[k]["yesterday"]["orders"] is None:
                    result[k] = 10
            return provider,result,errors
        except subprocess.TimeoutExpired:
            errors[provider] = "超时"
        except RuntimeError as exc:
            errors[provider] = str(exc)
        except OSError:
            errors[provider] = "无法调用"
        except ValueError:
            errors[provider] = "结果无效"
    return None,{},errors


def report(data, live, label, provider, result, errors):
    title = f"【龙虾店长 · {label}】仅供参考"
    if not provider:
        return title+"\n分析未生成，原调价规则照常运行。\n"+"、".join(k+v for k,v in errors.items())
    lines = [title+" · "+provider]
    if errors:
        lines.append("主模型"+next(iter(errors.values()))+"，本次由备用分析")
    if not live:
        lines.append("美团昨日单量 / 近五周同星期均值")
    for k,a in data.items():
        if live:
            t = a["today"]
            if result[k] == 0:
                continue
            evidence = (f'花费{t["spend"]:g}/{t["expected"]:g}元，出价{t["bid"]:g}元'
                        if t else "缺近期读数")
        else:
            n = a["yesterday"]["orders"]
            avg = a["baseline"].get("orders")
            evidence = f'{n if n is not None else "—"}/{round(avg,1) if avg is not None else "—"}单'
        lines.append(f'{a["store"]} {evidence} · {ACTIONS[result[k]]}')
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--backup-test", action="store_true")
    args = parser.parse_args()
    now = datetime.now()
    slots = {585:"早间复盘", 695:"午餐观察", 1085:"晚餐观察"}
    minute = now.hour*60+now.minute
    slot = next((s for s in slots if 0 <= minute-s < 10),None) if args.scheduled else 585
    if not slot or (args.scheduled and args.backup_test):
        return
    live = slot != 585
    folder = ROOT/"outputs/longxia_advisor"
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        path = folder/(f"{now.date()}-{slot}.json" if args.scheduled else
                       ("backup-test.json" if args.backup_test else "preview.json"))
        if args.scheduled and path.exists():
            return
        try:
            data = metrics(now,live)
            providers = ("Antigravity",) if args.backup_test else ("Codex","Antigravity")
            provider, result, errors = advise(data,live,providers)
            msg = report(data,live,slots[slot],provider,result,errors)
        except Exception:
            if not args.scheduled:
                raise
            data,provider,result,errors = {},None,{},{"数据":"读取异常"}
            msg = "龙虾店长本次分析数据异常，跳过建议。原调价规则照常运行。"
        doc = dict(time=now.isoformat(),provider=provider,errors=errors,data=data,
                   advice={k:ACTIONS[v] for k,v in result.items()},message=msg)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(doc,ensure_ascii=False,indent=2))
        temp.replace(path)
        if not args.scheduled:
            print(msg)
        elif not live or errors or any(result.values()):
            sys.path.insert(0,str(ROOT/"scripts"))
            from ops_notify import notify_with_result
            if not notify_with_result(msg)[0]:
                return 2
        return 0 if provider else 1


if __name__ == "__main__":
    sys.exit(main())
