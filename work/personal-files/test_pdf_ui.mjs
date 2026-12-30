import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { pageAt, pageFlow, restorePosition, visiblePages } from './document-flow.js';
import { geometry, wheelPosition, hitChar, selectedText, selectionRects } from './pdf-geometry.js';
const g=geometry({width:1200,height:900,appZoom:1.2,zoom:1,pdf:{width:600,height:1000}});
assert.equal(g.width,970);
assert.equal(g.viewportHeight,644);
assert.ok(g.maxY>0);
let pos=wheelPosition({x:0,y:0},{delta:{x:0,y:-120}},g,1.2);
assert.equal(pos.y,100);
pos=wheelPosition(pos,{delta:{x:0,y:10000}},g,1.2);assert.equal(pos.y,0);
pos=wheelPosition(pos,{delta_lines:{x:0,y:-10000},delta:{x:0,y:-100}},g,1.2);assert.equal(pos.y,70);
const chars=[{t:'A',r:[0.1,0.1,0.2,0.15]},{t:'B',r:[0.2,0.1,0.3,0.15]},{t:'\n',r:null},{t:'한',r:[0.1,0.2,0.2,0.25]}];
assert.equal(hitChar(chars,.15,.12),0);
assert.equal(hitChar(chars,.15,.22),3);
assert.equal(selectedText(chars,0,3),'AB\n한');
assert.equal(selectedText(chars,3,0),'AB\n한');
assert.equal(selectionRects(chars,0,3).length,2);
// Exercise the viewer itself with the wheel event shapes delivered by GPUI.
const source = readFileSync(process.argv[2] || new URL('./document-view.js', import.meta.url), 'utf8')
  .replace(/^import .*;\r?\n/gm, '').replace(/export (?:default )?class DocumentView/, 'class DocumentView');
