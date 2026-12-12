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
