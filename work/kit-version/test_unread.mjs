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

const main=(await readFile(new URL('./main.js',import.meta.url),'utf8'))
  .replace(/^import .*;$/gm,'').replace('export default class KitVersion','globalThis.KitVersion = class KitVersion');
let stored=[], props={version:'1.9.6'}, opened;
function build(node={}) {
  const data={...node, childrenList:[], styles:new Map()};
  const handle=new Proxy(data,{get(target,key) {
    if (key in target) return target[key];
    if (key==='child') return child=>{ data.childrenList.push(child); return handle; };
    if (key==='children') return children=>{ data.childrenList.push(...children); return handle; };
    if (key==='when') return (condition,create)=>{ if (condition) create(handle); return handle; };
    if (key==='on_click') return handler=>{ data.click=handler; return handle; };
    if (key==='id') return id=>{ data.idValue=id; return handle; };
    return (...args)=>{ data.styles.set(key,args); return handle; };
  }});
  return handle;
}
const context={
  View:class {}, props:()=>props, theme:()=>({}), shared:()=>stored, setShared:(_key,value)=>{stored=value;},
  focused:()=>null, window:()=>({active:true}), checking:()=>false, herdr:{},
  openOverlay:overlay=>{opened=overlay;}, closeOverlay:()=>{}, run:()=>{},
  accumulate, acknowledge, unreadCount, recent, div:()=>build(), h_flex:()=>build(), v_flex:()=>build(),
  svg:asset=>build({asset})
};
vm.runInNewContext(main,context);
const view=new context.KitVersion();
const bar=view.render();
assert.deepEqual(bar.childrenList[0].childrenList,['mod 1.9.6'],'Version occupies the left side');
assert.equal(bar.childrenList[1]?.childrenList[0]?.asset,'mods/herdr-kit-version/bell.svg','Bell occupies the right side');
assert.equal(bar.childrenList[1].childrenList.length,1,'Zero unread keeps the bell without a badge');
bar.click();
assert.equal(opened.mod,'herdr-kit-version');
assert.equal(opened.props.inbox,true);

stored=accumulate(stored,session('a'));
let status=view.render();
assert.deepEqual(status.childrenList[1].childrenList[1].childrenList,['1']);
for(let i=0;i<100;i++) stored=accumulate(stored,session('a'));
status=view.render();
assert.ok(status.childrenList[1].styles.has('relative'));
const badge=status.childrenList[1].childrenList[1];
assert.deepEqual(badge.childrenList,['99+']);
assert.ok(badge.styles.has('absolute') && badge.styles.has('right') && badge.styles.has('top'),
  'The badge is anchored to the bell’s top-right corner');
props={inbox:true,overlay:'inbox'};
const inbox=view.render();
inbox.childrenList[0].childrenList.find(child=>child.idValue==='read-all').click();
assert.equal(stored.length,0);
props={version:'1.9.6'};
assert.equal(view.render().childrenList[1].childrenList.length,1);
console.log('notification bell, unread badge, inbox activation, and mark all read passed');