const appZoom = 1.25;
{
  let currentWindow, timer;
  const activity = [];
  const Type = vm.runInNewContext(source+'\nDocumentView', {
    View:class {}, appWindow:()=>currentWindow,
    DocumentPlay:class { open() {} tick(visible) { activity.push(Boolean(visible)); } }
  });
  const view = new Type();
  view.isShown = () => true;
  view.htmlViewport = () => ({width:400,height:300});
  view.togglePlay({timer:{every:(_ms,fn)=>{ timer=fn; }},notify() {}});
  for (currentWindow of [{platform:'macos',active:true}, {platform:'macos',active:true,visible:false},
      {platform:'macos',active:false,visible:true}, null, {platform:'windows',active:true},
      {platform:'macos',active:true,visible:true}]) timer({});
  assert.deepEqual(activity,[true,false,false,false,false,true]);
}
const blocks=vm.runInNewContext(source+'\nmarkdownBlocks',{View:class{}});
assert.deepEqual([...blocks('# title\n\n![alt](pic.png)\n<img src=x>')],['# title\n\n&#33;[alt](pic.png)\n&lt;img src=x>']);
assert.deepEqual([...blocks('~~~js\nconst x="<img>";\n~~~')],['~~~js\nconst x="<img>";\n~~~']);
// Drive the HTML tab through its layout callback, capture, revision poll and toolbar.
{
  let revision='1', clock=1_000_000, textError=false, checkingViewer=false, hasAnnotations=false, failNotes=false, windowState;
  const requests=[], timers=new Set(), jobs=new Set(), captures=[], openedNotes=[];
  const node=(kind, value)=>{
    const data={kind,value,nodes:[],calls:{}};
    const el=new Proxy(data,{get(target,key) {
      if (key in target) return target[key];
      return (...args)=>{
        if (key==='when') { if (args[0]) args[1](el); }
        else if (key==='child') data.nodes.push(args[0]);
        else if (key==='children') data.nodes.push(...args[0]);
        else data.calls[key]=args;
        return el;
      };
    }});
    return el;
  };
  const walk=(el,predicate)=>{
    if (!el || typeof el!=='object') return;
    if (predicate(el)) return el;
    for (const child of el.nodes) { const found=walk(child,predicate); if(found) return found; }
  };
  const byId=(tree,id)=>walk(tree,el=>el.calls.id?.[0]===id);
  const byKind=(tree,kind)=>walk(tree,el=>el.kind===kind);
  const bridge=async q=>{
    requests.push(q);
    switch(q.action) {
      case 'revision': return {ok:true,revision:[revision]};
      case 'text':
        if (textError) throw Error('Cannot decode text');
        return {ok:true,revision:[revision],hasAnnotations,text:'<h1 class="hero">'+revision+'</h1>',html:'<h1>'+revision+'</h1>'};
      case 'preview':
        return {ok:true,revision:[revision],hasAnnotations,page:0,sizes:[[600,800],[600,800]],chars:[],pdf:q.source};
      case 'html-preview': return new Promise(resolve=>captures.push(resolve));
      case 'html-open': return {ok:true};
      default: throw Error('Unexpected request '+q.action);
    }
  };
  class Annotations {
    constructor() { this.items=[]; this.clearRequests=[]; }
    static key(doc) { return 'personal-files.notes.'+JSON.stringify([doc.on,doc.source]); }
    open(_cx,rev) { openedNotes.push(rev); this.failures=Number(failNotes); this.ready=!failNotes; }
    refresh() {}
    all() { return this.items; }
    cancel() { this.draft=null; }
    edit(note) { this.opened=note; }
    removeNote(note) { this.items=this.items.filter(item=>item.id!==note.id); }
    clearAll(snapshot) { this.clearRequests.push(snapshot); }
    copyOptions() { return node('button').id('annotation-path-option'); }
    copy(notes) { this.copied=notes; }
    copyDraft(cx) { cx.write_to_clipboard(this.detachedText); }
    cardBox() { return null; }
    surface(boxes,width,height) { return node('surface',{boxes,width,height}); }
  }
  const Viewer=vm.runInNewContext(source+'\nGroupPage',{
    View:class {}, checking:()=>checkingViewer, focused:()=>({tab:'work'}),groupState:()=>({active:'doc'}),appWindow:()=>windowState,
    theme:()=>({}),settings:()=>({zoom:1.25}),jobId:()=>'job',bridge,pageAt,pageFlow,restorePosition,visiblePages,
    DocumentAnnotations:Annotations,NOTE_HEIGHT:116,notify() {},
    ScrollHandle:{new:()=>({scroll_to_item(){}})},Date:{now:()=>clock},v_flex:()=>node('column'),h_flex:()=>node('row'),div:()=>node('div'),
    image:path=>node('image',path),EditorState:{new:opts=>({...opts,release(){}})},
    Editor:{new:code=>node('editor',code.value)},TextView:{html:(_id,html)=>node('text',html)}
  });
  const cx={timer:{
    after(_delay,fn) { const timer={fn,cancel(){ timers.delete(timer); }}; timers.add(timer); return timer; },
    every(_delay,fn) { cx.poll=fn; }
  },spawn(fn) { const job=fn(cx); jobs.add(job); job.finally(()=>jobs.delete(job)); },write_to_clipboard(text) { cx.copied=text; },
    notify(){},focus_handle(){return {};}};
  const runTimers=()=>{for(const timer of [...timers]){timer.cancel();timer.fn(cx);}};
  const doc=new Viewer();
  doc.initPage({id:'doc',groupId:'group',tab:'work',source:'/reports/보고서.HTM',on:'lab',mode:'document'},cx);
  const render=()=>doc.renderPage(cx);
  const resize=(width,height)=>byId(render(),'html-preview').calls.on_size_change[0]({width,height},cx);
  const click=id=>byId(render(),id).calls.on_click[0]({},cx);
  const captureCount=()=>requests.filter(q=>q.action==='html-preview').length;
  const png=(name,width,height,rev=revision,extra={})=>({ok:true,image:'data/files/'+name+'.png',width,height,revision:[rev],...extra});
  const finish=async reply=>{captures.shift()(reply);await Promise.all([...jobs]);};
  await Promise.all([...jobs]);
  assert.equal(doc.code.language,'html');
  assert.equal(requests.some(q=>q.action==='html-open'),false);
  assert.ok(byId(render(),'html-open'),'HTML tabs have an explicit browser action');
  resize(875,500); resize(750,450);
  runTimers();
  assert.equal(captureCount(),1,'Dragging the divider coalesces viewport measurements');
  const first=requests.find(q=>q.action==='html-preview');
  assert.deepEqual([first.source,first.on,first.width,first.height],['/reports/보고서.HTM','lab',600,360]);
  await finish(png('wide',600,1200));
  const image=byKind(render(),'image');
  assert.equal(image.value,'data/files/wide.png');
  assert.deepEqual([image.calls.w[0],image.calls.h[0]],[600,1200]);
  assert.ok(image.calls.flex_none && byId(render(),'html-preview').calls.overflow_y_scrollbar,
    'A tall page retains its aspect ratio and scrolls inside the tab');
  resize(650,450); runTimers();
  assert.equal(captureCount(),2);
  resize(500,450); runTimers();
  assert.equal(captureCount(),2,'Only one Edge capture runs at a time in this tab');
  assert.equal(byKind(render(),'image').value,'data/files/wide.png','The last good frame stays visible during resize');
  await finish(png('intermediate',520,400));
  assert.equal(byKind(render(),'image').value,'data/files/wide.png','A superseded layout never replaces the good frame');
  runTimers();
  assert.equal(captureCount(),3);
  await finish(png('narrow',400,1080));
  assert.equal(byKind(render(),'image').value,'data/files/narrow.png');
  for(let n=0;n<10;n++) { render(); runTimers(); }
  assert.equal(captureCount(),3,'An unchanged frame causes no extra captures');
  click('html-toggle');
  assert.equal(byKind(render(),'editor').value,'<h1 class="hero">1</h1>');
  revision='2'; clock+=20000; cx.poll(cx); await Promise.all([...jobs]); render(); runTimers();
  assert.equal(captureCount(),3);
  assert.equal(byKind(render(),'editor').value,'<h1 class="hero">2</h1>','Save updates Source while preview is hidden');
  click('html-toggle'); render(); resize(500,450); runTimers();
  assert.equal(captureCount(),4,'Returning to Preview picks up a save without another resize');
  await finish(png('saved',400,600));
  assert.equal(byKind(render(),'image').value,'data/files/saved.png');
  revision='3'; clock+=20000; cx.poll(cx); await Promise.all([...jobs]); render(); runTimers();
  assert.equal(captureCount(),5,'A visible preview refreshes on save at a fixed width');
  await finish({ok:false,error:'Edge unavailable'});
  assert.equal(byKind(render(),'text').value,'<h1>3</h1>','A failed browser render falls back to current readable HTML');
  for(let n=0;n<10;n++) { render(); runTimers(); }
  assert.equal(captureCount(),5,'A failed capture waits for a change or explicit retry');
  assert.equal(requests.some(q=>q.action==='html-open'),false);
  click('html-open'); await Promise.all([...jobs]);
  const opened=requests.filter(q=>q.action==='html-open');
  assert.deepEqual(opened.map(q=>[q.source,q.on]),[['/reports/보고서.HTM','lab']]);
  textError=true;
  revision='4'; clock+=20000; cx.poll(cx); await Promise.all([...jobs]); render(); runTimers();
  assert.equal(captureCount(),6,'Source decoding failure does not prevent a browser capture of the saved bytes');
  await finish(png('old',400,540,'3'));
  assert.equal(byKind(render(),'image'),undefined,'A bitmap from before the save cannot replace the current preview');
  revision='5'; clock+=20000; cx.poll(cx); await Promise.all([...jobs]); render(); runTimers();
  assert.equal(captureCount(),7);
  await finish(png('browser-decoded',400,4000,'5',{truncated:true}));
  const clipped=render();
  assert.equal(byKind(clipped,'image').value,'data/files/browser-decoded.png');
  assert.ok(walk(clipped,el=>el.nodes.some(child=>typeof child==='string' && /rest of this page/i.test(child))),
    'A clipped page explains how to read past the bitmap limit');
  console.log('HTML viewport capture, save refresh, Source, browser action and readable fallback passed');

  const actionsAbove = (tree, bodyId)=>{
    const body=tree.nodes.findIndex(el=>byId(el,bodyId));
    assert.ok(body>0,'The document viewport keeps its own row');
    for (const id of ['annotation-list-toggle','annotation-path-option','annotation-copy-all']) {
      assert.ok(tree.nodes.slice(1,body).some(el=>byId(el,id)),id+' is below the header and above the document');
    }
  };
  const checkLongNoteList=(viewer,render,click,page)=>{
    const saved=[viewer.width,viewer.height,viewer.notes.items];
    byId(render(),'file-document').calls.on_size_change[0]({width:220,height:220},cx);
    viewer.notes.items=Array.from({length:40},(_,index)=>({id:'many-'+index,number:index+1,page,
      rect:{x:.1,y:.2,w:.3,h:.4},text:'주석 '+(index+1)}));
    const tree=render(), tools=byId(tree,'annotation-tools'), panel=byId(tree,'annotation-list');
    assert.equal(tree.nodes[tree.nodes.indexOf(tools)+1],panel,'The list opens immediately below the annotation tools');
    const rows=byId(panel,'annotation-rows'), height=panel.calls.h?.[0];
    assert.ok(height>0 && height<=90,'At 125% zoom the short pane gives the list a definite, bounded height');
    assert.ok(rows.calls.flex_1 && rows.calls.overflow_y_scrollbar,'Native wheel and thumb scrolling use the allotted height');
    assert.ok(byId(rows,'annotation-clear-all'),'The controls remain reachable inside the scroll area');
    assert.ok(byId(rows,'annotation-row-many-39'),'The scroll area contains the final row');
    click('annotation-row-many-39');
    assert.equal(viewer.notes.opened.id,'many-39');
    click('annotation-remove-many-39');
    assert.equal(viewer.notes.items.length,39);
    assert.equal(byId(render(),'annotation-row-many-39'),undefined);
    viewer.notes.items=saved[2];
    byId(render(),'file-document').calls.on_size_change[0]({width:saved[0],height:saved[1]},cx);
  };
  click('document-annotate');
  actionsAbove(render(),'html-preview');
  assert.deepEqual(openedNotes,['5'],'Entering annotation mode opens the displayed revision');
  assert.equal(requests.find(q=>q.action==='text').noteKey,'personal-files.notes.["lab","/reports/보고서.HTM"]');
  assert.ok(requests.filter(q=>q.action==='html-preview').every(q=>!q.noteKey),'Resizing an unannotated preview only captures the HTML');
  const firstNote={id:'1',number:1,page:'보고서.HTM',rect:{x:.1,y:.2,w:.3,h:.4},text:'first'};
  const secondNote={...firstNote,id:'2',number:2,text:'from a second window'};
  doc.notes.items=[firstNote];
  click('annotation-copy-all');
  assert.deepEqual(doc.notes.copied,[firstNote]);
  click('annotation-list-toggle');
  assert.ok(byId(render(),'html-preview'),'Opening the list leaves the document accessible');
  checkLongNoteList(doc,render,click,'보고서.HTM');
  resize(500,240); runTimers();
  assert.equal(captureCount(),7,'Opening the list scrolls the existing HTML image without reflowing its viewport');
  click('annotation-clear-all');
  assert.ok(walk(render(),el=>el.nodes.some(child=>typeof child==='string' && /1개.*삭제/.test(child))),
    'Confirmation identifies the count of the saved annotations being deleted');
  click('annotation-clear-cancel');
  assert.equal(doc.notes.clearRequests.length,0,'Cancellation never deletes saved annotations');
  doc.notes.draft={...firstNote,saved:false};
  doc.notes.input={value:()=> 'unsaved'};
  click('annotation-clear-all');
  assert.equal(byId(render(),'annotation-clear-confirm'),undefined,'An unsaved draft prevents bulk deletion');
  doc.notes.draft=null;
  doc.notes.saving=true;
  click('annotation-clear-all');
  assert.equal(byId(render(),'annotation-clear-confirm'),undefined,'An in-flight save prevents bulk deletion');
  doc.notes.saving=false;
  click('annotation-clear-all');
  doc.notes.items=[firstNote,secondNote];
  click('annotation-clear-confirm');
  assert.deepEqual(doc.notes.clearRequests,[JSON.stringify([firstNote])],
    'The store receives the original confirmation snapshot even if another window has added an annotation');
  doc.notes.detachedText='unsaved work from the previous revision';
  click('annotation-copy-draft');
  assert.equal(cx.copied,doc.notes.detachedText);

  checkingViewer=true;
  const pdf=new Viewer();
  pdf.initPage({source:'/reports/book.pdf',mode:'pdf'},cx);
  pdf.queuePages=()=>{};
  hasAnnotations=true;
  await pdf.readPdf(cx);
  assert.equal(requests.at(-1).noteKey,'personal-files.notes.[null,"/reports/book.pdf"]');
  assert.deepEqual(openedNotes,['5','5'],'Saved annotations are checked even when mode is off');
  await pdf.readPdf(cx);
  assert.deepEqual(openedNotes,['5','5'],'Repeated reads of the same revision do not reopen saved annotations');
  pdf.toggleNotes(cx);
  const pdfRender=()=>pdf.renderPage(cx);
  const pdfClick=id=>byId(pdfRender(),id).calls.on_click[0]({},cx);
  const pdfResize=(width,height)=>byId(pdfRender(),'pdf-scroll').calls.on_size_change[0]({width,height},cx);
  actionsAbove(pdfRender(),'pdf-scroll');
  byId(pdfRender(),'file-document').calls.on_size_change[0]({width:240,height:500},cx);
  assert.ok(walk(pdfRender(),el=>el.calls.flex_wrap && byId(el,'annotation-copy-all')),
    'The annotation toolbar wraps at narrow pane widths');
  pdfResize(240,307.5);
  pdf.moveTo(0,pdf.flow().pages[1].top+10,cx);
  const position=Array.from(pdf.anchor());
  pdfClick('annotation-list-toggle');
  pdfResize(240,142.5);
  const body=byId(pdfRender(),'pdf-scroll'), surface=byKind(body,'surface');
  assert.equal(surface.value.height,114,'PDF coordinates track the measured height after wrapping and opening the list');
  assert.equal(surface.value.width,192,'PDF hit targets keep the full pane width');
  assert.equal(byId(body,'pdf-scroll-track').calls.h[0],114,'The scrollbar and annotation surface use the same available height');
  assert.deepEqual(Array.from(pdf.anchor()),position,'Toggling the list preserves the visible page anchor');
  assert.ok(byId(pdfRender(),'annotation-rows').calls.overflow_y_scrollbar,'The list can scroll independently');
  checkLongNoteList(pdf,pdfRender,pdfClick,1);
  revision='6';
  await pdf.readPdf(cx);
  assert.deepEqual(openedNotes,['5','5','6'],'A new document revision reopens annotations once');
  pdf.toggleNotes(cx);
  revision='7'; failNotes=true; clock+=20000;
  pdf.checkForChanges(cx); await Promise.all([...jobs]);
  assert.equal(pdf.notes.failures,1);
  failNotes=false; clock+=20000;
  pdf.checkForChanges(cx); await Promise.all([...jobs]);
  assert.deepEqual(openedNotes.slice(-2),['7','7'],'A transient annotation read failure is retried with the mode closed');
  const noteReads=openedNotes.length;
  hasAnnotations=false; revision='8'; clock+=20000;
  pdf.checkForChanges(cx); await Promise.all([...jobs]);
  assert.equal(openedNotes.length,noteReads,'A previously cleared annotation store does not check unchanged or replacement bytes');

  const pollPdf=async()=>{
    clock+=20000;
    pdf.checkForChanges(cx);
    await Promise.all([...jobs]);
  };
  hasAnnotations=true; failNotes=true; revision='9';
  for (let i=0;i<8;i++) await pollPdf();
  assert.equal(openedNotes.filter(r=>r==='9').length,3,'Persistent annotation failures stop automatic reads after three attempts');
  failNotes=false;
  pdf.toggleNotes(cx);
  assert.equal(openedNotes.filter(r=>r==='9').length,4,'Manually reopening annotations retries the same bytes');
  assert.ok(pdf.notes.ready,'A manual retry can recover the annotation store');
  pdf.toggleNotes(cx);
  failNotes=true; revision='10';
  for (let i=0;i<8;i++) await pollPdf();
  assert.equal(openedNotes.filter(r=>r==='10').length,3,'A new revision gets its own finite retry budget');
  failNotes=false; revision='11';
  await pollPdf();
  assert.ok(pdf.notes.ready,'Changing the document resumes annotation loading after an exhausted budget');

  doc.playing=true;
  const playCommands=[];
  doc.play={session:'play',frame:png('old-play-frame',400,300,'5'),close() { this.frame=null; },open() {},
    push(command) { playCommands.push(command); }};
  doc.pausedFrame=doc.play.frame;
  assert.equal(byKind(render(),'image').value,'data/files/old-play-frame.png');
  byId(render(),'file-document').calls.on_size_change[0]({width:doc.width,height:doc.height+80},cx);
  resize(500,320);
  assert.deepEqual(playCommands.map(q=>[q.op,q.width,q.height]),[['resize',400,424]],
    'Making the pane taller updates live HTML even though opening the annotation list did not');
  textError=false; clock+=20000;
  cx.poll(cx); await Promise.all([...jobs]);
  assert.equal(byKind(render(),'image'),undefined,'A live HTML frame from the previous revision is removed before the new capture');
  assert.equal(byKind(render(),'surface'),undefined,'The viewer cannot attach annotations to a stale live frame');
  const fileRequests=requests.length;
  windowState={visible:false}; clock+=20000;
  cx.poll(cx); await Promise.all([...jobs]);
  assert.equal(requests.length,fileRequests,'A hidden window suspends periodic document polling');
  windowState={visible:true};
  cx.poll(cx); await Promise.all([...jobs]);
  assert.equal(requests.at(-1).action,'revision');
  assert.ok(requests.length>fileRequests,'Document polling resumes when the window is shown again');
  console.log('Annotation toolbar order, PDF viewport geometry, revision binding, bulk-delete confirmation and draft recovery passed');
}
const DocumentView = vm.runInNewContext(source + '\nDocumentView', {
  View: class {}, settings: () => ({zoom: appZoom}), pageAt, pageFlow, restorePosition, wheelPosition
});
const viewer = new DocumentView();
Object.assign(viewer, {width:1000, height:600, zoom:1, scroll:{x:0,y:1200},
  sizes:[[600,900],[600,900],[900,600]], queuePages() {}});
