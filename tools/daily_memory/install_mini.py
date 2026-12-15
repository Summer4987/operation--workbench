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
    label='com.summer.operation.personal-todo'
    domain=f'gui/{os.getuid()}'
    plist=Path.home()/'Library/LaunchAgents'/(label+'.plist')
    plist.write_bytes(plistlib.dumps(dict(Label=label,ProgramArguments=['/usr/bin/python3','-B',str(here/'brief.py'),'--send'],
        StartCalendarInterval=dict(Hour=10,Minute=0),EnvironmentVariables={'TZ':'Asia/Shanghai'},
        StandardErrorPath=str(ROOT/'schedule.log'))))
    subprocess.run(['plutil','-lint',str(plist)],check=True)
    subprocess.run(['launchctl','bootout',domain+'/'+label],capture_output=True)
    subprocess.run(['launchctl','bootstrap',domain,str(plist)],check=True)
