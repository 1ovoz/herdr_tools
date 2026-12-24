import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {resolve} from 'node:path';
import {pageFlow,pageAt,visiblePages,restorePosition} from './document-flow.js';

function element(kind,value) {
  const data={kind,value,children:[],calls:{}};
  const el=new Proxy(data,{get(target,key) {
    if (key in target && key!=='children') return target[key];
    if (key==='nodes') return data.children;
    return (...args)=>{
      if (key==='when') { if (args[0]) args[1](el); }
      else if (key==='child') data.children.push(args[0]);
      else if (key==='children') data.children.push(...args[0]);
      else if (key==='on_action') (data.calls.actions??=new Map()).set(...args);
      else data.calls[key]=args;
      return el;
    };
  }});
  return el;
}
const widgets={div:()=>element('div'),h_flex:()=>element('row'),v_flex:()=>element('column'),
  image:path=>element('image',path),Textarea:{new:state=>element('textarea',state)}};
function byId(el,id) {
  if (!el?.calls) return;
  if (el.calls.id?.[0]===id) return el;
  for (const child of el.nodes) { const found=byId(child,id);if (found) return found; }
}

function load(name, declaration, globals) {
  const path=process.argv[2]?resolve(process.argv[2],name==='./document-view.js'?'main.js':name):new URL(name,import.meta.url);
  const code=readFileSync(path,'utf8')
    .replace(/^import .*;\r?\n/gm,'').replace(/^export (?:default )?/gm,'');
  return vm.runInNewContext(code+'\n'+declaration,globals);
}
const db=new Map(),fileStore=new Map();
const tick=()=>new Promise(resolve=>setImmediate(resolve));
let next=0,focused=0,copied='',stopped=0;
const bindings=[],alerts=[];
let revision='r1',digest='a'.repeat(64),hashes=0,failDigest=false,owner;
async function noteBridge(q) {
  if (q.action!=='annotation-store') return {path:"/cache/crop.png"};
  if (failDigest || (q.revision && q.revision!==revision)) return {ok:false,error:'changed'};
  if (!q.verifyOnly) hashes++;
  return {ok:true,path:"/profile/annotations/"+Buffer.from(q.key).toString("hex")+".json",
    owner,variantPath:owner?'/profile/annotations/'+owner+'.json':undefined,revision,digest:q.verifyOnly?undefined:digest};
}
const cx={spawn(fn){return fn(cx);},notify(){},stop_propagation(){stopped++;},
  timer:{after(_delay,fn){fn(cx);}},write_to_clipboard(s){copied=s;},
  bind_keys(keys){bindings.push(...keys);return keys.length;},focus_handle:()=>({focus(){}})};
