"""Local browser simulation. No connection to the platform or production hub."""
import tempfile
from threading import Thread
from pathlib import Path
from playwright.sync_api import sync_playwright
import hub

class Local(hub.Handler):
    def do_GET(self):
        self.headers['X-Hub-Key']='test'
        super().do_GET()
    do_POST=do_GET

with tempfile.TemporaryDirectory() as folder,sync_playwright() as pw:
    srv=hub.ThreadingHTTPServer(('127.0.0.1',0),Local)
    srv.root=Path(folder)
    srv.key=b'test'
    hub.ORIGIN='http://127.0.0.1:'+str(srv.server_port)
    Thread(target=srv.serve_forever,daemon=True).start()
    browser=pw.chromium.launch()
    page=browser.new_page()
    page.set_default_timeout(4000)
    page.on('pageerror',lambda e: print(e))
    page.goto(hub.ORIGIN+hub.BASE)
    def click(text):
        page.get_by_role('button',name=text,exact=True).click()
    def fill(**fields):
        for k,v in fields.items():
            page.locator('[name='+k+']').fill(v)
        page.locator('#save').click()
        page.locator('dialog').wait_for(state='hidden')
    click('＋ 新建任务')
    fill(scope='模拟门店',title='午餐活动',goal='提交一份草案')
    click('领取')
    fill()
    click('交接')
    fill(progress='整理完成',next='确认活动时间')
    page.wait_for_selector('#detail:has-text("确认活动时间")')
    page.reload()
    click('领取')
    fill()
    click('提交')
    fill(delivery='第一稿 <script>throw 1</script>')
    click('退回')
    fill(note='补充时段')
    click('领取')
    fill()
    click('提交')
    fill(delivery='第二稿 11:00 至 12:00')
    click('验收')
    fill()
    page.wait_for_selector('#detail:has-text("已验收")')
    click('＋ 记忆')
    fill(scope='测试',title='时段',content='午间',source='模拟')
    click('更新')
    fill(content='晚间')
    page.wait_for_selector('#detail:has-text("晚间")')
    page.set_viewport_size(dict(width=375,height=790))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('失效')
    fill(note='到期')
    page.wait_for_selector('#detail:has-text("已失效")')
    browser.close()
    srv.shutdown()
    print('浏览器建单、交接、重载、退回、验收、记忆及手机宽度测试通过')
