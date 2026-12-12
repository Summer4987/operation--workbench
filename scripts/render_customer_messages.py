#!/usr/bin/env python3
"""Build the authenticated direct-store conversation archive from local snapshots."""
import html
import json
import shutil
from customer_message_data import ROOT, OUT, WEB, scope_status


def esc(v):
    return html.escape(str(v), quote=True)


def summary(messages):
    customers = [m['content'] for m in messages if m['role'] == 'customer' and not m['content'].startswith('我要咨询以下订单')]
    replies = [m['content'] for m in messages if m['reply_type'] == '门店回复']
    joined = '\n'.join(customers)
    if any(x in joined for x in ['失败', '没收到', '异物', '少了', '漏了', '变质', '不新鲜']):
        status = '需跟进：尚需核实业务处理结果'
    elif replies:
        status = '已有门店回复；实际处理结果以业务凭证或顾客确认为准'
    elif customers:
        status = '未见门店人工回复；请检查 AI 回复及业务处理记录'
    else:
        status = '系统/卡片记录；请结合原文核实是否需要处理'
    return status, customers, replies


def status_meta(status_text):
    if status_text.startswith('需跟进'):
        return 'followup', '需跟进', 0
    if status_text.startswith('未见门店人工回复'):
        return 'noreply', '未见人工回复', 1
    if status_text.startswith('已有门店回复'):
        return 'replied', '已有门店回复', 2
    return 'system', '系统 / 卡片', 3


def complaint_panel(data, stores, issues):
    if issues is None:
        return '<p class="basis">本日 AI 客诉摘要暂不可用，请查看下方会话。</p>'
    rows = []
    for config in stores:
        store = config['store']
        findings, notes = [], []
        for platform in ('美团', '淘宝闪购'):
            key = store + '|' + platform
            scope = data['scopes'].get(key, {})
            if scope.get('status') != 'ready':
                notes.append(platform + '采集不完整')
            if scope.get('skipped_group_chats'):
                notes.append(platform + '有群聊跳过')
            for index, session in enumerate(scope.get('sessions', [])):
                issue = issues.get((key, index))
                if (key, index) in issues and not issue:
                    notes.append(f'{platform}有会话待人工核对')
                if issue:
                    tone = 'plat-mt' if platform == '美团' else 'plat-el'
                    findings.append(f'<button type="button" data-case="{index}" data-shop="{esc(store)}" data-channel="{platform}">'
                                    f'<span class="plat-pill {tone}">{platform}</span>{esc(issue)} ↗</button>')
        description = ''.join(findings) or ('暂无可确认的客诉' if notes else '已采集文字中未见明确客诉')
        notice = f'<small>{esc(" · ".join(notes))}</small>' if notes else ''
        rows.append(f'<div class="complaint-row"><b>{esc(store)}</b><div>{description}{notice}</div></div>')
    return (f'<section class="complaints"><h2>AI 客诉摘要 · {esc(data["target_date"])}</h2>'
            + ''.join(rows) + '<p class="basis">仅分析当日顾客文字，图片、语音和视频不计入。点击问题核对原文。</p></section>')


