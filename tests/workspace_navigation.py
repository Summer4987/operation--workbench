"""Run directly with Playwright. Local fixtures only. Verifies unified shell + owner/non-owner isolation."""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
import tempfile, sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'ai-business-center/hub'))
import hub
from test_center import fixture

with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    db = Path(tmp) / 'private'
    fixture(db)
    is_owner = {'val': True}

    def routes(route):
        url_path = urlsplit(route.request.url).path
        if url_path == '/api/access/me':
            return route.fulfill(json={'id': 'owner' if is_owner['val'] else 'staff', 'owner': is_owner['val'], 'stores': []})
        path = url_path.removeprefix('/operation-workbench/')
        if path == 'hub/':
            if not is_owner['val']:
                return route.fulfill(status=403, json={'error': '拒绝访问'})
            if route.request.method == 'POST':
                return route.fulfill(json=hub.run(route.request.post_data_json, db, True))
            return route.fulfill(
                content_type='text/html;charset=utf-8',
                body=hub.PAGE.read_text().replace(
                    '<!--CENTER-->',
                    hub.PAGE.with_name('panel.html').read_text() + hub.PAGE.with_name('skill_panel.html').read_text() + hub.PAGE.with_name('bot_panel.html').read_text(),
                ),
            )
        if path in ('', 'workbench.js', 'workbench.css', 'account-session.js', 'business-recap.js', 'business-recap.css', 'ops-skills/index.html', 'order-margin.js', 'eleme-bidding.js'):
            return route.fulfill(path=root / (path or 'index.html'))
        if path == 'workbench-data.js':
            return route.fulfill(content_type='application/javascript', body='window.WORKBENCH_DATA={};')
        return route.fulfill(status=404, body='{}')

    b = pw.chromium.launch()
    # 1. Verify Owner unified 7-tab navigation + embedded AI panels + no double nav bar (desktop + mobile)
    for width in (1440, 390):
        is_owner['val'] = True
        p = b.new_page(viewport={'width': width, 'height': 860})
        errors = []
        p.on('pageerror', lambda err: errors.append(str(err)))
        p.set_default_timeout(5000)
        p.route('**/*', routes)
        reports = []
        p.on('request', lambda r: reports.append(r.url) if 'workbench-data.js' in r.url else None)
        base = 'https://demo.invalid/operation-workbench/'

        # Direct #hub-stores loads AI workspace without loading workbench-data.js and hides inner duplicate nav
        p.goto(base + '#hub-stores')
        p.wait_for_selector('.workspace-switch a[href="#hub-stores"]:visible')
        f = p.frame_locator('#hub iframe')
        f.locator('#business:has-text("全品牌 16 店联合分析简报")').wait_for()
        assert f.locator('#sections').is_hidden(), 'Inner duplicate nav should be hidden in unified shell'
        assert not reports, reports
        assert f.locator('body').evaluate('e=>e.scrollWidth<=innerWidth')

        assert not p.locator('.nav a[href="#hub-bot"], #hub-bot').count()
        bot_tab = p.locator('.workspace-switch a[href="#hub-effects"] + a[href="#hub-bot"]:last-child')
        assert p.locator('a[href="#hub-bot"]').count()==1
        assert not f.locator('#botOpen').count()
        bot_tab.click()
        f.locator('body.bot-inline #botDesk:visible').wait_for()
        f.locator('#botGuide summary').click()
        f.locator('#botGuide ol:visible').wait_for()
        assert len(p.context.pages)==1 and bot_tab.get_attribute('aria-current')=='page'
        assert f.locator('#botDesk').evaluate('e=>e.scrollWidth<=innerWidth')
        p.reload()
        f.locator('body.bot-inline #botDesk:visible').wait_for()
        p.locator('.workspace-switch a[href="#hub-stores"]').click()
        f.locator('#botDesk').wait_for(state='hidden')
        f.locator('#business:visible').wait_for()
        # Switch across unified tabs from top bar
        for href, sec_id in [
            ('#home', 'home'),
            ('#business-recap', 'business-recap'),
            ('#hub-activity', 'hub'),
            ('#hub-tasks', 'hub'),
            ('#hub-effects', 'hub'),
            ('#home', 'home'),
        ]:
            p.locator(f'.workspace-switch a[href="{href}"]').click()
            p.wait_for_selector(f'#{sec_id}:visible')
            p.wait_for_selector(f'.workspace-switch a[href="{href}"][aria-current]')
            for frame in p.frames:
                assert not frame.locator('#botOpen, button:text-is("熊小小BOT")').count(), (href,frame.url)
            assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'), (href, width)
            assert p.locator('.nav a.active').first.get_attribute('href') == '#home'

        # Verify Today 4-tab layout: Issues | Promo Spend | Store Ranking | 7-Day Compare
        p.wait_for_selector('#homeAiLive:visible')
        home_ai = p.frame_locator('#homeAiFrame')
        home_ai.locator('#business:has-text("今天订单变化明显的店")').wait_for()
        assert home_ai.locator('#sections').is_hidden()
        p.locator('[data-home-tab="promo"]').click()
        p.wait_for_selector('#homeTabPromo:visible')
        p.frame_locator('#homeAiPromoFrame').locator('#business:has-text("推广消耗")').wait_for()
        p.locator('[data-home-tab="stores"]').click()
        p.wait_for_selector('#homeTabStores:visible')
        p.locator('[data-home-tab="week"]').click()
        p.wait_for_selector('#homeTabWeek:visible')
        p.locator('[data-home-tab="issues"]').click()

        # Verify Business Recap second tab strictly hides #businessRecap (no CSS display:grid override) & no duplicate store issues
        p.locator('.workspace-switch a[href="#business-recap"]').click()
        p.wait_for_selector('#recapModeBar:visible')
        p.locator('[data-recap-mode="ai"]').click()
        assert p.locator('#businessRecap').is_hidden(), '#businessRecap must be visually hidden when viewing feedback tab'
        recap_ai = p.frame_locator('#recapAiFrame')
        recap_ai.locator('#business:has-text("顾客投诉与中差评归类简报")').wait_for()
        assert '门店重点问题与行动建议' not in recap_ai.locator('#business').inner_text()
        p.locator('[data-recap-mode="overview"]').click()
        assert p.locator('#recapAiBrief').is_hidden()
        assert p.locator('#businessRecap').is_visible()

        # Verify Tool Warehouse (#skills) under 小工具仓库
        p.goto(base + '#skills')
        p.reload()
        p.frame_locator('#skills iframe').locator('#business:has-text("工具仓库")').wait_for()

        assert not errors, errors
        print(width, 'owner unified navigation OK')
        p.close()

    # 2. Verify Non-owner staff cannot see owner-only tabs, embedded AI panels, or AI tool link
    is_owner['val'] = False
    p = b.new_page(viewport={'width': 1280, 'height': 860})
    p.set_default_timeout(4000)
    p.route('**/*', routes)
    p.goto('https://demo.invalid/operation-workbench/#home')
    p.wait_for_selector('#home:visible')
    p.wait_for_timeout(300)
    assert p.locator('.workspace-switch a[href="#hub-stores"]').is_hidden()
    assert p.locator('#homeAiLive').is_hidden()
    assert p.locator('a[href="#skills"]').is_hidden()
    assert p.locator('a[href="#hub-bot"]').is_hidden()
    p.goto('https://demo.invalid/operation-workbench/#hub-bot')
    p.wait_for_url('**/#home')
    assert not p.locator('#hub iframe').get_attribute('src')
    print('non-owner isolation OK')
    p.close()
    b.close()
