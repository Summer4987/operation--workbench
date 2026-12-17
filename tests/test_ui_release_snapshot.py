"""Simulate stale main and failed downloads with a local file transport."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class Release(unittest.TestCase):
    def test_pinned(self):
        installer=Path(__file__).resolve().parents[1]/'scripts/install_github_ui_autodeploy.zsh'
        script=installer.read_text().split("<<'REMOTE_SCRIPT_EOF'\n")[1].split('\nREMOTE_SCRIPT_EOF')[0]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('main','live','a'*40,'b'*40):
                (root/name).mkdir()
            for name in ('main','a'*40,'b'*40):
                for file in ('index.html','workbench.css','workbench.js'):
                    (root/name/file).write_text(name+' ./workbench.js?v=old"')
            (root/('b'*40)/'index.html').unlink()
            (root/'flock').write_text('#!/bin/sh\nexit 0\n')
            (root/'flock').chmod(0o700)
            env=dict(os.environ,PATH=str(root)+':'+os.environ['PATH'],
                     OPERATION_CLOUD_REMOTE_DIR=str(root/'live'),
                     OPERATION_GITHUB_UI_STATE_DIR=tmp,
                     OPERATION_GITHUB_UI_DEPLOY_LOG=str(root/'log'),
                     OPERATION_GITHUB_RAW_BASE=(root/'main').as_uri(),
                     OPERATION_GITHUB_BRANCH_REF=(root/'api').as_uri())
            for char in ('a','b'):
                (root/'api').write_text(json.dumps({'sha':char*40}))
                result=subprocess.run(['bash'],input=script,env=env,text=True,capture_output=True)
                self.assertEqual(result.returncode==0,char=='a',result.stderr)
                self.assertEqual((root/'github-ui.sha').read_text(),'a'*40)
                for file in ('index.html','workbench.css','workbench.js'):
                    self.assertTrue((root/'live'/file).read_text().startswith('a'*40))


if __name__=='__main__':
    unittest.main()