const doc={source:'/docs/보고서.pdf',on:'lab',mode:'pdf'};
const Notes=load('./document-annotations.js','DocumentAnnotations',{
  ...widgets,shared:k=>db.get(k),setShared:(k,v)=>db.set(k,v),jobId:()=>String(++next),
  bridge:noteBridge,
  readTextFile:async path=>fileStore.get(path) ?? null,
  writeTextFile:async (path,text,expected)=>{
    assert.equal(fileStore.get(path) ?? null,expected);
    fileStore.set(path,text);
  },
  notify(message){alerts.push(message);},settings:()=>({zoom:2}),
  TextareaState:{new(){return {s:'',on(){},set_soft_wrap(){},focus(){focused++;},set_value(s){this.s=s;},replace(text){this.s+=text;},value(){return this.s;}};}}
});
const notes=new Notes(doc); notes.open(cx);await tick();
const page={key:1,left:10,top:-30,width:500,height:1000,chars:[{r:[.18,.12,.2,.13],t:'표'}]};
function drag(start,end) {
  notes.down({local_position:{x:start.x*2,y:start.y*2}},[page],cx);
  notes.up({local_position:{x:end.x*2,y:end.y*2}},[page],cx);
}
drag({x:210,y:170},{x:60,y:70});
assert.equal(focused,1);
assert.deepEqual(JSON.parse(JSON.stringify(notes.draft.rect)),{x:.1,y:.1,w:.3,h:.1});
notes.input.set_value('첫째 줄\n한글 수정'); notes.save(cx);await tick();
assert.equal(notes.all().length,1);
assert.equal(notes.all()[0].quote,'표');
const again=new Notes(doc);again.open(cx);await tick();
assert.equal(again.all()[0].text,'첫째 줄\n한글 수정');
for (const other of [{...doc,on:'local'},{...doc,source:'/else.pdf'}]) {
  const isolated=new Notes(other); isolated.open(cx);await tick();assert.equal(isolated.all().length,0);
}
assert.doesNotMatch(JSON.stringify([...db]),/한글 수정|보고서/);
const legacy=new Notes({...doc,source:"/old.pdf"});
db.set(legacy.storage,[{id:"old",number:1,text:"이전 메모"}]);
legacy.open(cx);await tick();
assert.equal(legacy.all()[0].text,"이전 메모");assert.equal(db.get(legacy.storage),null);
drag({x:80,y:110},{x:80,y:110});
assert.equal(notes.input.value(),'첫째 줄\n한글 수정');
notes.input.set_value('취소 확인');notes.cancel(cx);
assert.equal(notes.all()[0].text,'첫째 줄\n한글 수정');
drag({x:360,y:320},{x:460,y:520});
notes.input.set_value('둘째');notes.save(cx);await tick();
assert.deepEqual([...notes.all()].map(n=>n.number),[1,2]);
notes.copy(notes.all(),cx);await tick();
assert.match(copied,/보고서\.pdf/);assert.doesNotMatch(copied,/lab|\/docs/);assert.match(copied,/표/);assert.match(copied,/둘째/);
assert.match(copied,/2쪽/);assert.match(copied,/10%/);
drag({x:80,y:110},{x:80,y:110});
const first=notes.all()[0], second=notes.all()[1];
notes.input.set_value('저장하지 않은 문구');
const card=()=>notes.card(notes.cardBox([page],500));
assert.ok(byId(card(),'annotation-delete'),'Delete is visible on the saved annotation card');
byId(card(),'annotation-copy-one').calls.on_click[0]({},cx);await tick();
assert.match(copied,/저장하지 않은 문구/);
notes.removeNote(second,cx);await tick();
assert.equal(notes.draft.id,first.id,'Removing another note keeps the open draft');
assert.equal(notes.input.value(),'저장하지 않은 문구');
const newer={...first,text:'다른 창에서 수정한 문구'};
fileStore.set(notes.path,JSON.stringify({digest,items:[newer]}));
byId(card(),'annotation-delete').calls.on_click[0]({},cx);await tick();
assert.equal(JSON.parse(fileStore.get(notes.path)).items[0].text,newer.text);
assert.match(alerts.at(-1).body,/다른 창에서 수정/);
assert.equal(notes.input.value(),'저장하지 않은 문구');
notes.edit(newer,true,cx);
byId(card(),'annotation-delete').calls.on_click[0]({},cx);await tick();
assert.equal(notes.draft,null);
assert.equal(notes.all().length,0);

// Adopt existing unversioned notes once. Never discard on a mere timestamp change.
const oldPath=legacy.path;
assert.equal(JSON.parse(fileStore.get(oldPath)).digest,digest);
const initialHashes=hashes;
legacy.open(cx,revision);await tick();
assert.equal(hashes,initialHashes,'No rescan of a known revision');
revision='r2';
legacy.open(cx,revision);await tick();
assert.equal(legacy.all()[0].text,'이전 메모');
const beforeFailure=fileStore.get(oldPath);
revision='r3';failDigest=true;
legacy.open(cx,revision);await tick();
assert.equal(fileStore.get(oldPath),beforeFailure);
assert.equal(legacy.ready,false);
failDigest=false;digest='b'.repeat(64);
legacy.open(cx,revision);await tick();
assert.equal(legacy.all().length,0);
assert.equal(fileStore.get(oldPath),'[]','Content changed while open');
const oldDisk=new Notes({...doc,source:'/before-upgrade.pdf'});
oldDisk.open(cx,revision);await tick();
const legacyRows=[{...first,text:'이전 파일'}];
fileStore.set(oldDisk.path,JSON.stringify(legacyRows));
const adopted=new Notes(oldDisk.doc);adopted.open(cx,revision);await tick();
assert.equal(adopted.all()[0].text,'이전 파일');
const snap=adopted.all().slice();
fileStore.set(oldDisk.path,JSON.stringify({digest,items:[...legacyRows,second]}));
adopted.clearAll(snap,cx);await tick();
assert.equal(JSON.parse(fileStore.get(oldDisk.path)).items.length,2,'Protect concurrent edits');
revision='r4';digest='c'.repeat(64);
const changed=new Notes(oldDisk.doc);changed.open(cx,revision);await tick();
assert.equal(changed.all().length,0,'Changed between viewer sessions');
adopted.edit({...second,text:''},false,cx);
adopted.input.set_value('stale');
adopted.save(cx);await tick();
assert.equal(fileStore.get(oldDisk.path),'[]','A stale window cannot restore old notes');
assert.equal(adopted.input.value(),'stale');
console.log('Content changes, legacy migration, metadata changes, stale writes and read failures passed');

