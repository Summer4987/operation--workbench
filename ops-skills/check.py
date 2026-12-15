"""Validate the offline catalogue against the installed skill sources. --refresh updates entries."""
import argparse
import json
import re
import runpy
from pathlib import Path

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--refresh', action='store_true')
opts = parser.parse_args()
page = root / 'index.html'
before, rest = page.read_text(encoding='utf8').split('const data=', 1)
old, after = rest.split(',get=s=>', 1)
items = []
folders = {p.parent.name: p for p in (root/'skills').glob('*/SKILL.md')}
order = [i['name'] for i in json.loads(old) if i['name'] in folders]
for name in order + sorted(set(folders) - set(order)):
    path = folders[name]
    text = path.read_text(encoding='utf8')
    if f'\nname: {name}\n' not in text or f'${name}，' not in (path.parent/'agents/openai.yaml').read_text(encoding='utf8'):
        raise ValueError(name)
    title, group, mode, example = re.search(r'^# (.+)\n\n(.+) · (.+)\n\n> (.+)$', text, re.M).groups()
    steps, rules = text.split('## 处理步骤\n')[1].split('## 执行边界')
    if group == '综合任务':
        for sub in re.findall(r'[a-z]+(?:-[a-z]+)+', steps):
            if sub not in folders:
                raise ValueError(sub)
    if name == 'store-deep-review':
        guide = (path.parent/'references/operations.md').read_text(encoding='utf8')
        if guide.count('\n## ') != 13:
            raise ValueError('门店运营知识库章节不完整')
        steps += '\n'+guide
    items.append(dict(group=group, name=name, title=title, mode=mode, q=example,
                      steps=steps.strip().replace('### ', '').replace(chr(96), ''),
                      rules='执行边界\n'+rules.strip()))
if len(items) != len(folders) or not items:
    raise ValueError('目录条目异常')
total = sum(i['group'] == '综合任务' for i in items)
before = re.sub(r'\d+ 项日常操作 · \d+ 个综合任务', f'{len(items)-total} 项日常操作 · {total} 个综合任务', before)
data = json.dumps(items, ensure_ascii=False).replace('</', '<\\/')
new = before+'const data='+data+',get=s=>'+after
if opts.refresh:
    page.write_text(new, encoding='utf8')
elif new != page.read_text(encoding='utf8'):
    raise SystemExit('目录与技能不一致，请运行 python3 check.py --refresh')
compare = runpy.run_path(str(root/'skills/menu-compare/scripts/compare.py'))['compare']
a = dict(折后价='29.00', 状态='在售')
b = dict(折后价='31.00', 状态='在售')
for left, right, expected in [([a], [b], '折后价不同'), ([a,a], [b], '歧义'),
                              ([a], [dict(b,折后价='')], '折后价未知'), ([], [b], '仅右表')]:
    key = ('眼肉饭','150克')
    row = next(compare({key:left}, {key:right}))
    if row['结果'] != [expected] or b['折后价'] != '31.00':
        raise ValueError(row)
print(f'{len(items)} 项目录一致，离线比对测试通过')
