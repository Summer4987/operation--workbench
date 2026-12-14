"""Exercise each tool and its receipt in Chromium against disposable local data."""
from copy import deepcopy
from threading import Thread
from unittest.mock import patch
from playwright.sync_api import sync_playwright
import center, hub, skill_center
from test_skills import Skills


class Local(hub.Handler):
    def do_GET(self):
        self.headers['X-Hub-Key']='test'
        super().do_GET()
    do_POST=do_GET


def form_values(values):
    """Match the labels of the fields a person would fill, including repeatable rows."""
    result={}
    for key,val in values.items():
        if key in ('单位成本','在售天数'):
            name,number=next(iter(val.items()))
            result['菜名']=name
            result['每份成本（元）' if key=='单位成本' else '已上架天数']=str(number)
        elif key=='阶梯':
            result.update({'满多少元':'30','减多少元':'5'})
        elif key=='清单':
            result.update(form_values(val[0]))
        elif isinstance(val,dict):
            result.update(form_values(val))
        else:
            result[key]=('是' if val else '否') if isinstance(val,bool) else str(val)
    return result


def check(page,case):
    page.goto(hub.ORIGIN+hub.BASE+'#tools')
    page.wait_for_load_state('networkidle')
    page.get_by_label('技能门店').select_option(case.store)
    page.get_by_label('技能平台').select_option(case.platform)
    page.locator('.skillbox input[type=date]').first.fill(case.day)
    page.locator('.skillbox input[type=date]').first.dispatch_event('change')
    picture=dict(name='test.png',mimeType='image/png',buffer=page.screenshot(clip=dict(x=0,y=0,width=16,height=16)))
    for key in skill_center.registry():
        page.get_by_label('技能名称').select_option(key)
        v=case.body(key)['params']
        if key=='launch-review':v['首售日']=case.day
        if key=='store-header':v['标题']='望京招牌'
        if key.startswith('decor-'):v['目标门店']=case.store
        if key=='store-launch':v['decor-check'].update(目标门店=case.store,当前版本='样张B')
        if key=='campaign-gate':v['promo-stack'].update(券额=6,商家券承担=3)
        if key=='new-launch':v['campaign-price']['目标毛利']=4
        if key=='menu-verify':
            m=deepcopy(case.materials)
            m[case.key]['menu']['items'].append(m[case.key]['launch'])
            with case.db:center.write(case.db,'materials',m)
        form=page.locator('.skillbox article').nth(1)
        values=form_values(v)
        for el in form.locator('[data-key]').all():
            value=values[el.get_attribute('data-key')]
            if el.evaluate('el=>el.tagName')=='SELECT':el.select_option(value)
            else:el.fill(value)
        for label in ('再加一道菜','再加一档','再加一项'):
            add=form.get_by_text(label,exact=True)
            if add.count():
                add.first.click()
                form.get_by_text('移除这一行').first.click()
        form.get_by_text('怎么检查？').click()
        form.get_by_text('想交给其他 AI 做？').click()
        for label in ('复制给 Codex','复制给其他 AI'):
            form.get_by_text(label,exact=True).click()
            form.get_by_text('已复制，可以粘贴到对话里了。').wait_for()
        assert not form.locator('textarea:not([aria-label])').count()
        with page.expect_response(lambda r:r.request.method=='POST' and r.request.post_data_json['action']=='技能运行') as response:
            form.locator('button.active').click()
        result=response.value.json()
        assert result.get('ready'),(key,result.get('error') or result.get('text'))
        receipt=page.locator('.skillbox article').nth(2)
        receipt.locator('pre').wait_for()
        assert 'False' not in receipt.inner_text() and 'True' not in receipt.inner_text()
        if key in skill_center.PICTURES or key=='new-launch':
            receipt.locator('input[type=file]').set_input_files([picture]*(2 if key=='new-banner' else 1))
            with page.expect_download() as file:
                receipt.get_by_text('保存 PNG 草图').click()
            assert file.value.path().read_bytes().startswith(b'\x89PNG')

        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),key
        if key=='menu-verify':
            with case.db:center.write(case.db,'materials',case.materials)
        if key in ('sales-daily','order-lines','menu-update'):
            label={'sales-daily':'标为有帮助','order-lines':'标为不采用','menu-update':'请人检查这份草稿'}[key]
            with page.expect_response(lambda r:r.request.method=='POST' and r.request.post_data_json['action']=='技能复核') as response:
                receipt.get_by_text(label).click()
            assert response.value.ok
        print(key,'OK',flush=True)
    page.locator('summary',has_text='我查过的记录').click()
    page.locator('.skillbox details details summary').first.click()
    page.locator('.skillbox details details summary',has_text='预览改价或改分类').first.click()
    page.get_by_text('打开跟进任务',exact=True).first.click()
    page.wait_for_selector('#detail:has-text("草案")')
    page.get_by_role('button',name='运营工具',exact=True).click()
    page.get_by_label('按业务筛选').select_option(index=1)
    page.get_by_label('岗位',exact=True).select_option(index=1)
    page.locator('.skillbox input[type=search]').fill('没有这种工具')
    page.get_by_text('未匹配到技能',exact=False).wait_for()
    page.get_by_label('岗位',exact=True).select_option(index=0)
    page.get_by_label('按业务筛选').select_option(index=0)
    page.locator('.skillbox input[type=search]').fill('menu-create')
    page.get_by_text('生成草稿',exact=True).first.click()
    page.get_by_text('请检查「描述」').wait_for()
    page.get_by_text('补充资料',exact=True).first.click()
    page.get_by_text('填写菜单',exact=True).wait_for()


if __name__=='__main__':
    case=Skills()
    case.setUp()
    srv=hub.ThreadingHTTPServer(('127.0.0.1',0),Local)
    srv.root=case.private
    srv.key=b'test'
    hub.ORIGIN='http://127.0.0.1:'+str(srv.server_port)
    Thread(target=srv.serve_forever,daemon=True).start()
    try:
        with patch('insights.read',return_value=(case.rows,[])),sync_playwright() as pw:
            browser=pw.chromium.launch()
            page=browser.new_page(viewport=dict(width=375,height=790),permissions=['clipboard-read','clipboard-write'])
            errors=[]
            page.set_default_timeout(3000)
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('dialog',lambda d:d.accept())
            check(page,case)
            assert not errors,errors
            browser.close()
    finally:
        srv.shutdown()
        case.doCleanups()
