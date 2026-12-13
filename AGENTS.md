## GitHub 同步要求

- 后续所有有效代码、脚本、看板和配置改动，完成验证后都必须提交并推送到 GitHub。
- 后续所有修复完成验证并推送到 GitHub `main` 后，必须主动继续执行可触达环境的拉取、部署或安装更新步骤；不要把“再去 Mac mini 拉取/重新安装”留作用户第二步。若受登录态、权限、网络、远端冲突或生产安全边界限制无法自动完成，最终回复必须明确阻塞原因和用户下一步。
- 以后任何代码、脚本、看板或配置改动，最终回复用户“好了/完成/已上线”之前，必须已经完成生产主机部署并验证线上正式链接可用；不能只以“本地验证通过”或“已推送 GitHub”作为完成标准。
- 如果本地存在他人或其他 Mac 产生的改动，提交前先区分本次改动和既有改动；不要回滚他人改动。
- 如果因为登录、权限、网络或远端冲突导致无法推送，最终回复必须明确说明阻塞原因和需要用户处理的下一步。

## Mac mini 生产主机规则

- 这台 Mac mini 是唯一生产主机，负责真实运行自动化任务、正式定时任务、真实平台操作和生产发布。
- Mac mini 只运行 GitHub `main` 分支上的已验证代码；部署时只允许从 GitHub 拉取，不接受手动拷贝文件作为部署来源。
- MacBook/Codex 可以作为开发机进行开发、修改、预览和模拟；开发完成后必须提交并推送到 GitHub，再由 Mac mini 拉取部署。
- Mac mini 的浏览器登录态、Chrome profile、日志、下载数据、运行结果、运行截图、本地数据库和平台导出文件不上传 GitHub。
- 如果 Mac mini 本地出现未提交改动，先不要拉取或覆盖；必须先判断哪些是本机运行产物、哪些是有效代码、哪些是临时文件或重复文件。
- 所有文件名带 ` 2` 的重复文件默认不要提交；必须确认与原文件完全相同或确认无业务价值后，才能清理。
- 正式 `launchd` 定时任务只在 Mac mini 安装；MacBook 不安装正式定时任务，不执行生产预算、出价、订货或发布动作。
- 高风险动作，包括推广预算设置、出价调整、订货、财务发布和云端发布，必须区分预览/模拟与正式执行；没有明确要求时默认只做预览或健康检查。
- 涉及生产登录态、平台后台页面、Chrome/CDP、实时采集复查或恢复的操作必须在 Mac mini 上执行；MacBook/Codex 不得启动本机平台页面代替生产环境验证。

## 客服消息采集完成规则

- 淘宝闪购实时单量收入采集前必须通过门店切换器选择“熊小小牛排饭pokebear（全国）”，进入数据页后再次核对全国范围；总公司“成都熊小小餐饮管理有限公司”不等同于全国。跳转后范围不符时停止读取，不用部分门店数据覆盖完整结果。

- 三方群聊属于可选采集项。已确认是三方群聊的会话如遇正文读取、门店归属、历史完整性或附件采集失败，记录原因并跳过，不阻塞门店、客服采集或整个上午运营任务完成，也不因该项失败触发整项补跑。
- 成功读取的三方群聊可以保留；跳过不等于“当天没有消息”。普通顾客单聊、登录态、门店身份和会话列表覆盖校验仍按原规则判断，不能一并忽略。

## 订货链接命名约定

- `http://139.155.148.169/order-submit?token=xiongxiaoxiao-order` 正式名称为“熊小小日配订货”；后续用户说“日配订货”时，默认指这个链接。
- `http://139.155.148.169/daily-order/` 正式名称为“熊小小成都门店订货”；后续用户说“门店订货”时，默认指这个链接。
- `http://139.155.148.169/beijing-order/` 正式名称为“熊小小北京门店订货”；后续用户说“北京门店订货”时，默认指这个链接。

## 企微通知与 AI 值守（2026-11-26 起）

