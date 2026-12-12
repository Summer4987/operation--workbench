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
