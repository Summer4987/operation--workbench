"""Install from a clean Mac mini checkout of main. No platform operations."""
import os
from pathlib import Path
import plistlib
import secrets
import shlex
import subprocess
import sys
import time
import urllib.request

from hub import BASE, ROOT

HERE=Path(__file__).resolve().parent
HOME=Path.home()
DOMAIN='gui/'+str(os.getuid())
SSH=['/usr/bin/ssh','-o','BatchMode=yes','-i',str(HOME/'.ssh/xiong_operation_cloud_ed25519')]
HOST='ubuntu@139.155.148.169'


def agent(name,args,interval=None):
    label='com.summer.operation.hub-'+name
    plist=HOME/'Library/LaunchAgents'/(label+'.plist')
    config=dict(Label=label,ProgramArguments=args,RunAtLoad=True,KeepAlive=True,
                ThrottleInterval=15,StandardErrorPath=str(ROOT/(name+'.log')))
    if interval:
        config.pop('KeepAlive')
        config.update(StartInterval=interval,EnvironmentVariables={'TZ':'Asia/Shanghai','PYTHONNOUSERSITE':'1','OPERATION_ROOT':str(ROOT.parent/'production')})
    payload=plistlib.dumps(config)
    target=DOMAIN+'/'+label
    if plist.exists() and plist.read_bytes()==payload:
        # Reuse a loaded tunnel. Restart the API only, never kill a running analysis.
        loaded=subprocess.run(['launchctl','print',target],capture_output=True)
        if loaded.returncode==0:
            if name=='api':
                subprocess.run(['launchctl','kickstart','-k',target],check=True)
            elif name=='worker':
                subprocess.run(['launchctl','kickstart',target],check=True)
            return
    plist.write_bytes(payload)
    subprocess.run(['launchctl','bootout',target],capture_output=True)
    # launchd bootout can return while the old service is still unloading.
    for attempt in range(10):
        proc=subprocess.run(['launchctl','bootstrap',DOMAIN,str(plist)],capture_output=True)
        if proc.returncode==0:
            return
        if proc.returncode!=5:
            break
        time.sleep(0.5)
    sys.exit(f'{label} load failed: {proc.stderr.decode()}')


def install():
    def git(*args):
        return subprocess.check_output(['git',*args],cwd=HERE,text=True).strip()
    if HERE!=ROOT.parent/'hub-release/ai-business-center/hub' or git('branch','--show-current')!='main' or git('status','--porcelain') or git('rev-parse','HEAD')!=git('rev-parse','origin/main'):
        sys.exit('Use clean Mac mini hub-release on main')
    os.umask(0o077)
    ROOT.mkdir(mode=0o700,exist_ok=True)
    key=ROOT/'proxy.key'
    if not key.exists():
        key.write_text(secrets.token_hex(32))
    launcher=HOME/'bin/xiong-hub'
    launcher.parent.mkdir(exist_ok=True)
    content='#!/bin/zsh\nexec /usr/bin/python3 '+shlex.quote(str(HERE/'hub.py'))+'\n'
    if launcher.exists() and launcher.read_text()!=content:
        sys.exit('Existing launcher differs')
    launcher.write_text(content)
    launcher.chmod(0o700)
    python=ROOT.parent/'production/business-report-dashboard/.venv/bin/python'
    if not python.exists() or not (HERE.parents[1]/'scripts/longxia_advisor.py').exists():
        sys.exit('Check production interpreter and scripts checkout')
    import release
    release.record('部署中')
    try:
        start_services(python,key,release)
    except (Exception,SystemExit):
        release.record('部署或验证未通过')
        raise


def start_services(python,key,release):
    agent('worker',[str(python),str(HERE/'worker.py')],60)
    agent('api',['/usr/bin/python3',str(HERE/'hub.py'),'serve'])
    agent('link',SSH+['-N','-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=30',
                      '-o','ServerAliveCountMax=3','-R','127.0.0.1:28963:127.0.0.1:18963',HOST])
    for attempt in range(20):
        try:
            req=urllib.request.Request('http://127.0.0.1:18963'+BASE,headers={'X-Hub-Key':key.read_text()})
            with urllib.request.urlopen(req,timeout=3) as response:
                if response.status==200:
                    break
        except OSError:
            time.sleep(1)
    else:
        sys.exit('Check hub API')
    subprocess.run(SSH+[HOST,'sudo python3 -c '+shlex.quote((HERE/'gateway.py').read_text())],
                   input=key.read_bytes(),check=True)
    release.verify()


if __name__=='__main__':
    install()
