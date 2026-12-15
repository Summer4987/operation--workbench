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


def answer(root,t,today,review=None):
    text=t['feedback']
    if any(s in text and s!=t['scope'] for s in ix.STORES):
        return None,'这张调查单只核对原门店。追问涉及其他门店，需另行核实。'
    try:
        d=requested_day(text,t)
    except ValueError:
        return None,'无法确定唯一的经营日期，需核对追问中的日期或范围。'
    if d>=today:
        return None,f'{d} 的全天日报还未形成，暂时无法与上周同日比较。'
    if (not DATE.search(text) and not re.search('新客|老客|新老|分析|文字|结论|原因|数据|淘宝|闪购|饿了么|美团|平台|两边|单量|订单|收入|下单|转化|进店|曝光|经营|客单|推广费|毛利|有没有问题|对比|昨日|昨天|前天|次日|第二天',text)
        or re.search('改价|调整预算|充值|发布|退款|下架|上架|差评|客诉|菜品|库存|分时|午餐|晚餐|小时|近一周|上个月|本月|上周汇总|本周|最近|近几天|同比去年|单品|菜单|周报',text)):
        return None,'本次追问超出单日双平台经营对比范围，已保留原问题，需进一步核查。未执行任何平台操作。'
    import diagnosis
    return diagnosis.build(root,ix.read(root,d)[0],t,d,review)
