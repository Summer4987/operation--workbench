"""Temporary hub only. No external messages."""
import tempfile
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright
import hub
from test_center import fixture

class Local(hub.Handler):
    def do_GET(self):
        self.headers['X-Hub-Key']='test'
        super().do_GET()
    do_POST=do_GET

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder,sync_playwright() as pw:
        srv=hub.ThreadingHTTPServer(('127.0.0.1',0),Local)
        srv.root=Path(folder)/'private'
        fixture(srv.root)
        srv.key=b'test'
        hub.ORIGIN='http://127.0.0.1:'+str(srv.server_port)
        Thread(target=srv.serve_forever,daemon=True).start()
        browser=pw.chromium.launch()
        for width in (1280,390):
            page=browser.new_page(viewport=dict(width=width,height=830))
            page.set_default_timeout(4000)
            errors=[]
            page.on('pageerror',lambda e: errors.append(str(e)))
            page.goto(hub.ORIGIN+hub.BASE+'#bot')
            desk=page.locator('#botDesk')
            def click(name):
                desk.get_by_role('button',name=name,exact=True).click()
            click('＋ 登记群档案')
            desk.locator('input[type=text]').fill('场景'+str(width))
            desk.locator('select').first.select_option('加盟店')
            desk.locator('select').last.select_option('滨江')
            click('保存档案')
            desk.get_by_role('button',name='停止静默学习').wait_for()
            click('停止静默学习')
            desk.get_by_role('button',name='开启静默学习').wait_for()
            desk.locator('summary').filter(has_text='聊天记录').click()
            desk.get_by_text('找到 0 条',exact=False).wait_for()
            desk.get_by_role('textbox',name='聊天关键词').fill('模拟')
            click('查找')
            click('近 7 天要点')
            desk.get_by_text('这段时间还没有提取到要点。',exact=True).wait_for()
            click('允许记录')
            click('添加记忆')
            desk.locator('textarea').fill('模拟记录')
            click('保存待确认')
            click('确认记忆')
            desk.get_by_text('已确认',exact=False).wait_for()
            assert desk.evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            click('暂停')
            desk.get_by_text('已暂停',exact=True).wait_for()
            assert not errors,errors
            page.close()
        browser.close()
        srv.shutdown()
