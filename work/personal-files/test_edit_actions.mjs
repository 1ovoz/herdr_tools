import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const secret="NOT_A_REAL_CREDENTIAL=테스트";
const sent=[], events=[], changes=[];
let body, mode;
const context={
  appHome:()=>"/profile", readTextFile:async()=>JSON.stringify({python:"python",hc:"hc"}),
  exec:async (cmd,args)=>{
    assert.ok(!args.join(" ").includes(secret));
    assert.ok(!args.join(" ").includes("draft-private-token"));
    const req=JSON.parse(args.at(-1));
    assert.ok(!("text" in req) && !("editToken" in req));
    sent.push(req);
    events.push(req.action);
    if(req.action==="edit-prepare")return {code:0,stdout:JSON.stringify({ok:true,path:"/tmp/body",ticket:"f".repeat(32)})};
    if(req.action==="edit-take"){
      const data=body?.data;
      body=undefined;
      return {code:0,stdout:JSON.stringify(data?{ok:true,data}:{ok:false,code:"edit_failed"})};
    }
    if(req.action==="save-text" && mode==="stopped") throw new Error("stopped");
    if(req.action==="save-text" && mode==="conflict")return {code:0,stdout:JSON.stringify({ok:false,code:"edit_conflict"})};
    return {code:0,stdout:JSON.stringify({ok:true,revision:["2"],editToken:"next"})};
  },
  writeTextFile:async (path,data,expected)=>{
    assert.equal(path,"/tmp/body");
    assert.equal(expected,null);
    events.push("write");
    if(mode==="failed")throw new Error(secret);
    body=JSON.parse(data);
  },
  setShared:(key,v)=>changes.push([key,v]),console:{error(){}}
};
const path=process.argv[2]||new URL("./actions.js",import.meta.url);
vm.runInNewContext(readFileSync(path,"utf8").replace(/^import .*;/gm,"").replace(/^export /gm,""),context);
const request={action:"save-text",on:"lab",source:"/x/.env",text:secret,editToken:"old",job:"e".repeat(32)};
const saved=await context.bridge(request);
assert.equal(saved.ok,true);
assert.deepEqual(body,{text:secret,editToken:"old"});
assert.deepEqual(events,["edit-prepare","write","save-text"]);
assert.equal(sent.at(-1).on,"lab");
assert.equal(changes.length,1);
assert.ok(!JSON.stringify(changes).includes(secret));
for(mode of ["failed","stopped","conflict"]){
  events.length=0;
  const result=await context.bridge(request);
  assert.equal(result.ok,false);
  assert.ok(!JSON.stringify(result).includes(secret));
  if(mode==="conflict")assert.equal(result.code,"edit_conflict");
  else assert.equal(events.at(-1),"edit-discard");
  assert.equal(changes.length,1);
}
const draft={nonce:"target-request",id:"source-tab",source:"/x/.env",on:null,text:secret,
  baseline:"original",editToken:"draft-private-token",revision:'["2"]',conflict:true,showSource:true};
mode=undefined;
events.length=0;
const ticket=await context.prepareTabDraft(draft);
assert.equal(ticket,"f".repeat(32));
assert.deepEqual(body,{kind:"tab-draft",data:draft});
assert.deepEqual(events,["edit-prepare","write"]);
assert.deepEqual(JSON.parse(JSON.stringify(await context.takeTabDraft(ticket))),draft);
assert.deepEqual(events,["edit-prepare","write","edit-take"]);
assert.deepEqual(Object.keys(sent.at(-1)).sort(),["action","job","ticket"]);
await assert.rejects(context.takeTabDraft(ticket));
assert.equal(changes.length,1);

mode="failed";
events.length=0;
await assert.rejects(context.prepareTabDraft(draft),err=>!String(err).includes(secret));
assert.deepEqual(events,["edit-prepare","write","edit-discard"]);
assert.equal(sent.at(-1).ticket,ticket);

mode=undefined;
events.length=0;
await assert.rejects(context.prepareTabDraft({...draft,text:"한".repeat(700000)}));
assert.deepEqual(events,[]);
console.log("Editor save and tab draft handoffs keep private values out of argv and shared settings, and clean up failed handoffs.");