- 企微有两个入口，名称固定：
  - **通知助手**：企微群（原名 agent 群），群机器人 webhook。所有自动化通知都发到这里（`config/ops_notify.json` 的 `channel` 为 `webhook`）。
  - **熊小小工作助手**：企微官方智能机器人，用于老板问答和叫值守；日常问答用 DeepSeek。它自带的“运营异常”推送已关闭（`WECOM_OPS_ALERTS_ENABLED=0`），避免与通知助手重复。
- 所有通知统一经 `scripts/ops_notify.py` 发送，发送前由 `scripts/notify_text.py` 去掉文件路径、任务 ID、命令、报错堆栈和英文代码词；新增通知不要绕开它。通用格式为“结论 / 原因 / 下一步 / 时间”，不写日志路径、补跑命令和错误分类。每条发送记录在 `outputs/ops_notify/<日期>.jsonl`。
- 工作助手主动推送只支持 Markdown（会弹通知但不显示内容）和卡片（显示标题但不弹通知），因此通知不走工作助手；`WECOM_NOTIFY_FORMAT` 保持 `markdown`。
- **AI 值守（Codex）运行在 Mac mini**，命令行在 `~/Library/Application Support/xiong-operation/codex-cli/codex`，只通过本机代理 `127.0.0.1:7897`（launchd `com.summer.codex-proxy`，mihomo）访问 OpenAI；它执行的命令剔除代理变量，美团/饿了么保持国内直连。
  - 上午运营失败后、自动续跑前，由 `scripts/morning_ai_watch.zsh` 唤醒，规则见 `docs/MORNING_AI_WATCH.md`；每天最多 3 次。关闭：创建 `config/morning_ai_watch.disabled`。
  - 老板在工作助手发“值守：…”或由 DeepSeek 调用 `request_ai_watch`，后台运行 `scripts/ai_watch_request.zsh`，规则见 `docs/AI_WATCH_CHAT.md`；结果回到工作助手对话。开关 `WECOM_AI_WATCH_ENABLED`。
  - 其它定时任务失败后**自动**唤醒：launchd `com.summer.operation.ai-watch-auto` 每 2 分钟运行 `scripts/ai_watch_auto.py`，从任务账本（刚失败 2–45 分钟内）和 launchd 退出码发现失败，调用 `ai_watch_request.zsh`（`AI_WATCH_MODE=auto`），结果以“【自动值守｜任务名】”发到通知助手。规则见 `docs/AI_WATCH_AUTO.md`；覆盖实时采集、晚间预算（修好后用补跑入口补失败门店）、库存预警、ROI、订单毛利、时段汇总、登录到期检查；上午运营仍归上午值守。验证码/登录类只通知不唤醒；同类问题 30 分钟冷却、每类每天 3 次、全天 8 次，活动时段 07:30–22:30。关闭：创建 `config/ai_watch_auto.disabled`。安装：`scripts/install_ai_watch_auto_launchd.zsh`（首次安装把已有失败记为已处理）。
  - 值守修好问题后**直接补跑**，不再等老板第二次下令：采集类按 `docs/AI_WATCH_CHAT.md` 的入口；推广预算只能用 `scripts/rerun_failed_budget.zsh --period 午餐|晚餐 [--platform eleme|meituan] [--dry-run]`，它只补当时段结果里失败的门店（按原目标值设置并读回，不补按配置跳过的门店），窗口午餐 10:50–12:30、晚餐 16:20–19:30，每平台每时段每天 1 次，正式预算/上午运营运行中拒绝；结束后重新汇总写入账本并通知。
  - 订单毛利统计属于运营采集与分析，值守可按 `docs/AI_WATCH_CHAT.md` 补跑当天任务并确认看板结果；老板明确要求补跑时无需再次确认。
  - 淘宝闪购门店范围：所有淘宝闪购任务开始前先跑 `scripts/eleme_nationwide_guard.py`，把商家版门店切换器切到“熊小小牛排饭pokebear（全国）”；只看切换器显示的范围，全国首屏白屏属正常、不算失败。已接入上午运营（Chrome 就绪后、每次续跑都重跑）、午/晚预算开跑前（`run_current_budget.zsh`）、预算补跑；预算提交前 `run_eleme_automation.zsh` 另有严格校准（单店→全国并核对 16 家），实时采集与客服消息有各自的全国校验。注意晚间预算实际运行 `~/Library/Scripts/xiong-operation/` 下的 `run_current_budget.zsh` 副本，改动后要同步复制（见 `install_macmini_operation_launchd.zsh`）。
  - 三者共用锁 `outputs/ai_watch/lock`，同一时间只有一个 Codex。值守可关弹窗、重启 Chrome、补跑采集类任务、用补跑入口补跑失败的推广预算；不碰出价、订货、财务，不直接运行正式预算入口，不改配置和代码，不登录、不输验证码。
  - 老板的“值守：…”在锁被占用时**排队**（`outputs/ai_watch/queue`，按到达顺序，最多等 1 小时），轮到时发“轮到了，开始处理”；“值守：不用了/算了/取消/没事了”取消最近一件排队中的请求，已开始的不中途停止。熊小小助手以 `AI_WATCH_ACK_STDOUT=1` 调用，脚本的第一句确认只打印到标准输出、由助手作为唯一回复发出，不再出现“已交给值守”+“正在处理另一件事”的矛盾回复。
