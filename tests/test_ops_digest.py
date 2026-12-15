import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import ops_digest as d
import ops_notify


class Digest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "ops_digest"
        self.now = datetime(2026,12,15,13,15)

    def route(self, text):
        return d.enqueue(self.folder, text, self.now)

    def test_queue(self):
        self.folder.mkdir()
        (self.folder/"enabled").touch()
        with patch.object(ops_notify,"SEND_LOG_DIR",self.root/"ops_notify"), patch.object(
                ops_notify,"send_cleaned",return_value=(True,"ok")) as send:
            self.assertTrue(ops_notify.notify("【实时数据采集成功】"))
            send.assert_not_called()
            self.assertTrue(ops_notify.notify("【登录失效】 /Users/a/secret"))
            self.assertNotIn("secret",send.call_args.args[0])
            self.assertFalse((self.root/"ops_notify").exists())

    def test_cases(self):
        for text in ["【实时数据采集成功】","【推广巡检】午餐需留意\n安贞余额待核实",
                     "【经营调查】3 项调查有了结果","【自动值守｜订单毛利统计】已恢复",
                     "【晚间运营｜推广设置成功】","【龙虾店长｜门店读取/运行故障】等待下一轮",
                     "【上午运营分类报告】\n美团预算提交：成功，失败 0","请到老板工作台核对调查结论和待办"]:
            self.assertFalse(self.route(text),text)
        for text in ["验证码","人工验证","库存不足","订货异常","【晚间运营｜推广设置失败，需处理】",
                     "【技术值守】采集尚未确认恢复。","【自动值守｜订单毛利统计】未完全恢复",
                     "【龙虾店长｜门店读取/运行故障】登录失效","营业额严重异常","新类型未知警报"]:
            self.assertTrue(self.route(text),text)
            self.assertFalse(self.route(text),text)

    def test_combined(self):
        msg = "【推广巡检】午餐需留意\n甲店 余额待核实\n乙店 余额3.12元，计划还需15.00元"
        self.assertNotIn("甲店",self.route(msg))
        self.assertFalse(self.route(msg.replace("3.12","2.50")))
        self.assertTrue(self.route(msg.replace("3.12元，计划还需15.00元","已用尽")))
        self.assertTrue(self.route(msg.replace("午餐","晚餐")))

    def test_concurrent(self):
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(map(bool,pool.map(self.route,["【技术值守】订单毛利未恢复"]*12))),1)
            calls=[]
            def dispatch(_):
                d.run(self.root,self.now,"13:15",lambda text:(calls.append(text) is None,"ok"))
            list(pool.map(dispatch,range(8)))
            self.assertEqual(len(calls),1)

    def test_no_retry_on_unknown_receipt(self):
        def fail(_):
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            d.run(self.root,self.now,"13:15",fail)
        d.run(self.root,self.now,"13:15",fail)
        self.assertIn("待核对",d.run(self.root,self.now,"13:15"))

    def test_totals(self):
        folder = self.root/"realtime_order_income"
        folder.mkdir()
        row=dict(target_stores=["甲"],generated_at="2026-12-15 13:02:00",status="ok",
                 summary=dict(store_count=1,platform_store_count=2,missing_count=0,
                              income_missing_count=0,account_out_count=0,total_orders=51,total_income=800))
        path=folder/"2026-12-15.jsonl"
        path.write_text(json.dumps(row))
        self.assertIn("51单",d.run(self.root,self.now,"13:15"))
        row["summary"]["missing_count"]=1
        path.write_text(json.dumps(row))
        self.assertNotIn("51单",d.run(self.root,self.now,"13:15"))
        for slot in d.SLOTS:
            self.assertIn(d.SLOTS[slot],d.run(self.root,self.now,slot))

    def test_same_store_delta(self):
        folder = self.root/"realtime_order_income"
        folder.mkdir()
        a=dict(target_stores=["甲"],generated_at="2026-12-15 10:55:00",status="ok",
               summary=dict(store_count=1,platform_store_count=2,missing_count=0,
                            income_missing_count=0,account_out_count=0,total_orders=3,total_income=10))
        direct=[dict(store=name,orders=4,income=40) for name in ("金融城","朝阳门","保利中心","银泰城","万象城")]
        b=dict(a, generated_at="2026-12-15 13:02:00",summary=dict(a["summary"],total_orders=8,total_income=80),
               pospal=dict(status="ok",today=dict(date="2026-12-15",stores=direct)))
        (folder/"2026-12-15.jsonl").write_text(json.dumps(a)+"\n"+json.dumps(b))
        text=d.run(self.root,self.now,"13:15")
        self.assertIn("6家店今天共28单",text)
        self.assertNotIn("新增25单",text)
        self.assertNotIn("上周同期",text)

    def test_new_incident(self):
        issue = "【自动值守｜订单毛利统计】\n未恢复"
        self.assertTrue(self.route(issue))
        self.assertFalse(self.route(issue))
        self.assertFalse(self.route(issue.replace("未恢复","已恢复")))
        self.assertTrue(self.route(issue))

    def test_failed_recovery_is_not_a_reset(self):
        issue = "结论：熊小小助手的手机端卡住了，自动重启后仍没恢复。"
        self.assertTrue(self.route(issue))
        self.assertFalse(self.route("结论：熊小小助手的手机端一小时内自动恢复了 3 次仍不正常，需要人看一下。"))
        self.assertFalse(self.route(issue))
        self.assertFalse(self.route("结论：熊小小助手的手机端已恢复收消息。"))
        self.assertTrue(self.route(issue))

    def test_mobile_layout(self):
        promo = ("美团（15店）：花 1757 元 / 计划 1837 元\n"
                 "• 美团·金融城店：推广已暂停\n• 美团·光谷店：推广已暂停")
        text = ops_notify.notify_text.clean(d.run(self.root,self.now,"13:15",preview_promo=promo))
        self.assertIn("新版预览",text)
        self.assertIn("\n\n美团推广累计",text)
        self.assertIn("1,757元，比计划少80元",text)
        self.assertIn("金融城、光谷",text)
        self.assertEqual(text.count("已暂停"),1)
        self.assertFalse(self.folder.exists())
        live=d.render(self.root,"2026-12-15","13:15",[])
        self.assertNotIn("预览",live)

    def test_short_findings(self):
        rows=[dict(group="调查",text=f"2026-12-14 对比上周同日，{name}美团，订单 20 → 21 单，收入变化 {money} 元。")
              for name,money in [("甲","-2.00"),("乙","-85.00"),("丙","-24.00")]]
        text=d.render(self.root,"2026-12-15","22:00",rows)
        self.assertIn("明天先查乙美团",text)
        self.assertNotIn("丙美团",text)
        self.assertIn("待核算",text)

    def test_matching_windows(self):
        folder = self.root/"realtime_order_income"
        folder.mkdir()
        def save(day, start, start_count, end_count, shop="甲"):
            def snapshot(stamp,count):
                return dict(target_stores=[shop],generated_at=day+" "+stamp+":00",status="ok",
                            summary=dict(store_count=1,platform_store_count=2,missing_count=0,
                            income_missing_count=0,account_out_count=0,total_orders=count,total_income=count*10))
            (folder/(day+".jsonl")).write_text("\n".join(json.dumps(s) for s in
                [snapshot(start,start_count),snapshot("11:01",start_count+3),snapshot("13:01",end_count)]))
        save("2026-12-15","10:54",20,40)
        save("2026-12-08","10:31",10,35)
        text=d.run(self.root,self.now,"13:15")
        self.assertIn("11:01–13:01", text)
        self.assertIn("订单少5单，营业额少50元",text)
        save("2026-12-08","10:31",10,35,"乙")
        self.assertNotIn("订单少",d.run(self.root,self.now,"13:15"))

    def test_morning_loss_by_income(self):
        def store(name,delta):
            return dict(store=name,orders=10,diff=-1,parts=[dict(now=dict(income=100),base=dict(income=100+delta))]*2)
        doc=dict(metrics=dict(orders=[20,-2,4],income=[400,-50,4]),count=2,
                 stores=[store("甲",2),store("乙",23)])
        text="".join(d.morning(doc,[],"待核算"))
        self.assertIn("先看乙",text)
        self.assertIn("单均收入",text)

    def test_zero_orders_does_not_imply_store_closure(self):
        def counts(a,b):
            return dict(target_stores=["甲"],summary=dict(total_orders=a+b),stores=[
                dict(store="甲",orders=a+b,platforms={"美团":{"orders":a},"饿了么":{"orders":b}})])
        text=d.focus(counts(0,32),counts(17,33),counts(0,25),counts(11,25))
        self.assertIn("少18单",text)
        self.assertIn("两平台晚餐合计7单",text)
        self.assertIn("美团从17单降到0单",text)
        self.assertNotIn("停业",text)
