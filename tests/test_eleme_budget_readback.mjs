import assert from 'node:assert/strict';
import fs from 'node:fs';
const source = fs.readFileSync(new URL('../scripts/eleme_dianjin_adapter.mjs', import.meta.url), 'utf8');
const verify = new Function("setTimeout",source.slice(source.indexOf('async function verifyBudget'), source.indexOf('async function runExecutionPreview')) + 'return verifyBudget')(resolve => resolve());
const row = {shopId: 123, targetBudget: 150};
async function read(budget, shopId = 123, fresh = true) {
  let reload = false;
  const cdp = {async send(method, params) {
    if (method === 'Page.reload') { reload = params.ignoreCache; return; }
    return {result:{value: reload && fresh ? 2 : 1}};
  }};
  return verify(cdp, async only => {
    assert.ok(only && reload);
    return {result:{value:{shopId, budget}}};
  }, row, {submitted:true});
}
assert.equal((await read(105)).failure_type, 'budget_mismatch');
assert.equal((await read(150)).saved, true);
assert.equal((await read(null)).ok, false);
assert.equal((await read(150, 1234)).ok, false);
assert.equal((await read(150, 123, false)).ok, false);