- 上午运营包装脚本设置 `MEITUAN_ACCOUNT_WAIT_SECONDS=480`：美团同账号排队时等龙虾店长一轮余额巡检结束，而不是 120 秒判失败。龙虾店长照常占用账号做余额巡检，不要为上午运营去限制它。
- 修改 `run_morning_ops.zsh` 的模板在 `scripts/install_macmini_operation_launchd.zsh`；部署时只重新生成该文件，不要为此重装全部 launchd。
- 2026-11-26 清理：10:25 的 `ai-center-guardian` 已退役（检查的是旧目录 `operation-workbench-clean`，报告失真），plist 与脚本归档在 `~/Library/LaunchAgents/retired-20261126/`、`~/Library/Scripts/xiong-operation/archive/retired-20261126/`，不要再用 `install_ai_center_guardian_launchd.zsh` 装回。Mac mini 上 Codex App 6 月建的三个定时自动化（09:00 上午运营、09:30 体检、17:30 晚餐预算）已暂停，它们会与 launchd 重复执行真实预算，不要恢复；定时任务只用 launchd。
- 美团登录约 30 天失效。`com.summer.operation.meituan-login-expiry` 每天 14:30（午晚高峰之间）只读检查各会话 token 到期时间（总部/直营 Chrome 与龙虾店长 16 个门店分区），剩余 ≤10 天时经通知助手提醒老板在 14:30–15:30 主动重新登录；≤5 天或已失效每天提醒。安装：`scripts/install_meituan_login_expiry_launchd.zsh`；结果 `outputs/meituan_login_expiry/latest.json`。
- 美团龙虾店长推广规则（2026-12-12 更新）：出价范围 0.30–1.10 元，开场价 0.50 元，常规按 0.10 元一档调整，花费差距大时单次最多 0.30 元。美团由龙虾店长 0.8.32（GitHub `Summer4987/dianjin-mac`，`core/engine.mjs` 的 `largeStep`、`core/runner.mjs` 的 `fleetOpeningBid`）与云端模板 minBid 30 / maxBid 110 执行；不要再用旧的 0.50/0.60/0.20 参数覆盖。
- 推广时段汇总：`com.summer.operation.promo-period-summary` 每天 13:00（午餐）、20:10（晚餐）运行 `scripts/promo_period_summary.py`，把美团龙虾店长与淘宝闪购各店“已花/计划、快慢、调价次数、现价”及需留意项发到通知助手；只读状态文件，不开平台页面。
- 淘宝闪购点金自动调价在 `Summer4987/dianjin-mac` 仓库（Mac mini 生产检出 `~/Library/Application Support/xiong-eleme-fleet-release`，部署 = 在该目录 `git pull` 后运行 `scripts/install-eleme-fleet.zsh`；**不要**从 `~/Documents/longxia-16-store-preview` 运行：两台 Mac 的“文稿”经 iCloud 同步，MacBook 上未提交的改动会直接出现在那里；`core/eleme-fleet.mjs`、`core/eleme-cdp.mjs`、`scripts/eleme-fleet.mjs`，launchd `com.xiongxiaoxiao.eleme-fleet` 每 5 分钟），不在龙虾店长 App 里，但复用龙虾的 Runner/decide 调价规则。2026-11-30 起：使用淘宝闪购专用 Chrome（9223，独立登录、独立门店切换器），与预算/实时采集的总部 Chrome（9222）分开；读数走点金页面自己的 `queryBranchSolutions` 接口（必须沿用页面生成的 reqId，自拼会被回“系统被限流”），一次读全部门店，出价=门店推广组 bidPrice、花费=TODAY_COST（分）；门店范围不是全国时调用本仓库 `scripts/eleme_nationwide_guard.py` 切回；保存仍走 `scripts/eleme_dianjin_adapter.mjs execute-preview`（`ELEME_CDP_DEBUG_URL` 指向 9223），保存后接口读回确认，并把页面真实保存请求记录到 `~/Library/Application Support/xiong-eleme-fleet/save-requests.jsonl` 供以后改为接口保存。模式文件 `~/Library/Application Support/xiong-eleme-fleet/mode.json`：preview（默认，只算不改）/ pilot（只改 pilotShops）/ live；从 preview 改为 pilot/live 需老板确认。开场价窗口提前到 10:00–10:35、16:30–17:05（页面逐店保存约 1 分钟/家，16 家需要提前），其余调价仍只在推广时段。状态 `outputs/eleme_bid_fleet/latest.json`。
- 淘宝闪购浏览器任务锁：`scripts/eleme_browser_lock.py`（目录 `outputs/eleme_browser_lock/<端口>.lock`，Node 端同格式），同一个 Chrome 同一时间只让一个任务操作；调价与全国前置检查已使用，已持有锁的子任务通过 `ELEME_BROWSER_LOCK_HELD` 放行。

