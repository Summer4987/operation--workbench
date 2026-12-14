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
        if text in ['各店数据','门店异常','调查进度','补资料和对账']:
            page.get_by_role('button',name='看门店',exact=True).click()
        if text in ['AI 分析结果和费用','改进建议和历史版本','系统运行情况']:
            page.get_by_role('button',name='更多 ▾').click()
            page.locator('#tools button').filter(has_text=text).click()
            return
        page.get_by_role('button',name=text,exact=True).click()
    def fill(**fields):
        for k,v in fields.items():
            page.locator('[name='+k+']').fill(v)
        page.locator('#save').click()
        page.locator('#modal').wait_for(state='hidden')
    click('任务')
    page.select_option('#filter','系统记录')
    page.wait_for_selector('#detail h2:text-is("测试更新")')
    assert not page.locator('#actions button').count()
    click('全部任务')
    assert '测试更新' not in page.inner_text('#list')
    click('＋ 记一件事')
    fill(scope='模拟门店',title='午餐活动',goal='提交一份草案')
    click('我来做')
    fill()
    click('交给别人接手')
    fill(progress='整理完成',next='确认活动时间')
    page.wait_for_selector('#detail:has-text("确认活动时间")')
    page.reload()
    click('任务')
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
    click('给 AI 的要求')
    click('＋ 添加要求')
    fill(scope='测试',title='时段',content='午间',source='模拟')
    click('修改要求')
    fill(content='晚间')
    page.wait_for_selector('#detail:has-text("晚间")')
    page.set_viewport_size(dict(width=375,height=790))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('不再使用')
    fill(note='到期')
    page.wait_for_selector('#detail:has-text("已失效")')
    for label in ['各店数据','门店异常','AI 分析结果和费用','看效果']:
        click(label)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),label
    click('＋ 记录一项调整')
    def confirm():
        page.locator('#confirm').click()
        page.locator('#flow').wait_for(state='hidden')
    for k,v in dict(title='午餐试点',start=board['day'],reason='样例',goal='对比').items():
        page.locator('#fbody [name='+k+']').fill(v)
    page.locator('select[name=days]').select_option('1')
    page.locator('select[name=control]').select_option('清河')
    confirm()
    click('写下结论并让 AI 记住')
    page.locator('#fbody [name=content]').fill('仅供参考')
    confirm()
    page.wait_for_selector('text=效果总结 · 已保存')
    click('门店异常')
    page.locator('button:text-is("请 AI 分析原因")').first.click()
    confirm()
    page.wait_for_selector('text=排队中')
    page.get_by_text('查看或修改费用估算单价').click()
    click('设置 Codex 单价')
    for k in ['input','cache','output']:
        page.locator('#fbody [name='+k+']').fill('1')
    confirm()
    page.get_by_text('查看或修改费用估算单价').click()
    page.wait_for_selector('text=1 / 1 / 1 元每百万')
    click('改进建议和历史版本')
    click('近七天建议')
    page.wait_for_selector('text=经验草稿')
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('请人评估建议')
    confirm()
    page.wait_for_selector('#detail:has-text("只写改进办法")')
    click('改进建议和历史版本')
    click('编辑并存入经验')
    page.locator('#fbody [name=content]').fill('核对午间时段')
    confirm()
    page.wait_for_selector('#detail:has-text("核对午间时段")')
    click('今日待办')
    page.get_by_text('自动排查了哪些问题？',exact=True).click()
    page.locator('summary').filter(has_text='等待次日报表').first.click()
    page.get_by_text('对照单品销量',exact=False).first.wait_for()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('＋ 查一家店')
    page.locator('select[name=scope]').select_option('清河')
    confirm()
    page.wait_for_selector('#detail:has-text("等待 AI 调查")')
    import investigate,team
    with hub.connect(srv.root) as conn:
        investigate.process(conn,hub,srv.root.parent/'production',None,lambda _:True)
        team.tick(conn,hub,srv.root.parent/'production',lambda _:True)
    page.reload()
    page.wait_for_selector('text=门店调查结果')
    assert page.locator('#learning').is_hidden()
    page.get_by_text('推广出价的调整记录',exact=True).click()
    page.wait_for_selector('#learning')
    page.get_by_text('推广出价的调整记录',exact=True).click()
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
    for label,content in [('调查进度','查看已查到的情况和缺少的资料'),('系统运行情况','故障与恢复办法'),('补资料和对账','扣除门店费用后还剩多少')]:
        click(label)
        page.get_by_text(content,exact=True).first.wait_for()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),label
    import materials
    for kind in materials.TEMPLATES:
        click('填写'+kind)
        assert not page.locator('#fbody').get_by_text('JSON').count()
        if kind=='菜单':
            click('再填一件商品')
            click('移除这项商品')
        for el in page.locator('#fbody [data-field]').all():
            t=el.evaluate('x=>x.type')
            if t=='checkbox':el.check()
            elif t=='select-one':el.select_option('yes')
            else:el.fill('4.50' if t=='number' else '测试商品')
        confirm()
        page.wait_for_selector('#alert:has-text("资料已保存")')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    assert not errors,errors
    page.get_by_role('button',name='更多 ▾').click()
    page.locator('#tools button',has_text='技能中心').click()
    page.wait_for_selector('.skillbox h2:has-text("79 项")')
    selector=page.get_by_label('技能名称')
    assert selector.locator('option').count()==79
    selector.select_option('sales-daily')
    page.get_by_label('技能门店').select_option('望京')
    click('运行本机核查')
    page.locator('.skillbox pre').first.wait_for()
    assert '40 单' in page.locator('.skillbox pre').first.inner_text()
    page.locator('.skillbox input[type=search]').fill('新品上架')
    assert selector.input_value()=='new-launch'
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.goto(hub.ORIGIN+hub.BASE+'#skill=budget-retry')
    page.reload()
    page.wait_for_selector('.skillbox h2:has-text("受控")')
    assert selector.input_value()=='budget-retry'
    assert not errors,errors
    browser.close()
    srv.shutdown()
    print('浏览器建单、交接、重载、退回、验收、记忆及手机宽度测试通过')
