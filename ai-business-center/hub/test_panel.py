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
        hub.evolution.scan(db,hub,srv.root.parent/'production',hub.now(),lambda _:False,inventory=dict(total=79,bad=['测试']))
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
        if text in ['自动任务有没有出错？','补资料和对账','AI 的分析结果和费用']:
            click('工具仓库')
            el=page.locator('summary').filter(has_text=text).first
            if not el.evaluate('s=>s.parentElement.open'):el.click()
            return
        page.get_by_role('button',name=text,exact=True).click()
    def fill(**fields):
        for k,v in fields.items():
            page.locator('[name='+k+']').fill(v)
        page.locator('#save').click()
        page.locator('#modal').wait_for(state='hidden')
    page.wait_for_selector('#business :text("今天订单变化明显的店")')
    assert '推广' in page.inner_text('#business')
    page.evaluate('''()=>{
      briefData.recap={day:"2026-12-14",meal:"dinner",at:"20:15",reports:{美团:{plan:10000,spend:9000,excluded:[],rows:[{name:"清河",spend:9000,plan:10000,gap:-1000,label:"未达计划",edits:3,aiReason:"当前消耗低于分时预算，可能开场出价偏保守。",aiPlan:"核对开场出价和投放覆盖。"}]}}}
      draw()
    }''')
    today_txt=page.inner_text('#business')
    assert '晚餐推广消耗简报' in today_txt
    assert today_txt.index('今天订单变化明显的店') < today_txt.index('晚餐推广消耗简报')
    assert '消耗未达预算（有盈余）' in today_txt and '清河' in today_txt
    assert '昨日中差评' not in page.inner_text('#business')
    click('昨日复盘')
    page.wait_for_selector('#business :text("昨日中差评")')
    assert '今天订单变化明显的店' not in page.inner_text('#business')
    page.evaluate('''()=>{
      briefData.chat={count:10,at:"2026-12-16T08:20",rows:[{store:"万象城店",platform:"美团",response:"有门店回复",urgent:true,food:"小番茄",topic:"疑似变质或异味",check:"核查同批食材",dish:"招牌牛排饭",customer:"小番茄有臭腥味",merchant:"抱歉已核实批次",hasMedia:true}]}
      briefData.direct={count:10,at:"2026-12-16T08:12",rows:[{store:"万象城店",platform:"美团",stars:1,reply:false,blocked:false,urgent:false,food:"",topic:"餐品温度低",check:"核查加热",content:"送达超时，餐完全冷掉了"}]}
      briefData.franchise={count:22,at:"2026-12-16T08:12",rows:[{store:"望京",platform:"美团",stars:3,reply:false,blocked:false,urgent:false,food:"",topic:"",check:"查看原评价和附图",content:""}]}
      board.alerts.push({store:"双井",platform:"淘宝闪购",day:briefData.day,title:"单均收入下降",evidence:"与上周同日相比，单均收入变化 -18.3%。",check:"核对折扣、商品组合及订单结构"})
      draw()
    }''')
    recap_text=page.inner_text('#business')
    assert recap_text.index('门店重点问题与行动建议') < recap_text.index('顾客投诉与中差评归类简报')
    assert '疑似变质或异味' in recap_text and '餐品温度低' in recap_text
    assert '每单收入变化 -18.3%' in recap_text
    page.get_by_text('展开原始客诉与中差评明细').click()
    assert '小番茄有臭腥味' in page.inner_text('#business') and '送达超时，餐完全冷掉了' in page.inner_text('#business')
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    click('今日经营')
    page.evaluate('''()=>{
      briefData.recap=null
      briefData.changes=[{at:"11:31",base:"12-08 11:32",days:7,partialClosed:[{name:"五一广场",closedPlatform:"美团",closedNote:"依据记忆：美团当日停业",openPlatform:"淘宝闪购",openOrders:36,openIncome:980,comparisons:[{days:1,deltaOrders:6,deltaPct:20.0}]}],alerts:[{name:"清河",risk:true,trend:"差距扩大",orders:-6,income:-175,reason:"美团少了 6 单",action:"核对主餐",evidence:"本段新增 2 单",opsFeedback:{platform:"美团",clues:["美团实时推广消耗落后预算 ¥10（曝光可能偏弱）"],note:"盘中暂未实时抓取页面曝光与转化率"}}]}]
      briefData.live={at:"2026-12-15 11:31",stores:{安贞:22},franchiseOnly:true,orders:22,income:420}
      briefData.promotion={美团:{at:"11:30",spend:2000,plan:3000,count:1,rows:[
       {name:"银泰城",direct:true,gap:-1000,spend:2000,plan:3000,bid:50,label:"偏慢",at:"11:28",aiReason:"当前消耗低于分时预算，可能开场出价偏保守。",aiPlan:"核对开场出价。"},
       {name:"五一广场",label:"暂停巡检",gap:null}]}}
      draw()
    }''')
    assert '差距扩大' in page.inner_text('#business')
    assert '单平台未营业' in page.inner_text('#business') and '淘宝闪购独立走势' in page.inner_text('#business')
    assert '运营经理反馈' in page.inner_text('#business')
    page.evaluate('''()=>{
      const g=briefData.changes[0]
      g.comparisons=[{days:1,base:'12-14 11:30',rows:[['清河',24,30,625,800]]},{days:7,base:g.base,rows:[['清河',24,26,625,700]]}]
      g.alerts[0].days=1
      g.alerts[0].trend='正在追回'
      g.recovered=[{name:'滨江',history:[{days:7,time:'11:01',orders:-6,income:-160}]}]
      draw()
    }''')
    text=page.inner_text('#business')
    assert all(x in text for x in ['正在追回','较昨天','较上周同日','已恢复','11:01 首次触发'])
    page.evaluate('''()=>{
      const g=briefData.changes[0]
      g.compareDays=[7]
      g.comparisons=[{days:7,base:'12-12 11:32',rows:[['清河',24,30,625,800]]}]
      g.alerts[0].days=7
      draw()
    }''')
    weekend_text=page.inner_text('#business')
    assert '周末仅对比上周同期' in weekend_text and '昨天 暂无同期数据' not in weekend_text
    page.evaluate('''()=>{
      const g=briefData.changes[0]
      g.compareDays=[7,1]
      g.comparisons=[{days:1,base:'12-14 11:30',rows:[['清河',24,30,625,800]]},{days:7,base:g.base,rows:[['清河',24,26,625,700]]}]
      g.alerts[0].days=1
      draw()
    }''')
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    page.evaluate('''()=>{Object.assign(briefData.changes[0],{closing:true,closed:true,at:"20:01",base:"12-08 20:01"})
      briefData.changes.push({direct:true,closing:true,at:"19:31",stale:true,alerts:[]})
      draw()}''')
    content=page.inner_text('#business')
    assert '已收店 · 全天累计截至 20:01' in content and '20 点收店数据尚未到齐' in content and '先不判断' not in content
    page.get_by_text('查看判断依据与分日数据',exact=True).click()
    assert '本段新增 2 单' in page.inner_text('#business')
    assert '加盟店 · 今天订单' in page.inner_text('#business')
    assert '不含 5 家直营店' in page.inner_text('#business')
    page.get_by_text('查看美团每家店的消耗和出价明细').click()
    page.get_by_text('银泰城 · 直营',exact=True).wait_for()
    assert '较预算有盈余 10.00 元' in page.inner_text('#business')
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    # Verify personal daily todos are excluded, 系统记录 is hidden by default, and redundant top fold is removed
    hub.run(dict(action='建单',actor='测试',scope='模拟门店',title='个人日常待办',goal='不应出现在AI员工工作室'),srv.root)
    with hub.connect(srv.root) as conn:
        with conn:
            hub.change(conn,dict(action='建单',scope='模拟门店',title='快捷关闭测试',goal='测试右上角关闭'),True,extra=dict(role='运营经理'))
            hub.change(conn,dict(action='建单',scope='模拟门店',title='午餐活动',goal='提交一份草案'),True,extra=dict(role='推广经理'))
    click('刷新')
    click('AI 员工工作室')
    assert not page.locator('#new').count()
    assert '系统记录' not in page.locator('#filter option').all_inner_texts()
    assert 'AI 正在查的问题' not in page.inner_text('#business')
    assert '个人日常待办' not in page.inner_text('#list')
    assert '测试更新' not in page.inner_text('#list')
    # Verify 系统记录 is still accessible via 工具仓库 -> 自动任务有没有出错？ -> 查看系统记录
    click('自动任务有没有出错？')
    page.get_by_text('查看系统记录',exact=True).click()
    page.wait_for_selector('#detail h2:text-is("测试更新")')
    assert not page.locator('#actions button').count()
    click('AI 调查任务')
    assert '系统记录' not in page.locator('#filter option').all_inner_texts()
    assert '测试更新' not in page.inner_text('#list')
    page.wait_for_selector('#list .list-group')
    page.wait_for_selector('#list .store-badge:has-text("模拟门店")')
    page.locator('#list .list-item',has_text='快捷关闭测试').locator('.quick-close').click()
    page.wait_for_selector('#alert:has-text("已关闭")')
    assert page.locator('#filter').input_value()!='已验收'
    page.locator('#list .list-item',has_text='午餐活动').locator('.list-pick').click()
    page.wait_for_selector('#detail h2:text-is("午餐活动")')
    click('我来做')
    fill()
    click('更新进度')
    fill(progress='检查',next='整理')
    click('交给别人接手')
    fill(progress='整理完成',next='确认活动时间')
    page.wait_for_selector('#detail:has-text("确认活动时间")')
    page.reload()
    click('AI 员工工作室')
    page.locator('#list .list-item',has_text='午餐活动').locator('.list-pick').click()
    page.wait_for_selector('#detail h2:text-is("午餐活动")')
    click('我来做')
    fill()
    click('提交结果')
    fill(delivery='第一稿 <script>throw 1</script>')
    click('退回补充')
    fill(note='补充时段')
    click('我来做')
    fill()
    click('提交结果')
    fill(delivery='第二稿 11:00 至 12:00')
    assert '等你确认' in page.inner_text('#detail')
    assert '待验收' not in page.inner_text('#detail')
    click('看明白了，结单')
    fill()
    page.wait_for_selector('#alert:has-text("已结单")')
    assert page.locator('#filter').input_value()!='已验收'
    page.locator('#filter').select_option('已验收')
    page.wait_for_selector('#detail:has-text("已完成")')
    page.wait_for_selector('#taskHelp:has-text("回到未完成待办")')
    page.get_by_text('复制给其他 AI 或下载结果').click()
    with page.expect_download() as file:
        click('下载正文')
    assert '第二稿' in file.value.path().read_text()
    click('复制交接记录')
    click('回到未完成待办')
    assert page.locator('#filter').input_value()=='未完成'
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
    for label in ['看门店','AI 的分析结果和费用','执行与观察']:
        click(label)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),label
    click('＋ 记录一项调整')
    click('取消')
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
    click('看门店')
    page.locator('#business .plat-tabs button').filter(has_text='昨日异常预警').click()
    page.locator('button:text-is("请 AI 分析原因")').first.click()
    confirm()
    page.wait_for_selector('text=排队中')
    click('看门店')
    page.locator('button:text-is("请 AI 分析原因")').first.click()
    page.select_option('#fbody [name=mode]','复核')
    confirm()
    import center
    with hub.connect(srv.root) as db:
        jobs=center.read(db,'jobs',[])
        jobs[0].update(status='已返回',reply='核对门店库存')
        center.write(db,'jobs',jobs)
    click('刷新')
    for rating in ('我采纳了建议','我没有采纳'):
        click(rating)
        confirm()
    page.get_by_label('日期范围').select_option('今天')
    page.get_by_label('模型筛选').select_option('全部')
    page.get_by_text('查看或修改费用估算单价').click()
    click('设置 Codex 单价')
    for k in ['input','cache','output']:
        page.locator('#fbody [name='+k+']').fill('1')
    confirm()
    page.get_by_text('查看或修改费用估算单价').click()
    page.wait_for_selector('text=1 / 1 / 1 元每百万')
    click('设置 Antigravity 单价')
    click('取消')
    click('看门店')
    page.locator('#business .plat-tabs button').filter(has_text='全店联合简报').click()
    assert '全品牌 16 店联合分析简报' in page.inner_text('#business')
    assert '补资料和对账' not in page.inner_text('#business')
    brief_align=page.evaluate("""()=>{
     const table=document.querySelector('#business article table')
     if(!table)return null
     const ths=[...table.querySelectorAll('tr:first-child th')]
     const row=table.querySelector('tr:nth-child(2)')
     const tds=row?[...row.querySelectorAll('td')]:[]
     const textLeft=el=>{
      const r=document.createRange()
      r.selectNodeContents(el)
      return r.getBoundingClientRect().left
     }
     return [1,2].map(i=>({
      thAlign:getComputedStyle(ths[i]).textAlign,
      tdAlign:getComputedStyle(tds[i]).textAlign,
      thLeft:textLeft(ths[i]),
      cellLeft:tds[i].querySelector('.brief-cell').getBoundingClientRect().left,
     }))
    }""")
    assert brief_align and all(x['thAlign']=='left' and x['tdAlign']=='left' and abs(x['thLeft']-x['cellLeft'])<=2 for x in brief_align), brief_align
    page.locator('#business .plat-tabs button').filter(has_text='昨日异常预警').click()
    page.get_by_label('平台筛选').select_option('美团')
    page.get_by_label('平台筛选').select_option('全部')
    page.get_by_text('哪些问题会自动排查？').click()
    page.locator('button:text-is("看这家店的数据")').first.click()
    page.get_by_text('逐日明细').click()
    page.get_by_label('门店',exact=True).select_option('所有门店')
    page.locator('#business .plat-tabs button').filter(has_text='全店联合简报').click()
    page.get_by_text('最近 14 天的订单变化').click()
    click('自动任务有没有出错？')
    click('近七天建议')
    page.wait_for_selector('text=待确认的经验')
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('请人评估建议')
    confirm()
    page.wait_for_selector('#detail:has-text("只写改进办法")')
    click('自动任务有没有出错？')
    click('编辑并存入经验')
    page.locator('#fbody [name=content]').fill('核对午间时段')
    confirm()
    page.wait_for_selector('#detail:has-text("核对午间时段")')
    click('AI 员工工作室')
    assert page.locator('#sections button').count()==6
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
    click('AI 员工工作室')
    page.wait_for_selector('#detail #actions')
    page.wait_for_selector('#detail .chat-thread')
    page.wait_for_selector('#detail .chat-msg.from-ai:has-text("初次调查报告")')
    assert page.locator('#detail .chat-msg.from-ai .chat-time').count() >= 1
    assert page.locator('#detail .chat-composer .chat-input').is_visible()
    page.locator('#detail .chat-composer .chat-input').fill('淘宝呢？只查美团？')
    click('发送追问')
    page.wait_for_selector('#detail .chat-msg.from-me:has-text("淘宝呢？只查美团？")')
    page.wait_for_selector('#detail .chat-receipt.waiting:has-text("等待 AI 接单")')
    page.wait_for_selector('#detail .chat-msg.is-pending:has-text("已收到追问")')
    assert page.locator('#detail .chat-composer .chat-input').count() == 0
    with hub.connect(srv.root) as conn:
        investigate.process(conn,hub,srv.root.parent/'production',None,lambda _:True)
    page.evaluate('pollTasks()')
    page.wait_for_selector('#detail .chat-msg.from-ai:has-text("补充答复 #1")')
    page.wait_for_selector('#detail .chat-receipt.replied:has-text("AI 已于")')
    page.wait_for_selector('#detail .brief-card')
    thread_txt=page.inner_text('#detail .chat-thread')
    assert thread_txt.index('初次调查报告') < thread_txt.index('淘宝呢？只查美团？') < thread_txt.index('补充答复 #1')
    assert '淘宝闪购' in thread_txt
    assert '大盘情况' in thread_txt
    assert '明确行动建议' in thread_txt
    assert page.locator('#detail .chat-msg.from-ai .msg-more summary').count() >= 1
    page.locator('#detail .chat-msg.from-ai .msg-more summary').first.click()
    assert page.locator('#detail .chat-msg.from-ai .msg-more[open]').count() >= 1
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    import director
    with hub.connect(srv.root) as conn:
        director.tick(conn,hub,srv.root.parent/'production',True)
    click('刷新')
    page.get_by_text('想针对某一项深查？').first.click()
    for action in page.get_by_text('顺着这项深查',exact=True).all():
        action.click()
        click('取消')
    page.get_by_text('顺着这项深查',exact=True).first.click()
    confirm()
    page.get_by_text('想针对某一项深查？').first.click()
    page.get_by_text('跟进单 · ',exact=False).first.click()
    page.wait_for_selector('#detail #actions')
    click('执行与观察')
    assert page.locator('#learning').is_hidden()
    page.get_by_text('推广出价的调整记录',exact=True).click()
    page.wait_for_selector('#learning')
    page.get_by_text('推广出价的调整记录',exact=True).click()
    click('AI 员工工作室')
    page.get_by_text('项没查清').first.click()
    for control in page.locator('#detail button').filter(has_text='填 ').all():
        control.click()
        assert page.locator('#fbody [name=scope]').input_value() in page.inner_text('#detail')
        assert page.locator('#fbody [name=platform]').input_value() in page.inner_text('#detail')
        assert page.locator('#fbody [name=day]').input_value()[5:] in control.inner_text()
        click('取消')
    page.get_by_text('想针对某一项深查？').first.click()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    click('拆给指定岗位深查')
    page.locator('#fbody [name=step]').select_option(label='产品经理')
    confirm()
    page.wait_for_selector('#detail:has-text("产品经理核实")')
    click('AI 员工工作室')
    page.locator('button:text-is("我已改店，记下看效果")').first.click()
    page.locator('#fbody [name=reason]').fill('测试')
    page.locator('#fbody [name=goal]').fill('模拟观察')
    confirm()
    page.wait_for_selector('text=查看已做的调整')
    with hub.connect(srv.root) as conn:
        cases=center.read(conn,'team-cases',{})
        item=next(c for c in cases.values() if c.get('decision'))
        item['checks'][0].update(status='待复盘',detail='订单 10 → 12')
        center.write(conn,'team-cases',cases)
    page.reload()
    click('AI 员工工作室')
    click('查看已做的调整')
    page.get_by_text('第 3、7、14 天的变化').first.click()
    click('写下第 3 天的结果')
    page.locator('#fbody [name=note]').fill('测试第 3 天的结果')
    confirm()
    click('AI 员工工作室')
    import director
    with hub.connect(srv.root) as conn:
        director.tick(conn,hub,srv.root.parent/'production',True)
    click('刷新')
    page.get_by_text('想针对某一项深查？').first.wait_for()
    for label,content in [('自动任务有没有出错？','故障与恢复办法'),('补资料和对账','扣除门店费用后还剩多少')]:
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
    click('工具仓库')
    page.wait_for_selector('.skillbox h2:has-text("你想做什么？")')
    selector=page.get_by_label('技能名称')
    assert selector.locator('option').count()==80
    selector.select_option('sales-daily')
    page.get_by_label('技能门店').select_option('望京')
    click('查看结果')
    page.locator('.skillbox pre').first.wait_for()
    assert '40 单' in page.locator('.skillbox pre').first.inner_text()
    page.locator('.skillbox input[type=search]').fill('新品上架')
    assert selector.input_value()=='new-launch'
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.goto(hub.ORIGIN+hub.BASE+'#skill=budget-retry')
    page.reload()
    page.wait_for_selector('.skillbox h2:has-text("哪些店的预算")')
    assert selector.input_value()=='budget-retry'
    # Verify Store Activities tab, online status card on Today page, cross-store comparison & mobile width
    page.evaluate('''()=>{
      director.activityAudit={
        date:"2026-12-15",configDate:"2026-12-16",capturedAt:"2026-12-16 08:30",status:"complete",
        coverage:{ok_pairs:32,expected_pairs:32},
        health:{onlinePairs:30,warnPairs:1,alertPairs:1,expectedPairs:32,allOnline:false,
          abnormal:[{level:"P0",store:"安贞",platform:"美团",reason:"美团减配送费将于2026-12-30到期(剩2天)"}]},
        compare:{
          voucher:[
            {store:"清河",state:"正常在线",mtBase:"5-22元",mtTopup:3,mtNewTopup:0,mtSpecial:"—",eleVoucher:"阶梯爆涨(5-22元)",eleExtra:"智能最高1.5元(1:1)",eleExtraExpire:"2026-12-31（未开自动延期）",eleExpire:"2026-12-31（未开自动延期）"},
            {store:"望京",state:"正常在线",mtBase:"5-22元",mtTopup:1,mtNewTopup:2.5,mtSpecial:"差异化+2元",eleVoucher:"阶梯爆涨(5-22元)",eleExtra:"智能最高1.5元(1:1)；固定通用1元+新客1元",eleExtraExpire:"2026-12-31（未开自动延期）",eleExpire:"2026-12-31（未开自动延期）"}
          ],
          delivery:[
            {store:"安贞",state:"关注",mtSummary:"立减4.1元",mtSplit:"全商补或未拆分",mtExpire:"2026-12-30（未开自动延期）",eleSummary:"0-4km减6 / 4-10km减4.5",eleExpire:"2026-12-31（未开自动延期）"},
            {store:"金融城",state:"正常在线",mtSummary:"立减6.1元",mtSplit:"商¥4.1 / 美¥2",mtExpire:"2026-12-28（自动延期）",eleSummary:"0-4km减6 / 4-10km减4.5",eleExpire:"2026-12-31（未开自动延期）"}
          ],
          manjian:[{store:"望京",state:"正常在线",mtSummary:"满60减1 | 满90减2",mtExtra:"流量助手关",mtExpire:"自动延期",eleSummary:"满65减1 | 满95减2",eleExpire:"2027-01-03"}],
          discount:[{store:"望京",mtDiscount:"21个折扣商品",mtFixed:"神抢手一口价",eleDiscount:"全店特价菜",eleFixed:"超抢手"}],
          other:[{store:"望京",mtOther:"收藏有礼满15减2；1对1急送1元",eleOther:"无"}]
        },
        matrix:[{store:"安贞",state:"异常",mtVoucher:"追补1.5 / 新客1.5",mtDelivery:"立减4.1元",eleVoucher:"阶梯爆涨(5-22元)",eleDelivery:"0-4km减6",note:"减配送费即将到期"}],
        warnings:[],changes:[],errors:[],summaries:[{label:"美团总部12店",date:"2026-12-15",text:"商补 12,832.99 元"}]
      }
    }''')
    click('今日经营')
    assert '门店活动在线状态' in page.inner_text('#business')
    assert '发现 1 项活动异常' in page.inner_text('#business')
    click('门店活动')
    page.wait_for_selector('#business h2:has-text("同活动跨门店横向对比")')
    assert page.locator('.activity-compare .scroll').evaluate('''box=>{
      const first=[...box.querySelectorAll('tr > :first-child')]
      const left=cell=>cell.getBoundingClientRect().left
      const start=first.map(left)
      box.scrollLeft=box.scrollWidth
      return box.scrollLeft>0 && first.length===3 && first.every((cell,i)=>Math.abs(left(cell)-start[i])<1)
    }''')
    page.get_by_role('button',name='清河 ↗',exact=True).click(trial=True)
    act_txt=page.inner_text('#business')
    assert '美团全时段追补' in act_txt and '清河' in act_txt and '+3.0 元' in act_txt
    assert '淘宝爆单红包（含追加）' in act_txt and '追加：智能最高1.5元(1:1)；固定通用1元+新客1元' in act_txt
    click('减配送费')
    assert '美团商补/美补' in page.inner_text('#business') and '商¥4.1 / 美¥2' in page.inner_text('#business')
    click('店铺满减')
    assert '满60减1' in page.inner_text('#business')
    click('折扣商品 / 一口价')
    assert '神抢手一口价' in page.inner_text('#business')
    click('新客 / 收藏 / 急送')
    assert '收藏有礼满15减2' in page.inner_text('#business')
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    # Verify 14-day joint trend (orders x promo ROI x activity), stage setting, and improvement plans
    click('看门店')
    page.get_by_label('门店',exact=True).select_option('望京')
    page.wait_for_selector('#business h2:has-text("近 14 天订单 × 推广 ROI × 活动联合分析")')
    store_txt=page.inner_text('#business')
    assert '推广改进方案（实时规则）' in store_txt and '门店活动改进方案（实时规则）' in store_txt
    assert '发起深度联合调查（推广+活动方案）' in store_txt
    click('设置门店阶段')
    page.locator('#fbody [name=stage]').select_option('冲量期')
    page.locator('#fbody [name=note]').fill('测试短期让利冲量')
    confirm()
    page.wait_for_selector('#business:has-text("冲量期（允许短期让利换单量）")')
    click('双平台合计')
    assert '查看美团完整方案' in page.inner_text('#business')
    click('美团')
    # Verify Chinese red-up / green-down palette
    pos_rgb=page.evaluate('''()=>{
      const a=document.createElement('span');a.className='pos';document.body.append(a);
      const b=document.createElement('span');b.className='neg';document.body.append(b);
      const out=[getComputedStyle(a).color,getComputedStyle(b).color];a.remove();b.remove();return out;
    }''')
    assert '185, 28, 28' in pos_rgb[0] and '4, 120, 87' in pos_rgb[1], pos_rgb
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    # Verify 监测观察 (scheduled re-check + long-term watch) end-to-end flow
    click('执行与观察')
    page.wait_for_selector('#business h2:has-text("监测观察 · 定期复查与长期观察")')
    click('＋ 新建监测任务')
    page.locator('#fbody [name=kind]').select_option('observe')
    page.locator('#fbody [name=scope]').select_option('清河')
    page.locator('#fbody [name=platform]').select_option('美团')
    page.locator('#fbody [name=title]').fill('日订单7天监测')
    page.locator('#fbody [name=focusMetric]').select_option('orders')
    page.locator('#fbody [name=targetValue]').fill('90')
    page.locator('#fbody [name=start]').fill(board['day'])
    page.locator('#fbody [name=days]').fill('7')
    page.locator('#fbody [name=question]').fill('满7天核对日订单是否回升')
    page.locator('#fbody [name=condition]').fill('日订单 >= 90')
    confirm()
    page.wait_for_selector('.watch-store-group:has-text("清河")')
    page.wait_for_selector('.watch-card:has-text("日订单7天监测")')
    page.wait_for_selector('.watch-clock-strip:has-text("下次数据更新")')
    page.wait_for_selector('.watch-trend-box svg')
    assert '每日进度走势' in page.inner_text('.watch-trend-box')
    assert '目标 90单' in page.inner_text('.watch-trend-box')
    page.locator('.watch-metric-tabs button:has-text("单均收入")').first.click()
    page.wait_for_selector('.watch-trend-box:has-text("每日进度走势 · 单均收入")')
    assert page.locator('.watch-trend-box svg polyline').count() >= 1
    page.locator('.watch-card button:text-is("＋2 天")').first.click()
    page.wait_for_selector('#alert:has-text("延长 2 天")')
    page.locator('.watch-card button:text-is("登记改店动作")').first.click()
    page.locator('#fbody [name=actionDate]').fill(board['day'])
    page.locator('#fbody [name=actionNote]').fill('上线新客专享券')
    confirm()
    page.wait_for_selector('.watch-action-pill:has-text("上线新客专享券")')
    assert '⚡ 调店' in page.inner_text('.watch-trend-box')
    page.locator('.watch-card button:text-is("立即出阶段结论")').first.click()
    page.wait_for_selector('.watch-pending-box')
    import watches
    with hub.connect(srv.root) as conn:
        assert watches.process_pending(conn,hub,srv.root.parent/'production',None)==1
    page.evaluate('pollWatches()')
    page.wait_for_selector('.watch-conclusion')
    page.wait_for_selector('#sections .nav-badge')
    page.set_viewport_size(dict(width=375,height=810))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size(dict(width=1250,height=810))
    page.locator('.watch-card button:text-is("结束观察")').first.click()
    page.locator('#fbody [name=note]').fill('测试结案')
    confirm()
    click('已结束（1）')
    page.wait_for_selector('.watch-card.is-closed:has-text("测试结案")')
    # Verify unified approval queue creation & owner approval in browser
    page.locator('#business .plat-tabs button:has-text("审批执行")').click()
    page.wait_for_selector('#business h2:has-text("统一审批与 AI 自动执行队列")')
    click('＋ 新建受控审批单')
    page.locator('#fbody [name=kind]').select_option('activity_adjust')
    page.locator('#fbody [name=scope]').select_option('清河')
    page.locator('#fbody [name=platform]').select_option('美团')
    page.locator('#fbody [name=activityType]').select_option('神券/追加补贴')
    page.locator('#fbody [name=beforeValue]').fill('1.5')
    page.locator('#fbody [name=afterValue]').fill('2.0')
    page.locator('#fbody [name=reason]').fill('测试补贴红线内调整')
    confirm()
    page.wait_for_selector('#business h2:has-text("神券/追加补贴")')
    page.locator('#business button:text-is("批准并执行")').first.click()
    confirm()
    page.wait_for_selector('#alert:has-text("受控执行器将在 1 分钟内执行并回读")')
    assert not errors,errors
    browser.close()
    srv.shutdown()
    print('浏览器建单、交接、重载、退回、验收、记忆、审批执行、监测观察及手机宽度测试通过')
