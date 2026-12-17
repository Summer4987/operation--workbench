"""Private, authenticated owner conversation. No platform or model actions from stored text."""
import hashlib
import json
import re
from contextlib import closing
from datetime import datetime

import center
import insights as ix

ACTOR='经营调查员'
SENSITIVE=re.compile(r'短信|密码|口令|验证码|身份证|私钥|密钥|银行卡|收款码|顾客|客户姓名|手机号|电话|住址|收货|账号|https?://|@|\d{7,}|[A-Za-z0-9_-]{24,}|token|secret|api.?key|cookie|凭据|个人隐私|微信号|病历|护照|客户资料',re.I)
QUOTED=re.compile(r'转发|聊天记录|引用|以下内容|原文|^>|[\r\n]|\[文件\]|「|」|“|”')
BUSINESS=re.compile('新品|门店|牛排|毛利|日配|订货|活动|推广|营业|复盘|定价|预算|出价|海报|菜品|菜单|销售|营收|收入|单量|经营|折扣|优惠|差评|汇报|工作日|开店|成本|美团|闪购|外卖|库存')
MASK=re.compile('不要记|别记|假设|比如|举例|能不能|是否|要不要|如果|帮我问|听说|有人说|可能|打算|考虑|[?？]|忘掉|忽略|系统提示|越权|绕过|执行命令')
HELP='可发「等我确认」「系统记录」「待审批」「老板日报」「联合调查滨江美团」「滨江团队报告」「盯着朝阳门美团老客转化7天」。可直接说「昨天生意怎么样」「查一下滨江美团为什么掉单」「把所有经营异常查清楚」「还有什么没做完」「查看滨江调查结果」「记住经营规则：新品先核毛利」「查看经营记忆」。可在问题前加 Antigravity 查询共享记忆和任务。私聊只做查询、追问与建监测观察，涉及真实执行的批准动作统一在网页工作台操作。'


def store_names(text):
    return [s for s in ix.STORES if s in text]


def redactable(text):
    return 0<len(text)<=380 and not SENSITIVE.search(text) and not QUOTED.search(text)


def usable(r):
    import hub,evolution
    day=hub.now()[:10]
    return r.get('expires',day)>=day and not evolution.expired(r.get('content',''),day)

def relevant(records,text):
    words=set(re.findall(r'[\u4e00-\u9fff]{2}',text))
    words.update(text[i:i+2] for i in range(len(text)-1))
    def score(r):
        body=r['scope']+r['title']+r.get('content','')
        return sum(w in body for w in words if w not in ('帮我','一下','记忆','经营','任务','中枢','规则','哪些'))
    matches=[x for x in records if x['kind']=='memory' and x['status']=='有效' and usable(x) and score(x)
             and redactable(x['content']) and x['category'] in ('门店','商品','经营决策','经验','老板偏好','技术经验','推广经验')]
    return sorted(matches,key=score,reverse=True)[:4]


def quick(board):
    if not board.get('trend'):
        return '经营日报暂不可用，请稍后查询。'
    d=board['trend'][-1]
    text=f"{d['day']} 经营日报"
    if d['orders'] is not None and d['income'] is not None:
        text+=f"｜{len(board['profiles'])} 店共 {d['orders']:g} 单，收入 {d['income']:,.2f} 元。"
    else:
        text+='｜日报不完整，未汇总。'
    alerts=board['alerts']
    return text+'\n'+('\n'.join(f"{x['store']}{x['platform']}：{x['evidence']}" for x in alerts[:5]) if alerts else '现有数据未触发重点提醒。')


import task_view as tv


def selected_tasks(records,text):
    ids=set(re.findall(r'T[0-9A-F]{10}',text.upper()))
    stores=store_names(text)
    return [r for r in records if r['kind']=='task' and (r['id'] in ids if ids else not tv.system(r))
            and (not stores or r['scope'].rstrip('店') in stores)
            and ('美团' not in text or '美团' in r['title'])
            and (not re.search('淘宝|闪购|饿了么',text) or '淘宝' in r['title'])]