let stopped = 0;
const cx = {notify() {}, stop_propagation() { stopped++; }};
const cursor = {x:375,y:150};
const scroll = (dy, modifiers, lines) => viewer.wheel({
  delta:{x:0,y:dy}, delta_lines:lines, local_position:cursor, modifiers
}, cx);
function underCursor() {
  const flow = viewer.flow();
  const y = viewer.scroll.y + cursor.y/appZoom;
  const page = flow.pages[pageAt(flow, y)];
  return [(viewer.scroll.x + cursor.x/appZoom - 12)/page.width, (y-page.top)/page.height];
}
const before = underCursor();
scroll(84,{control:true},{x:0,y:3});
assert.equal(viewer.zoom,1.25);
assert.ok(underCursor().every((v,i)=>Math.abs(v-before[i])<1e-8));
scroll(-80,{control:true});
assert.equal(viewer.zoom,1);
for (let i=0;i<8;i++) scroll(84,{control:true},{x:0,y:3});
assert.equal(viewer.zoom,2);
const yBefore = viewer.scroll.y;
scroll(-25,{});
assert.equal(viewer.scroll.y,yBefore+20);
const xBefore = viewer.scroll.x;
scroll(-25,{shift:true});
assert.equal(viewer.scroll.x,xBefore+20);
assert.equal(viewer.scroll.y,yBefore+20);
for (let i=0;i<12;i++) scroll(-84,{control:true},{x:0,y:-3});
assert.equal(viewer.zoom,0.5);
scroll(0,{control:true});
assert.equal(viewer.zoom,0.5);
assert.equal(stopped,25);