const Play=load('./document-play.js','DocumentPlay',{});
const sent=[],pending=[],jobs=[];
const play=new Play(async q=>{sent.push(q);return new Promise(resolve=>pending.push(resolve));});
const task={notify(){},spawn(fn){jobs.push(fn(task));}};
play.open({width:640,height:480},task);
play.push({op:'click',x:15,y:70},task);
play.push({op:'scroll',x:20,y:50,deltaX:0,deltaY:16},task);
play.push({op:'scroll',x:20,y:50,deltaX:0,deltaY:40},task);
assert.deepEqual(sent.map(r=>r.op),['start']);
const frame={session:'test',image:'a.png',width:640,height:480};
pending.shift()(frame);await tick();
assert.equal(sent[1].op,'click');
pending.shift()(frame);await tick();
assert.equal(sent[2].deltaY,56);
assert.equal(sent[2].session,'test');
pending.shift()(frame);await tick();
assert.equal(play.frame.image,'a.png');
play.close();await tick();
assert.equal(sent.at(-1).op,'close');
pending.shift()({});await Promise.all(jobs);
console.log('Document annotation coordinates, Korean edit, isolation, clipboard and play input queue passed');

// Drive normal product toolbar and pointer handlers with GPUI's element-relative coordinates.
const GroupPage=load('./document-view.js','GroupPage',{
  ...widgets,View:class {},DocumentAnnotations:Notes,DocumentPlay:Play,NOTE_HEIGHT:116,
  checking:()=>true,theme:()=>({}),settings:()=>({zoom:2}),pageFlow,pageAt,visiblePages,restorePosition,notify:msg=>alerts.push(msg),
  ScrollHandle:{new:()=>({scroll_to_item(){}})}
});
const ui={...cx,focus_handle:()=>({focus(){}}),timer:{...cx.timer,every(){}},spawn:fn=>fn(ui)};
// A successful new preview reconciles annotations even when the toolbar is closed.
// Distinct files on a case-sensitive Windows volume share an old lower-case key.
owner='1'.repeat(64);
const upper=new Notes({...doc,source:'C:/Work/Report.pdf'});
upper.open(cx,revision);await tick();
upper.edit({...first,text:''},false,cx);
upper.input.set_value('대문자');upper.save(cx);await tick();
const upperBytes=fileStore.get(upper.path);
owner='2'.repeat(64);digest='8'.repeat(64);
const lower=new Notes({...doc,source:'C:/Work/report.pdf'});
lower.open(cx,revision);await tick();
assert.notEqual(upper.path,lower.path);
assert.equal(fileStore.get(upper.path),upperBytes);
assert.equal(lower.all().length,0);
owner=undefined;
const observed=new GroupPage();
observed.initPage({source:'/observed.pdf',mode:'pdf'},ui);
observed.queuePages=()=>{};
observed.request=async (action,fields)=>({revision:[revision],page:0,sizes:[[600,800]],chars:[],hasAnnotations:true});
await observed.readPdf(ui);await tick();
assert.ok(observed.notes?.ready);
const savedPath=observed.notes.path;
fileStore.set(savedPath,JSON.stringify({digest,items:[first]}));
observed.notes.edit({...second,text:''},false,ui);
observed.notes.input.set_value('임시 내용');
observed.noteClearSnapshot=[first];
revision='r5';digest='d'.repeat(64);
await observed.readPdf(ui);await tick();
assert.equal(observed.noteClearSnapshot,null);
assert.equal(observed.notes.detachedText,'임시 내용');
assert.equal(observed.notes.draft,null);
assert.equal(fileStore.get(savedPath),'[]');
// A single failed comparison should recover with the ordinary change poll.
fileStore.set(savedPath,JSON.stringify({digest,items:[first]}));
revision='r6';digest='e'.repeat(64);failDigest=true;
await observed.readPdf(ui);await tick();
assert.equal(observed.notes.ready,false);
failDigest=false;
observed.checkForChanges(ui);await tick();
assert.equal(fileStore.get(savedPath),'[]');
assert.equal(observed.notes.ready,true);
const nearlyFull=new Notes({...doc,source:'large.pdf'});
nearlyFull.open(cx);await tick();
const minimal=JSON.stringify([{id:'large',text:''}]);
fileStore.set(nearlyFull.path,minimal.replace('""','"'+ 'x'.repeat(1048576-minimal.length) +'"'));
const large=new Notes(nearlyFull.doc);large.open(cx);await tick();
assert.equal(large.ready,true,'A valid 1 MiB legacy array must remain readable');
large.clearAll(large.all(),cx);await tick();
assert.equal(fileStore.get(large.path),'[]');
const html=new GroupPage();
html.initPage({source:'/site/페이지.html',on:'remote',mode:'document'},ui);
html.width=1200;html.height=900;
html.htmlSize={width:1200,height:600};
html.htmlAttemptKey=html.htmlViewport().key;
html.htmlFrame={image:'static.png',width:600,height:1200};
const commands=[];
const live={session:'html-session',width:600,height:300,documentWidth:600,documentHeight:1200,
  pagePath:'페이지.html',scrollX:0,scrollY:300,image:'state.png'};
