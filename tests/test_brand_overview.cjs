const assert = require("node:assert/strict");
const source = require("node:fs").readFileSync("workbench.js", "utf8");
const section = (a,b) => source.slice(source.indexOf(a), source.indexOf(b,source.indexOf(a)));
const {brandDay, brandReports, brandTotals, brandPromotion, regular, direct} = Function(
  section("function dailyStoreCards(", "function renderOverviewDailyStoreCards(") +
  section("const brandPlatformShops", "function brandCard(") +
  "return {brandDay,brandReports,brandTotals,brandPromotion,regular:brandPlatformShops,direct:brandDirectShops};"
)();
const shops = [...regular,...direct];
const makeReport = names => ({records:Array.from({length:14},(_,i)=>names.flatMap(store=>
  ["美团","饿了么"].map(platform=>({date:brandDay(i+1),store:store+"店",platform,
    income:i<7?10.25:5,orders:i<7?3:2})))).flat()});
const a=makeReport(regular), b=makeReport(direct);
const view=brandReports(a,b);
assert.equal(view.records.length,32);
assert.equal(view.previous.income,225.5);
assert.equal(view.previous.orders,66);
assert.equal(view.changes.length,16);
assert.ok(view.changes.every(s=>s.orders===14 && s.cents===7350));
b.records.push(b.records[0]);
assert.equal(brandReports(a,b).records.length,0);
b.records.pop();
b.records.pop();
assert.equal(brandReports(a,b).changes.length,0);
const samples=direct.map(store=>({store,income:10.25,orders:1}));
assert.deepEqual(brandTotals(samples,direct),{income:51.25,orders:5});
samples[1]=samples[0];
assert.equal(brandTotals(samples,direct),null);
const day=brandDay(), feed={day,available:true,online:true,generatedAt:Date.now(),
  stores:shops.map((name,i)=>({name,day,spend:100,state:i?"ok":"blocked",status:i?"running":"inspection_paused"}))};
const mt={...feed,stores:feed.stores.map(s=>({...s}))};
mt.stores[0].day=brandDay(1);
const result=brandPromotion(mt,feed,day);
assert.equal(result.unique,1);
assert.equal(result.spend,3100);
assert.equal(result.m.count,15);
assert.equal(brandPromotion(mt,{...feed,day:brandDay(1)},day).spend,null);
console.log("Brand coverage, split, rolling windows, duplicate shops and stale spend passed");
assert.equal(result.m.issues.size,0);
feed.stores[0].paused=true;
assert.equal(brandPromotion(mt,feed,day).unique,0);
feed.stores[0].paused=false;
assert.equal(brandPromotion(mt,feed,day,new Set([shops[0]])).unique,0);
