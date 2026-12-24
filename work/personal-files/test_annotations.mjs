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
const db=new Map(),fileStore=new Map(),fileVersions=new Map();
const aDigest='a'.repeat(64),bDigest='b'.repeat(64),annotationRequests=[];
let beforeStoreResponse,beforeStoreRead,beforeStoreWrite;
const tick=()=>new Promise(resolve=>setImmediate(resolve));
let next=0,focused=0,copied='',stopped=0;
const bindings=[],alerts=[];
const cx={spawn(fn){return fn(cx);},notify(){},stop_propagation(){stopped++;},
  timer:{after(_delay,fn){fn(cx);}},write_to_clipboard(s){copied=s;},
  bind_keys(keys){bindings.push(...keys);return keys.length;},focus_handle:()=>({focus(){}})};
const doc={source:'/docs/보고서.pdf',on:'lab',mode:'pdf'};
const Notes=load('./document-annotations.js','DocumentAnnotations',{
  ...widgets,shared:k=>structuredClone(db.get(k)),setShared:(k,v)=>db.set(k,structuredClone(v)),jobId:()=>String(++next),
  bridge:async q=>{
    if (q.action!=="annotation-store") return {path:"/cache/crop.png"};
    annotationRequests.push(q);
    const requested=q.revision || '10:1:42';
    const source=fileVersions.get(q.source) ?? {revision:requested,digest:aDigest};
    if (q.revision && source.revision!==q.revision) return {ok:false,error:'The source changed'};
    const path='/profile/annotations/'+Buffer.from(q.key).toString('hex')+'.json';
    const owner=source.owner?{owner:source.owner,variantPath:path+'-'+source.owner}:undefined;
    const result={ok:true,path,revision:source.revision,...owner,...(q.verifyOnly?{}:{digest:source.digest})};
    if (beforeStoreResponse) await beforeStoreResponse(q);
    return result;
  },
  readTextFile:async path=>{
    beforeStoreRead?.(path);
    return fileStore.get(path) ?? null;
  },
  writeTextFile:async (path,text,expected)=>{
    beforeStoreWrite?.(path);
    assert.equal(fileStore.get(path) ?? null,expected);
    fileStore.set(path,text);
  },
  notify(message){alerts.push(message);},settings:()=>({zoom:2}),
  TextareaState:{new(){return {s:'',on(){},set_soft_wrap(){},focus(){focused++;},set_value(s){this.s=s;},replace(text){this.s+=text;},value(){return this.s;}};}}
});

