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
const statusProps={version:'1.9.6'};
let stored=[], props=statusProps, opened, selection=null, windowState={active:true,visible:true};
const closed=[], commands=[], badges=[];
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
  focused:()=>selection, window:()=>windowState, checking:()=>false,
  herdr:{setBadge:badge=>badges.push(badge)},
  openOverlay:overlay=>{opened=overlay;}, closeOverlay:id=>closed.push(id), run:(name,args)=>commands.push([name,args]),
  accumulate, acknowledge, unreadCount, recent, div:()=>build(), h_flex:()=>build(), v_flex:()=>build(),
  svg:asset=>build({asset})
};
vm.runInNewContext(toast+'\n'+main,context);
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
props=statusProps;
assert.equal(view.render().childrenList[1].childrenList.length,1);
console.log('notification bell, unread badge, inbox activation, and mark all read passed');

function addToast(id, notification) {
  const payload={...notification, overlay:id};
  const copy=new context.KitVersion();
  props=payload;
  copy.init(payload);
  props=statusProps;
  return {
    render() {
      props=payload;
      try { return copy.render(); } finally { props=statusProps; }
    },
    close() { return copy.close?.(); }
  };
}

stored=accumulate(stored,session('remote/t1'));
addToast('remote-1',session('remote/t1'));
const alreadyTimedOut=addToast('timed-out',session('remote/t1'));
await alreadyTimedOut.close();
addToast('remote-2',session('remote/t1'));
const localToast=addToast('local-1',session('t1'));
addToast('download',{title:'Downloaded'});
windowState={active:false,visible:true};
selection={terminal:'remote/t1'};
view.render();
assert.deepEqual(closed,[],'A background selection cannot dismiss a toast');
assert.equal(unreadCount(stored),6);
windowState={active:true,visible:false};
view.render();
assert.deepEqual(closed,[],'A hidden window cannot dismiss a toast');
assert.equal(unreadCount(stored),6);
windowState={active:true,visible:true};
view.render();
assert.deepEqual(closed,['remote-1','remote-2'],'A visit closes only the session’s still-open toasts');
assert.equal(unreadCount(stored),2,'A visit reads the session’s saved and timed-out notifications as well');
assert.equal(badges.at(-1),'2');
assert.equal(commands.length,0,'Automatic acknowledgement must not run the notification action');

const newer=addToast('remote-new',session('remote/t1'));
view.render();
newer.render();
assert.equal(stored.find(row=>row.terminal==='remote/t1')?.count,1,'A new notification in the same focus stays unread');
assert.deepEqual(closed,['remote-1','remote-2']);
const newerLocal=addToast('local-new',session('t1'));
localToast.render().click();
assert.equal(stored.find(row=>row.terminal==='t1')?.count,1,'Clicking a toast reads only its own notification');
assert.equal(commands[0][0],'agent.focus');
assert.equal(commands[0][1].terminal,'t1');
assert.equal(closed.at(-1),'local-1');

selection={terminal:'t1',shown:'remote/t1'};
view.render();
assert.deepEqual(closed,['remote-1','remote-2','local-1'],'Focusing the same shown terminal cannot consume a later alert');
selection={terminal:'t1',agent:'remote/t1'};
newerLocal.render();
assert.equal(closed.at(-1),'local-new','Actual keyboard focus beats an agent displayed elsewhere');
assert.equal(stored.find(row=>row.terminal==='remote/t1')?.count,1);

selection={terminal:'t1',shown:'remote/t1'};
const arrival=addToast('during-visit',session('remote/t1'));
view.render();
assert.equal(closed.at(-1),'remote-new','An incoming toast can observe the focus change before the status bar');
assert.equal(stored.find(row=>row.terminal==='remote/t1')?.count,1,'A toast delivered after the visit remains unread');
assert.equal(stored.find(row=>row.title==='Downloaded')?.count,1,'A generic notification remains unread');
arrival.render().click();
assert.equal(stored.find(row=>row.terminal==='remote/t1'),undefined);
assert.equal(closed.at(-1),'during-visit');

selection={terminal:null,agent:null};
view.render();
const old=addToast('old',session('t1'));
props={inbox:true,overlay:'inbox'};
view.render().childrenList[0].childrenList.find(child=>child.idValue==='read-all').click();
props=statusProps;
addToast('new',session('t1'));
old.render().click();
assert.equal(stored.find(row=>row.terminal==='t1')?.count,1,'A manually read toast cannot consume newer unread notifications');

addToast('agent-block',session('remote/helper'));
selection={pane:'document-pane',terminal:null,shown:null,agent:'remote/helper'};
view.render();
assert.ok(!closed.includes('agent-block'),'Showing a document next to an agent is not a visit to that agent');
assert.equal(stored.find(row=>row.terminal==='remote/helper')?.count,1);
selection={terminal:null,agent:'remote/helper'};
view.render();
assert.equal(closed.at(-1),'agent-block','An agent layout block can be the only session shown');
addToast('after-visit',session('remote/helper'));
windowState=null;
view.render();
assert.equal(closed.at(-1),'agent-block','Losing the window does not read the pending toast');
windowState={active:true,visible:true};
view.render();
assert.equal(closed.at(-1),'after-visit','Returning to the same session after losing focus counts as another visit');
assert.equal(stored.find(row=>row.terminal==='t1')?.count,1);
console.log('session visits, active window, toast lifecycle, and newer notifications passed');