viewer.zoom=1;
viewer.scroll.y=1200;
for (const lines of [3,3,12,30,-3,-12,-30]) {
  const previous=viewer.scroll.y;
  scroll(0,{}, {x:0,y:lines});
  assert.ok(Math.abs(viewer.scroll.y-previous+Math.sign(lines)*84/appZoom)<1e-6);
}
for (const lines of [.01,-.25,1,-1]) {
  const previous=viewer.scroll.y;
  scroll(0,{}, {x:0,y:lines});
  assert.ok(Math.abs(viewer.scroll.y-previous+lines*28/appZoom)<1e-6,'Preserve partial wheel steps');
}
const fine=viewer.scroll.y;
scroll(0.5,{});
assert.equal(viewer.scroll.y,fine-0.5/appZoom);
const beforeSpike=viewer.scroll.y;
scroll(2500,{});
assert.equal(viewer.scroll.y,beforeSpike-120/appZoom);
{
  let complete;
  viewer.request=()=>new Promise(resolve=>{complete=resolve;});
  const refresh=viewer.readPdf(cx);
  scroll(-30,{});
  const expected=viewer.scroll.y;
  complete({page:0,revision:[2],sizes:viewer.sizes,chars:[]});
  await refresh;
  assert.ok(Math.abs(viewer.scroll.y-expected)<1e-6,'A pending refresh must not undo user scrolling');
}

viewer.zoom = 1;
const raster = viewer.rasterWidth();
assert.ok(raster >= viewer.flow().pages[0].width*appZoom*2);
viewer.width = 1750;
assert.ok(viewer.rasterWidth() > raster);
viewer.zoom = 2;
assert.equal(viewer.rasterWidth(),4096);
// Page loading: one helper run per screenful, pages kept for scrolling back, and bounded retries.
const flowApi = await import('./document-flow.js');

// Run the same pointer handlers against both the window-wide and older viewport APIs.
for (const windowEvents of [true,false]) {
  const widgets=new Map();
  function element() {
    const calls={};
    const el=new Proxy({calls},{get(target,key) {
      if (key in target) return target[key];
      if (!windowEvents && String(key).startsWith('on_window_')) return undefined;
      return (...args)=>{
        if (key==='id') widgets.set(args[0],el);
        if (key==='when' && args[0]) args[1](el);
        calls[key]=args;
        return el;
      };
    }});
    return el;
  }
  const Page=vm.runInNewContext(source+'\nGroupPage',{
    View:class {},div:element,h_flex:element,v_flex:element,theme:()=>({}),settings:()=>({zoom:appZoom}),
    ...flowApi,checking:()=>true,NOTE_HEIGHT:116, wheelPosition
  });
  const page=new Page();
  const task={...cx,focus_handle:()=>({focus(){}})};
  page.initPage({source:'book.pdf',mode:'pdf'},task);
  page.sizes=Array(50).fill([600,800]);
  page.queuePages=()=>{};
  page.renderPage(task);
  const g=page.flow();
  const track=widgets.get('pdf-scroll-track');
  assert.ok(track,'The indicator needs a clickable track');
  const mouse=y=>({pressed_button:'left',local_position:{x:6,y:y*appZoom},position:{x:200,y:100+y*appZoom}});
  track.calls.on_mouse_down[1](mouse(g.viewportHeight/2),task);
  assert.ok(Math.abs(page.scroll.y-g.maxY/2)<1e-5);
  page.renderPage(task);
  const viewport=widgets.get('pdf-scroll').calls;
  const move=viewport[windowEvents?'on_window_mouse_move':'on_mouse_move'][0];
  const up=viewport[windowEvents?'on_window_mouse_up':'on_mouse_up'][1];
  move(mouse(g.viewportHeight-1),task);
  assert.equal(page.scroll.y,g.maxY);
  up(mouse(0),task);
  assert.equal(page.scroll.y,0);
  move(mouse(g.viewportHeight/2),task);
  assert.equal(page.scroll.y,0,'Releasing ends drag');
  page.renderPage(task);
  widgets.get('pdf-scroll-track').calls.on_mouse_down[1](mouse(5),task);
  assert.equal(page.scroll.y,0,'Grabbing the thumb off-center does not jump');
  page.renderPage(task);
  const active=widgets.get('pdf-scroll').calls;
  active[windowEvents?'on_window_mouse_move':'on_mouse_move'][0](mouse(55),task);
  assert.ok(page.scroll.y>0 && !page.selecting);
  if (windowEvents) {
    const y=page.scroll.y;
    active.on_window_mouse_move[0]({...mouse(130),pressed_button:undefined},task);
    assert.equal(page.scroll.y,y,'Re-entering after release outside the window must not move the page');
    assert.equal(page.scrollDrag,null);
  } else {
    active.on_hover[0](false,task);
    const y=page.scroll.y;
    active.on_mouse_move[0](mouse(99),task);
    assert.equal(page.scroll.y,y);
  }
}