html.request=async (action,q)=>{assert.equal(action,'html-play');commands.push(q);return live;};
const click=(view,id)=>byId(view.renderPage(ui),id).calls.on_click[0]({},ui);
const mouse=(x,y)=>({local_position:{x,y}});
function editorKey(view,keystroke) {
  const editor=byId(view.renderPage(ui),'annotation-editor');
  const context=editor.calls.key_context?.[0];
  const binding=bindings.find(b=>b.keystroke===keystroke && b.context===`${context} > Input`);
  const before=stopped;
  assert.ok(editor.calls.track_focus);
  assert.ok(binding,'Missing annotation binding for '+keystroke);
  editor.calls.actions.get(binding.action)({},ui);
  assert.equal(stopped,before+1);
}
click(html,'html-play');await tick();
assert.deepEqual(commands.map(q=>q.op),['start']);
let hit=byId(html.renderPage(ui),'html-play-surface');
hit.calls.on_mouse_up[1](mouse(100,120),ui);await tick();
assert.deepEqual([commands.at(-1).x,commands.at(-1).y],[50,60]);
hit.calls.on_scroll_wheel[0]({...mouse(100,120),delta:{x:0,y:-160}},ui);await tick();
assert.equal(commands.at(-1).deltaY,80);
html.renderPage(ui).calls.on_key_down[0]({key:'down',modifiers:{}},ui);await tick();
assert.equal(commands.at(-1).key,'ArrowDown');
click(html,'document-annotate');await tick();
hit=byId(html.renderPage(ui),'annotation-surface');
hit.calls.on_mouse_down[1](mouse(120,120),ui);hit.calls.on_mouse_up[1](mouse(600,360),ui);
assert.equal(html.notes.draft.rect.y,.3,'Page rectangle accounts for the browser scroll offset');
assert.equal(html.notes.draft.page,'페이지.html');
assert.deepEqual([...html.notes.draft.snapshot.pixels],[60,60,240,120],'Snapshot pixels stay relative to the captured viewport');
assert.equal(byId(html.renderPage(ui),'annotation-editor').calls.top[0],188,'Editor sits below the selected screen region');
assert.equal(byId(html.renderPage(ui),'annotation-delete'),undefined,'An unsaved draft has no delete control');
editorKey(html,'enter');await tick();
assert.equal(html.notes.all().length,0,'Enter keeps an empty draft open');
html.notes.input.set_value('이 버튼의 문구 변경');
editorKey(html,'shift-enter');
assert.equal(html.notes.input.value(),'이 버튼의 문구 변경\n');
assert.equal(html.notes.all().length,0);
html.notes.input.set_value(html.notes.input.value()+'둘째 줄');
editorKey(html,'enter');await tick();
assert.equal(html.notes.all()[0].text,'이 버튼의 문구 변경\n둘째 줄');
click(html,'annotation-copy-all');await tick();assert.doesNotMatch(copied,/state.png|crop.png|remote|\/site/);
click(html,'annotation-path-option');click(html,'annotation-copy-all');await tick();
assert.match(copied,/crop.png/);assert.match(copied,/remote/);assert.doesNotMatch(copied,/state.png/);assert.match(copied,/이 버튼/);
live.documentWidth=1600;live.scrollX=900;
click(html,'annotation-list-toggle');
click(html,'annotation-row-'+html.notes.all()[0].id);await tick();
assert.equal(commands.at(-1).op,'scroll');
assert.ok(commands.at(-1).deltaX<0,'Bring a horizontally distant note into view');
editorKey(html,'escape');
click(html,'html-play');await tick();
assert.equal(commands.filter(q=>q.op==='start').length,1,'Leaving annotations reuses the live document');
assert.ok(byId(html.renderPage(ui),'html-play-surface'));
click(html,'document-annotate');await tick();
html.revision=revision;
html.pausedFrame=html.play.frame;
revision='r7';digest='f'.repeat(64);
html.request=async (action,q)=>{
  if(action==='revision')return {revision:[revision]};
  if(action==='text')return {revision:[revision],text:null,hasAnnotations:true};
  commands.push(q);
  return {...live,revision:[revision],image:'changed.png'};
};
html.checkForChanges(ui);await tick();await tick();
assert.equal(html.htmlFrame,null,'No previous static frame after replacement');
assert.equal((html.pausedFrame || html.play.frame)?.image,'changed.png');
assert.equal(html.notes.all().length,0);
click(html,'document-annotate');
html.update({closing:true});await tick();
assert.equal(commands.at(-1).op,'close');
const pdf=new GroupPage();
pdf.initPage({source:'/새.pdf',on:'remote',mode:'pdf'},ui);
pdf.width=1200;pdf.height=900;pdf.sizes=[[600,800],[600,800]];
pdf.pages.set(0,{image:'p.png',chars:[],at:Date.now()});pdf.queuePages=()=>{};
click(pdf,'document-annotate');await tick();
hit=byId(pdf.renderPage(ui),'annotation-surface');
hit.calls.on_mouse_down[1](mouse(70,80),ui);hit.calls.on_mouse_up[1](mouse(340,200),ui);
pdf.notes.input.set_value('제목 수정');editorKey(pdf,'enter');await tick();
pdf.zoom=1.5;pdf.scroll.y=42;
hit=byId(pdf.renderPage(ui),'annotation-surface');
const note=pdf.notes.all()[0],pageNow=pdf.pdfNoteBoxes(pdf.flow())[0];
const inside=mouse(2*(pageNow.left+(note.rect.x+note.rect.w/2)*pageNow.width),
  2*(pageNow.top+(note.rect.y+note.rect.h/2)*pageNow.height));
