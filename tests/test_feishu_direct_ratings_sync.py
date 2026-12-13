from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "sync_feishu_direct_ratings.py"
TZ = ZoneInfo("Asia/Shanghai")


def _load_module():
    spec = importlib.util.spec_from_file_location("sync_feishu_direct_ratings_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _sample_direct_latest(
    *,
    collected_at: str = "2026-12-13T08:02:17+08:00",
    target_date: str = "2026-12-12",
    yintai_eleme: float | None = 4.9,
    yintai_eleme_status: str = "ready",
) -> dict:
    rating_day = collected_at[:10]

    def _plat(val, status="ready"):
        return {
            "current_rating": val,
            "rating_status": status,
            "rating_collected_at": f"{rating_day}T08:01:12+08:00" if val is not None else "",
        }

    return {
        "review_summary": {
            "source": "review_pages",
            "status": "ready",
            "target_date": target_date,
            "used_date": target_date,
            "collected_at": collected_at,
            "stores": {
                "朝阳门店": {"platforms": {"美团": _plat(4.9), "饿了么": _plat(4.6)}},
                "银泰城店": {"platforms": {"美团": _plat(5.0), "饿了么": _plat(yintai_eleme, yintai_eleme_status)}},
                "万象城店": {"platforms": {"美团": _plat(4.9), "饿了么": _plat(5.0)}},
                "金融城店": {"platforms": {"美团": _plat(4.9), "饿了么": _plat(5.0)}},
                "保利中心店": {"platforms": {"美团": _plat(5.0), "饿了么": _plat(5.0)}},
            },
        }
    }


def _sample_sheet_rows() -> list[list]:
    return [
        [None, "银泰城店", None, "万象城店", None, "金融城店", None, "保利中心店"],
        [None, "美团", "淘宝闪购", "美团", "淘宝闪购", "美团", "淘宝闪购", "美团", "淘宝闪购"],
        ["2026/12/11", "5.00", "4.90", "4.90", "5.00", "4.90", "5.00", "5.00", "5.00"],
        ["2026/12/12", "5.00", "4.80", "4.90", "5.00", "4.90", "4.90", "5.00", "5.00"],
        ["2026/12/13"],
        ["平均值", "5.00", "4.85", "4.90", "5.00", "4.90", "4.95", "5.00", "5.00"],
    ]


def _make_fake_api(
    *,
    can_edit: bool = True,
    readback_override: list | None = None,
    calls: list[tuple[str, str, dict | None]] | None = None,
):
    written_row: dict[int, float] = {}

    def fake_api(method: str, path: str, access_token: str, payload: dict | None = None):
        if calls is not None:
            calls.append((method, path, payload))
        if path == "/open-apis/auth/v3/tenant_access_token/internal":
            return {"code": 0, "tenant_access_token": "t-test"}
        if path.startswith("/open-apis/wiki/v2/spaces/get_node"):
            return {"code": 0, "data": {"node": {"obj_token": "sht_test", "obj_type": "sheet", "title": "「绩效考核」实时记录 12月"}}}
        if path.endswith("/metainfo"):
            return {
                "code": 0,
                "data": {
                    "properties": {"title": "「绩效考核」实时记录 12月"},
                    "sheets": [{"sheetId": "y3cx9E", "title": "月均评分排名20%"}],
                },
            }
        if "/members/auth?" in path:
            return {"code": 0, "data": {"auth_result": can_edit}}
        if "/values/y3cx9E%21A1%3AZ45" in path:
            return {"code": 0, "data": {"valueRange": {"values": _sample_sheet_rows()}}}
        if path.endswith("/values_batch_update"):
            assert payload is not None
            for vr in payload["valueRanges"]:
                rng = vr["range"].split("!", 1)[1].split(":", 1)[0]
                col_letter = "".join(ch for ch in rng if ch.isalpha())
                col_idx = ord(col_letter) - ord("A") + 1
                written_row[col_idx] = vr["values"][0][0]
            return {"code": 0, "data": {"totalUpdatedCells": len(payload["valueRanges"])}}
        if "valueRenderOption=UnformattedValue" in path:
            if readback_override is not None:
                return {"code": 0, "data": {"valueRange": {"values": [readback_override]}}}
            min_col = min(written_row)
            max_col = max(written_row)
            row = [written_row.get(c) for c in range(min_col, max_col + 1)]
            return {"code": 0, "data": {"valueRange": {"values": [row]}}}
        raise AssertionError(f"Unexpected API path: {method} {path}")

    return fake_api


class FeishuDirectRatingsSyncTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_sheet_layout_and_dates(self):
        cols, date_rows = self.mod.parse_sheet_layout(
            _sample_sheet_rows(),
            {"美团": ["美团"], "饿了么": ["淘宝闪购", "饿了么"]},
            default_year=2026,
        )
        self.assertEqual(
            [(c["store"], c["platform"], c["col_letter"]) for c in cols],
            [
                ("银泰城店", "美团", "B"),
                ("银泰城店", "饿了么", "C"),
                ("万象城店", "美团", "D"),
                ("万象城店", "饿了么", "E"),
                ("金融城店", "美团", "F"),
                ("金融城店", "饿了么", "G"),
                ("保利中心店", "美团", "H"),
                ("保利中心店", "饿了么", "I"),
            ],
        )
        self.assertEqual(date_rows, {"2026-12-11": 3, "2026-12-12": 4, "2026-12-13": 5})
        self.assertEqual(self.mod.parse_sheet_date(46368, default_year=2026), "2026-12-12")
        self.assertEqual(self.mod.parse_sheet_date("12月13日", default_year=2026), "2026-12-13")

    def test_scheduled_writes_once_and_skips_second_run_same_day(self):
        calls: list[tuple[str, str, dict | None]] = []
        data_file = self.tmp_path / "direct-latest.json"
        data_file.write_text(json.dumps(_sample_direct_latest(), ensure_ascii=False), encoding="utf-8")
        state_file = self.tmp_path / "state.json"

        with mock.patch.dict(os.environ, {"FEISHU_APP_ID": "cli_test", "FEISHU_APP_SECRET": "sec_test"}, clear=False):
            with mock.patch.object(self.mod, "_api_json", _make_fake_api(calls=calls)):
                first = self.mod.run_sync(
                    scheduled=True,
                    now=datetime(2026, 12, 13, 8, 20, tzinfo=TZ),
                    data_path=data_file,
                    state_path=state_file,
                )
                self.assertEqual(first["status"], "success")
                self.assertEqual(first["row_date"], "2026-12-12")
                self.assertEqual(first["row_num"], 4)
                self.assertEqual(len(first["ready_cells"]), 8)
                write_calls = [c for c in calls if c[1].endswith("/values_batch_update")]
                self.assertEqual(len(write_calls), 1)
                written_ranges = [vr["range"] for vr in write_calls[0][2]["valueRanges"]]
                self.assertEqual(
                    written_ranges,
                    [
                        "y3cx9E!B4:B4",
                        "y3cx9E!C4:C4",
                        "y3cx9E!D4:D4",
                        "y3cx9E!E4:E4",
                        "y3cx9E!F4:F4",
                        "y3cx9E!G4:G4",
                        "y3cx9E!H4:H4",
                        "y3cx9E!I4:I4",
                    ],
                )

                calls_before_second = len(calls)
                second = self.mod.run_sync(
                    scheduled=True,
                    now=datetime(2026, 12, 13, 9, 0, tzinfo=TZ),
                    data_path=data_file,
                    state_path=state_file,
                )
                self.assertEqual(second["status"], "already_synced")
                self.assertEqual(len(calls), calls_before_second)

    def test_scheduled_waits_for_today_dashboard_update(self):
        calls: list[tuple[str, str, dict | None]] = []
        data_file = self.tmp_path / "direct-latest.json"
        data_file.write_text(
            json.dumps(_sample_direct_latest(collected_at="2026-12-12T08:02:17+08:00", target_date="2026-12-11"), ensure_ascii=False),
            encoding="utf-8",
        )
        with mock.patch.object(self.mod, "_api_json", _make_fake_api(calls=calls)):
            res = self.mod.run_sync(
                scheduled=True,
                now=datetime(2026, 12, 13, 8, 10, tzinfo=TZ),
                data_path=data_file,
                state_path=self.tmp_path / "state.json",
            )
        self.assertEqual(res["status"], "waiting_dashboard")
        self.assertEqual(calls, [])

    def test_partial_missing_waits_before_flush_and_preserves_missing_cell_after_flush(self):
        calls: list[tuple[str, str, dict | None]] = []
        notified: list[tuple[str, str, str]] = []
        data_file = self.tmp_path / "direct-latest.json"
        data_file.write_text(
            json.dumps(_sample_direct_latest(yintai_eleme=None, yintai_eleme_status="missing"), ensure_ascii=False),
            encoding="utf-8",
        )
        state_file = self.tmp_path / "state.json"

        with mock.patch.dict(os.environ, {"FEISHU_APP_ID": "cli_test", "FEISHU_APP_SECRET": "sec_test"}, clear=False):
            with mock.patch.object(self.mod, "_api_json", _make_fake_api(calls=calls)):
                with mock.patch.object(self.mod, "_notify_ops", lambda c, r, n: notified.append((c, r, n))):
                    early = self.mod.run_sync(
                        scheduled=True,
                        now=datetime(2026, 12, 13, 8, 30, tzinfo=TZ),
                        data_path=data_file,
                        state_path=state_file,
                    )
                    self.assertEqual(early["status"], "waiting_partial")
                    self.assertFalse(any(c[1].endswith("/values_batch_update") for c in calls))

                    late = self.mod.run_sync(
                        scheduled=True,
                        now=datetime(2026, 12, 13, 10, 55, tzinfo=TZ),
                        data_path=data_file,
                        state_path=state_file,
                    )
                    self.assertEqual(late["status"], "success")
                    self.assertEqual(len(late["ready_cells"]), 7)
                    self.assertEqual(len(late["missing_cells"]), 1)
                    write_calls = [c for c in calls if c[1].endswith("/values_batch_update")]
                    self.assertEqual(len(write_calls), 1)
                    written_ranges = [vr["range"] for vr in write_calls[0][2]["valueRanges"]]
                    self.assertNotIn("y3cx9E!C4:C4", written_ranges)
                    self.assertEqual(len(notified), 1)

    def test_readback_mismatch_fails_without_marking_synced(self):
        data_file = self.tmp_path / "direct-latest.json"
        data_file.write_text(json.dumps(_sample_direct_latest(), ensure_ascii=False), encoding="utf-8")
        state_file = self.tmp_path / "state.json"

        with mock.patch.dict(os.environ, {"FEISHU_APP_ID": "cli_test", "FEISHU_APP_SECRET": "sec_test"}, clear=False):
            with mock.patch.object(
                self.mod,
                "_api_json",
                _make_fake_api(readback_override=[5.0, 4.1, 4.9, 5.0, 4.9, 5.0, 5.0, 5.0]),
            ):
                with self.assertRaisesRegex(self.mod.FeishuRatingSyncError, "读回校验失败"):
                    self.mod.run_sync(
                        commit=True,
                        now=datetime(2026, 12, 13, 8, 30, tzinfo=TZ),
                        data_path=data_file,
                        state_path=state_file,
                    )
        self.assertFalse(state_file.exists())

    def test_preview_never_writes_and_reports_edit_permission(self):
        calls: list[tuple[str, str, dict | None]] = []
        data_file = self.tmp_path / "direct-latest.json"
        data_file.write_text(json.dumps(_sample_direct_latest(), ensure_ascii=False), encoding="utf-8")

        with mock.patch.dict(os.environ, {"FEISHU_APP_ID": "cli_test", "FEISHU_APP_SECRET": "sec_test"}, clear=False):
            with mock.patch.object(self.mod, "_api_json", _make_fake_api(can_edit=False, calls=calls)):
                res = self.mod.run_sync(
                    commit=False,
                    scheduled=False,
                    now=datetime(2026, 12, 13, 9, 0, tzinfo=TZ),
                    data_path=data_file,
                    state_path=self.tmp_path / "state.json",
                )
                self.assertEqual(res["status"], "preview")
                self.assertFalse(res["can_edit"])
                self.assertFalse(any(c[1].endswith("/values_batch_update") for c in calls))

                with self.assertRaisesRegex(self.mod.FeishuRatingSyncError, "可编辑权限"):
                    self.mod.run_sync(
                        commit=True,
                        now=datetime(2026, 12, 13, 9, 0, tzinfo=TZ),
                        data_path=data_file,
                        state_path=self.tmp_path / "state.json",
                    )


if __name__ == "__main__":
    unittest.main()
