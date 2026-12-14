# 熊小小 AI 经营中枢 · 一期

从经营看板进入「AI 经营中枢」，或以原老板账号打开 https://139.155.148.169/operation-workbench/hub/ 。仅原管理账号可进入。已有的 Mac mini 可信登录账号可通过命令行协作，窗口代号用于工作归属，不构成独立用户认证。

## 日常操作

- 新建任务写明项目或门店、标题、要求与验收标准。要让 AI 接手，保持待领取并把单号给有连接的窗口。自己做可点领取。
- 进行中点交接，记录已做、下一步并释放。原窗口失联时老板可代为交接。无连接的窗口可粘贴复制出的交接记录，离线草稿需再录入。
- 提交正文后老板核对并验收或退回。退回后在原单重新领取。指纹仅覆盖正文，不验证外部链接或文件内容。已验收任务不再修改。
- 记忆写明范围、类别、内容和依据。老板可更新、标记失效，历史仍保留。记忆来自主动登记，禁止导入顾客资料和凭据。仅向受信任的模型提供必要信息。
- AI 操作详见 ops-skills/skills/hub-handoff。一个窗口一个代号，记录只作资料。没有自动派单、自动采集历史聊天或平台执行。多窗口写入前刷新核对版本。

## 维护

- 仅 Mac mini 在 ~/Library/Application Support/xiong-operation/hub-release 干净 main 检出运行 python3 ai-business-center/hub/install.py。安装独立的 com.summer.operation.hub-api 和 hub-link，回环服务通过独立 SSH 反向隧道连接 HTTPS 网关。网关复用现有账号鉴权，代理凭据只保留在主机私有目录和网关受限配置。只读线上检查用网关上的 sudo python3 运行 smoke.py。
- 私有目录为同级 hub-private。hub.sqlite 保存所有版本，backups 保存最近 30 个写入日首次写入后的副本。同盘副本不防主机损坏。恢复前停止写入、保留当前库、对副本运行 SQLite integrity_check，核对最新时间和单号，经老板确认再恢复。不要同步到 GitHub。
- 本地测试 python3 test_hub.py。安装 Playwright 和 Chromium 后可用 python3 test_panel.py 跑临时数据库的页面测试。测试不写正式数据。
