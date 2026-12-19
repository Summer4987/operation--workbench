"""Run only from Mac mini daily-memory-release."""
import os
from pathlib import Path
import plistlib
import socket
import subprocess
import sys
from memory import ROOT

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]/'scripts'))
import ops_wechat
import ops_notify

if __name__=="__main__":
    assert 'mini' in socket.gethostname().lower()
    assert here==Path.home()/'Library/Application Support/xiong-operation/daily-memory-release/tools/daily_memory'
    assert (ROOT/'memo.auth').is_file() and (ROOT/'inbox.db').is_file()
    assert ops_notify.ASSISTANT_TOKEN.is_file()
    ops_wechat.owner()
    os.umask(0o077)
    domain=f'gui/{os.getuid()}'
    jobs=[
        ('com.summer.operation.personal-todo',
         dict(ProgramArguments=['/usr/bin/python3','-B',str(here/'brief.py'),'--send'],
              StartCalendarInterval=[dict(Hour=h,Minute=0) for h in (10,14,18)],
              StandardErrorPath=str(ROOT/'schedule.log'))),
        ('com.summer.operation.personal-todo-due',
         dict(ProgramArguments=['/usr/bin/python3','-B',str(here/'brief.py'),'--check-due'],
              StartInterval=60,
              StandardErrorPath=str(ROOT/'due.log'))),
    ]
    for label,spec in jobs:
        plist=Path.home()/'Library/LaunchAgents'/(label+'.plist')
        plist.write_bytes(plistlib.dumps(dict(Label=label,EnvironmentVariables={'TZ':'Asia/Shanghai'},**spec)))
        subprocess.run(['plutil','-lint',str(plist)],check=True)
        subprocess.run(['launchctl','bootout',domain+'/'+label],capture_output=True)
        subprocess.run(['launchctl','bootstrap',domain,str(plist)],check=True)
