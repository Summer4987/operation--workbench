"""Minimal, read-only operational context for trusted Codex and Antigravity clients."""
import json
import subprocess
import sys
from pathlib import Path

if __name__=='__main__':
    query=' '.join(sys.argv[1:]).strip()
    if not query or len(query)>380:
        sys.exit('请给门店、业务关键词或中枢单号。')
    cli=Path.home()/'bin/xiong-hub'
    command=[str(cli)] if cli.is_file() else ['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','macmini-remote','~/bin/xiong-hub']
    result=subprocess.run(command,input=json.dumps(dict(action='工作背景',query=query)),text=True,capture_output=True,timeout=18)
    if result.returncode:
        sys.exit('未连上中枢，没有读取记录。')
    print(result.stdout)
