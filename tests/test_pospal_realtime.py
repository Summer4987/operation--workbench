import pytest
from scripts.pospal_realtime import DIRECT, parse_rows, shop_ids


def test_pospal_excludes_headquarters_and_normalizes_beijing():
    options = [('熊小小牛排饭', '1')] + [
        (f'熊小小牛排饭（{"北京" if s == "朝阳门店" else ""}{s}）', str(i+2)) for i, s in enumerate(DIRECT)]
    assert list(shop_ids(options)) == list(DIRECT)
    with pytest.raises(ValueError):
        shop_ids(options[:-1])
    with pytest.raises(ValueError):
        shop_ids(options + [options[1]])


def test_pospal_valid_zero_is_not_missing():
    rows = [(shop, "25.31", "2") for shop in DIRECT[:-1]] + [(DIRECT[-1], "0.00", "0")]
    assert sum(x["orders"] for x in parse_rows(rows)) == 8
    for bad in [(DIRECT[-1], "", "0"), (DIRECT[-1], "25", None), rows[0]]:
        with pytest.raises(ValueError):
            parse_rows(rows[:-1]+[bad])


def test_delivery_sources_are_separate_from_total():
    from scripts.pospal_realtime import channel_metrics
    assert channel_metrics([["美团外卖", "7", "147.45"], ["京东秒送", "2", "32.00"],
                            ["饿了么", "0", "0.00"]]) == {
        "美团": {"orders": 7, "income": 147.45}, "饿了么": {"orders": 0, "income": 0}}
    assert channel_metrics([["淘宝闪购", "3", "-"]]) == {"饿了么": {"orders": 3}}
    assert channel_metrics([["美团外卖", "7", "100"], ["美团", "7", "100"]]) == {}


def test_pospal_saved_login_on_simulated_form():
    from scripts.pospal_realtime import resume_saved_login, DASHBOARD
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(channel="chrome")
        except pw.Error:
            pytest.skip("requires Chrome for the offline form test")
        page = browser.new_page()
        # Fulfill every request locally, including the simulated dashboard.
        form = """
          <input id="txt_userName" value="demo">
          <input id="txt_password" type="password" value="sample">
          <iframe src="https://advertsystem.pospal.cn/demo"></iframe>
          <div id="submitLoginBtn" onclick="location.href='/Dashboard/Catering'">登 录</div>
        """
        page.route("**/*", lambda route: route.fulfill(
            content_type="text/html; charset=utf-8", body=form if route.request.url.endswith("/Account/Signin") else "ok"))
        page.goto("https://other.invalid/Account/Signin")
        assert not resume_saved_login(page)
        page.goto("https://beta6.pospal.cn/Account/Signin")
        password = page.locator("#txt_password")
        password.fill("")
        assert not resume_saved_login(page)
        password.fill("sample")
        page.evaluate("document.body.insertAdjacentHTML('beforeend','<div id=challenge>安全验证</div>')")
        assert not resume_saved_login(page)
        page.locator("#challenge").evaluate("e => e.remove()")
        assert resume_saved_login(page)
        assert page.url == DASHBOARD
        page.goto("https://beta6.pospal.cn/Account/Signin")
        assert not resume_saved_login(page)
        browser.close()