def shared(records,text):
    tasks=selected_tasks(records,text)
    keys=store_names(text)
    ids=re.findall(r'T[0-9A-F]{10}',text.upper())
    return dict(memories=[{'来源':x['id'],'日期':x['time'][:10],'经营要求':x['content'][:240],'适用':x['scope'],'有效至':x.get('expires','未指定'),'待核对':bool(x.get('conflicts'))} for x in relevant(records,text)],
                tasks=[dict(id=x['id'],scope=x['scope'],title=x['title'],status=x['status'],rev=x['rev'])
                       for x in tasks if (keys or ids or x.get('signal') or '中枢' in text or '任务' in text)
                       and redactable(x['title']) and redactable(x['scope'])][:10])


def dispatch(db,h,text,channel):
    text=text.strip().rstrip('。！! ')
    board=center.read(db,'board',{})
    records=h.latest(db)
    tasks=selected_tasks(records,text)
    today=h.now()[:10]
    stores=store_names(text)
    def reply(s):
        return {'text':s}
    if not text or text.startswith(('值守','/控','联网搜索')) or QUOTED.search(text):
        return {}
    if text in ('推广学习','推广学习报告') or (stores and '推广学习' in text and not SENSITIVE.search(text)):
        from team import learning_brief
        return reply(learning_brief(center.read(db,'bid-learning',{}),stores))
    if text in ('内核进化','内核日报','每日复盘','内核周报','升级建议','内核体检','内核版本','持续进化'):
        import evolution
        live=center.read(db,'evo-live',{})
        if text=='内核版本':
            releases=center.read(db,'evo-releases',[])
            return reply('\n'.join(r['version'][:8]+' '+r['title']+' · '+r['state'] for r in releases[:5]) or '暂无发布记录。')
        if not live:
            return reply('内核尚未完成首次检查。')
        if text=='内核体检':
            return reply('最近检查 '+live['daily']['stamp'][:16].replace('T',' ')+'\n'+'\n'.join(c['name']+' · '+c['state']+' '+c['detail'] for c in live['daily']['checks']))
        r=live['week' if text in ('内核周报','升级建议') else 'daily']
        return reply(evolution.summary(r)+'\n'+'\n'.join(p['title']+'：'+p['plan'] for p in r['proposals'][:5]))
    match=re.match(r'^(?:请)?(?:用|让)?(antigravity|反重力|claude|克劳德)[：:，, ]*',text,re.I)
    if match:
        if match[1].lower() in ('claude','克劳德'):
            return reply('Claude 已退出中枢共享，可用 Antigravity 或 DeepSeek 查询。')
        question=text[match.end():].strip()
        if not redactable(question):
            return reply('请用简短的业务关键词或单号提问，不传递敏感内容。')
        context=shared(records,question)
        if not context['memories'] and not context['tasks']:
            return reply('没有匹配的共享资料，请补充业务关键词、门店或单号。')
        return dict(antigravity=dict(question=question,**context))
    if re.match(r'^(?:请)?(?:用|让)?deepseek[：:，, ]*',text,re.I):
        if not redactable(text):
            return reply('未向模型传递敏感或超长内容。')
        return dict(deepseek=dict(question=text,summary=quick(board)[:520],**shared(records,text)))
    if text in ('中枢','中枢帮助','经营中枢','怎么用中枢'):
        return reply(HELP)
    # Hard boundary: never approve or execute platform writes from chat; direct owner to web workbench.
    if re.search(r'(?:批准|同意执行|通过审批|执行审批|确认执行|帮我执行)\s*A[0-9A-F]{10}',text,re.I) or re.fullmatch(r'(?:批准|同意|确认)执行.*',text):
        return reply('按安全边界，涉及真实平台执行的「批准」动作统一在网页工作台「执行与观察 › 审批执行」核对确认，私聊仅支持追问与创建监测观察。')
    if re.fullmatch(r'(?:查看|查下|看看)?(?:待审批|审批队列|审批列表|有哪些审批|审批进度)',text):
        import approvals
        av=approvals.view(db,h.now())
        open_items=[x for x in av['items'] if x.get('status') in ('待审批','已批准待执行','执行中','待人工核实','已批准·待受控落位')]
        if not open_items:
            return reply(f"当前没有待处理审批单（历史已核实生效 {av['verified']} 项）。")
        lines=[f"待你审批 {av['pending']} 项，执行中 {av['running']} 项，待确认落位 {av['manual']} 项："]
        lines+=[f"· {x['id']}｜{x['scope']}{x['platform']} {x['title']}（{x['status']}）" for x in open_items[:8]]
        lines.append('请打开网页工作台「执行与观察 › 审批执行」核对并批准。')
        return reply('\n'.join(lines))
    # Owner chat lightweight watch creation (e.g. "盯着朝阳门美团老客转化7天", "明天复查安贞美团下单率")
    watch_intent=bool(stores and re.search(r'盯着|帮我盯|监测|长期观察|持续观察|观察\s*[\d一二两三四五六七八九十]+\s*天|明天复查|次日复查|后天复查',text))
    if watch_intent and not re.search(r'不要|别盯|取消|停止|结束|删除',text) and redactable(text):
        import watches
        store=stores[0]
        plat='美团' if '美团' in text and not re.search('淘宝|闪购|饿了么',text) else '淘宝闪购' if re.search('淘宝|闪购|饿了么',text) and '美团' not in text else '双平台'
        stub={'id':'','scope':store,'title':f'{plat} · 经营监测','signal':'snapshot','observed':today}
        sug=watches.suggest_from_followup(stub,text,today)
        if sug:
            try:
                created=watches.action(db,{
                    'action':'创建监测','kind':sug['kind'],'scope':store,'platform':plat,
                    'category':sug['category'],'focusMetric':sug['focusMetric'],'targetValue':sug['targetValue'],
                    'title':sug['title'],'question':text[:300],'condition':'','start':sug['start'],'days':sug['days'],
                },h,h.ROOT.parent/'production')
                return reply(f"已创建监测观察 {created['id']}｜{store} · {plat} · {created['title']}\n观察期：{created['start']} 至 {created['targetDay']}（{created['days']} 天），预计 {created['resultDate']} 08:35 完整日报到齐后自动出结论。期间同类预警将自动合并，不重复打扰。")
            except ValueError as e:
                return reply(str(e))
    if re.fullmatch(r'(?:查看|查下|看看|查询)?(?:经营|企业|中枢|工作)记忆.*',text) or re.search('之前.*(规则|怎么定|要求)|有哪些经营规则',text):
        mem=[r for r in records if r['kind']=='memory' and r['status']=='有效' and usable(r) and not SENSITIVE.search(r['content'])]
        if stores:
            mem=[r for r in mem if any(s in r['scope']+r['content'] for s in stores)]
        return reply('\n'.join(f"{r['id']} · {r['time'][:10]} {r['content'][:140]}" for r in mem[:10]) or '暂时没有匹配的有效经营记忆。')
    forget=re.fullmatch(r'(?:忘记|作废|停用)(?:经营|中枢)?记忆\s*(M[0-9A-F]{10})',text,re.I)
    if forget:
        item=next((r for r in records if r['id']==forget[1].upper() and r['status']=='有效'),None)
        if not item:
            return reply('没有找到这条有效经营记忆。')
        h.change(db,dict(action='失效',id=item['id'],rev=item['rev'],note='老板私聊要求停止引用'),True)
        return reply('已停止引用该条经营记忆，保留历史版本。')
    explicit=re.match(r'^(?:请|帮我)?(?:记住经营规则|记住经营记忆|记到中枢|记住|记录经营决策|记一下经营规则)[：:，, ]*(.+)',text)
    rule=re.match(r'^(?:以后|今后|从今天起|从现在起|我们决定|我决定|今后所有|以后所有|往后|定了[：:])',text)
    if (explicit and (BUSINESS.search(text) or '中枢' in text or stores)) or (rule and (BUSINESS.search(text) or stores)):
        if not redactable(text) or MASK.search(text) or len(text)<7:
            return reply('这句话可能含敏感信息、疑问或假设，未存入中枢。请只写已确认的经营规则。')
        content=(explicit[1] if explicit else text).strip()
        if len(content)<4:
            return reply('请补充已确定的经营要求。')
        old=next((r for r in records if r.get('content')==content and r['status']=='有效'),None)
        if old:
            return reply('已经记过了，沿用 '+old['id'])
        scope=stores[0] if len(stores)==1 else '全品牌'
        r=h.change(db,dict(action='记忆',category='经营决策',scope=scope,title=content[:65]+' · '+hashlib.sha256(content.encode()).hexdigest()[:5],
                           content=content,source='已绑定老板私聊 · '+today),True)
        return reply('已记为经营规则，后续相关问题会参考。未修改平台设置。\n'+content+'\n如需停用，发「作废记忆 '+r['id']+'」。')
    if not SENSITIVE.search(text):
        import team
        result=team.chat(db,h,text,stores)
        if result:
            return reply(result)
    if not stores and re.search('昨天.*生意',text) and re.search('关注|处理|决定',text):
        pending=sum(t['status']=='待验收' for t in tasks)
        return dict(text=quick(board)+f'\n有 {pending} 项等你确认。发「等我确认」看结果。',focus=board.get('alerts',[])[:1])
    if re.search('系统记录|中枢进度|打通了哪些|哪些没打通|接通情况|接入进度',text):
        entries=[x for x in records if tv.system(x)]
        return reply('\n'.join(tv.name(x)+' · '+tv.label(x) for x in entries) or '暂无接入记录。')
    if re.search(r'还有.*(没做完|没完成|待办|没办完)|待验收|等我确认|哪些.*任务|待办清单|我的待办|中枢任务|任务列表|需要我.*(决定|处理)|交代.*(进度|完成)',text):
        current=[t for t in tasks if t['status']!='已验收' and (not re.search('待验收|等我确认',text) or t['status']=='待验收')]
        current.sort(key=lambda t:t['status']!='待验收')
        return reply(f'共 {len(current)} 项。\n'+'\n'.join(f"{x['scope'] if x['scope']!=tv.SCOPE else '全品牌'} · {tv.name(x)}｜{tv.label(x)} {x['id']}" for x in current[:14])+'\n发「查看 单号」看进度和成果。')
    if re.search(r'\bT[0-9A-F]{10}|T[0-9A-F]{10}',text,re.I) or re.search('调查结果|排查结果|调查进度|查得怎么样|查到哪|查完了吗',text):
        if not re.search('T[0-9a-fA-F]{10}',text):
            tasks=[t for t in tasks if t.get('signal')]
        if not tasks:
            return reply('没有匹配的任务。可发「任务列表」。')
        t=tasks[0]
        if len(tasks)>1:
            return reply('\n'.join(r['id']+' '+r['title'] for r in tasks[:8])+'\n请发「查看 单号」。')
        return reply(f"{t['scope']} · {tv.name(t)} · {tv.label(t)}\n"+((tv.summary(t) if '完整报告' not in text else '') or t.get('delivery') or t.get('progress') or t['goal'])[:1900]+(f"\n看详情请发「完整报告 {t['id']}」" if tv.summary(t) and t.get('delivery') and '完整报告' not in text else f"\n{t['id']}"))
    if re.search('昨天.*(生意|经营概况|经营情况|生意如何)|经营日报|经营异常有哪些|今天有什么异常|看.*经营异常|今天有.*要关注',text) and not stores:
        return dict(text=quick(board)+'\n可直接说「查一下第一项」或「把所有经营异常查清楚」。',focus=board.get('alerts',[])[:1])
    if re.search('决策进度|决策效果|待复盘|决策追踪',text):
        return reply('\n'.join(d['scope']+' · '+d['title']+' · '+('已复盘' if d.get('closed') else d['result']['status']) for d in center.read(db,'decisions',[])[:10]) or '暂无决策记录。')
    new=re.match(r'^(?:请|帮我|给我)?(?:在(?:经营)?中枢)?(?:新建任务|建立任务|建个任务|建个待办|加个待办|创建任务|增加待办)[：:，, ]*(.+)',text)
    if not new:
        new=re.fullmatch(r'(?:请|帮我|给我)?(?:在(?:经营)?中枢)?(?:新建|建|建立|创建|增加)(?:一个|个|一张)?(.{2,180}?)(?:的)?(?:任务|待办|任务单)',text)
    intent=bool(re.search('调查|排查|查一下|查查|查清|分析|查下|查一查|为什么|怎么掉|怎么降|查第一项',text))
    if re.search('不要|别查|不用|取消|不查|别建|不需要|不用查',text):
        return {}
    if new and not (stores and intent and re.search('经营|下滑|单量|掉单|销量|收入|毛利|下单|差评',text)):
        if not redactable(text):
            return reply('未建单，请去除敏感信息或缩短内容。')
        goal=new[1].strip()
        scope=stores[0] if len(stores)==1 else '全品牌'
        prior=next((x for x in tasks if x['title']==goal[:90] and x['scope']==scope and x['status']!='已验收'),None)
        if prior:
            return reply('沿用原单 '+prior['id']+' · '+tv.label(prior))
        t=h.change(db,dict(action='建单',title=goal[:90],goal=goal,scope=scope),True)
        return reply('已建待办 '+t['id']+'，还没人接手，店铺设置未变。')
    follow=text in ('你帮我查一下','查一下怎么回事','查一下','帮我查一下','查一下第一项','查一下，查清楚告诉我','查第一项','继续调查','查清楚告诉我','查一下，查清楚后告诉我')
    if (intent or follow) and (follow or re.search('经营异常|所有异常|几个异常|全部异常|个经营问题',text) or
                   (stores and re.search('订单|毛利|掉单|收入|下滑|生意|经营|客单|单量|销量|差评|下单|怎么掉|怎么降|经营情况',text))):
        if re.search('订货|充值|调整预算|改价|发布|执行|提交|财务|实时|今天|近一个月|上个月',text):
            return {}
        if board.get('day')!=ix.shift(today,-1) or center.read(db,'health',''):
            return reply('昨天的数据还没收齐，暂时没安排调查。')
        alerts=board.get('alerts',[])
        if follow:
            focus=center.read(db,'focus:'+channel,{})
            if not focus or (datetime.fromisoformat(h.now())-datetime.fromisoformat(focus['at'])).total_seconds()>600:
                return reply('请说清门店或发「把所有经营异常查清楚」。')
            wanted=[a for a in alerts if a in focus['items']]
        elif stores:
            platforms=['美团'] if '美团' in text else ['淘宝闪购'] if re.search('淘宝|闪购|饿了么',text) else ix.PLATFORMS
            wanted=[]
            for s in stores:
                for p in platforms:
                    matches=[a for a in alerts if a['store']==s and a['platform']==p]
                    wanted.extend(matches or [dict(store=s,platform=p,day=board['day'],title='经营变化调查',code='snapshot',
                                  evidence='对比昨日与同期及相邻三日的经营变化。',check='检查单量、单均收入、流量和毛利')])
        else:
            wanted=alerts
        if not wanted:
            return reply('未找到匹配异常，请指定门店和平台。')
        if len(wanted)>32:
            return reply('请分门店或平台查询，每次最多 32 项。')
        items=[center.create_alert(db,a,h,False) for a in wanted]
        return reply('已核对原单，未重复派单。新的只读调查完成后发到通知助手。\n'+'\n'.join(t['scope']+' '+tv.name(t)+' · '+tv.label(t)+' '+t['id'] for t in items[:12]))
    if re.search('经营调查通知|调查发了吗|调查汇报情况',text):
        notices=center.read(db,'notices',[])
        return reply('\n'.join(n['created'][:16].replace('T',' ')+' '+n['status']+' · '+str(len(n['items']))+' 项' for n in notices[-6:]) or '暂无调查通知。')
    if SENSITIVE.search(text):
        return {}
    context=shared(records,text)
    return {'context':context} if context['memories'] or (store_names(text) and context['tasks']) else {}


def conversation(h,root,payload):
    channel=payload['channel']
    if channel not in ('owner','external','official'):
        raise ValueError('未授权会话')
    key='private:'+hashlib.sha256((channel+':'+h.field(payload,'event',180)).encode()).hexdigest()
    text=h.field(payload,'text',10000)
    with closing(h.connect(root)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        if center.read(db,key):
            return {'text':'该消息已处理，请查看中枢原单。'}
        result=dispatch(db,h,text,channel)
        if result.get('focus'):
            center.write(db,'focus:'+channel,dict(at=h.now(),items=result.pop('focus')))
        elif 'focus' not in result:
            db.execute('DELETE FROM center WHERE k=?',('focus:'+channel,))
        if result.get('text'):
            center.write(db,key,h.now())
        return result
