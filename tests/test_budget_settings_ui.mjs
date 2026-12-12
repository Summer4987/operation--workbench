import fs from 'node:fs';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(process.env.LONGXIA_PACKAGE_JSON || new URL('../dianjin-mac/package.json', import.meta.url));
const { JSDOM } = require('jsdom');
const baseline = JSON.parse(fs.readFileSync(new URL('../inventory-board/app/budget_totals_baseline.json', import.meta.url)));
const longxia = JSON.parse(fs.readFileSync(new URL('../inventory-board/app/longxia_defaults.json', import.meta.url)));
const entries = baseline.stores;
for (const row of entries) {
  for (const [platform, days] of Object.entries(row.platforms)) {
    for (const value of Object.values(days)) {
      value.templateId = platform === '美团'
        ? longxia.stores.find(store => store.sourceStore === row.sourceStore)?.templateId || null
        : null;
    }
  }
}

const saved = { budgetSettings: { schema: 1, entries, revision: 'budget-revision' }, longxia };
const index = fs.readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const formMarkup = index.match(/<form\b[^>]*id="budgetEditor"[\s\S]*?<\/form>/)[0];
const dom = new JSDOM(formMarkup, { runScripts: 'outside-only' });
const { window } = dom;
const { document } = window;
const source = fs.readFileSync(new URL('../workbench.js', import.meta.url), 'utf8');
let lastPost;
let fail = true;
window.saved = saved;
window.fetch = async (url, options) => {
  assert.equal(url, '/api/promo-budget-overrides');
  assert.equal(options.method, 'POST');
  lastPost = JSON.parse(options.body);
  return fail
    ? { ok: false, json: async () => ({ detail: '请稍后重试' }) }
    : { ok: true, json: async () => ({ data: lastPost }) };
};
window.eval(`
  const PROMO_BUDGET_OVERRIDES_URL = '/api/promo-budget-overrides';
  const escapeHtml = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
  const biddingMoney = n => '¥' + (n / 100).toFixed(2);
  const longxiaSyncText = () => '等待 Mac mini 接收';
  let overrides = saved;
  function applyBudgetOverrides(payload) { overrides = payload.data; }
  function renderBudget() { renderBudgetEditor({ overrides_refreshed_at: 'now' }, overrides); }
` + source.slice(source.indexOf('const budgetDays ='), source.indexOf('\nfunction renderBudget() {')));

const button = document.querySelector('#budgetSaveButton');
const fields = document.querySelector('#budgetEditorRows');
window.renderBudgetEditor({}, saved);
assert.equal(fields.disabled, true, '实时读取成功前锁定预算编辑');
window.renderBudget();
assert.equal(fields.disabled, false);
assert.equal(button.disabled, true);
assert.equal(document.querySelectorAll('tbody tr').length, 16);
assert.equal(document.querySelectorAll('tbody input').length, 64);
assert.equal(document.querySelectorAll('tbody select').length, 64);
const rowFor = name => [...document.querySelectorAll('tbody tr')].find(row => row.cells[0].textContent === name);
const chaoyang = rowFor('朝阳门店');
const weekday = chaoyang.cells[1].querySelector('input');
const template = chaoyang.cells[1].querySelector('select');
const weekend = chaoyang.cells[4].querySelector('input');
const another = document.querySelector('tbody tr').cells[2].querySelector('input');
const edit = (field, value) => {
  field.value = value;
  field.dispatchEvent(new window.Event('input', { bubbles: true }));
};

assert.equal(weekday.value, '200');
assert.equal(weekend.value, '80');
edit(template, longxia.templates[1].id);
assert.match(chaoyang.cells[1].textContent, /午餐上限 ¥120\.00/);
assert.match(chaoyang.cells[3].querySelector('select').options[0].textContent, /沿用美团模板/);
edit(weekday, '180.5');
assert.equal(weekday.validity.stepMismatch, true);
button.click();
assert.equal(lastPost, undefined, '小数预算应阻止提交');
edit(weekday, '180');
edit(weekend, '90');
edit(another, '120');
assert.equal(document.querySelectorAll('.budget-cell-dirty').length, 3);
assert.equal(button.disabled, false);

button.click();
assert.equal(fields.disabled, true, '保存期间冻结编辑');
await new Promise(resolve => setImmediate(resolve));
assert.equal(fields.disabled, false);
assert.equal(button.disabled, false);
assert.match(document.querySelector('#budgetSaveStatus').textContent, /保存失败/);
assert.equal(weekday.value, '180');
assert.equal(weekend.value, '90');

fail = false;
button.click();
await new Promise(resolve => setImmediate(resolve));
const after = lastPost.budgetSettings.entries.find(row => row.sourceStore === '朝阳门店').platforms;
assert.equal(after['美团'].weekday.dailyBudget, 18000);
assert.equal(after['美团'].weekday.lunchBudget, 10800);
assert.equal(after['饿了么'].weekend.dailyBudget, 9000);
assert.equal(lastPost.budgetSettings.entries[0].platforms['美团'].weekend.dailyBudget, 12000);
assert.equal(lastPost.budgetSettings.revision, 'budget-revision');
assert.equal(saved.budgetSettings.entries.find(row => row.sourceStore === '朝阳门店').platforms['美团'].weekday.dailyBudget, 20000);
assert.equal(document.querySelectorAll('.budget-cell-dirty').length, 0);
assert.equal(button.disabled, true);
assert.match(document.querySelector('#budgetSaveStatus').textContent, /已保存到云端/);
console.log('门店表内批量编辑、分时预览、整元校验、保存失败重试及成功状态通过');

// A stale tab must never restore the previous bid cap or another shop's budget.
const remote = structuredClone(lastPost);
remote.longxia.revision = 'latest';
remote.longxia.templates[0].maxBid = 110;
remote.budgetSettings.revision = 'latest-settings';
remote.budgetSettings.entries[0].platforms['美团'].weekday.dailyBudget = 21000;
const shuang = cfg => cfg.budgetSettings.entries.find(x => x.name === '双井店').platforms;
const calls = [];
window.fetch = async (_, options) => {
  calls.push(options.method || 'GET');
  if (!options.method) return {ok:true, json:async () => structuredClone(remote)};
  if (calls.length === 1) return {ok:false, status:409};
  lastPost = JSON.parse(options.body);
  return {ok:true,json:async () => ({data:lastPost})};
};
for (const col of [1,3]) edit(rowFor('双井店').cells[col].querySelector('input'), '160');
button.click();
await new Promise(resolve => setImmediate(resolve));
assert.deepEqual(calls,['POST','GET','POST']);
assert.equal(lastPost.longxia.templates[0].maxBid,110);
assert.equal(lastPost.longxia.revision,'latest');
assert.equal(lastPost.budgetSettings.entries[0].platforms['美团'].weekday.dailyBudget,21000);
for (const p of ['美团','饿了么']) assert.equal(shuang(lastPost)[p].weekday.dailyBudget,16000);
calls.length = 0;
shuang(remote)['美团'].weekday.dailyBudget = 17000;
const field = rowFor('双井店').cells[1].querySelector('input');
edit(field,'180');
button.click();
await new Promise(resolve => setImmediate(resolve));
assert.deepEqual(calls,['POST','GET']);
assert.equal(field.value,'180');
assert.match(document.querySelector('#budgetSaveStatus').textContent,/双井店.*170.*180/);
assert.equal(button.disabled,false);
console.log('模板版本变更自动合并，同一项冲突保留草稿并阻止覆盖');