- 美团开场价从 10:05 开始核对，10:30 起正常调价。12 月 14–18 日仅中关村原 200 元日预算、140 元午餐方案试跑午餐累计 20% / 50% / 80% / 90% / 100%，清河对照。美团安装检出为 ~/Library/Application Support/xiong-meituan-fleet-release。时段汇总同一个 launchd 在 10:33、11:10、11:50、12:18 检查预算差异和开场，13:10 汇总分时订单和近期经营结果。独立发布目录 lunch-release 的安装需设置 OPERATION_ROOT 指向生产数据目录。

- 龙虾店长的美团只读分析由 Mac mini 的 lunch-release 运行，设置 OPERATION_ROOT 指向生产数据后用 zsh scripts/install_longxia_advisor.zsh 安装。09:45 复盘昨日，11:35、18:05 看累计消耗，仅建议，不写预算出价。每次优先 Codex，失败转本机已登录的 agy。默认手动执行只预览，--backup-test 单测备用，均不通知。正式结果在 outputs/longxia_advisor。

- 2026-12-12 双平台授权门店启用有边界的 AI 调价。美团五一广场店人工暂停期间跳过，不自动恢复、不作为异常。Mac mini 的 lunch-release 通过 OPERATION_ROOT 指向生产目录，zsh scripts/install_bid_ai.zsh 安装独立策略任务。10:28–12:28、16:58–19:58 每 3 分钟利用本地已有快照按平台和店生成策略，5 分钟失效，不额外访问平台。只在原调价引擎许可的方向和幅度内收窄或暂缓加价，出价 0.30–1.10 元并遵守平台上下限，预算与模板不变。午餐加价最多一角、11:15 前根据新数据和消耗速度选择 3/5/10 分钟加价观察期（3 分钟须有新读数且落后超过 5 分钟），之后间隔至少十分钟，近期速度足以赶上分时计划时暂缓。双模型失败回到带午餐限速的规则。手工运行 bid_ai.py 只生成预览。dianjin-mac 0.8.37 起，10:30–11:15 和 17:00–17:45 美团串行目标与淘宝闪购轮询均为 3 分钟，其余投放时段 5 分钟。各平台单店常规出价提交间隔至少 3 分钟，滚动 15 分钟最多 3 次，失败提交也计数。开场初始化按原独立规则。美团检测到限流或验证按账号暂停。美团调价应用各店自动页面导航与重载共用队列，优先复用有效页面，不能为 AI 提速增加刷新。淘宝闪购真正的请求限制或验证不重试，调价至少暂停 30 分钟。AI 只使用本机采集结果，旧的只读复盘和 AI 值守权限均不变。