// Values made inside the viewer's context compare by content.
const plain = value => JSON.parse(JSON.stringify(value));
function loader(pageCount, charsPerPage = 1) {
  const state = {requests:[], timers:[], pending:[], fail:new Set(), clock:1_000_000, revision:'1'};
  const Viewer = vm.runInNewContext(source + '\nDocumentView', {
    View: class {}, settings: () => ({zoom:1}), ...flowApi, jobId: () => 'job', Date: {now: () => state.clock},
    groupState: () => ({active:'doc'}), focused: () => ({tab:'tab'}),
    bridge: async request => {
      state.requests.push(request);
      if (request.pages.some(page => state.fail.has(page))) return {ok:false,code:'pdf',error:'render failed'};
      return {ok:true,revision:[state.revision],rendered:request.pages.map((page,i) => ({page,image:`page-${page}-${request.width}.png`,
        width:request.width,height:1,chars:request.chars[i] ? Array(charsPerPage).fill({t:'a',r:[0,0,1,1]}) : []}))};
    },
  });
  const view = new Viewer();
  Object.assign(view,{document:{source:'C:/docs/a.pdf',on:null,mode:'pdf'},cachedPdf:'C:/docs/a.pdf',revision:'1',
    width:1000,height:1900,zoom:1,scroll:{x:0,y:0},sizes:Array.from({length:pageCount},() => [600,800]),
    pages:new Map(),requestVersion:1,renderingPage:false,groupId:'group',documentId:'doc',viewerTab:'tab'});
  const cx = {notify() {}, stop_propagation() {}, spawn: fn => state.pending.push(fn(cx)),
    timer:{after: (ms,fn) => { state.timers.push({ms,fn}); return {cancel() {}}; }}};
  const settle = async () => { while (state.pending.length) await state.pending.shift(); };
  return {state,view,cx,settle};
}
{
  const {state,view,cx,settle} = loader(30);
  const flow = view.flow(), shown = flowApi.visiblePages(flow,0);
  assert.deepEqual(shown,[0,1],'This fixture shows two pages at the top');
  view.queuePages(cx); view.queuePages(cx);
  await settle();
  assert.deepEqual(plain(state.requests.map(r => r.pages)),[[0,1],[2],[3]],
    'Missing visible pages share one helper run, then two pages are read ahead one at a time');
  assert.deepEqual(plain(state.requests[0].chars),[true,true]);
  assert.equal(state.requests[0].action,'preview');
  view.moveTo(0,flow.pages[2].top,cx);
  await settle();
  assert.deepEqual(plain(state.requests.slice(3).map(r => r.pages)),[[4],[5]],'Pages read ahead are not rendered again on arrival');
  const before = state.requests.length;
  view.moveTo(0,0,cx);
  await settle();
  assert.equal(state.requests.length,before,'Scrolling back to kept pages starts no helper');
  assert.ok(view.pages.get(0).chars.length,'Kept pages still carry their text for selection');
  view.zoom = 2;
  view.queuePages(cx);
  await settle();
  const sharper = state.requests.slice(before);
  assert.deepEqual(plain(sharper[0].pages),[0]);
  assert.deepEqual(plain(sharper[0].chars),[false],'A sharper bitmap reuses the text already extracted');
  assert.ok(view.pages.get(0).chars.length);
  view.zoom = 1;
  for (let page = 0; page < 30; page++) { view.moveTo(0,flow.pages[page].top,cx); await settle(); }
  assert.ok(view.pages.size <= 12 + 3,'Only nearby pages are kept: ' + view.pages.size);
  assert.ok(view.pages.has(29) && !view.pages.has(0));
  const calm = state.requests.length;
  state.clock += 9*60*1000;
  view.queuePages(cx);
  await settle();
  assert.ok(state.requests.slice(calm).some(r => r.pages.includes(29)),'A page shown past its cache protection is asked for again');
}
{
  const {state,view,cx,settle} = loader(30);
  for (let page = 0; page < 30; page++) state.fail.add(page);
  view.queuePages(cx);
  await settle();
  assert.deepEqual(plain(state.requests.map(r => r.pages)),[[0,1],[2],[3]],'A broken helper is tried once per page, not in a loop');
  assert.equal(state.timers.length,1);
  const waits = [];
  while (state.timers.length) {
    const {ms,fn} = state.timers.shift();
    waits.push(ms);
    state.clock += ms;
    fn(cx);
    await settle();
  }
  assert.deepEqual(waits,[2000,8000,30000],'Visible pages are retried further apart, then left alone');
  const stopped = state.requests.length;
  assert.ok(stopped <= 3 + 3*3,'Retries stay bounded: ' + stopped);
  state.clock += 3600*1000;
  view.queuePages(cx);
  await settle();
  assert.equal(state.requests.filter(r => r.pages.includes(0)).length,4,'After the last retry a visible page waits for the person');
  state.fail.clear();
  view.startSelection({},cx);
  await settle();
  assert.ok(view.pages.has(0) && view.pages.has(1),'A click on the page loads it again');
}
{
  const {state,view,cx,settle} = loader(10,50000);
  // Cap this fixture's helper launches so a recurring prefetch fails promptly.
  cx.spawn = fn => { if (state.requests.length < 8) state.pending.push(fn(cx)); };
  view.queuePages(cx);
  await settle();
  assert.deepEqual(plain(state.requests.map(r => r.pages)),[[0,1],[2],[3]],
    'A dense prefetched page evicted by the character budget is requested once per viewport');
  assert.ok(!view.pages.has(3));
  view.moveTo(0,view.flow().pages[3].top,cx);
  await settle();
  assert.ok(view.pages.has(3),'An evicted page is loaded when it becomes visible');
}
{
  const {state,view,cx,settle} = loader(4);
  state.revision = '2';
  view.queuePages(cx);
  await settle();
  assert.equal(view.pages.size,0,'A bitmap of a file that changed meanwhile is not shown');
  assert.equal(state.timers.length,1,'It is retried, and the change poll reloads the document');
}
console.log('PDF scrolling, pointer-anchored Ctrl+wheel zoom, raster sizing, text selection and page loading passed');