const v1='10:1:42',v2='10:2:42',v3='10:3:42';
const stored={id:'known',number:1,page:0,rect:{x:0,y:0,w:.1,h:.1},text:'기존 주석'};
const versionsDoc={...doc,source:'/versions.pdf'};
const versions=new Notes(versionsDoc);
const versionsPath='/profile/annotations/'+Buffer.from(versions.storage).toString('hex')+'.json';
fileStore.set(versionsPath,JSON.stringify([stored]));
fileVersions.set(versionsDoc.source,{revision:v1,digest:aDigest});
versions.open(cx,v1);await tick();
assert.deepEqual(JSON.parse(fileStore.get(versionsPath)),{digest:aDigest,items:[stored]},'Bind an older annotation array to the first observed document content');
assert.equal(versions.all()[0].text,stored.text);
for (let i=0;i<3;i++) { versions.open(cx,v1);await tick(); }
assert.equal(annotationRequests.filter(q=>q.source===versionsDoc.source && !q.verifyOnly).length,1,'An unchanged revision needs only one content comparison');
assert.equal(Notes.key(versionsDoc),versions.storage);
versions.edit(versions.all()[0],true,cx);
versions.input.set_value('아직 저장하지 않은 수정');
fileVersions.set(versionsDoc.source,{revision:v2,digest:aDigest});
versions.open(cx,v2);await tick();
assert.equal(versions.input.value(),'아직 저장하지 않은 수정');
assert.equal(versions.draft.id,stored.id);
assert.equal(versions.all().length,1,'Timestamp and identity changes alone preserve stored rows');
const unrelatedLegacy=[{...stored,id:'unrelated',text:'다른 이전 주석'}];
db.set(versions.storage,unrelatedLegacy);
fileVersions.set(versionsDoc.source,{revision:v3,digest:bDigest});
versions.save(cx);await tick();
assert.deepEqual(JSON.parse(fileStore.get(versionsPath)),{digest:aDigest,items:[stored]},'Save checks the source revision again');
assert.equal(versions.draft.id,stored.id);
beforeStoreRead=path=>{
  if (path!==versionsPath) return;
  beforeStoreRead=undefined;
  throw new Error('Temporary read failure');
};
versions.open(cx,v3);await tick();
assert.equal(versions.failures,1);
assert.equal(versions.ready,false);
assert.deepEqual(JSON.parse(fileStore.get(versionsPath)).items,[stored]);
versions.open(cx,v3);await tick();
assert.equal(versions.failures,0,'A successful retry clears the read failure count');
assert.deepEqual(JSON.parse(fileStore.get(versionsPath)),{digest:bDigest,items:[]},'A different document digest clears rows on disk');
assert.equal(versions.all().length,0);
assert.equal(versions.draft,null);
assert.deepEqual(db.get(versions.storage),unrelatedLegacy,'Resetting bound rows leaves unbound shared data intact');
const versionsAgain=new Notes(versionsDoc);
versionsAgain.open(cx,v3);await tick();
assert.equal(versionsAgain.all().length,0,'Opening the new format never imports a leftover shared array again');
assert.equal(versions.detachedText,'아직 저장하지 않은 수정');
versions.copyDraft(cx);
assert.equal(copied,'아직 저장하지 않은 수정');
versions.edit(stored,false,cx);
versions.input.set_value('그다음 작성한 초안');
fileVersions.set(versionsDoc.source,{revision:'10:4:42',digest:aDigest});
versions.open(cx,'10:4:42');await tick();
versions.copyDraft(cx);
assert.equal(copied,'아직 저장하지 않은 수정\n\n그다음 작성한 초안','Repeated source changes preserve every undismissed draft');
focused=0;

const bulkDoc={...doc,source:'/bulk.html'};
const bulk=new Notes(bulkDoc);
bulk.open(cx,v1);await tick();
const changed={...stored,text:'다른 창의 주석'};
fileStore.set(bulk.path,JSON.stringify({digest:aDigest,items:[stored]}));
const snapshot=JSON.stringify([stored]);
fileStore.set(bulk.path,JSON.stringify({digest:aDigest,items:[changed]}));
bulk.clearAll(snapshot,cx);await tick();
assert.deepEqual(JSON.parse(fileStore.get(bulk.path)).items,[changed],'A stale confirmation does not delete another window’s changes');
beforeStoreWrite=path=>{
  if (path!==bulk.path) return;
  beforeStoreWrite=undefined;
  fileStore.set(path,JSON.stringify({digest:aDigest,items:[stored,changed]}));
};
bulk.clearAll(JSON.stringify([changed]),cx);await tick();
assert.deepEqual(JSON.parse(fileStore.get(bulk.path)).items,[stored,changed],'A concurrent update after the first read also blocks bulk deletion');
bulk.clearAll(JSON.stringify([stored,changed]),cx);await tick();
assert.deepEqual(JSON.parse(fileStore.get(bulk.path)).items,[]);

const largeDoc={...doc,source:'/large-notes.pdf'};
const large=new Notes(largeDoc);
large.open(cx,v1);await tick();
large.edit(stored,false,cx);
large.input.set_value('한'.repeat(350000));large.save(cx);await tick();
assert.equal(fileStore.has(large.path),false,'The 1 MiB limit uses the UTF-8 byte length of the entire store');
assert.ok(large.draft);

const overflowDoc={...doc,source:'/full-legacy.pdf'};
const overflow=new Notes(overflowDoc);
const overflowPath='/profile/annotations/'+Buffer.from(overflow.storage).toString('hex')+'.json';
const nearLimit={...stored,id:'large-legacy-note',text:''};
nearLimit.text='x'.repeat(1048576-Buffer.byteLength(JSON.stringify([nearLimit,stored])));
const oldArray=JSON.stringify([nearLimit,stored]);
fileStore.set(overflowPath,oldArray);
overflow.open(cx,v1);await tick();
assert.equal(overflow.ready,true,'A full legacy array remains available when its envelope would exceed 1 MiB');
assert.equal(overflow.all().length,2);
assert.equal(fileStore.get(overflowPath),oldArray);
assert.match(alerts.at(-1).body,/용량/);
overflow.removeNote(overflow.all()[0],cx);await tick();
assert.deepEqual(JSON.parse(fileStore.get(overflowPath)),{digest:aDigest,items:[stored]},'Deleting a large note makes room for the new format');