def page(data, dates, issues=None):
    stores = json.loads((ROOT / 'config/customer_messages.json').read_text())['stores']
    cards = []
    coverage = []
    total = 0
    messages = 0
    unavailable = 0
    followup_count = 0
    noreply_count = 0
    for c in stores:
        for platform in ['美团', '淘宝闪购']:
            s = data.get('scopes', {}).get(c['store'] + '|' + platform)
            if not s:
                s = dict(store=c['store'], platform=platform, status='failed', sessions=[], error='本次未采集')
            s['status'] = scope_status(s)
            status = s['status']
            label = {'ready': '已核验', 'partial': '采集不完整', 'failed': '采集失败'}.get(status, status)
            plat_cls = 'plat-mt' if platform == '美团' else 'plat-el'
            issue = '；'.join([s.get('error', ''), *s.get('errors', [])])
            skipped_note = (
                f'<p class="basis">三方群聊已跳过 {len(s["skipped_group_chats"])} 个（读取、归属或完整性异常）；不影响任务完成，不代表没有群聊消息。</p>'
                if s.get('skipped_group_chats')
                else ''
            )
            session_entries = []
            scope_followups = 0
            for case_index, session in enumerate(s['sessions']):
                selected = [m for m in session['messages'] if m['on_target_date']]
                total += 1
                messages += len(selected)
                unavailable += sum(m.get('unavailable_text', False) for m in selected)
                status_text, customer, replies = summary(selected)
                st_key, st_short, st_rank = status_meta(status_text)
                if st_key == 'followup':
                    followup_count += 1
                    scope_followups += 1
                elif st_key == 'noreply':
                    noreply_count += 1
                bubbles = []
                for m in session['messages']:
                    # Keep original full fetched history separately; display target-day messages plus preceding context in collapsible block.
                    attachments = []
                    if m.get('audio_not_archived'):
                        attachments.append('<p class="basis">语音消息：暂不保存音频文件，如需收听请到门店平台后台查看。</p>')
                    if m.get('video_not_archived'):
                        attachments.append('<p class="basis">视频消息：暂不保存视频文件，如需查看请到门店平台后台查看。</p>')
                    for a in m.get('media', []):
                        if a.get('status') == 'saved':
                            url = esc(a['file'])
                            kind = a.get('kind', 'image')
                            if a.get('source_mode') == 'platform-image-screenshot':
                                attachments.append('<small>图片原文件下载异常；下方保留平台已显示的图片截图。</small>')
                            if kind == 'image':
                                attachments.append(f'<a href="{url}" target="_blank" rel="noopener"><img class="attachment" src="{url}" loading="lazy" alt="{esc(a.get("alt") or "消息图片")}"></a>')
                            elif kind == 'audio':
                                attachments.append(f'<audio controls src="{url}"></audio><a href="{url}" target="_blank">语音原文件（未转写）</a>')
                            else:
                                attachments.append(f'<video controls src="{url}"></video>')
                        else:
                            attachments.append('<p class="warning">附件未成功保存，需复查</p>')
                    if m.get('required_media') and m['required_media'] not in {'audio', 'video'} and not any(a.get('status') == 'saved' and a.get('kind') == m['required_media'] for a in m.get('media', [])):
                        attachments.append('<p class="warning">语音原文件尚未取得，需复查；截图或时长不等于完整消息内容。</p>')
                    bubble = f'<div class="msg {esc(m["role"])}"><small>{esc(m["reply_type"])} {esc(m.get("sender", ""))} · {esc(m["timestamp"] or "时间未识别")}{" · 时间取自分组/上下文" if m.get("time_inferred") else ""}</small><div>{esc(m["content"]).replace(chr(10), "<br>")}</div>{"".join(attachments)}</div>'
                    if m['on_target_date']:
                        bubbles.append(bubble)
                context = [m for m in session['messages'] if not m['on_target_date']]
                prior = ''
                if context:
                    texts = '\n\n'.join(f'{m["timestamp"] or "时间未识别"} {m["reply_type"]}\n{m["content"]}' for m in context)
                    prior = f'<details class="context"><summary>跨日上下文 · {len(context)} 条（不计入当日）</summary><pre>{esc(texts)}</pre></details>'
                title_text = session.get('title') or session['label'].split('\n')[0]
                cust_text = ' / '.join(customer) or '仅有系统/订单等卡片记录'
                reply_text = ' / '.join(replies) or '未见人工回复'
                card_html = (
                    f'<article class="session-card tone-{st_key}" data-case-index="{case_index}" data-status="{st_key}">'
                    f'<div class="card-top"><h3>{esc(title_text)}</h3><span class="st-pill st-{st_key}" title="{esc(status_text)}">{esc(st_short)}</span></div>'
                    f'<p class="status-desc">{esc(status_text)}</p>'
                    f'<div class="qa-list">'
                    f'<div class="qa-row"><span class="qa-tag qa-cust">顾客</span><div class="qa-text">{esc(cust_text)}</div></div>'
                    f'<div class="qa-row"><span class="qa-tag qa-reply">门店</span><div class="qa-text">{esc(reply_text)}</div></div>'
                    f'</div>'
                    f'<details class="thread-details"><summary><span>查看当日完整原文</span><em>{len(selected)} 条</em></summary><div class="chat">{"".join(bubbles)}</div>{prior}</details>'
                    f'<p class="basis">{esc(session.get("history_basis", ""))}</p>'
                    f'</article>'
                )
                session_entries.append((st_rank, card_html))
            session_entries.sort(key=lambda item: item[0])
            body = [item[1] for item in session_entries]
            cov_flag = f'<em class="cov-alert">{scope_followups} 需跟进</em>' if scope_followups else f'<em>{len(s["sessions"])} 段</em>'
            coverage.append(
                f'<button type="button" class="coverage {status} {plat_cls}" data-jump-store="{esc(c["store"])}" data-jump-platform="{platform}">'
                f'<div class="cov-top"><b>{esc(c["store"])}</b><span class="plat-pill {plat_cls}">{platform}</span></div>'
                f'<div class="cov-meta"><span>{label}</span>{cov_flag}</div>'
                f'</button>'
            )
            empty = '本次核验范围内未发现目标日期的消息。' if status == 'ready' else '当前结果不可视为“当天没有消息”。'
            body_html = f'<div class="session-grid">{"".join(body)}</div>' if body else f'<p class="empty-scope">{empty}</p>'
            cards.append(
                f'<section class="scope {plat_cls}" data-store="{esc(c["store"])}" data-platform="{platform}" data-count="{len(body)}">'
                f'<div class="scopehead">'
                f'<div class="scope-title"><h2>{esc(c["store"])}</h2><span class="plat-pill {plat_cls}">{platform}</span><span class="scope-count">{len(body)} 段会话</span></div>'
                f'<span class="badge {status}">{label}</span>'
                f'</div>'
                f'<p class="basis">检查会话 {s.get("scanned_sessions", 0)} 个 · {esc(s.get("list_basis", ""))} · {esc(s.get("collected_at", ""))}</p>'
                f'{f"<p class=warning>{esc(issue)}</p>" if issue.strip("；") else ""}'
                f'{skipped_note}'
                f'{body_html}'
                f'</section>'
            )
    restore_warning = f'<p class="warning">总部范围恢复异常：{esc(data["context_error"])}</p>' if data.get('context_error') else ''
    good = sum(v.get('status') == 'ready' for v in data.get('scopes', {}).values())
    options = ''.join(f'<option>{esc(c["store"])}</option>' for c in stores)
    links = ''.join(f'<a href="{d}.html" class="{"active" if d == data["target_date"] else ""}">{d}</a>' for d in dates[:14])
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>直营门店消息复盘</title><style>
*{box-sizing:border-box}
body{margin:0;background:#f5f7fa;color:#0f172a;font:13.5px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
main{max-width:1420px;margin:0 auto;padding:16px 20px 36px}
h1,h2,h3,p{margin:0}
.page-header{background:#ffffff;border:1px solid #dce3ec;border-top:3px solid #2563eb;border-radius:12px;padding:15px 18px;margin-bottom:12px;box-shadow:0 1px 2px rgba(15,23,42,.04);display:grid;gap:12px}
.header-top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.header-top h1{font-size:17px;font-weight:750;color:#0f172a;letter-spacing:-0.01em}
.subtitle{font-size:12px;color:#64748b;margin-top:2px}
.kpi-strip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.kpi-box{padding:10px 13px;border-radius:9px;background:#f8fafc;border:1px solid #e2e8f0;display:flex;align-items:baseline;justify-content:space-between;gap:8px}
.kpi-box.is-alert{background:#fffafa;border-color:#fecaca;border-left:3.5px solid #dc2626}
.kpi-box.is-warn{background:#fffdf7;border-color:#fde68a;border-left:3.5px solid #d97706}
.kpi-box span{font-size:12px;font-weight:600;color:#64748b}
.kpi-box strong{font-size:21px;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums;letter-spacing:-0.02em}
.kpi-box.is-alert strong{color:#dc2626}
.kpi-box.is-warn strong{color:#b45309}
.info-note{border-top:1px solid #eef2f6;padding-top:9px;font-size:12px;color:#64748b}
.info-note summary{cursor:pointer;font-weight:600;color:#475569;list-style:none;display:flex;align-items:center;gap:6px}
.info-note summary::-webkit-details-marker{display:none}
.info-note p{margin-top:8px;line-height:1.65;color:#475569}
.coveragegrid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;margin-bottom:12px}
.coverage{appearance:none;text-align:left;width:100%;padding:9px 11px;background:#ffffff;border:1px solid #dce3ec;border-radius:9px;cursor:pointer;transition:all 120ms ease;box-shadow:0 1px 2px rgba(15,23,42,.03);font:inherit}
.coverage:hover{border-color:#94a3b8;transform:translateY(-1px)}
.coverage.is-selected{box-shadow:0 0 0 2px #2563eb;border-color:#2563eb}
.coverage.plat-mt{border-left:3px solid #ea580c}
.coverage.plat-el{border-left:3px solid #2563eb}
.coverage.partial,.coverage.failed{border-color:#fde68a;border-left:3.5px solid #d97706;background:#fffbeb}
.cov-top{display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px}
.cov-top b{font-size:12.5px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cov-meta{display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:11.5px;color:#64748b}
.cov-meta em{font-style:normal;font-weight:650;color:#334155}
.cov-meta .cov-alert{color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;padding:0 6px;border-radius:999px;font-size:11px}
.plat-pill{display:inline-flex;align-items:center;gap:4px;padding:1px 7px;border-radius:5px;font-size:11px;font-weight:650;white-space:nowrap}
.plat-pill::before{content:"";width:6px;height:6px;border-radius:999px}
.plat-pill.plat-mt{background:#fff7ed;border:1px solid #fed7aa;color:#c2410c}
.plat-pill.plat-mt::before{background:#f97316}
.plat-pill.plat-el{background:#eff6ff;border:1px solid #bfdbfe;color:#1d4ed8}
.plat-pill.plat-el::before{background:#2563eb}
.toolbar-wrap{position:sticky;top:0;z-index:12;background:#f5f7fa;padding:4px 0 10px}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;padding:9px 12px;background:#ffffff;border:1px solid #dce3ec;border-radius:10px;align-items:center;justify-content:space-between;box-shadow:0 2px 6px rgba(15,23,42,.04)}
.toolbar-group{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.seg-pills{display:inline-flex;gap:3px;padding:3px;border-radius:8px;background:#eef2f6}
.seg-pill{border:0;background:transparent;color:#475569;font:inherit;font-size:12px;font-weight:650;padding:5px 10px;border-radius:6px;cursor:pointer;transition:all 120ms ease}
.seg-pill:hover{color:#0f172a}
.seg-pill.active{background:#ffffff;color:#0f172a;box-shadow:0 1px 2px rgba(15,23,42,.1)}
.seg-pill.tone-followup.active{color:#b91c1c}
select{height:32px;padding:0 10px;border:1px solid #cbd5e1;border-radius:7px;background:#ffffff;color:#0f172a;font:inherit;font-size:12.5px}
.action-btn{height:32px;padding:0 11px;border:1px solid #dce3ec;border-radius:7px;background:#f8fafc;color:#334155;font:inherit;font-size:12px;font-weight:650;cursor:pointer}
.action-btn:hover{background:#eff6ff;border-color:#bfdbfe;color:#1d4ed8}
.archive{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin:0 0 14px;font-size:12px;color:#64748b}
.archive a{display:inline-flex;padding:2px 8px;border-radius:6px;background:#ffffff;border:1px solid #dce3ec;color:#475569;text-decoration:none;font-weight:600;font-variant-numeric:tabular-nums}
.archive a:hover,.archive a.active{border-color:#2563eb;color:#1d4ed8;background:#eff6ff}
.scope{margin:0 0 14px;padding:15px 17px;background:#ffffff;border:1px solid #dce3ec;border-radius:12px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.scope.plat-mt{border-top:3px solid #ea580c}
.scope.plat-el{border-top:3px solid #2563eb}
.scopehead{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding-bottom:9px;border-bottom:1px solid #eef2f6}
.scope-title{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.scopehead h2{font-size:15px;font-weight:750;color:#0f172a}
.scope-count{font-size:12px;font-weight:600;color:#64748b}
.badge{font-size:11px;font-weight:650;padding:2px 8px;border-radius:6px;background:#ecfdf5;border:1px solid #a7f3d0;color:#047857}
.badge.partial,.badge.failed{background:#fffbeb;border-color:#fde68a;color:#b45309}
.basis{font-size:11.5px;color:#94a3b8;margin-top:6px;line-height:1.5}
.warning{color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;padding:8px 11px;border-radius:8px;font-size:12px;margin:8px 0 0}
.empty-scope{margin:10px 0 0;padding:12px;border-radius:8px;background:#f8fafc;color:#64748b;font-size:12.5px}
.session-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:12px}
.session-card{padding:13px 14px;background:#ffffff;border:1px solid #e2e8f0;border-left:3px solid #cbd5e1;border-radius:10px;display:flex;flex-direction:column;gap:8px;min-width:0}
.session-card.tone-followup{border-color:#fecaca;border-left:3.5px solid #dc2626;background:#fffafa}
.session-card.tone-noreply{border-color:#fde68a;border-left:3.5px solid #d97706;background:#fffdf7}
.session-card.tone-replied{border-left-color:#10b981}
.card-top{display:flex;align-items:flex-start;justify-content:space-between;gap:8px}
.card-top h3{font-size:13.5px;font-weight:700;color:#0f172a;line-height:1.35;overflow-wrap:anywhere}
.st-pill{flex-shrink:0;font-size:11px;font-weight:700;padding:2px 7px;border-radius:5px;white-space:nowrap}
.st-followup{background:#dc2626;color:#ffffff}
.st-noreply{background:#fffbeb;border:1px solid #fde68a;color:#b45309}
.st-replied{background:#ecfdf5;border:1px solid #a7f3d0;color:#047857}
.st-system{background:#f1f5f9;border:1px solid #e2e8f0;color:#64748b}
.status-desc{font-size:11.5px;color:#64748b;line-height:1.45}
.qa-list{display:grid;gap:6px;padding:8px 10px;border-radius:8px;background:#f8fafc;border:1px solid #eef2f6}
.qa-row{display:grid;grid-template-columns:36px minmax(0,1fr);gap:8px;align-items:start}
.qa-tag{display:inline-flex;align-items:center;justify-content:center;padding:1px 0;border-radius:4px;font-size:11px;font-weight:700}
.qa-cust{background:#e2e8f0;color:#334155}
.qa-reply{background:#dbeafe;color:#1d4ed8}
.qa-text{font-size:12.5px;line-height:1.5;color:#1e293b;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.thread-details{border-top:1px solid #eef2f6;padding-top:6px;margin-top:auto}
.thread-details > summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;font-size:12px;font-weight:650;color:#2563eb;padding:2px 0}
.thread-details > summary::-webkit-details-marker{display:none}
.thread-details > summary em{font-style:normal;font-size:11.5px;color:#64748b;font-weight:600}
.chat{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;display:flex;flex-direction:column;gap:8px;margin-top:8px;max-height:420px;overflow-y:auto}
.msg{padding:9px 11px;background:#ffffff;border:1px solid #e2e8f0;border-radius:8px;max-width:90%;overflow-wrap:anywhere;font-size:12.5px;line-height:1.55}
.msg.merchant{align-self:flex-end;background:#eff6ff;border-color:#bfdbfe}
.msg.system{align-self:center;background:#f1f5f9;border-color:#e2e8f0;color:#475569;font-size:11.5px}
.msg small{display:block;color:#64748b;font-size:11px;margin-bottom:4px}
.attachment{max-height:220px;max-width:100%;border-radius:6px;margin-top:6px;border:1px solid #e2e8f0}
video,audio{max-width:100%}
.context{margin:8px 0 0}
.context summary{cursor:pointer;font-size:11.5px;color:#64748b;font-weight:600}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 inherit;color:#475569;background:#ffffff;padding:8px 10px;border-radius:6px;border:1px solid #e2e8f0;margin:6px 0 0}
a{color:#2563eb}
footer{font-size:11.5px;color:#94a3b8;margin:20px 0 0;padding-top:12px;border-top:1px solid #dce3ec;line-height:1.6}
.hidden{display:none !important}
@media(max-width:1080px){.session-grid{grid-template-columns:1fr}.coveragegrid{grid-template-columns:repeat(2,minmax(0,1fr))}.kpi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:640px){main{padding:12px}.scope{padding:12px}.msg{max-width:96%}}
.complaints{padding:16px 18px;margin:14px 0;background:white;border:1px solid #dce3ec;border-radius:12px;color:#334155}
.complaints h2{font-size:16px;margin:0 0 8px;color:#0f172a}
.complaint-row{display:grid;grid-template-columns:7em 1fr;gap:8px;border-top:1px solid #edf1f6;padding:9px 0;font-size:13px;line-height:1.6;color:#64748b}
.complaint-row b{color:#1e293b}
.complaint-row button{display:block;text-align:left;background:transparent;padding:1px;border:none;font:inherit;font-weight:600;color:#1e293b;cursor:pointer}
.complaint-row button:hover{color:#1d4ed8}
.complaint-row span{margin-right:8px}
.complaint-row small{display:block;color:#92400e}
@media(max-width:520px){.complaint-row{grid-template-columns:6em 1fr}.complaints{padding:12px}}
</style><main><div class="page-header"><div class="header-top"><div>''' + f'''<h1>直营门店消息复盘</h1><p class="subtitle">消息日期：{esc(data['target_date'])} · 最近采集：{esc(data['generated_at'])} · 需跟进会话已自动置顶</p></div></div><div class="kpi-strip"><div class="kpi-box"><span>核验范围</span><strong>{good}/10</strong></div><div class="kpi-box"><span>当日会话 / 消息</span><strong>{total} <small style="font-size:12px;font-weight:600;color:#64748b">/ {messages}条</small></strong></div><div class="kpi-box {"is-alert" if followup_count else ""}"><span>需跟进核实</span><strong>{followup_count}</strong></div><div class="kpi-box {"is-warn" if noreply_count else ""}"><span>未见人工回复</span><strong>{noreply_count}</strong></div></div><details class="info-note"><summary>▸ 采集口径与注意事项（电脑版未展示正文的系统卡 {unavailable} 条）</summary><p>门店、AI、自动回复、系统及三方群聊记录分别保留；处理是否成功以实际业务记录为准。“已核验”表示当前平台可见范围检查通过；平台已删除、撤回正文或不可访问的历史无法恢复。语音和视频仅保留消息标记，如需收听或查看请到门店平台后台；音视频文件不保存，不影响采集状态。三方群聊为可选项，读取、归属或完整性异常时跳过并记录，不影响任务完成；普通顾客单聊的未解析或附件失败仍标为待复查。淘宝历史起点按滚动复核，美团按平台末尾提示核对。</p></details></div>{restore_warning}{complaint_panel(data, stores, issues)}<div class="coveragegrid">{''.join(coverage)}</div><div class="toolbar-wrap"><div class="toolbar"><div class="toolbar-group"><div class="seg-pills" id="statusFilter"><button type="button" class="seg-pill active" data-st="all">全部会话 ({total})</button><button type="button" class="seg-pill tone-followup" data-st="followup">仅看需跟进 ({followup_count})</button><button type="button" class="seg-pill" data-st="noreply">未见人工回复 ({noreply_count})</button></div><select id="store" aria-label="筛选门店"><option value="">全部门店</option>{options}</select><select id="platform" aria-label="筛选平台"><option value="">全部平台</option><option>美团</option><option>淘宝闪购</option></select></div><div class="toolbar-group"><button type="button" class="action-btn" id="expand">展开当前原文</button><button type="button" class="action-btn" id="collapse">收起原文</button></div></div></div><div class="archive"><span>历史日期：</span>{links}</div>{''.join(cards)}<footer>原始数据及附件由 Mac mini 每日留档，不上传 GitHub；展示范围为目标日，跨日上下文单独折叠。打开平台会话可能更新已读状态；采集不发送回复、不处理退款或开票。规则提示仅辅助复核。</footer><script>
let activeStatus='all';
function filter(){{
  const s=document.querySelector('#store').value,p=document.querySelector('#platform').value;
  document.querySelectorAll('.coverage').forEach(b=>b.classList.toggle('is-selected',s&&p&&b.dataset.jumpStore===s&&b.dataset.jumpPlatform===p));
  document.querySelectorAll('.scope').forEach(sec=>{{
    const scopeMatch=(!s||sec.dataset.store===s)&&(!p||sec.dataset.platform===p);
    let visibleCards=0;
    sec.querySelectorAll('.session-card').forEach(card=>{{
      const ok=activeStatus==='all'||card.dataset.status===activeStatus;
      card.classList.toggle('hidden',!ok);
      if(ok)visibleCards++;
    }});
    const hideScope=!scopeMatch||(activeStatus!=='all'&&visibleCards===0);
    sec.classList.toggle('hidden',hideScope);
  }});
}}
document.querySelector('#store').addEventListener('change',filter);
document.querySelector('#platform').addEventListener('change',filter);
document.querySelectorAll('#statusFilter .seg-pill').forEach(btn=>btn.addEventListener('click',()=>{{
  activeStatus=btn.dataset.st;
  document.querySelectorAll('#statusFilter .seg-pill').forEach(b=>b.classList.toggle('active',b===btn));
  filter();
}}));
document.querySelectorAll('.coverage').forEach(btn=>btn.addEventListener('click',()=>{{
  const st=document.querySelector('#store'),pl=document.querySelector('#platform');
  const same=st.value===btn.dataset.jumpStore&&pl.value===btn.dataset.jumpPlatform;
  st.value=same?'':btn.dataset.jumpStore;
  pl.value=same?'':btn.dataset.jumpPlatform;
  filter();
}}));
document.querySelectorAll('[data-case]').forEach(btn=>btn.onclick=()=>{{
  document.querySelector('#store').value=btn.dataset.shop;
  document.querySelector('#platform').value=btn.dataset.channel;
  document.querySelector('[data-st="all"]').click();
  const card=document.querySelector('.scope:not(.hidden) [data-case-index="'+btn.dataset.case+'"]');
  if(card){{card.querySelector('.thread-details').open=true;card.scrollIntoView({{block:'center'}});}}
}});
document.querySelector('#expand').onclick=()=>document.querySelectorAll('.scope:not(.hidden) .session-card:not(.hidden) > .thread-details').forEach(x=>x.open=true);
document.querySelector('#collapse').onclick=()=>document.querySelectorAll('details.thread-details,details.context').forEach(x=>x.open=false);
</script></main></html>'''


def with_analysis(data, dates, generate=False):
    try:
        from customer_complaints import analysis
        issues = analysis(data, OUT / data['target_date'], generate)
    except Exception as error:
        print('客诉摘要读取失败', type(error).__name__)
        issues = None
    return page(data, dates, issues)


def build(generate=False):
    WEB.mkdir(parents=True, exist_ok=True)
    snapshots = sorted(OUT.glob('????-??-??/snapshot.json'), reverse=True)
    if not snapshots:
        return
    dates = [p.parent.name for p in snapshots]
    latest = json.loads((OUT / 'latest.json').read_text())
    (WEB / 'index.html').write_text(with_analysis(latest, dates, generate), encoding='utf-8')
    for source in snapshots:
        data = json.loads(source.read_text())
        attachments = source.parent / 'attachments'
        if attachments.exists():
            shutil.copytree(attachments, WEB / 'attachments', dirs_exist_ok=True)
        (WEB / f'{data["target_date"]}.html').write_text(with_analysis(data, dates), encoding='utf-8')
    print(f'客服消息网页：{WEB}/index.html')


if __name__ == '__main__':
    build()
