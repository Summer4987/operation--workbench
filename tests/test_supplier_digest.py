import json
from datetime import datetime
from unittest.mock import Mock

import pytest
from test_store_order_auth_gate import load_daily_order_module


def test_consecutive_cutoffs_and_supplier_isolation(tmp_path, monkeypatch):
    m = load_daily_order_module()
    s = m.supplier_digest
    monkeypatch.setattr(m, "SUBMISSION_DIR", tmp_path)
    def order(date, clock, store, skus):
        items = []
        for sku in skus:
            _, name, unit = s.PRODUCTS[sku]
            items.append(dict(sku=sku, name=name, unit=unit, quantity=1, note="电话 https://example.test"))
        record = dict(submitted_at=date+"T"+clock+"+08:00", store_name=store, items=items)
        (tmp_path / ("DO-"+date.replace("-", "")+"-"+clock.replace(":", "")+".json")).write_text(json.dumps(record))
    order("2026-12-17","17:59:59","银泰城店",["CJ-030"])
    order("2026-12-17","18:00:00","银泰城店",["CJ-038","CJ-033","CJ-015"])
    order("2026-12-17","23:59:59","银泰城店",["CJ-038"])
    order("2026-12-18","00:00:00","万象城店",["CJ-015","CJ-044"])
    order("2026-12-18","17:59:59","银泰城店",["CJ-027"])
    order("2026-12-18","18:00:00","银泰城店",["CJ-030"])
    assert [len(s.read_window(tmp_path,f"2026-12-{n}")) for n in (17,18,19)] == [1,4,1]
    groups = m._supplier_groups("2026-12-18")
    assert groups[s.PACK][0] == "万象城店：打包袋 1袋\n\n银泰城店：定制餐盒 2箱、四件套 1袋、玉米淀粉盒 1箱"
    assert groups[s.KIMCHI][0] == "万象城店：辣白菜 1箱\n银泰城店：辣白菜 1箱"
    assert groups[s.PACK][1].startswith("【颂李包装群】\n") and "餐具 1袋" in groups[s.PACK][1]
    assert m._supplier_groups("2026-12-20") == {}
    for name in ("大米", "虾仁", "黑米", "燕麦米"):
        assert not m._wechat_group_channel(name,"")


@pytest.mark.parametrize("timeout", [True, False])
def test_delivery_and_duplicate_protection(tmp_path, monkeypatch, timeout):
    s = load_daily_order_module().supplier_digest
    now = datetime(2026,12,18,18,tzinfo=s.CST)
    day = "2026-12-18"
    groups = {s.PACK: ("银泰城店：四件套 1袋", "【颂李包装群】\n银泰城店：餐具 1袋"),
              s.KIMCHI: ("银泰城店：辣白菜 1箱", "【辣白菜群】\n银泰城店：辣白菜 1箱")}
    post = Mock(return_value=True, side_effect=TimeoutError if timeout else None)
    backup = Mock(return_value=True)
    monkeypatch.setattr(s.qwai_notify, "_post", post)
    monkeypatch.setattr(s.qwai_notify, "enabled", lambda: True)
    monkeypatch.setattr(s, "_backup", backup)
    assert s.deliver(day,groups,tmp_path,now.replace(hour=17))["status"]=="outside_window"
    assert s.deliver(day,{},tmp_path,now)["status"]=="empty"
    assert not post.called and not backup.called
    for _ in range(2):
        result = s.deliver(day,groups,tmp_path,now)
        assert result["status"] == ("unconfirmed" if timeout else "submitted")
    assert [c.args[0] for c in post.call_args_list] == [
        dict(target=g, day=day, kind="supplier_digest", text=groups[g][0]) for g in groups]
    assert [c.args[0] for c in backup.call_args_list] == [v[1] for v in groups.values()]