// Exercise the native editor's documented value/change/focus API and the tab strip.
{
  const requests=[], jobs=[], warnings=[], persisted=[];
  const files=new Map();
  let platform='macos', clock=1_000_000, stopped=0, copied, activeEditor;
  let revisionReply, textReply, saveReply;
  function node(kind, value) {
    const state={kind,value,nodes:[],calls:{}};
    const el=new Proxy(state,{get(target,key) {
      if (key in target) return target[key];
      return (...args)=>{
        if (key==='when') { if (args[0]) args[1](el); }
        else if (key==='child') state.nodes.push(args[0]);
        else if (key==='children') state.nodes.push(...args[0]);
        else state.calls[key]=args;
        return el;
      };
    }});
    return el;
  }
  function walk(el, predicate) {
    if (!el || typeof el!=='object' || !el.nodes) return;
    if (predicate(el)) return el;
    for (const child of el.nodes) {
      const match=walk(child,predicate);
      if (match) return match;
    }
  }
  const byId=(tree,id)=>walk(tree,el=>el.calls.id?.[0]===id);
  const editor=tree=>walk(tree,el=>el.kind==='editor')?.value;
  const status=tree=>byId(tree,'document-edit-status')?.nodes.join('');
  const click=(tree,id)=>byId(tree,id).calls.on_click[0]({},cx);
  const key=(tree,stroke,is_held=false)=>byId(tree,'document-editor').calls.on_key_down[0]({keystroke:stroke,is_held},cx);
  const file=(path,editToken='capability-fixture',text='VALUE=initial\n')=>{
    files.set(path,{text,revision:['1'],editToken});
    return {id:path,source:path,name:path,mode:'document'};
  };
  const group={pane:'pane',tab:'tab',docs:[],active:null};
  const bridge=async query=>{
    requests.push(query);
    const current=files.get(query.source);
    if (query.action==='revision') return revisionReply ?? {ok:true,revision:current.revision};
    if (query.action==='text') return textReply ?? {ok:true,...current};
    if (query.action==='save-text') return saveReply ?? {ok:true,editToken:'next-capability',revision:['2']};
    throw Error('Unexpected request '+query.action);
  };
  const [Document,Page]=vm.runInNewContext(source+'\n[DocumentView,GroupPage]',{
    View:class{},jobId:()=>'fixture-job',bridge,checking:()=>false,focused:()=>({tab:'tab',pane:'pane'}),
    props:()=>({}),groupState:()=>group,fileDrag:()=>null,attachGroup:()=>'group',groupPaneFor:()=>group.pane,
    setDocumentDraft:(pane,id,protectedDraft)=>persisted.push({pane,id,protectedDraft}),
    choosePage:(_group,id)=>{group.active=id;persisted.push({active:id});},
    closePage:(_group,id)=>{group.docs=group.docs.filter(doc=>doc.id!==id);persisted.push({closed:id});},
    notify:warning=>warnings.push(warning),run(){},appWindow:()=>({platform}),Date:{now:()=>clock},
    theme:()=>({}),settings:()=>({zoom:1}),...flowApi,
    v_flex:()=>node('column'),h_flex:()=>node('row'),div:()=>node('div'),
    Button:{new:id=>node('button').id(id)},
    TextView:{markdown:(_id,text)=>node('markdown',text)},
    ScrollHandle:{new:()=>({scroll_to_item(){}})},Editor:{new:model=>node('editor',model)},
    EditorState:{new:({value,readonly,language})=>{
      const handlers=new Map();
      const model={readonly,language,value:()=>value,released:false,
        on:(event,callback)=>{handlers.set(event,callback);return true;},
        type(next){assert.ok(!readonly && !model.released);value=next;handlers.get('change')?.({},cx);},
        focus(){activeEditor?.blur();activeEditor=model;handlers.get('focus')?.({},cx);},
        blur(){if (activeEditor===model) activeEditor=null;handlers.get('blur')?.({},cx);},
        release(){model.released=true;return true;}};
      return model;
    }}
  });
  const cx={notify(){},stop_propagation(){stopped++;},write_to_clipboard(text){copied=text;},
    focus_handle:()=>({focus(){activeEditor?.blur();}}),spawn(fn){jobs.push(fn(cx));},
    timer:{every(){return {cancel(){}};},after(){return {cancel(){}};}},
    new(Type,fields){
      const page=new Type();page.init(fields,cx);
      return {page,set_props(p){page.update(p);},release(){this.released=true;return true;}};
    }};
  const flush=async()=>{while(jobs.length) await jobs.shift();};
  const load=async doc=>{
    group.active=doc.id;
    const page=new Page();page.init({...doc,groupId:'group',tab:'tab',pane:'pane'},cx);
    await flush();return page;
  };
  const renders=page=>page.renderPage(cx);
  for (const name of ['.env','.env.local','notes.MD','notes.markdown','notes.txt']) {
    const page=await load(file(name));
    const tree=renders(page);
    assert.equal(editor(tree)?.readonly,false,'An eligible bridge reply opens directly as a native editor for '+name);
    assert.ok(byId(tree,'document-save'),'An editable document has an explicit Save button');
    assert.ok(byId(tree,'document-editor'),'Only the editable source wraps keyboard saving');
    page.update({closing:true});
  }
  for (const doc of [file('large.txt',null),file('.env.',null),file('app.json')]) {
    const page=await load(doc);
    const tree=renders(page);
    assert.equal(editor(tree)?.readonly,true);
    assert.equal(byId(tree,'document-save'),undefined);
    assert.equal(byId(tree,'document-editor'),undefined);
    page.update({closing:true});
  }
  {
    const draft=await load(file('notes.md'));
    const sourceView=renders(draft);
    editor(sourceView).type('# unsaved 한글');
    click(sourceView,'markdown-toggle');
    assert.deepEqual([...draft.markdown],['# unsaved 한글'],'Preview uses the unsaved text');
    click(renders(draft),'markdown-toggle');
    assert.equal(editor(renders(draft)).value(),'# unsaved 한글');
    draft.update({closing:true});
  }
  const page=await load(file('secrets/.env'));
  let tree=renders(page), code=editor(tree);
  const actions=()=>requests.filter(q=>q.action==='save-text');
  const privateDraft='TEST_SECRET=한글\n';
  code.focus();
  let count=stopped;
  key(tree,'s');key(tree,'ctrl-s');key(tree,'cmd-shift-s');key(tree,'alt-s');
  assert.equal(stopped,count,'Normal typing and alternate shortcuts propagate through the editable wrapper');
  assert.equal(actions().length,0);
  code.type(privateDraft);
  tree=renders(page);
  assert.match(status(tree),/unsaved/i);
  let finishSave;
  saveReply=new Promise(resolve=>{finishSave=resolve;});
  key(tree,'cmd-s');key(tree,'cmd-s',true);click(tree,'document-save');
  assert.equal(actions().length,1,'The Mac shortcut, repeats and Save share one in-flight request');
  assert.deepEqual([actions()[0].editToken,actions()[0].text],['capability-fixture',privateDraft]);
  assert.match(status(renders(page)),/saving/i);
  const secondDraft=privateDraft+'CONTINUE=계속\n';
  code.type(secondDraft);
  finishSave({ok:true,editToken:'next-capability',revision:['2']});
  await flush();
  assert.equal(editor(renders(page)),code,'Saving keeps the native editor instance and its input state');
  assert.equal(code.value(),secondDraft);
  assert.match(status(renders(page)),/unsaved/i);
  platform='windows';
  saveReply={ok:true,editToken:'last-capability',revision:['3']};
  tree=renders(page); key(tree,'cmd-s'); key(tree,'ctrl-s'); await flush();
  assert.equal(actions().length,2,'Windows handles Ctrl+S and leaves the Windows key chord alone');
  assert.deepEqual([actions()[1].editToken,actions()[1].text],['next-capability',secondDraft]);
  assert.match(status(renders(page)),/saved/i);

  // A refresh can race a save and must never clear the editor or apply a stale result.
  let finishRevision;
  revisionReply=new Promise(resolve=>{finishRevision=resolve;});
  clock+=20_000;page.checkForChanges(cx);
  code.type('third draft');
  saveReply={ok:true,editToken:'new-capability',revision:['4']};
  click(renders(page),'document-save');
  await jobs.pop();
  finishRevision({ok:true,revision:['3']});await flush();
  assert.equal(code.value(),'third draft');
  assert.match(status(renders(page)),/saved/i);
  assert.equal(actions().length,3);

  code.type('new local draft');
  saveReply={ok:false,code:'edit_limit',error:'private fixture error payload'};
  click(renders(page),'document-save');await flush();
  assert.match(status(renders(page)),/256/);
  assert.ok(!status(renders(page)).includes('private fixture'));
  saveReply={ok:false,code:'edit_conflict'};
  click(renders(page),'document-save');await flush();
  assert.match(status(renders(page)),/changed on disk/i);
  click(renders(page),'document-copy-draft');
  assert.equal(copied,'new local draft');
  key(renders(page),'ctrl-s');
  assert.equal(actions().length,5,'A conflicted edit cannot try a stale token again');
  revisionReply=undefined;
  Object.assign(files.get('secrets/.env'),{text:'other process',editToken:'from-disk',revision:['9']});
  clock+=20_000;page.checkForChanges(cx);await flush();
  assert.equal(code.value(),'new local draft','Polling never replaces a conflicting draft');
  click(renders(page),'document-reload-text');
  assert.equal(code.value(),'new local draft','Closing a draft requires an explicit second click');
  textReply={ok:false,code:'unavailable'};
  click(renders(page),'document-reload-text');await flush();
  assert.equal(code.value(),'new local draft','A failed reload preserves the draft');
  textReply=undefined;
  click(renders(page),'document-reload-text');click(renders(page),'document-reload-text');await flush();
  assert.equal(editor(renders(page)).value(),'other process');
  page.update({closing:true});

  const changed=await load(file('poll.txt'));
  const changedEditor=editor(renders(changed));
  const disk={text:'external change',editToken:'already-on-disk',revision:['9']};
  files.set('poll.txt',disk);
  let finishRead;
  textReply=new Promise(resolve=>{finishRead=resolve;});
  clock+=20_000;changed.checkForChanges(cx);
  await Promise.resolve();await Promise.resolve();await Promise.resolve();
  assert.equal(requests.at(-1).action,'text','An idle editor can start a refresh after a disk change');
  changedEditor.focus();changedEditor.type(privateDraft);
  finishRead({ok:true,...disk});await flush();
  assert.equal(editor(renders(changed)),changedEditor);
  assert.equal(changedEditor.value(),privateDraft,'An external read already in flight preserves subsequent input');
  assert.match(status(renders(changed)),/changed on disk/i);
  click(renders(changed),'document-reload-text');
  textReply=new Promise(resolve=>{finishRead=resolve;});
  click(renders(changed),'document-reload-text');
  changedEditor.focus();changedEditor.type('계속 작성');
  finishRead({ok:true,...disk});await flush();
  assert.equal(changedEditor.value(),'계속 작성','Additional input cancels an earlier explicit reload');
  textReply=undefined;
  changed.update({closing:true});

  const pendingView=new Document();
  const pendingDoc=file('late-pane.md');
  group.pane=undefined;
  group.active=pendingDoc.id;
  group.docs=[pendingDoc];
  pendingView.initDocument(cx);
  pendingView.syncOpenViews(cx);await flush();
  const earlyEditor=editor(renders(pendingView.page.page));
  earlyEditor.type(privateDraft);
  group.pane='pane';
  pendingView.renderDocument(cx);
  assert.equal(pendingView.mountPending,true,'A late pane assignment schedules another sync');
  pendingView.syncOpenViews(cx);
  assert.equal(pendingView.page.page.viewerPane,'pane');
  assert.equal(editor(renders(pendingView.page.page)).value(),privateDraft);
  assert.deepEqual(persisted.at(-1),{pane:'pane',id:pendingDoc.id,protectedDraft:true});
  pendingView.close();
  assert.deepEqual(persisted.at(-1),{pane:'pane',id:pendingDoc.id,protectedDraft:false});
  const viewer=new Document();
  viewer.initDocument(cx);
  const main=file('personal/.env'), other=Array.from({length:5},(_,i)=>file(`other-${i}.txt`));
  group.docs=[main,...other];group.active=main.id;
  viewer.syncOpenViews(cx);await flush();
  const pageEntity=viewer.page;
  const draftEditor=editor(renders(pageEntity.page));
  draftEditor.focus();draftEditor.type(privateDraft);
  const draftUpdates=persisted.length;
  assert.deepEqual(persisted.at(-1),{pane:'pane',id:main.id,protectedDraft:true});
  draftEditor.type(privateDraft+'X');draftEditor.type(privateDraft);
  assert.equal(persisted.length,draftUpdates,'Typing in an already protected editor does not publish more metadata');
  click(viewer.renderDocument(cx),'close-file-tab-'+main.id);
  assert.ok(group.docs.includes(main),'The group × keeps a tab with unsaved text');
  assert.match(warnings.at(-1).title,/unsaved/i);
  for (const doc of other) { group.active=doc.id;viewer.syncOpenViews(cx);await flush(); }
  assert.equal(viewer.openViews.size,4,'Keeping a draft still bounds the cache after four tabs');
  assert.equal(viewer.openViews.get(main.id),pageEntity);
  group.active=main.id;viewer.syncOpenViews(cx);await flush();
  assert.equal(editor(renders(viewer.page.page)).value(),privateDraft);
  for (const doc of other.slice(0,3)) {
    group.active=doc.id;viewer.syncOpenViews(cx);await flush();
    editor(renders(viewer.page.page)).type(privateDraft);
  }
  group.active=other[3].id;viewer.syncOpenViews(cx);await flush();
  assert.equal(viewer.page,undefined,'All four draft slots stay protected when opening another file');
  assert.equal(viewer.openViews.size,4);
  group.active=main.id;viewer.syncOpenViews(cx);await flush();
  click(renders(viewer.page.page),'document-reload-text');
  click(renders(viewer.page.page),'document-reload-text');await flush();
  group.active=other[3].id;viewer.syncOpenViews(cx);await flush();
  assert.equal(viewer.page.page.document.source,other[3].source,'Discarding a draft frees a view slot');
  assert.ok(!JSON.stringify(persisted).includes(privateDraft));
  assert.ok(!JSON.stringify(persisted).includes('capability-fixture'));
  viewer.close();
  console.log('Native editor contract, scoped Mac/Windows save, conflict recovery and grouped drafts passed');
}

