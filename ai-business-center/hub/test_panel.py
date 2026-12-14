"""Local browser simulation. No connection to the platform or production hub."""
import tempfile
from threading import Thread
from pathlib import Path
from playwright.sync_api import sync_playwright
import hub
from test_center import fixture

class Local(hub.Handler):
    def do_GET(self):
        self.headers['X-Hub-Key']='test'
        super().do_GET()
    do_POST=do_GET

with tempfile.TemporaryDirectory() as folder,sync_playwright() as pw:
    srv=hub.ThreadingHTTPServer(('127.0.0.1',0),Local)
    srv.root=Path(folder)/"private"
    board=fixture(srv.root)
    with hub.connect(srv.root) as db:
        hub.evolution.scan(db,hub,srv.root.parent/'production',hub.now(),lambda _:False,inventory=dict(total=79,bad=[]))
    hub.run(dict(action='建单',actor='Codex·测试',systemWork=True,scope=hub.tv.SCOPE,title='测试更新',goal='检查'),srv.root)
    srv.key=b'test'
    hub.ORIGIN='http://127.0.0.1:'+str(srv.server_port)
    Thread(target=srv.serve_forever,daemon=True).start()
    browser=pw.chromium.launch()
    page=browser.new_page()
    page.set_default_timeout(4000)
    errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    page.goto(hub.ORIGIN+hub.BASE)
    def click(text):
        page.get_by_role('button',name=text,exact=True).click()
    def fill(**fields):
        for k,v in fields.items():
            page.locator('[name='+k+']').fill(v)
        page.locator('#save').click()
        page.locator('#modal').wait_for(state='hidden')
    click('任务与记忆')
    page.select_option('#filter','系统记录')
    page.wait_for_selector('#detail h2:text-is("测试更新")')
    assert not page.locator('#actions button').count()
    click('任务中心')
    assert '测试更新' not in page.inner_text('#list')
    click('＋ 新建任务')
    fill(scope='模拟门店',title='午餐活动',goal='提交一份草案')
    click('我来做')
    fill()
    click('转交')
    fill(progress='整理完成',next='确认活动时间')
    page.wait_for_selector('#detail:has-text("确认活动时间")')
    page.reload()
    click('任务与记忆')
    click('我来做')
    fill()
    click('提交结果')
    fill(delivery='第一稿 <script>throw 1</script>')
    click('退回修改')
    fill(note='补充时段')
    click('我来做')
    fill()
    click('提交结果')
    fill(delivery='第二稿 11:00 至 12:00')
    assert '等你确认' in page.inner_text('#detail')
    assert '待验收' not in page.inner_text('#detail')
    click('确认完成')
    fill()
    page.wait_for_selector('#detail:has-text("已完成")')
    click('＋ 添加记忆')
    fill(scope='测试',title='时段',content='午间',source='模拟')
    click('修改记忆')
    fill(content='晚间')
    page.wait_for_selector('#detail:has-text("晚间")')
    page.set_viewport_size(dict(width=375,height=790))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('不再使用')
    fill(note='到期')
    page.wait_for_selector('#detail:has-text("已失效")')
    for label in ['门店档案','门店异常','AI 用量与费用','决策跟进']:
        click(label)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),label
    click('＋ 记录决策')
    def confirm():
        page.locator('#confirm').click()
        page.locator('#flow').wait_for(state='hidden')
    for k,v in dict(title='午餐试点',start=board['day'],reason='样例',goal='对比').items():
        page.locator('#fbody [name='+k+']').fill(v)
    page.locator('select[name=days]').select_option('1')
    page.locator('select[name=control]').select_option('清河')
    confirm()
    click('确认复盘并存入经验')
    page.locator('#fbody [name=content]').fill('仅供参考')
    confirm()
    page.wait_for_selector('text=复盘结论 · 已保存')
    click('门店异常')
    page.locator('button:text-is("模型诊断")').first.click()
    confirm()
    page.wait_for_selector('text=排队中')
    click('设置 Codex 单价')
    for k in ['input','cache','output']:
        page.locator('#fbody [name='+k+']').fill('1')
    confirm()
    page.wait_for_selector('text=1 / 1 / 1 元每百万')
    click('系统改进')
    click('近七天建议')
    page.wait_for_selector('text=经验草稿')
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('列为待办')
    confirm()
    page.wait_for_selector('#detail:has-text("只写改进办法")')
    click('系统改进')
    click('编辑并存入经验')
    page.locator('#fbody [name=content]').fill('核对午间时段')
    confirm()
    page.wait_for_selector('#detail:has-text("核对午间时段")')
    click('今日待办')
    page.get_by_text('运营经理 · 主动跟进',exact=True).wait_for()
    page.locator('summary').filter(has_text='等待次日报表').first.click()
    page.get_by_text('对照单品销量',exact=False).first.wait_for()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('＋ 查一家店')
    page.locator('select[name=scope]').select_option('清河')
    confirm()
    page.wait_for_selector('#detail:has-text("经营改善")')
    import investigate,team
    with hub.connect(srv.root) as conn:
        investigate.process(conn,hub,srv.root.parent/'production',None,lambda _:True)
        team.tick(conn,hub,srv.root.parent/'production',lambda _:True)
    page.reload()
    page.wait_for_selector('text=门店调查结果')
    page.wait_for_selector('#learning')
    page.get_by_text('看各项分析').first.click()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.get_by_text('请产品经理跟进').first.click()
    confirm()
    page.wait_for_selector('#detail:has-text("产品经理核实")')
    click('今日待办')
    page.get_by_text('记录已做的调整').first.click()
    page.locator('#fbody [name=reason]').fill('测试')
    page.locator('#fbody [name=goal]').fill('模拟观察')
    confirm()
    page.wait_for_selector('text=查看已做的调整')
    import director
    with hub.connect(srv.root) as conn:
        director.tick(conn,hub,srv.root.parent/'production',True)
    for label,content in [('总经理','岗位证据和待补材料'),('运行质量','故障与恢复办法'),('经营资料','全店分摊后经营估算')]:
        click(label)
        page.get_by_text(content,exact=True).first.wait_for()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),label
    click('起送配送')
    page.locator('#fbody textarea').fill('{"scene":"同地址午餐","minimum":14,"delivery":4}')
    confirm()
    assert not errors,errors
    browser.close()
    srv.shutdown()
    print('浏览器建单、交接、重载、退回、验收、记忆及手机宽度测试通过')
