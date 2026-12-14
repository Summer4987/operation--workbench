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
