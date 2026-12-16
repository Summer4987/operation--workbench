import test from 'node:test';
import assert from 'node:assert/strict';
import {hubAnswer} from './hub.mjs';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
test('私聊中枢拒绝群聊，不向模型授权工具，遵守共享开关',async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hub-'));
 try{
  const py=path.join(dir,'stub.py');
  fs.writeFileSync(py,'import sys,json\nb=json.load(sys.stdin)\nprint(json.dumps(dict(deepseek=dict(question=b["text"]))))');
  const call=async(messages,config,tools)=>{assert.deepEqual(tools,[]);return {content:'测试分析'};};
  const conf={WECOM_MEMORY_MODEL_CONSENT:'1'};
  assert.deepEqual(await hubAnswer({channel:'group'},conf,call,py),{});
  const b={channel:'owner',event:'local',text:'DeepSeek 看看经营任务'};
  assert.match((await hubAnswer(b,conf,call,py)).text,/测试分析/);
  assert.match((await hubAnswer(b,{},call,py)).text,/未启用/);
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
});
test('Antigravity 私聊仅在授权后读取匹配背景',async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hub-agy-'));
 try{
  const py=path.join(dir,'stub.py');
  fs.writeFileSync(py,'print(\'{"antigravity":{"tasks":[{"rev":3}]}}\')');
  fs.writeFileSync(path.join(dir,'agy_chat.py'),'import sys,json\nprint(json.load(sys.stdin)["tasks"][0]["rev"])');
  const b={channel:'owner',event:'local',text:'Antigravity 查任务'};
  assert.match((await hubAnswer(b,{},null,py)).text,/未启用/);
  assert.equal((await hubAnswer(b,{WECOM_MEMORY_MODEL_CONSENT:'1'},null,py)).text,'Antigravity 只读分析\n3');
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
});
test('个人微信私聊支持待办核对与完成回复，空输出自动回落中枢',async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hub-todo-'));
 try{
  const hubPy=path.join(dir,'hub.py');
  fs.writeFileSync(hubPy,'import json\nprint(json.dumps({"text":"来自中枢"}))');
  const helperPy=path.join(dir,'brief.py');
  fs.writeFileSync(helperPy,'import sys\nq=sys.stdin.read().strip()\nif q in ("核对","留 1 3，2 已完成","完成 1"):\n print("已处理:"+q)\n');
  assert.equal((await hubAnswer({channel:'external',text:'核对'},{},null,hubPy,helperPy)).text,'已处理:核对');
  assert.equal((await hubAnswer({channel:'external',text:'留 1 3，2 已完成'},{},null,hubPy,helperPy)).text,'已处理:留 1 3，2 已完成');
  assert.equal((await hubAnswer({channel:'external',text:'完成 1'},{},null,hubPy,helperPy)).text,'已处理:完成 1');
  assert.equal((await hubAnswer({channel:'external',text:'忽略 99'},{},null,hubPy,helperPy)).text,'来自中枢');
  assert.equal((await hubAnswer({channel:'external',text:'值守：完成 1'},{},null,hubPy,helperPy)).text,'来自中枢');
  assert.deepEqual(await hubAnswer({channel:'group',text:'核对'},{},null,hubPy,helperPy),{});
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
});
test('个人微信私聊支持添加待办提醒路由，中枢任务仍归中枢',async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hub-add-'));
 try{
  const hubPy=path.join(dir,'hub.py');
  fs.writeFileSync(hubPy,'import json\nprint(json.dumps({"text":"来自中枢"}))');
  const helperPy=path.join(dir,'brief.py');
  fs.writeFileSync(helperPy,'import sys\nq=sys.stdin.read().strip()\nif "？" not in q and ("提醒我" in q or "加待办" in q):\n print("已添加:"+q)\n');
  assert.equal((await hubAnswer({channel:'external',text:'12月19日提醒我确认手机订单'},{},null,hubPy,helperPy)).text,'已添加:12月19日提醒我确认手机订单');
  assert.equal((await hubAnswer({channel:'external',text:'加待办：明天交房租'},{},null,hubPy,helperPy)).text,'已添加:加待办：明天交房租');
  assert.equal((await hubAnswer({channel:'external',text:'能否12月19日提醒我确认手机订单？'},{},null,hubPy,helperPy)).text,'来自中枢');
  assert.equal((await hubAnswer({channel:'external',text:'帮我在经营中枢加个待办：核对活动'},{},null,hubPy,helperPy)).text,'来自中枢');
  assert.equal((await hubAnswer({channel:'external',text:'新建任务：准备圣诞活动'},{},null,hubPy,helperPy)).text,'来自中枢');
  assert.deepEqual(await hubAnswer({channel:'group',text:'12月19日提醒我确认手机订单'},{},null,hubPy,helperPy),{});
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
});
