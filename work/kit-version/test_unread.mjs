import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const source=await readFile(new URL('./unread.js',import.meta.url),'utf8');
const {accumulate,acknowledge,unreadCount,recent}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
const session=(terminal)=>({title:'Done',action:{name:'agent.focus',args:{terminal}}});
let rows=[];
for(const id of ['a','b','a'])rows=accumulate(rows,session(id));
rows=accumulate(rows,{title:'Downloaded'});
assert.equal(unreadCount(rows),4);
const original=rows;
rows=acknowledge(rows,rows.find(x=>x.terminal==='a').key,false);
assert.equal(unreadCount(rows),3);
assert.equal(unreadCount(original),4);
rows=acknowledge(rows,rows.find(x=>x.terminal==='b').key,true);
assert.equal(unreadCount(rows),2);
assert.equal(rows.find(x=>x.title==='Downloaded').terminal,null);
assert.equal(acknowledge(rows,'absent',true).length,2);
const day=24*60*60*1000,now=60*day;
const retained=recent([{title:'old',count:1,updated:now-31*day},{title:'legacy',count:1}],now);
assert.equal(retained.length,1);assert.equal(retained[0].updated,now);
let many=[];
for (let i=0;i<110;i++) many=accumulate(many,{title:String(i)});
assert.equal(many.length,100);assert.equal(many[0].title,'109');
console.log('notification grouping, click acknowledgement, and session read counts passed');

// Herdr gives a custom toast a fixed height and omits the built-in fitHeight prop.
const body='The command failed.\nThe second line explains why.';
const text=[];
let scrollable=false;
function element() {
  const el=new Proxy({}, {get(_target,method) {
    return (...args)=>{
      if (method==='when' && args[0]) args[1](el);
      if (method==='child' && typeof args[0]==='string') text.push(args[0]);
      if (method==='overflow_y_scrollbar') scrollable=true;
      return el;
    };
  }});
  return el;
}
const toast=(await readFile(new URL('./toast.js',import.meta.url),'utf8'))
  .replace(/^import .*;$/gm,'').replace('export function renderToast','function renderToast');
vm.runInNewContext(toast+'\nrenderToast(()=>{});',{
  props:()=>({title:'Build',body}),theme:()=>({}),div:element,h_flex:element,v_flex:element
});
assert.ok(text.includes(body),'The toast retains every line of the original message');
assert.ok(scrollable,'A long message can be scrolled inside the fixed-height toast');
