"""Read-only answers to owner follow-ups. Never treat free text as commands."""
import re
from datetime import date
import insights as ix

DATE=re.compile(r'(?<!\d)(?:(\d{4})[-年/])?(?:(\d{1,2})[-月/])?(\d{1,2})(?:日|号|(?!\d))')


def requested_day(text,t):
    ref=date.fromisoformat(t['feedbackDay'])
    original=date.fromisoformat(t['observed'])
    days=[]
    for m in DATE.finditer(text):
        if not m[2] and not m[0].endswith(('日','号')):
            raise ValueError()
        month=int(m[2] or original.month)
        year=int(m[1] or (ref.year-(month>ref.month) if m[2] else original.year))
        days.append(date(year,month,int(m[3])).isoformat())
    for word,n in [('昨天',1),('昨日',1),('前天',2),('前日',2),('今天',0),('今日',0),('次日',-1),('第二天',-1)]:
        if word in text:
            days.append(ix.shift(t['observed'],1) if n<0 else ix.shift(ref.isoformat(),-n))
    if len(set(days))>1:
        raise ValueError()
    return days[0] if days else t['observed']


def answer(root,t,today):
    text=t['feedback']
    if any(s in text and s!=t['scope'] for s in ix.STORES):
        return None,'这张调查单只核对原门店。追问涉及其他门店，需另行核实。'
    try:
        d=requested_day(text,t)
    except ValueError:
        return None,'无法确定唯一的经营日期，需核对追问中的日期或范围。'
    if d>=today:
        return None,f'{d} 的全天日报还未形成，暂时无法与上周同日比较。'
    if (not DATE.search(text) and not re.search('淘宝|闪购|饿了么|美团|平台|两边|单量|订单|收入|下单|转化|进店|曝光|经营|客单|推广费|毛利|有没有问题|对比|昨日|昨天|前天|次日|第二天',text)
        or re.search('改价|调整预算|充值|发布|退款|下架|上架|差评|客诉|菜品|库存|分时|午餐|晚餐|小时|近一周|上个月|本月|上周汇总|本周|最近|近几天|同比去年|单品|菜单|周报',text)):
        return None,'本次追问超出单日双平台经营对比范围，已保留原问题，需进一步核查。未执行任何平台操作。'
    rows=ix.read(root,d)[0]
    before=ix.shift(d,-7)
    store=t['scope']
    totals=[0,0,0,0]
    lines=[]
    missing=[]
    for platform in ix.PLATFORMS:
        a,b=[rows.get((store,platform,day),{}) for day in (before,d)]
        vals=[a.get('orders'),b.get('orders'),a.get('income'),b.get('income')]
        if None in vals:
            missing.append(platform)
            continue
        totals=[x+y for x,y in zip(totals,vals)]
        lines.append(f"{platform}　订单 {vals[0]:g} → {vals[1]:g}（{vals[1]-vals[0]:+g} 单），收入 {vals[2]:,.2f} → {vals[3]:,.2f} 元。")
        facts=[]
        for key,title,fmt in [('impressions','曝光','g'),('visit_conversion','进店率','.1%'),('order_conversion','下单率','.1%'),('spend','推广费','.2f'),('profit','订单毛利','.2f')]:
            if a.get(key) is not None and b.get(key) is not None:
                facts.append(f'{title} {a[key]:{fmt}} → {b[key]:{fmt}}')
        if min(vals[:2])>0:
            facts.append(f'每单收入 {vals[2]/vals[0]:.2f} → {vals[3]/vals[1]:.2f} 元')
        if facts:
            lines.append('，'.join(facts)+'。')
        if vals[1]<vals[0]:
            if None not in (a.get('order_conversion'),b.get('order_conversion')) and b['order_conversion']<a['order_conversion']:
                lines.append(f"少单的同时下单率下降了 {(a['order_conversion']-b['order_conversion'])*100:.2f} 个百分点，建议先核对缺货、到手价和配送时间。")
            else:
                lines.append('订单下降，建议核对营业时段和进店人数。')
        lines.append('')
    if missing:
        return None,f"{store} {'、'.join(missing)} 缺少 {d} 或 {before} 的订单或收入，无法核对全店变化。\n"+'\n'.join(lines)
    a,b,x,y=totals
    title=f'{store} · {d} 对比 {before}，全店订单 {b-a:+g} 单，收入 {y-x:+,.2f} 元。'
    return title+'\n\n'+'\n'.join(lines)+'以上为双平台日报对比，未显示的指标没有完整可比数据。变化原因需另行核实。',None
