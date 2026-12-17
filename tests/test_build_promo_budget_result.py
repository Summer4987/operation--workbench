from scripts import build_promo_budget_result as result


def test_summary_counts_success_failed_and_missing_stores():
    expected = [
        {"keyword": "总部A", "status": "auto"},
        {"keyword": "直营B", "status": "auto"},
        {"keyword": "总部C", "status": "auto"},
    ]
    payloads = [
        {
            "mode": "commit",
            "results": [
                {"keyword": "总部A", "ok": True},
                {"keyword": "直营B", "ok": False, "failure_type": "auth_block", "error": "登录页"},
            ]
        }
    ]

    summary = result.summarize_platform("meituan", expected, payloads)

    assert summary["status"] == "failed"
    assert summary["success_count"] == 1
    assert summary["failed_count"] == 2
    assert summary["failed_stores"] == ["直营B", "总部C"]


def test_final_message_always_contains_both_platform_counts():
    platforms = {
        "eleme": {"status": "success", "success_count": 15, "total": 15, "failed_count": 0, "failed_stores": []},
        "meituan": {"status": "failed", "success_count": 11, "total": 15, "failed_count": 4, "failed_stores": ["A", "B", "C", "D"]},
    }

    message = result.build_message("晚餐", platforms)

    assert "饿了么：成功；成功 15/15 家" in message
    assert "美团：有失败；成功 11/15 家；失败 4 家（A、B、C、D）" in message


def test_expected_tasks_accepts_eleme_scheduled_and_meituan_auto():
    preview = {
        "eleme_dinner": [{"store": "饿A", "status": "scheduled"}, {"store": "已停", "status": "disabled"}],
        "meituan_dinner": [{"store": "美A", "status": "auto"}],
    }

    assert [item["store"] for item in result.expected_tasks(preview, "eleme", "晚餐")] == ["饿A"]
    assert [item["store"] for item in result.expected_tasks(preview, "meituan", "晚餐")] == ["美A"]


def test_cli_fails_closed_for_partial_or_missing_budget_coverage(tmp_path,monkeypatch,capsys):
    payload={'status':'failed','period':'晚餐','platforms':{'meituan':{'success_count':4,'total':15,'failed_count':11}},'message':'美团成功 4/15 家'}
    monkeypatch.setattr(result,'build_result',lambda period,since:payload)
    monkeypatch.setattr(result.sys,'argv',['result','--period','晚餐','--since-epoch','0','--output',str(tmp_path/'result.json'),'--check-success','--print-message'])
    assert result.main()==1
    assert '4/15' in capsys.readouterr().out
    payload['status']='success'
    assert result.main()==0


def test_eleme_budget_requires_matching_shop_and_amount():
    task = dict(store="A", shopId=123, targetBudget=150)
    click = dict(task, type="budget", ok=True, saved=True)
    def summary(*items):
        return result.summarize_platform("eleme", [task], [{"mode": "commit", "results": list(items)}])
    assert summary(click)["failure_details"][0]["failure_type"] == "budget_unverified"
    wrong = dict(click, postSaveVerification=dict(shopId=123, budget=105))
    assert summary(wrong)["failed_stores"] == ["A"]
    assert summary(dict(click, postSaveVerification=dict(shopId=1234, budget=150)))["failed_count"] == 1
    fixed = dict(click, postSaveVerification=dict(shopId=123, budget=150))
    assert summary(wrong, fixed, dict(click, type="bid-check"))["success_count"] == 1
    assert summary(dict(click, skipped=True, saved=False))["skipped_stores"] == ["A"]


def test_retry_preview_excludes_unknown_and_success(tmp_path):
    import json
    import subprocess
    from datetime import date
    import os
    folder = tmp_path / "outputs/promo_budget_result"
    folder.mkdir(parents=True)
    data = {"generated_at": str(date.today()), "platforms": {"eleme": {
        "failed_stores": ["A", "B"], "success_stores": ["C"], "failure_details": [
            {"store": "A", "failure_type": "budget_mismatch"},
            {"store": "B", "failure_type": "budget_unverified"}]}}}
    (folder / "latest_晚餐.json").write_text(json.dumps(data))
    run = subprocess.run(["zsh", "scripts/rerun_failed_budget.zsh", "--period", "晚餐",
                          "--platform", "eleme", "--dry-run"], check=True, text=True,
                         capture_output=True, env=dict(os.environ, OPERATION_ROOT=str(tmp_path)))
    assert "== 补跑 晚餐 eleme：A ==" in run.stdout
    assert "不自动补跑：B" in run.stdout