const overflowChangedDoc={...doc,source:'/full-legacy-changed.pdf'};
const overflowChanged=new Notes(overflowChangedDoc);
const overflowChangedPath='/profile/annotations/'+Buffer.from(overflowChanged.storage).toString('hex')+'.json';
fileStore.set(overflowChangedPath,oldArray);
overflowChanged.open(cx,v1);await tick();
assert.equal(overflowChanged.all().length,2);
fileVersions.set(overflowChangedDoc.source,{revision:v2,digest:bDigest});
overflowChanged.open(cx,v2);await tick();
assert.deepEqual(JSON.parse(fileStore.get(overflowChangedPath)),{digest:bDigest,items:[]},'A subsequent content change clears the deferred legacy array');

const delayedDoc={...doc,source:'/delayed.pdf'};
const delayed=new Notes(delayedDoc);
let finishOldOpen;
beforeStoreResponse=q=>q.source===delayedDoc.source && q.revision===v1?
  new Promise(resolve=>{finishOldOpen=resolve;}):undefined;
fileVersions.set(delayedDoc.source,{revision:v1,digest:aDigest});
delayed.open(cx,v1);await tick();
fileVersions.set(delayedDoc.source,{revision:v2,digest:bDigest});
delayed.open(cx,v2);
finishOldOpen();await tick();
assert.equal(delayed.ready,true,'The latest open request is serviced after a delayed earlier request');
delayed.edit(stored,false,cx);delayed.save(cx);await tick();
assert.equal(JSON.parse(fileStore.get(delayed.path)).digest,bDigest);
beforeStoreResponse=undefined;
focused=0;

const savingDoc={...doc,source:'/mid-save.html'};
const saving=new Notes(savingDoc);
fileVersions.set(savingDoc.source,{revision:v1,digest:aDigest});
saving.open(cx,v1);await tick();
saving.edit(stored,false,cx);
let finishSaveVerification;
beforeStoreResponse=q=>q.source===savingDoc.source && q.verifyOnly?
  new Promise(resolve=>{finishSaveVerification=resolve;}):undefined;
saving.save(cx);await tick();
fileVersions.set(savingDoc.source,{revision:v2,digest:bDigest});
saving.open(cx,v2);
finishSaveVerification();await tick();
assert.equal(saving.ready,true);
assert.equal(fileStore.has(saving.path),false,'An open request supersedes a save that is still awaiting its source check');
assert.equal(saving.detachedText,stored.text);
beforeStoreResponse=undefined;

const savedDuringOpenDoc={...doc,source:'/saved-during-open.pdf'};
const savedDuringOpen=new Notes(savedDuringOpenDoc);
fileVersions.set(savedDuringOpenDoc.source,{revision:v1,digest:aDigest});
savedDuringOpen.open(cx,v1);await tick();
savedDuringOpen.edit(stored,false,cx);
beforeStoreWrite=path=>{
  if (path!==savedDuringOpen.path) return;
  beforeStoreWrite=undefined;
  fileVersions.set(savedDuringOpenDoc.source,{revision:v2,digest:aDigest});
  savedDuringOpen.open(cx,v2);
};
savedDuringOpen.save(cx);await tick();
assert.equal(savedDuringOpen.all().length,1);
assert.equal(savedDuringOpen.draft,null,'The next open must not retain a successfully written new draft');
assert.equal(savedDuringOpen.detachedText,'');
savedDuringOpen.edit({...stored,id:'second'},false,cx);
beforeStoreWrite=path=>{
  if (path!==savedDuringOpen.path) return;
  beforeStoreWrite=undefined;
  fileVersions.set(savedDuringOpenDoc.source,{revision:v3,digest:bDigest});
  savedDuringOpen.open(cx,v3);
};
savedDuringOpen.save(cx);await tick();
assert.equal(savedDuringOpen.all().length,0);
assert.equal(savedDuringOpen.detachedText,'','Reset does not recover a draft that was saved before switching content');

