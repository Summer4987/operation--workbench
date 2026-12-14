"""Bundle the workbench's existing markup and renderers without any operational data."""
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def template(path, name, fields):
    # Read only literal pieces of the upstream f-string. Never run collectors or import pandas.
    tree = ast.parse((ROOT / path).read_text())
    fn = next(n for n in tree.body if getattr(n, 'name', '') == name)
    node = next(n for n in fn.body if isinstance(n, ast.Return)) if name == 'page' else next(
        n for n in fn.body if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'html')
    expr = node.value
    prefix = ''
    if isinstance(expr, ast.BinOp):
        prefix, expr = expr.left.value, expr.right
    chunks = [prefix]
    for piece in expr.values:
        if isinstance(piece, ast.Constant):
            chunks[-1] += piece.value
        else:
            chunks.extend([fields[ast.unparse(piece.value)], ''])
    return chunks


def build():
    daily = template('business-report-dashboard/process_reports.py', 'write_dashboard', {
        'generated_at':'generated', 'focus_html':'empty', 'diagnosis_html':'empty',
        'html_lib.escape(review_message)':'empty', 'json_script(payload)':'payload'})
    for file in ['daily_report_v2.js', 'customer_conversion_charts.js']:
        script = (ROOT/'business-report-dashboard'/file).read_text()
        daily[-1] = daily[-1].replace('</body>', '<script>'+script+'</script>\n</body>')
    messages = template('scripts/render_customer_messages.py', 'page', {
        "esc(data['target_date'])":'day', "esc(data['generated_at'])":'generated',
        **{k:k for k in ('good','total','messages','followup_count','noreply_count','options','links')},
        "'is-alert' if followup_count else ''":'alert', "'is-warn' if noreply_count else ''":'warn',
        'unavailable':'empty', 'restore_warning':'empty', 'complaint_panel(data, stores, issues)':'complaints',
        "''.join(coverage)":'coverage', "''.join(cards)":'cards'})
    messages = [s.replace('/10</strong>', '/@@coverage@@</strong>').replace('（电脑版未展示正文的系统卡 ', '').replace(' 条）</summary>', '</summary>') for s in messages]
    index = (ROOT/'index.html').read_text()
    shell = index.split('<body>')[1].split('<nav class="subnav-bar"')[0]
    shell = re.sub(r'<div class="nav-primary-wrap">.*?</div>', '', shell, flags=re.S)
    shell += '<nav class="subnav-bar" id="subNavBar" hidden></nav>'
    for key in ['direct-daily','direct-messages','direct-reviews','daily','reviews']:
        section = re.search(r'<section class="center-section[^"]*" id="'+key+r'" hidden>.*?</section>',index,re.S)[0]
        section = re.sub(r'<div class="module-actions">.*?</div>', '', section, flags=re.S)
        section = re.sub(r'data-report-src="[^"]+"', '', section)
        shell += section
    shell += '</section></main>'
    js = (ROOT/'workbench.js').read_text()
    def function(name):
        start = js.index('function '+name+'(')
        return js[start:js.index('\n}',start)+2]
    shared = '\n'.join(function(n) for n in ('text','escapeHtml','rows','renderPageReviews','navLinkLabel','renderSubNavForLink','closeMobileSidebar'))
    shared += '\nconst subNavBar=document.getElementById("subNavBar");\n'
    shared += js[js.index('function bindInteractiveControls()'):js.index('// Home focus tabs')]+'}\nbindInteractiveControls();'
    shared += '\nexport {renderPageReviews,renderSubNavForLink,closeMobileSidebar};'
    return dict(shell=shell,script=shared,css=(ROOT/'workbench.css').read_text(),daily=daily,messages=messages)


if __name__ == '__main__':
    Path(sys.argv[1]).write_text(json.dumps(build(),ensure_ascii=False))
