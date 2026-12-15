"""Install the optional personal desktop hook. No scheduler or phone access."""
from pathlib import Path
import os
import tempfile
import shutil
from memory import ROOT

SCANNER = Path.home()/".gemini/config/skills/wechat-daily-todo/scripts/scan_today.py"
ANCHOR = "    if not args.no_update_checkpoint:\n"
HOOK = '''    # DailyMemory: archive a completed local scan before generating the note.
    try:
        import subprocess as _dm_process
        _dm = _dm_process.run(
            ["/usr/bin/python3", os.path.expanduser("~/Library/Application Support/DailyMemory/memory.py"),
             "archive", out_json], capture_output=True, text=True, timeout=60, check=True)
        if json.loads(_dm.stdout)["missing_images"]:
            print("微信扫描已归档，部分截图缺失", flush=True)
    except Exception:
        print("微信扫描归档失败，请保留扫描文件", flush=True)

'''


def patch(src):
    if HOOK in src:
        return src
    if src.count(ANCHOR)!=1 or 'out_json = os.path.join(args.out_dir, "scan_results.json")' not in src:
        raise ValueError("scanner changed")
    result = src.replace(ANCHOR,HOOK+ANCHOR)
    compile(result,str(SCANNER),"exec")
    return result


def put(path,data,mode):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(),mode)
    os.replace(tmp.name,path)


if __name__=="__main__":
    os.umask(0o077)
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    put(ROOT/"memory.py",Path(__file__).with_name("memory.py").read_bytes(),0o600)
    if SCANNER.exists():
        src = SCANNER.read_text()
        updated = patch(src)
        if src!=updated:
            shutil.copy2(SCANNER,ROOT/"scan_today.before.py")
            if SCANNER.read_text()!=src:
                raise RuntimeError("concurrent scanner update")
            put(SCANNER,updated.encode(),SCANNER.stat().st_mode & 0o777)
        print("hook installed")
    else:
        print("archive reader only")
    if SCANNER.exists() and "--sync" in __import__("sys").argv:
        put(ROOT/"sync.py",Path(__file__).with_name("sync.py").read_bytes(),0o600)
        for path,anchor,mode in [
            (SCANNER,ANCHOR,'"upload"'),
            (SCANNER.with_name("auto_daily_todo.py"),'    wn_cmd = [sys.executable, WRITE_NOTE_SCRIPT, "--input", summary_path]\n','"note", summary_path')]:
            original = path.read_text()
            block = '''    # DailyMemory private sync
    try:
        subprocess.run(["/usr/bin/python3", "-B", os.path.expanduser("~/Library/Application Support/DailyMemory/sync.py"),
                        MODE], timeout=25, capture_output=True, check=True)
    except Exception:
        print("待办同步暂未成功，下次扫描自动补传", flush=True)

'''.replace("MODE",mode)
            if block not in original:
                assert original.count(anchor)==1
                updated = original.replace(anchor,block+anchor)
                compile(updated,str(path),"exec")
                shutil.copy2(path,ROOT/(path.name+".before-sync"))
                put(path,updated.encode(),path.stat().st_mode & 0o777)
