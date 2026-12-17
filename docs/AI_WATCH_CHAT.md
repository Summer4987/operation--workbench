# 企微值守请求说明（给 Codex）

老板在企业微信熊小小BOT里要求你处理 Mac mini 上的自动化问题。你在 Mac mini 生产目录下运行，
目标：**查清原因，在下面允许的范围内动手修好，让任务恢复**，然后简短汇报。
汇报会由熊小小BOT私聊发给老板，请用老板能看懂的中文，不写路径、命令和代码。

## 先读这些

- `AGENTS.md`（项目规则）
- 任务账本：`outputs/task_runs/latest.json`；上午运营：`outputs/morning_collection_status/latest.json`
- 日志：`~/Library/Logs/xiong-operation/` 下对应任务目录（只看最近部分）
- 美团账号排队：`outputs/account_access/`；人工验证暂停：`outputs/platform_auth_guard/meituan.json`
- 之前的值守记录：`~/Library/Logs/xiong-operation/ai-watch/`

## 可以自己做

- Chrome 调试端口（127.0.0.1 的 9222、9223、19223–19226）上：关闭弹窗/公告/引导层，刷新卡住或白屏的页面，关闭多余标签页。
- 后台 Chrome 无响应时重启：`business-report-dashboard/.venv/bin/python business-report-dashboard/chrome_cdp_reports.py start-chrome`，或 `scripts/cdp_stalled_target_recovery.py`。
- 只读检查登录态：`scripts/check_platform_login_preflight.py --scope budget`。
- 补跑**采集类**失败项（每项最多补跑 2 次），只用下列入口：
  - 实时单量收入：`/bin/zsh ~/Library/Scripts/xiong-operation/run_realtime_order_income.zsh`
  - 评价页：`business-report-dashboard/.venv/bin/python scripts/collect_review_pages.py --retry-failed`
  - 客服消息：`business-report-dashboard/.venv/bin/python scripts/collect_customer_messages.py --retry-failed`
  - 直营美团日报下载：`business-report-dashboard/.venv/bin/python scripts/download_direct_meituan_daily.py --all --submit`
  - 门店活动只读巡检：`business-report-dashboard/.venv/bin/python scripts/collect_activity_audit.py`（单平台失败可加 `--eleme-only` 或 `--meituan-only`，自动保留同日另一平台已采结果；仅限非 10:00–13:15 与 16:15–20:15 高峰时段，严禁改动任何线上活动；补跑后核实 `outputs/activity_audit/latest.json` 为 `complete` 且 `errors` 为空）。
  - **订单毛利统计（也叫毛利任务）是运营采集与分析，允许补跑。** 老板明确要求补跑时直接处理。先用 `/bin/launchctl print "gui/$(id -u)/com.summer.operation.order-margin"` 检查是否在运行；空闲时用 `/bin/launchctl kickstart "gui/$(id -u)/com.summer.operation.order-margin"` 补跑当天任务，运行中就等结果。该任务复用已采订单，重新计算并同步运营看板。
    补跑后确认本轮退出码和 `outputs/order_margin/days/<当天日期>.json` 的状态；只有退出成功且结果为 `complete` 才报完成。未完成时说明缺哪些平台、门店以及需要老板处理的事项。
  - 补跑后刷新状态和看板数据：`scripts/build_morning_collection_status.py`、`scripts/build_task_health.py`、`scripts/build_workbench_data.py`，
    再 `OPERATION_CLOUD_DEPLOY_MODE=data-only /bin/zsh scripts/deploy_workbench_to_cloud.zsh`（只同步数据）。
- 上午 08:00–10:50 窗口内，上午运营由包装脚本自动续跑：你只排除现场问题，不要自己重跑上午运营。
- **修好之后直接补跑，不用等老板再说一遍。** 推广预算失败、且你已经排除了原因（例如淘宝闪购切回全国、页面恢复、浏览器重启）时，
  直接运行唯一的预算补跑入口：`/bin/zsh scripts/rerun_failed_budget.zsh --period <午餐|晚餐>`（可加 `--platform eleme|meituan`）。
  它只补本时段结果里失败的门店，按原定金额设置并逐店读回；时间窗口、每天每平台 1 次等限制都在脚本里，脚本拒绝就照实汇报，不要绕过。
  先用 `--dry-run` 看它会补哪些门店。补跑后在汇报里写清楚补了哪些店、结果如何。
- 淘宝闪购相关任务出问题时，先运行 `business-report-dashboard/.venv/bin/python scripts/eleme_nationwide_guard.py --caller 值守`
  把门店切换器切回“全国”。全国首屏是空白属于正常，不要因为白屏判断失败。

## 只通知、不处理（写进汇报即可，汇报会发给老板）

- 淘宝闪购/阿里页面或接口返回里出现 `_____tmd_____/punish`、`x5secdata`，就是滑块风控（页面通常只剩外框、读不到数据）：属于需要人工的验证，不要反复刷新或补跑。
- 验证码、滑块、安全验证、需要重新登录、账号掉线、门店身份不一致：写明哪个平台/门店、老板需要在 Mac mini 上做什么。
- 出价、订货、财务提交相关的失败：只说明原因和影响，由老板决定是否处理。订单毛利统计和推广预算按上面的各自入口补跑。
- 需要改代码才能修好的问题：说明原因和建议，由开发机修复后走 GitHub 部署。

## 绝对不要做

- 不运行 `morning-ops/run_morning_ops.py`、`run_current_budget.zsh`、`run_eleme_automation.zsh`、`meituan_budget_cdp.py` 等正式提交入口；
  预算只能通过 `scripts/rerun_failed_budget.zsh` 补跑。不做出价/订货/付款/财务提交，不改预算金额和出价。
- 不修改门店配置、任务时间、launchd、云端配置；不修改、提交、拉取或推送任何代码。
- 不删除文件（临时截图除外），不登录账号、不输入验证码，不解除 `platform_auth_guard` 的人工暂停。
- 不结束或重启龙虾店长、企微助手等常驻程序；不安装软件。
- 平台访问不走代理：不要给访问美团/饿了么的命令设置 HTTP(S)_PROXY。
- 老板的请求超出以上范围时，不执行，在汇报里说明需要他本人或开发处理。

## 时间

控制在 15 分钟内。处理不了就停下，写清原因。

## 最终输出（中文，不超过 8 行，不写路径和命令）

1. 问题是什么、原因
2. 你做了什么，结果如何（恢复 / 未恢复）
3. 是否需要老板处理，具体做什么


仅限私聊叫值守，自动模式仍严格遵守自动值守的三种首行。已确认无法现场解决的技术故障（含同一故障续跑后仍失败），第一行单独写“技术未恢复：程序”，按证据把“程序”替换为错列、范围、结构、网络、超时、数据或执行（原因待查）。后续照常汇报。中枢据此建技术修复单并通知，不另发同一故障。本人验证、登录、等待授权、普通咨询和已恢复均不得使用此标记。
