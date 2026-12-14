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
            return route.fulfill(content_type='text/html;charset=utf-8',body=hub.PAGE.read_text().replace('<!--CENTER-->',hub.PAGE.with_name('panel.html').read_text()))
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
        p.goto('https://demo.invalid/operation-workbench/#home')
        assert len(p.locator('.nav-primary-wrap a').all())==2
        for key,group in [('home','home'),('business-recap','home'),('hub','hub'),('skills','hub'),('hub','hub'),('home','home')]:
            if key!=group or p.locator('[data-workspace="'+group+'"]').is_visible():
                p.locator('.workspace-switch a[href="#'+key+'"]').click()
            else:
                if width<900:p.locator('#menuToggleBtn').click()
                p.locator('.nav-primary-wrap a[href="#'+key+'"]').click()
            p.wait_for_selector('#'+key+':visible')
            assert p.locator('.nav-primary-wrap .active').get_attribute('href')=='#'+group
            assert p.locator('.workspace-switch [aria-current]').get_attribute('href')=='#'+key
            assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'),(key,width)
            if key=='hub':
                f=p.frame_locator('#hub iframe')
                f.get_by_text('门店调查结果',exact=True).wait_for()
                assert not f.get_by_text('经营驾驶舱',exact=True).count()
                assert not f.locator('#business .money').count()
                assert f.locator('body').evaluate('e=>e.scrollWidth<=innerWidth')
                f.get_by_text('门店档案',exact=True).click()
                f.locator('.all-stores > summary').click()
                f.get_by_text('门店经营概览',exact=True).wait_for()
                f.get_by_text('今日待办',exact=True).click()
            if key=='skills':
                f=p.frame_locator('#skills iframe')
                f.locator('#query').fill('promo-review')
                f.locator('.tile').first.wait_for()
        assert not errors,errors
        print(width,'navigation OK')
        p.close()
    b.close()