// Two independent pane runtimes share only the Herdr metadata store.
{
  const dragPath=process.argv[2] ? new URL('../../common/document-drag.js', (await import('node:url')).pathToFileURL(process.argv[2])) : new URL('./document-drag.js',import.meta.url);
  const dragCode=readFileSync(dragPath,'utf8').replace(/^import .*;$/gm,'').replace(/^export /gm,'');
  const mod=dragCode.includes('herdr-kit-pdf')?'herdr-kit-pdf':'personal-files';
  const state=new Map(),commands=[],timers=[],bodies=new Map(),panels=['a','b'].map(pane=>({pane,mod,tab:'tab'}));
  let serial=0;
  function el() {
    const node={childrenList:[],handlers:{}};
    const value=new Proxy(node,{get(o,k){
      if(k in o)return o[k];
      return (...args)=>{
        if(k==='when'){if(args[0])args[1](value);}
        else if(k==='child')o.childrenList.push(args[0]);
        else if(k==='id')o.name=args[0];
        else o.handlers[k]=args.at(-1);
        return value;
      };
    }});
    return value;
  }
  const find=(root,id)=>root?.name===id?root:root?.childrenList?.map(n=>find(n,id)).find(Boolean);
  const cx={stop_propagation(){},notify(){},focus_handle:()=>({focus(){}}),timer:{
    after(ms,fn){if(ms<=10)timers.push(fn);return {cancel(){}};},every(){return {cancel(){}};}},
    new(Type,p){
      const page=new Type();
      if(p.incoming)timers.push(()=>page.init(p,cx));
      else page.init(p,cx);
      return {page,set_props(p){page.update(p);},release(){}};
    },
    spawn(fn){jobs.push(fn(cx));},sleep:async()=>{await paint();}};
  const jobs=[],views=[];
  async function paint(){
    for(const v of views)v.renderDocument(cx);
    for(const task of timers.splice(0))task(cx);
    await Promise.resolve();
  }
  async function flush(){
    for(let i=0;i<18;i++){await paint();await Promise.resolve();}
    while(jobs.length)await jobs.shift();
    await paint();
  }
  function paneView(pane){
    const props={groupId:pane,mode:'group'};
    const context={View:class{},Date, checking:()=>false,jobId:()=>String(++serial),props:()=>props,
      shared:k=>structuredClone(state.get(k)),setShared:(k,v)=>state.set(k,structuredClone(v)),
      focused:()=>({tab:'tab',pane}),panes:()=>panels,spaces:()=>[{id:'space',active:true,tabs:[{active:true,id:'tab'}]}],
      run:(cmd,opts)=>commands.push([cmd,opts]),notify(){},settings:()=>({zoom:1}),theme:()=>({}),
      v_flex:el,h_flex:el,div:el,ScrollHandle:{new:()=>({scroll_to_item(){}})},
      bridge:async req=>req.action==='text'?{ok:true,text:'base',revision:['1'],editToken:'test-token'}:{ok:true,revision:['1']},
      prepareTabDraft:async data=>{bodies.set('ticket',structuredClone(data));return 'ticket';},
      takeTabDraft:async ticket=>{const v=bodies.get(ticket);bodies.delete(ticket);return v;},
      EditorState:{new:({value})=>{const h={};return {on:(k,f)=>h[k]=f,value:()=>value,
        type(v){value=v;h.change({},cx);},release(){}};}}};
    const api=vm.runInNewContext(dragCode+'\n'+source+'\n({DocumentView,attachGroup,groupState,routeDocument})',context);
    api.attachGroup(props,panels.find(p=>p.pane===pane));
    const v=new api.DocumentView();v.initDocument(cx);views.push(v);return {v,...api};
  }
  const a=paneView('a'),b=paneView('b');
  const file=name=>({mode:'document',source:'/tmp/'+name,name,on:null});
  for(const name of ['first.txt','second.txt'])a.routeDocument(file(name),'space','tab','a');
  b.routeDocument(file('third.txt'),'space','tab','b');
  await flush();
  const [first,second]=a.groupState('a').docs;
  const draft='local unsaved draft';
  a.v.page.page.code.type(draft);
  async function begin(legacy=false){
    const item=find(a.v.renderDocument(cx),'file-tab-'+second.id);
    assert.equal(typeof item.handlers.on_mouse_down,'function','Inner document tabs need a drag source');
    item.handlers.on_mouse_down({position:{x:30,y:4},click_count:1},cx);
    const handlers=a.v.renderDocument(cx).handlers;
    if(legacy)handlers.on_mouse_move({position:{x:80,y:5}},cx);
    else handlers.on_window_mouse_move({position:{x:80,y:5},pressed_button:'left'},cx);
    await paint();
  }
  const event={local_position:{x:2,y:4},bounds:{width:140,height:27}};
  await begin(true);
  find(a.v.renderDocument(cx),'file-tab-'+first.id).handlers.on_mouse_up(event,cx);
  await flush();
  assert.equal(a.groupState('a').docs[0].id,second.id);
  assert.equal(a.v.page.page.code.value(),draft);
  // A failed drop must not evict an annotation draft or a recovery buffer.
  const oldest=b.v.page;
  oldest.page.notes={draft:{text:'unfinished'}};
  for (const name of ['4.txt','5.txt','6.txt']){
    b.routeDocument(file(name),'space','tab','b');
    await flush();
  }
  const [,saving,recovery]=[...b.v.openViews.values()];
  saving.page.notes={saving:true};
  recovery.page.notes={detachedText:'recovery'};
  await begin();
  find(b.v.renderDocument(cx),'file-drop-middle').handlers.on_mouse_up(event,cx);
  await flush();
  assert.equal(a.v.page.page.code.value(),draft);
  assert.equal(b.v.openViews.size,4);
  assert.equal(oldest.page.closing,undefined);
  saving.page.notes=null;
  await begin();
  find(b.v.renderDocument(cx),'pane-file-tabs').handlers.on_mouse_up(event,cx);
  await flush();
  assert.ok(!a.groupState('a').docs.some(d=>d.id===second.id));
  assert.equal(b.groupState('b').active,second.id);
  assert.equal(b.v.page.page.code.value(),draft);
  assert.equal(b.v.page.page.editBaseline,'base');
  assert.equal(b.v.page.page.editDirty,true);
  assert.equal(saving.page.closing,true);
  assert.equal(oldest.page.closing,undefined);
  assert.equal(recovery.page.closing,undefined);
  assert.equal(bodies.size,0);
  assert.ok(!JSON.stringify([...state,commands]).includes(draft));
  assert.ok(!JSON.stringify([...state,commands]).includes('test-token'));
  for(const v of views)v.close();
  console.log('Document drag, reorder and protected draft transfer between isolated panes passed');
}