hit.calls.on_mouse_down[1](inside,ui);hit.calls.on_mouse_up[1](inside,ui);
assert.equal(pdf.notes.input.value(),'제목 수정','PDF hit detection follows the selected page after zoom and scroll');
pdf.notes.input.set_value('취소할 변경');editorKey(pdf,'escape');
assert.equal(pdf.notes.draft,null);
assert.equal(pdf.notes.all()[0].text,'제목 수정');
console.log('HTML Play/Annotate transitions, native coordinate mapping, PDF after zoom and editor placement passed');

// Use the real annotation store and list, including a note on an unloaded page.
pdf.sizes=Array(10).fill([600,800]);
pdf.moveTo(0,pdf.flow().pages[8].top,ui);
const fullWidth=pdf.flow().viewportWidth;
click(pdf,'annotation-list-toggle');
assert.ok(pdf.flow().viewportWidth<fullWidth);
click(pdf,'annotation-add');
assert.equal(pdf.flow().viewportWidth,fullWidth);
hit=byId(pdf.renderPage(ui),'annotation-surface');
hit.calls.on_mouse_down[1](mouse(80,80),ui);hit.calls.on_mouse_up[1](mouse(280,140),ui);
assert.equal(pdf.notes.draft.page,8);
pdf.notes.input.set_value('새 주석');
pdf.moveTo(0,0,ui);
click(pdf,'annotation-resume');
assert.ok(byId(pdf.renderPage(ui),'annotation-editor'));
assert.equal(pdf.notes.input.value(),'새 주석');
editorKey(pdf,'enter');await tick();
const other=pdf.notes.all()[1];
pdf.moveTo(0,0,ui);
click(pdf,'annotation-list-toggle');
click(pdf,'annotation-row-'+other.id);
assert.ok(visiblePages(pdf.flow(),pdf.scroll.y,0).includes(8));
assert.equal(pdf.notes.input.value(),'새 주석');
const anchor=pdf.anchor();
click(pdf,'annotation-list-close');
assert.ok(pdf.anchor().every((n,i)=>Math.abs(n-anchor[i])<1e-6));
pdf.notes.input.set_value('변경한 주석');
click(pdf,'annotation-list-toggle');
click(pdf,'annotation-add');
click(pdf,'annotation-row-'+note.id);
assert.equal(pdf.notes.input.value(),'변경한 주석');
assert.match(alerts.at(-1).title,/저장하거나 취소/);
pdf.moveTo(0,0,ui);
click(pdf,'annotation-row-'+other.id);
assert.ok(byId(pdf.renderPage(ui),'annotation-editor'),'Return to the draft without losing changes');
assert.equal(pdf.notes.input.value(),'변경한 주석');
editorKey(pdf,'enter');await tick();
assert.equal(pdf.notes.all()[1].text,'변경한 주석');
click(pdf,'annotation-remove-'+other.id);await tick();
assert.equal(byId(pdf.renderPage(ui),'annotation-row-'+other.id),undefined);
const reopened=new Notes(pdf.document);reopened.open(ui);await tick();
assert.equal(reopened.all().length,1);
assert.equal(reopened.all()[0].id,note.id);
pdf.width=640;
click(pdf,'annotation-row-'+note.id);
assert.equal(pdf.listOpen,false);
assert.equal(pdf.notes.draft.id,note.id);
click(pdf,'annotation-delete');await tick();
assert.equal(JSON.parse(fileStore.get(pdf.notes.path)).length,0);
console.log('Annotation list, persisted add/edit/delete, offscreen jump and draft protection passed');

