"""Run directly with Playwright. Local fixtures only."""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
import tempfile,sys
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'ai-business-center/hub'))
import hub
from test_center import fixture
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
    db=Path(tmp)/'private'
    fixture(db)
    def routes(route):
        path=urlsplit(route.request.url).path.removeprefix('/operation-workbench/')
        if path=='hub/':
            if route.request.method=='POST':
                return route.fulfill(json=hub.run(route.request.post_data_json,db,True))
            return route.fulfill(content_type='text/html;charset=utf-8',body=hub.PAGE.read_text().replace('<!--CENTER-->',hub.PAGE.with_name('panel.html').read_text()+hub.PAGE.with_name('skill_panel.html').read_text()))
        if path in ('','workbench.js','workbench.css','account-session.js','business-recap.js','business-recap.css','ops-skills/index.html','order-margin.js','eleme-bidding.js'):
            return route.fulfill(path=root/(path or 'index.html'))
        if path=='workbench-data.js':
            return route.fulfill(content_type='application/javascript',body='window.WORKBENCH_DATA={};')
        return route.fulfill(status=404,body='{}')
    b=pw.chromium.launch()
    for width in (1440,390):
        p=b.new_page(viewport={'width':width,'height':860})
        errors=[]
        p.on('pageerror',lambda err:errors.append(str(err)))
        p.set_default_timeout(3500)
        p.route('**/*',routes)
        reports=[]
        p.on('request',lambda r:reports.append(r.url) if 'workbench-data.js' in r.url else None)
        base='https://demo.invalid/operation-workbench/'
        p.goto(base+'#hub')
        f=p.frame_locator('#hub iframe')
        f.get_by_role('button',name='今日经营').wait_for()
        f.locator('#business .money').wait_for()
        assert not reports,reports
        assert f.locator('body').evaluate('e=>e.scrollWidth<=innerWidth')
        for key in ('home','business-recap','hub','overview','home'):
            if key=='business-recap':
                p.locator('.workspace-switch a[href="#business-recap"]').click()
            elif key in ('hub','home'):
                if width<900:p.locator('#menuToggleBtn').click()
                p.locator('.nav-primary-wrap a[href="#'+key+'"]').click()
            else:
                p.evaluate('k=>location.hash=k',key)
            p.wait_for_selector('#'+key+':visible')
            assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'),(key,width)
            group='home' if key=='business-recap' else key
            assert p.locator('.nav a.active').first.get_attribute('href')=='#'+group
            if key=='home':
                assert p.locator('.workspace-switch [aria-current]').get_attribute('href')=='#home'
        assert len(reports)==1,reports
        p.goto(base+'#skills')
        p.reload()
        p.frame_locator('#skills iframe').get_by_role('button',name='运营工具',exact=True).wait_for()
        assert len(reports)==1
        p.goto(base+'#home')
        p.wait_for_selector('#home:visible')
        p.reload()
        p.wait_for_selector('#home:visible')
        assert len(reports)==3
        p.route('**/workbench-data.js*',lambda route:route.fulfill(status=503,body=''),times=1)
        p.reload()
        p.get_by_role('button',name='重新加载',exact=True).click()
        p.wait_for_selector('#home:visible')
        assert not errors,errors
        print(width,'navigation OK')
        p.close()
    b.close()