- 老板特别确认：淘宝闪购点金业务提示“系统被限流”时，优先按门店范围失效处理。立即在门店选择器重新选择“熊小小牛排饭pokebear（全国）”，即使显示全国也通过 eleme_nationwide_guard.py --force-refresh 单店→全国校准。确认全国和门店清单后仅重读一次，不盲目重复提交，仍失败则停。与 HTTP 429、验证码、登录失效等真实限制分开处理。美团出现验证码则暂停对应账号，等待人工处理。

- 2026-12-13 双平台开场价不再统一五角。Mac mini 的 bid-ai 在 09:48、16:18 逐店计算午晚餐开场价。取近 28 天同餐段已确认记录，优先同类日最近 7 个有效样本并结合昨日；相对上次已确认开场限上下 0.10 元。实盘不足 3 天可参考观察记录中的平台原价和实耗，禁止用模拟目标价；有效样本不足 3 天或双模型失败维持历史价，无开场记录时基准为 0.50 元，始终服从平台和授权范围。预览命令参数 --opening-lunch / --opening-dinner 不参与实盘。美团复查按本店当餐目标，平台更新时间优先于本机采集时间。

- 2026-12-13 老板确认淘宝闪购午晚餐调价以分时消耗达成为目标。开场只参考同餐段出价及消耗进度，盘中只按消耗缺口、速度及出价调整。历史和实时转化、订单、曝光等经营指标均不参与淘宝出价决策，不能据此暂缓加价。保留追平判断、数据更新检查、频率、预算和出价安全限制。美团策略不变。

- 2026-12-13 淘宝闪购午晚餐盘中加价改为三档，取代之前午餐单次一角及晚餐首小时一角限制。通过原有加价条件后，落后至少 10 元且达到累计分时目标的 30% 加 0.30 元，至少 5 元且达到 15% 加 0.20 元，其余加 0.10 元。策略给出 30 分上限，执行端按实时缺口选档。开场、降价、追平保护、冷却、频率、预算、出价上下限及美团规则不变。

- 2026-12-13 淘宝闪购午餐 11:15–12:30 取消固定十分钟加价冷却。以本次分时缺口按上述三档判断，不按限价截断后的实际步长判断。上次加价后同出价、同预算有新增消耗或更新的统计时，严重落后且尚未达到五分钟前目标最短 3 分钟，其他中大缺口 5 分钟，轻微或没有可比新数据仍为 10 分钟。仍每 5 分钟检查，能追平时暂缓，提交至少间隔 3 分钟且滚动 15 分钟最多 3 次。午餐前段、晚餐及美团不变。

- 2026-12-13 老板确认双平台开场和盘中调价只看分时消耗、出价与预算。转化率、订单、曝光等经营数据不参与加价、降价、等待时间和最终决策。美团午餐取消固定 10 分钟观察，常规 5 分钟。实耗不足目标 40% 且落后至少 10 元的门店优先复查，上次加价后同价同预算有更新读数且仍落后超过 5 分钟，最快 3 分钟加一角，能追平则暂缓。原授权范围和提交限频不变。

- 2026-12-13 淘宝闪购午晚餐增加调价效果评估（dianjin-mac 的 core/eleme-pace.mjs）。只比较同店同餐、预算和计划可比、相邻 2–7 分钟的实耗读数。加价后首段速度比上段提升至少 25% 且达到计划速度 80%，或首次达到计划速度 120%，先观察一轮。按最近速度预计 15 分钟内能追平时暂缓追价。累计仍落后时，若同价连续两段各达到计划增量 120%、合计达到 130%，以最近一段与两段平均速度的较低值预测，预计超出未来分时目标至少 1 元且至少 2%，则提前降 0.10 元。预测不跨餐段或停投时间，提前降价后下一轮不反向追价。原有限频、授权、预算、提交前复查与回读确认继续生效。美团不变。