const typingDuringSaveDoc={...doc,source:'/typing-during-save.pdf'};
const typingDuringSave=new Notes(typingDuringSaveDoc);
typingDuringSave.open(cx,v1);await tick();
typingDuringSave.edit(stored,false,cx);
beforeStoreWrite=path=>{
  if (path!==typingDuringSave.path) return;
  beforeStoreWrite=undefined;
  typingDuringSave.input.set_value('저장 중 입력했습니다.');
};
typingDuringSave.save(cx);await tick();
assert.equal(typingDuringSave.draft.saved,true);
assert.equal(typingDuringSave.draft.text,stored.text);
assert.equal(typingDuringSave.input.value(),'저장 중 입력했습니다.');
typingDuringSave.save(cx);await tick();
assert.equal(typingDuringSave.all().length,1);
assert.equal(typingDuringSave.all()[0].text,'저장 중 입력했습니다.');

const upperDoc={...doc,source:'C:/Notes/Paper.pdf'},lowerDoc={...doc,source:'C:/Notes/paper.pdf'};
fileVersions.set(upperDoc.source,{revision:v1,digest:aDigest,owner:'first'});
fileVersions.set(lowerDoc.source,{revision:v1,digest:bDigest,owner:'second'});
const upper=new Notes(upperDoc);
upper.open(cx,v1);await tick();
upper.edit(stored,false,cx);upper.save(cx);await tick();
assert.equal(JSON.parse(fileStore.get(upper.path)).owner,'first');
const lower=new Notes(lowerDoc);
lower.open(cx,v1);await tick();
assert.equal(lower.all().length,0,'Case-sensitive Windows files with a legacy key collision use distinct rows');
assert.notEqual(lower.path,upper.path);
lower.edit(changed,false,cx);lower.save(cx);await tick();
assert.equal(JSON.parse(fileStore.get(lower.path)).owner,'second');
assert.equal(JSON.parse(fileStore.get(upper.path)).items[0].text,stored.text);
focused=0;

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
fileStore.set(notes.path,JSON.stringify([newer]));
byId(card(),'annotation-delete').calls.on_click[0]({},cx);await tick();
assert.equal(JSON.parse(fileStore.get(notes.path))[0].text,newer.text);
assert.match(alerts.at(-1).body,/다른 창에서 수정/);
assert.equal(notes.input.value(),'저장하지 않은 문구');
notes.edit(newer,true,cx);
byId(card(),'annotation-delete').calls.on_click[0]({},cx);await tick();
assert.equal(notes.draft,null);
assert.equal(notes.all().length,0);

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
const html=new GroupPage();
html.initPage({source:'/site/페이지.html',on:'remote',mode:'document'},ui);
html.revision=v1;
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
html.update({closing:true});await tick();
assert.equal(commands.at(-1).op,'close');
const pdf=new GroupPage();
pdf.initPage({source:'/새.pdf',on:'remote',mode:'pdf'},ui);
pdf.revision=v1;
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
assert.ok(byId(pdf.renderPage(ui),'annotation-list'));
assert.equal(pdf.flow().viewportWidth,fullWidth,'The list keeps the PDF viewport width');
click(pdf,'annotation-add');
assert.equal(byId(pdf.renderPage(ui),'annotation-list'),undefined);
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
assert.equal(pdf.listOpen,true,'A narrow viewport keeps the list visible above the draft');
assert.equal(pdf.notes.draft.id,note.id);
editorKey(pdf,'escape');
click(pdf,'annotation-clear-all');
assert.equal(JSON.parse(fileStore.get(pdf.notes.path)).items.length,1,'Opening the confirmation does not delete notes');
click(pdf,'annotation-clear-cancel');
assert.equal(byId(pdf.renderPage(ui),'annotation-clear-confirm'),undefined);
click(pdf,'annotation-clear-all');
click(pdf,'annotation-clear-confirm');await tick();
assert.equal(JSON.parse(fileStore.get(pdf.notes.path)).items.length,0);
console.log('Annotation list, persisted add/edit/delete, bulk confirmation, offscreen jump and draft protection passed');
