const {test} = require('node:test');
const assert = require('node:assert/strict');
const {analyze, compare, aggregate} = require('../business-report-dashboard/daily_report_v2.js');
const row = (date, income, extra={}) => ({date, store:'A', platform:'美团', income, orders:100, impressions:1000, visit_conversion:.1, order_conversion:.3,...extra});
const review = (a,b,c) => analyze([row('2026-10-20',a),row('2026-10-19',b),row('2026-10-13',c)],['A'],'2026-10-20')[0];
test('10% threshold includes positive and negative boundary',()=>{
  assert.equal(review(110,100,100).status,'up');
  assert.equal(review(90,100,100).status,'down');
  assert.equal(review(99,100,100).status,'stable');
});
test('four-week baseline cannot trigger a single-day alert',()=>{
  const r=analyze([row('2026-10-20',100),row('2026-10-19',100),row('2026-10-13',100),row('2026-10-06',10),row('2026-09-29',10),row('2026-09-22',10)],['A'],'2026-10-20')[0];
  assert.equal(r.status,'stable');
});
test('weekday revenue alone determines the group; previous day stays visible',()=>{
  const r=review(100,120,80);
  assert.equal(r.status,'up');
  assert.ok(r.comparisons[0].changes.income < 0);
  assert.equal(review(100,80,120).status,'down');
  assert.equal(review(100,80,100).status,'stable');
  assert.equal(review(100,80,0).status,'unknown');
});
test('a missing calendar day never falls back to an older available day',()=>{
  const all=[row('2026-10-20',100),row('2026-10-18',50),row('2026-10-13',100)];
  const r=analyze(all,['A'],'2026-10-20')[0];
  assert.equal(r.comparisons[0].changes.income,null);
  assert.equal(r.status,'stable');
});
test('same platform is paired within the same store',()=>{
  const c=compare([row('2026-10-20',100),row('2026-10-19',200,{store:'B'}),row('2026-10-19',500,{platform:'饿了么'})],'2026-10-20','2026-10-19','A');
  assert.equal(c.count,0); assert.equal(c.changes.income,null);
});
test('missing platform is not an income collapse',()=>{
  const all=[row('2026-10-20',100),row('2026-10-19',100),row('2026-10-13',100),row('2026-10-19',300,{platform:'饿了么'})];
  const r=analyze(all,['A'],'2026-10-20')[0];
  assert.equal(r.status,'pending'); assert.deepEqual(r.missing,['饿了么']);
  assert.equal(r.comparisons[0].changes.income,0);
  assert.equal(r.comparisons[0].complete,false);
});
test('zero baseline does not produce infinity or a stable label',()=>{
  assert.equal(review(100,0,0).status,'unknown');
  assert.equal(review(100,0,0).comparisons[0].changes.income,null);
});
test('a true current-day zero is a decline',()=>assert.equal(review(0,100,100).status,'down'));
test('missing current record remains unknown rather than zero',()=>{
  const r=analyze([row('2026-10-19',100)],['A'],'2026-10-20')[0];
  assert.equal(r.current.income,null); assert.equal(r.status,'pending');
});
test('conversion change is relative 10%, with a separate one-point difference',()=>{
  const r=analyze([row('2026-10-20',100,{visit_conversion:.09}),row('2026-10-19',100),row('2026-10-13',100)],['A'],'2026-10-20')[0];
  const s=r.signals.find(s=>s.key==='visit_conversion');
  assert.ok(Math.abs(s.change+.1)<1e-10); assert.ok(Math.abs(s.point+.01)<1e-10);
});
test('conversion aggregation uses funnel denominators',()=>{
  const a=aggregate([row('2026-10-20',100,{impressions:100,visit_conversion:.1,order_conversion:.2}),row('2026-10-20',100,{platform:'饿了么',impressions:900,visit_conversion:.2,order_conversion:.5})]);
  assert.equal(a.visit_conversion,.19);
  assert.ok(Math.abs(a.order_conversion-92/190)<1e-10);
});
test('missing conversion fields are not treated as zero',()=>{
  assert.equal(aggregate([row('2026-10-20',100,{order_conversion:null})]).order_conversion,null);
});

test('customer rates keep platforms and rolling periods separate', () => {
  const {customerDetails} = require('../business-report-dashboard/daily_report_v2.js');
  const all = [row('2026-11-21',100,{new_customer_order_conversion:.2,repurchase_rate_30d:.3}), row('2026-11-20',100,{new_customer_order_conversion:.1}), row('2026-11-21',100,{platform:'饿了么',new_customer_order_conversion:.4,repurchase_rate_7d:0})];
  const details = customerDetails(all,'2026-11-21','A');
  assert.equal(details[0].metrics.find(m=>m.key==='new_customer_order_conversion').comparisons[0].change,1);
  assert.equal(details[0].metrics.find(m=>m.key==='repurchase_rate_30d').comparisons[0].previous,null);
  assert.equal(details[0].metrics.some(m=>m.key==='repurchase_rate_7d'),false);
  assert.equal(details[1].metrics.find(m=>m.key==='repurchase_rate_7d').current,0);
  assert.equal(details[1].metrics.find(m=>m.key==='new_customer_order_conversion').comparisons[0].previous,null);
});

test('week uses two complete calendar weeks and revenue, not order direction',()=>{
  const {shift,analyzeWeek}=require('../business-report-dashboard/daily_report_v2.js');
  const date='2026-12-11';
  const data=Array.from({length:14},(_,i)=>row(shift(date,-i),i<7?110:100,{orders:i<7?50:90}));
  const week=rows=>analyzeWeek(rows,['A'],date)[0];
  assert.equal(week(data).status,'up');
  assert.equal(week(data.slice(1)).status,'pending');
  assert.equal(week([...data.slice(1),data[1]]).status,'pending');
  assert.equal(week([...data,row(date,200,{platform:'饿了么'})]).status,'pending');
  assert.equal(week(data.map((r,i)=>i>=7?{...r,income:0}:r)).status,'unknown');
});
test('platform figures retain actual zero and distinguish absent data',()=>{
  const r=review(0,120,80);
  assert.equal(r.split[0].income,0);
  assert.equal(r.split[1].income,null);
});
test('whole store closure requires two explicit zero counts even in platform view',()=>{
 const date='2026-10-20';
 const both=['美团','饿了么'].flatMap(platform=>[row(date,0,{orders:0,platform}),row('2026-10-13',100,{platform})]);
 const single=both.slice(0,2);
 assert.equal(analyze(single,['A'],date)[0].status,'down');
 const result=analyze(single,['A'],date,both)[0];
 assert.equal(result.status,'closed');
 assert.deepEqual(result.signals,[]);
 both[2].orders=null;
 assert.notEqual(analyze(both,['A'],date)[0].status,'closed');
});
