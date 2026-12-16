import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from prepare_morning_balances import readiness

NOW=1795132800000  # 2026-11-20 08:00 China time


def test_morning_requires_today_balances_but_paused_store_is_reported_not_waited(tmp_path):
    path,config=tmp_path/'fleet.json',tmp_path/'config.json'
    config.write_text(json.dumps({'longxia':{'stores':[{'profileId':'a','name':'正常店'},{'profileId':'b','name':'暂停店'}]}}))
    data={'schema':1,'generatedAt':NOW,'stores':[
        {'id':'a','name':'正常店','day':'2026-11-20','accountBalanceDay':'2026-11-20','accountBalanceAt':NOW,'accountBalance':0},
        {'id':'b','name':'暂停店','paused':True}]}
    def read():
        path.write_text(json.dumps(data));return readiness(path=path,config_path=config,now=NOW)
    result=read();assert result['ready'] and result['confirmed_count']==1 and len(result['paused'])==1
    data['stores'][0]['accountBalanceDay']='2026-11-19'
    assert not read()['ready']
    data['stores'][0]['accountBalanceDay']='2026-11-20';data['generatedAt']=NOW-90001
    assert not read()['ready']


def test_morning_flow_starts_prefetch_early_and_delivers_before_budget():
    text=(Path(__file__).resolve().parents[1]/'morning-ops/run_morning_ops.py').read_text()
    assert text.index('"启动上午余额预读"') < text.index('"总部平台登录态预检",\n                    budget_preflight_args')
    assert text.index('"上午美团余额预读"') < text.index('balance_result = run_step_with_pause')
    assert text.index('"上午推广低余额通知"') < text.index('f"美团{budget_period}预算真实提交"')

    assert text.index('"上午推广低余额通知"') < text.index('"直营双平台客服消息采集"')


def test_legacy_morning_hook_does_not_send_or_record_duplicate_receipt(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch
    import agent_task_notifier as notifier
    state=tmp_path/'state.json';state.write_text(json.dumps({'sent':{'growth.promo_balance.low_balance':'notification_slot|2026-11-19|上午'}}))
    args=SimpleNamespace(runs=str(tmp_path/'runs.json'),state=str(state),log=str(tmp_path/'log.json'),target='weixin',hermes_bin='',seed=False,dry_run=True,no_write=True,include_unconfigured=False,promo_balance_period='上午')
    tasks={'growth.promo_balance.low_balance':{'status':'warning','message':'中关村 0 元','finished_at':'2026-11-20 08:05:00'}}
    with patch.object(notifier,'load_promo_balance_alert_tasks',return_value=tasks),patch.object(notifier,'load_policy_rows',return_value=notifier.DIRECT_TASK_ROWS),patch.object(notifier.time,'strftime',return_value='2026-11-20'):
        payload=notifier.notify(args)
    assert payload['notification_count']==0
    assert payload['sent']['growth.promo_balance.low_balance']=='notification_slot|2026-11-19|上午'


def test_only_morning_waits_for_the_independent_round(monkeypatch):
    import cdp_all_balances as cdp
    from longxia_promo_snapshot import before_morning_round
    from unittest.mock import Mock
    assert before_morning_round(NOW + 119*60000 + 59000)
    assert not before_morning_round(NOW + 120*60000)
    monkeypatch.setattr(cdp, 'collect_eleme', lambda: ([dict(platform='饿了么', store_name='银泰城店', balance=300)], ''))
    reader = Mock(return_value=([], [dict(platform='美团', store_name='清河店', message='过期')]))
    monkeypatch.setattr(cdp, 'read_balance_items', reader)
    monkeypatch.setattr(cdp, 'before_morning_round', lambda: True)
    result, ok = cdp.collect_all_balances(morning=True)
    assert ok and result['delegated_platforms']['美团']['status']=='delegated'
    assert result['collected_platforms']==['饿了么']
    reader.assert_not_called()
    assert not cdp.collect_all_balances()[1]
    monkeypatch.setattr(cdp, 'before_morning_round', lambda: False)
    assert not cdp.collect_all_balances(morning=True)[1]
    assert reader.call_count == 2


def test_automatic_recharge_is_per_binding_and_does_not_mask_stale_peer(tmp_path):
    from longxia_promo_snapshot import read_balance_items
    from bid_funds import AUTO_FUNDED
    from build_promo_balance_status import direct_coverage_rows
    config, path = tmp_path/'config', tmp_path/'snapshot'
    names = ['保利中心店','金融城店','银泰城店','万象城店','朝阳门店']
    stores = [dict(name=n,profileId=n,key=k) for n,k in zip(names,sorted(AUTO_FUNDED))]
    stores.append(dict(name='清河店',profileId='q',key='267168671|32346101|cpc-manual'))
    config.write_text(json.dumps({'longxia':{'stores':stores}}))
    auto = []
    path.write_text(json.dumps(dict(schema=1, generatedAt=NOW, stores=[dict(id='q',day='2026-11-20',
        accountBalance=200,accountBalanceAt=NOW-1200001)])))
    items, issues = read_balance_items(path=path, config_path=config, now=NOW, automatic=auto)
    assert not items and [i['store_name'] for i in issues]==['清河店']
    assert len(auto)==5
    payload=dict(automatic_balance_stores=auto,collected_platforms=['美团','饿了么'],items=[])
    assert {r['platform'] for r in direct_coverage_rows(payload)}=={'饿了么'}
    assert readiness(path=path,config_path=config,now=NOW)['pending']==issues
    stores[0]['key']='267168671|unknown|cpc-manual'
    config.write_text(json.dumps({'longxia':{'stores':stores}}))
    assert len(read_balance_items(path=path,config_path=config,now=NOW)[1])==2


def test_publisher_appends_local_readings_once_without_redating_taobao(monkeypatch):
    from datetime import datetime
    from build_promo_balance_status import complete_morning
    import longxia_promo_snapshot as snapshot
    payload = dict(generated_at='2026-12-16 08:00:00', threshold=200,
                   items=[dict(platform='饿了么', store_name='清河店', balance=350)],
                   delegated_platforms={'美团':dict(source='longxia_snapshot')})
    assert complete_morning(payload, datetime(2026,12,16,9,59)) is payload
    assert complete_morning(payload, datetime(2026,12,17,10)) is payload
    monkeypatch.setattr(snapshot, 'read_balance_items', lambda **kw: ([], [dict(platform='美团',store_name='清河店')]))
    pending = complete_morning(payload, datetime(2026,12,16,10))
    assert pending['balance_collection_issues'] and pending['delegated_platforms']
    row = dict(platform='美团',store_name='清河店', balance=0, collected_at='2026-12-16 10:02:00')
    monkeypatch.setattr(snapshot, 'read_balance_items', lambda **kw: ([row], []))
    result = complete_morning(pending, datetime(2026,12,16,10,3))
    assert result['generated_at']==payload['generated_at']
    assert {r['platform']:r['collected_at'] for r in result['items']}=={'美团':row['collected_at'],'饿了么':payload['generated_at']}
    assert result['summary']['warning_count']==1 and not result['balance_collection_issues']
    assert complete_morning(result, datetime(2026,12,16,11)) is result