function checkToolbar(view, bodyId) {
  const root=view.renderPage(ui);
  const toolbar=byId(root,'annotation-toolbar');
  assert.ok(toolbar);
  const headerIndex=root.nodes.findIndex(el=>byId(el,'document-annotate'));
  const toolbarIndex=root.nodes.indexOf(toolbar);
  const bodyIndex=root.nodes.findIndex(el=>byId(el,bodyId));
  assert.equal(toolbarIndex,headerIndex+1,'Annotation controls sit directly below the document header');
  assert.ok(bodyIndex>toolbarIndex,'The document starts after the annotation controls');
  for (const id of ['annotation-list-toggle','annotation-copy-all','annotation-path-option']) {
    const button=byId(toolbar,id);
    const row=toolbar.nodes.find(el=>byId(el,id));
    assert.equal(row.nodes.includes(button),true);
    assert.ok(row.calls.items_center);
    assert.equal(button.calls.h[0],26);
    assert.ok(toolbar.calls.h[0]/toolbar.nodes.length>button.calls.h[0]);
  }
  return root;
}

for (const width of [1200,420]) {
  pdf.width=width;
  const root=checkToolbar(pdf,'pdf-scroll');
  assert.equal(root.nodes.reduce((height,el)=>height+el.calls.h[0],0),pdf.height/2,
    'The PDF viewport and toolbar use the measured pane height');
}
pdf.moveTo(0,pdf.flow().maxY,ui);
click(pdf,'document-annotate');
assert.equal(byId(pdf.renderPage(ui),'annotation-toolbar'),undefined);
assert.equal(pdf.scroll.y,pdf.flow().maxY,'Closing the annotation toolbar clamps the PDF scroll position');
pdf.width=1200;
pdf.moveTo(0,0,ui);
click(pdf,'document-annotate');await tick();

