#!/usr/bin/env python3
"""Build the authenticated direct-store conversation archive from local snapshots."""
import html
import json
import shutil
from customer_message_data import ROOT,OUT,WEB,scope_status


def esc(v):return html.escape(str(v),quote=True)


def summary(messages):
    customers=[m['content'] for m in messages if m['role']=='customer' and not m['content'].startswith('我要咨询以下订单')]
    replies=[m['content'] for m in messages if m['reply_type']=='门店回复']
    joined='\n'.join(customers)
    if any(x in joined for x in ['失败','没收到','异物','少了','漏了','变质','不新鲜']):status='需跟进：尚需核实业务处理结果'
    elif replies:status='已有门店回复；实际处理结果以业务凭证或顾客确认为准'
    elif customers:status='未见门店人工回复；请检查 AI 回复及业务处理记录'
    else:status='系统/卡片记录；请结合原文核实是否需要处理'
    return status,customers,replies


def page(data,dates):
    stores=json.loads((ROOT/'config/customer_messages.json').read_text())['stores']
    cards=[];coverage=[];total=0;messages=0;unavailable=0
    for c in stores:
        for platform in ['美团','淘宝闪购']:
            s=data.get('scopes',{}).get(c['store']+'|'+platform)
            if not s:s=dict(store=c['store'],platform=platform,status='failed',sessions=[],error='本次未采集')
            s['status']=scope_status(s)
            status=s['status'];label={'ready':'界面范围已核验','partial':'待复查：采集不完整','failed':'采集失败'}.get(status,status)
            plat_cls='plat-mt' if platform=='美团' else 'plat-el'
            coverage.append(f'<div class="coverage {status} {plat_cls}"><b>{esc(c["store"])}<span class="plat-pill {plat_cls}">{platform}</span></b><span>{label} · {len(s["sessions"])} 段</span></div>')
            previous_note=f'<p class=warning>本次复采不完整，保留上次同日采集内容：{esc(s["previous_capture_at"])}；不代表本次读取成功。</p>' if s.get('previous_capture_at') else ''
            issue='；'.join([s.get('error',''),*s.get('errors',[])])
            skipped_note=f'<p class=basis>三方群聊已跳过 {len(s["skipped_group_chats"])} 个（读取、归属或完整性异常）；不影响任务完成，不代表没有群聊消息。</p>' if s.get('skipped_group_chats') else ''
            body=[]
            for session in s['sessions']:
                selected=[m for m in session['messages'] if m['on_target_date']]
                total+=1;messages+=len(selected);unavailable+=sum(m.get('unavailable_text',False) for m in selected)
                status_text,customer,replies=summary(selected)
                bubbles=[]
                for m in session['messages']:
                    # Keep original full fetched history separately; display target-day messages plus preceding context in collapsible block.
                    attachments=[]
                    if m.get('audio_not_archived'):attachments.append('<p class=basis>语音消息：暂不保存音频文件，如需收听请到门店平台后台查看。</p>')
                    if m.get('video_not_archived'):attachments.append('<p class=basis>视频消息：暂不保存视频文件，如需查看请到门店平台后台查看。</p>')
                    for a in m.get('media',[]):
                        if a.get('status')=='saved':
                            url=esc(a['file']);kind=a.get('kind','image')
                            if a.get('source_mode')=='platform-image-screenshot':attachments.append('<small>图片原文件下载异常；下方保留平台已显示的图片截图。</small>')
                            if kind=='image':attachments.append(f'<a href="{url}" target="_blank" rel="noopener"><img class="attachment" src="{url}" loading="lazy" alt="{esc(a.get("alt") or "消息图片")}"></a>')
                            elif kind=='audio':attachments.append(f'<audio controls src="{url}"></audio><a href="{url}" target="_blank">语音原文件（未转写）</a>')
                            else:attachments.append(f'<video controls src="{url}"></video>')
                        else:attachments.append('<p class="warning">附件未成功保存，需复查</p>')
                    if m.get('required_media') and m['required_media'] not in {'audio','video'} and not any(a.get('status')=='saved' and a.get('kind')==m['required_media'] for a in m.get('media',[])):
                        attachments.append('<p class=warning>语音原文件尚未取得，需复查；截图或时长不等于完整消息内容。</p>')
                    bubble=f'<div class="msg {esc(m["role"])}"><small>{esc(m["reply_type"])} {esc(m.get("sender", ""))} · {esc(m["timestamp"] or "时间未识别")}{" · 时间取自分组/上下文" if m.get("time_inferred") else ""}</small><div>{esc(m["content"]).replace(chr(10),"<br>")}</div>{"".join(attachments)}</div>'
                    if m['on_target_date']:bubbles.append(bubble)
                context=[m for m in session['messages'] if not m['on_target_date']]
                prior=''
                if context:
                    texts='\n\n'.join(f'{m["timestamp"] or "时间未识别"} {m["reply_type"]}\n{m["content"]}' for m in context)
                    prior=f'<details class="context"><summary>跨日上下文 · {len(context)} 条（不计入当日）</summary><pre>{esc(texts)}</pre></details>'
                body.append(f'<article><h3>{esc(session.get("title") or session["label"].split(chr(10))[0])}</h3><p class="status">{esc(status_text)}</p><p><b>顾客：</b>{esc(" / ".join(customer) or "仅有系统/订单等卡片记录")}<br><b>门店：</b>{esc(" / ".join(replies) or "未见人工回复")}</p><details><summary>查看当日完整原文 · {len(selected)} 条</summary><div class="chat">{"".join(bubbles)}</div>{prior}</details><p class="basis">{esc(session.get("history_basis", ""))}</p></article>')
            empty='本次核验范围内未发现目标日期的消息。' if status=='ready' else '当前结果不可视为“当天没有消息”。'
            cards.append(f'<section class="scope {plat_cls}" data-store="{esc(c["store"])}" data-platform="{platform}"><div class="scopehead"><h2>{esc(c["store"])} <span class="plat-pill {plat_cls}">{platform}</span></h2><span class="badge {status}">{label}</span></div><p class="basis">检查会话 {s.get("scanned_sessions",0)} 个 · {esc(s.get("list_basis", ""))} · {esc(s.get("collected_at", ""))}</p>{f"<p class=warning>{esc(issue)}</p>" if issue.strip("；") else ""}{skipped_note}{"".join(body) or f"<p>{empty}</p>"}</section>')
    restore_warning=f'<p class=warning>总部范围恢复异常：{esc(data["context_error"])}</p>' if data.get('context_error') else ''
    good=sum(v.get('status')=='ready' for v in data.get('scopes',{}).values())
    options=''.join(f'<option>{esc(c["store"])}</option>' for c in stores)
    links=' '.join(f'<a href="{d}.html">{d}</a>' for d in dates)
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>直营门店消息复盘</title><style>
*{box-sizing:border-box}
body{margin:0;background:#f5f7fa;color:#0f172a;font:14px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
main{max-width:1360px;margin:0 auto;padding:20px 24px 36px}
.page-header{background:#ffffff;border:1px solid #dce3ec;border-top:3px solid #2563eb;border-radius:12px;padding:18px 22px;margin-bottom:14px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
h1{font-size:20px;font-weight:750;margin:0 0 6px;color:#0f172a;letter-spacing:-0.01em}
h2{font-size:16.5px;font-weight:750;color:#0f172a}
h3{font-size:15px;font-weight:700;margin:0;color:#0f172a}
.subtitle,.basis{color:#64748b;margin:0}
.subtitle{font-size:12.5px;line-height:1.6}
.basis{font-size:12px;margin-top:6px}
.banner{background:#f8fafc;border:1px solid #dce3ec;border-left:3.5px solid #2563eb;border-radius:10px;padding:13px 16px;color:#334155;font-size:12.5px;line-height:1.7;margin:0 0 14px}
.coveragegrid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin-bottom:14px}
.coverage{padding:11px 13px;background:#ffffff;border:1px solid #dce3ec;border-radius:10px;font-size:12px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.coverage.plat-mt{border-left:3px solid #ea580c}
.coverage.plat-el{border-left:3px solid #2563eb}
.coverage b{display:flex;align-items:center;justify-content:space-between;gap:6px;color:#0f172a;font-size:13px;margin-bottom:4px}
.coverage span{display:block;color:#64748b;font-size:11.5px}
.coverage.partial,.coverage.failed{border-color:#fde68a;border-left:3.5px solid #d97706;background:#fffbeb}
.plat-pill{display:inline-flex;align-items:center;gap:4px;padding:1px 7px;border-radius:5px;font-size:11px;font-weight:650;white-space:nowrap}
.plat-pill::before{content:"";width:6px;height:6px;border-radius:999px}
.plat-pill.plat-mt{background:#fff7ed;border:1px solid #fed7aa;color:#c2410c}
.plat-pill.plat-mt::before{background:#f97316}
.plat-pill.plat-el{background:#eff6ff;border:1px solid #bfdbfe;color:#1d4ed8}
.plat-pill.plat-el::before{background:#2563eb}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 14px;padding:10px 14px;background:#ffffff;border:1px solid #dce3ec;border-radius:10px;align-items:center;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.toolbar label{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;font-weight:600;color:#475569}
select{height:34px;padding:0 11px;border:1px solid #cbd5e1;border-radius:8px;background:#ffffff;color:#0f172a;font:inherit;font-size:13px}
.toolbar button{height:34px;padding:0 13px;border:1px solid #dce3ec;border-radius:8px;background:#f8fafc;color:#334155;font:inherit;font-size:12.5px;font-weight:650;cursor:pointer;transition:all 120ms ease}
.toolbar button:hover{background:#eff6ff;border-color:#bfdbfe;color:#1d4ed8}
.archive{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:0 0 16px;font-size:12.5px;color:#64748b}
.archive a{display:inline-flex;padding:3px 9px;border-radius:6px;background:#ffffff;border:1px solid #dce3ec;color:#334155;text-decoration:none;font-weight:600;font-variant-numeric:tabular-nums}
.archive a:hover{border-color:#2563eb;color:#2563eb;background:#eff6ff}
.scope{margin:0 0 18px;padding:18px 20px;background:#ffffff;border:1px solid #dce3ec;border-radius:12px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.scope.plat-mt{border-top:3px solid #ea580c}
.scope.plat-el{border-top:3px solid #2563eb}
.scopehead{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-bottom:10px;border-bottom:1px solid #eef2f6}
.scopehead h2{margin:0;display:inline-flex;align-items:center;gap:8px}
.badge{font-size:11.5px;font-weight:650;padding:3px 9px;border-radius:6px;background:#ecfdf5;border:1px solid #a7f3d0;color:#047857}
.badge.partial,.badge.failed{background:#fffbeb;border-color:#fde68a;color:#b45309}
article{padding:16px 18px;margin-top:12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px}
.status{display:inline-block;margin:8px 0 6px;padding:2px 9px;border-radius:6px;background:#fffbeb;border:1px solid #fde68a;color:#b45309;font-size:12px;font-weight:650}
.warning{color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;padding:9px 12px;border-radius:8px;font-size:12.5px;margin:10px 0 0}
summary{cursor:pointer;color:#2563eb;font-weight:650;font-size:13px;padding:8px 0}
.chat{background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;padding:14px;display:flex;flex-direction:column;gap:10px;margin-top:6px}
.msg{padding:11px 14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;max-width:86%;overflow-wrap:anywhere;font-size:13.5px}
.msg.merchant{align-self:flex-end;background:#eff6ff;border-color:#bfdbfe}
.msg.system{align-self:center;background:#f1f5f9;border-color:#e2e8f0;color:#475569;font-size:12.5px}
small{display:block;color:#64748b;font-size:11.5px;margin-bottom:5px}
.attachment{max-height:260px;max-width:100%;border-radius:8px;margin-top:6px;border:1px solid #e2e8f0}
video,audio{max-width:100%}
.context{margin:10px 0}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12.5px/1.65 inherit;color:#475569;background:#f8fafc;padding:10px 12px;border-radius:8px;border:1px solid #e2e8f0}
a{color:#2563eb}
footer{font-size:12px;color:#64748b;margin:24px 0 0;padding-top:14px;border-top:1px solid #dce3ec}
.hidden{display:none}
@media(max-width:960px){.coveragegrid{grid-template-columns:repeat(2,minmax(0,1fr))}main{padding:14px}.scope{padding:14px}article{padding:14px}.msg{max-width:96%}}
</style><main><div class="page-header">''' + f'''<h1>直营门店消息复盘</h1><p class="subtitle">消息日期：{esc(data['target_date'])} · 最近采集：{esc(data['generated_at'])} · 门店、AI、自动回复、系统及三方群聊记录分别保留；处理是否成功以实际业务记录为准。</p></div><div class="banner">5 家门店 × 2 个平台，界面范围核验通过 {good}/10；当日 {total} 段会话、{messages} 条消息（含系统及卡片）。<br>“核验通过”表示当前平台可见范围检查通过；平台已删除、撤回正文或不可访问的历史无法恢复。电脑版未展示正文的系统提示卡 {unavailable} 条，已保留时间和类型标记。语音和视频仅保留消息标记，如需收听或查看请到门店平台后台；音视频文件不保存，不影响采集状态。三方群聊为可选项，读取、归属或完整性异常时跳过并记录，不影响任务完成；普通顾客单聊的未解析或附件失败仍标为待复查。淘宝历史起点按滚动复核，美团按平台末尾提示核对。</div>{restore_warning}<div class="coveragegrid">{''.join(coverage)}</div><div class="toolbar"><label>门店 <select id="store"><option value="">全部门店</option>{options}</select></label><label>平台 <select id="platform"><option value="">全部平台</option><option>美团</option><option>淘宝闪购</option></select></label><button id="expand">展开当前原文</button><button id="collapse">收起原文</button></div><p class="archive">历史日期：{links}</p>{''.join(cards)}<footer>原始数据及附件由 Mac mini 每日留档，不上传 GitHub；展示范围为目标日，跨日上下文单独折叠。打开平台会话可能更新已读状态；采集不发送回复、不处理退款或开票。<br>本页面支持按门店、平台筛选。规则提示仅辅助复核。</footer><script>
function filter(){{const s=document.querySelector('#store').value,p=document.querySelector('#platform').value;document.querySelectorAll('.scope').forEach(x=>x.classList.toggle('hidden',(s&&x.dataset.store!==s)||(p&&x.dataset.platform!==p)));}}
document.querySelector('#store').addEventListener('change',filter);document.querySelector('#platform').addEventListener('change',filter);document.querySelector('#expand').onclick=()=>document.querySelectorAll('.scope:not(.hidden) article>details').forEach(x=>x.open=true);document.querySelector('#collapse').onclick=()=>document.querySelectorAll('details').forEach(x=>x.open=false);
</script></main></html>'''


def build():
    WEB.mkdir(parents=True,exist_ok=True)
    snapshots=sorted(OUT.glob('????-??-??/snapshot.json'),reverse=True)
    if not snapshots:
        return
    dates=[p.parent.name for p in snapshots]
    for source in snapshots:
        data=json.loads(source.read_text())
        attachments=source.parent/'attachments'
        if attachments.exists():shutil.copytree(attachments,WEB/'attachments',dirs_exist_ok=True)
        (WEB/f'{data["target_date"]}.html').write_text(page(data,dates),encoding='utf-8')
    latest=json.loads((OUT/'latest.json').read_text())
    (WEB/'index.html').write_text(page(latest,dates),encoding='utf-8')
    print(f'客服消息网页：{WEB}/index.html')

if __name__=='__main__':build()