html.queueHtmlPreview=()=>{};
click(html,'document-annotate');await tick();
checkToolbar(html,'html-preview');
click(html,'html-toggle');
assert.equal(byId(html.renderPage(ui),'annotation-toolbar'),undefined);
click(html,'html-toggle');
checkToolbar(html,'html-preview');
const isolatedNotes=fileStore.get(html.notes.path);

pdf.notes.detachedText='문서 변경 전 작성하던 초안\n다음 줄';
click(pdf,'annotation-copy-detached');
assert.equal(copied,'문서 변경 전 작성하던 초안\n다음 줄');
assert.equal(byId(pdf.renderPage(ui),'annotation-copy-detached'),undefined);

for (const [id,text] of [['first-clear','삭제 확인 하나'],['second-clear','삭제 확인 둘']]) {
  pdf.notes.edit({...note,id},false,ui);
  pdf.notes.input.set_value(text);
  editorKey(pdf,'enter');
  await tick();
}
const beforeClear=fileStore.get(pdf.notes.path);
click(pdf,'annotation-list-toggle');
click(pdf,'annotation-row-first-clear');
pdf.notes.input.set_value('저장되지 않은 초안');
click(pdf,'annotation-clear-all');
assert.equal(byId(pdf.renderPage(ui),'annotation-clear-confirmation'),undefined);
assert.equal(pdf.notes.input.value(),'저장되지 않은 초안');
editorKey(pdf,'escape');

click(pdf,'annotation-clear-all');
const confirmation=byId(pdf.renderPage(ui),'annotation-clear-confirmation');
assert.match(confirmation.nodes[0].nodes[0],/현재 문서.*2개/);
assert.equal(fileStore.get(pdf.notes.path),beforeClear,'Opening confirmation leaves notes intact');
click(pdf,'annotation-clear-cancel');
assert.equal(byId(pdf.renderPage(ui),'annotation-clear-confirmation'),undefined);
assert.equal(fileStore.get(pdf.notes.path),beforeClear);

click(pdf,'annotation-clear-all');
pdf.renderPage(ui).calls.on_key_down[0]({key:'Escape'},ui);
assert.equal(byId(pdf.renderPage(ui),'annotation-clear-confirmation'),undefined);
assert.equal(fileStore.get(pdf.notes.path),beforeClear);

click(pdf,'annotation-clear-all');
pdf.notes.edit(pdf.notes.all()[0],true,ui);
pdf.notes.input.set_value('확인 도중 변경한 초안');
click(pdf,'annotation-clear-confirm');
assert.equal(pdf.notes.input.value(),'확인 도중 변경한 초안');
assert.equal(fileStore.get(pdf.notes.path),beforeClear);
click(pdf,'annotation-clear-cancel');
editorKey(pdf,'escape');

click(pdf,'annotation-row-first-clear');
click(pdf,'annotation-clear-all');
click(pdf,'annotation-clear-confirm');
assert.equal(pdf.notes.draft,null,'A clean editor closes before the asynchronous deletion');
await tick();
assert.ok(byId(pdf.renderPage(ui),'annotation-list'));
assert.equal(byId(pdf.renderPage(ui),'annotation-clear-confirmation'),undefined);
assert.equal(pdf.notes.all().length,0);
assert.deepEqual(JSON.parse(fileStore.get(pdf.notes.path)),[]);
assert.equal(fileStore.get(html.notes.path),isolatedNotes);
click(pdf,'annotation-clear-all');
assert.equal(byId(pdf.renderPage(ui),'annotation-clear-confirmation'),undefined);
console.log('Top annotation toolbar, narrow layout, clipboard recovery, and scoped bulk-delete confirmation passed');
