import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';

const ids = new Map(), overlays = [], closed = [], jobs = [], shared = new Map(), bindings = [];
const splits = [], tasks = [], copied = [], opened = [];
const destinations = [], listed = [], listings = new Map();
const timers = [], written = [], bridgeReplies = [], gitCalls = [];
let focusedPane = null, listingRuns = 0, gitMock = null, layoutValue = null, windowActive = true, windowVisible = true;
let activeFocus = null;
let propsValue = {}, bridgeResult = {ok:true,path:'/download'}, stopped = 0, tid = 0, paints = 0, zoom = 1;
function element() {
  const handlers = {}, styles = {}, children = [];
  const proxy = new Proxy({handlers, styles, children}, {get(target, key) {
    if (key === 'handlers' || key === 'styles') return target[key];
    if (key === 'contents') return children;
    if (key === 'child') return value => { children.push(value); return proxy; };
    if (key === 'when') return (condition, build) => { if (condition) build(proxy); return proxy; };
    if (key === 'id') return id => { ids.set(id,proxy); return proxy; };
    if (key === 'key_context') return name => { handlers.context = name; return proxy; };
    if (key.startsWith('on_')) return (...args) => {
      const keyed = ['on_action','on_mouse_down','on_mouse_up'].includes(key);
      handlers[key + (keyed ? ':' + args[0] : '')] = args.at(-1);
      return proxy;
    };
    return (...args) => { styles[key] = args; return proxy; };
  }});
  return proxy;
}

const cx = {
  stop_propagation: () => stopped++, notify: () => paints++, spawn: fn => tasks.push(fn),
  timer: {every() {}, after(ms,fn) { timers.push({ms,fn}); return {cancel() {}}; }}, bind_keys: rows => bindings.push(...rows),
  write_to_clipboard: value => copied.push(value),
  focus_handle: () => ({focus() { activeFocus = this; }, is_focused() { return activeFocus === this; }})
};
const context = {
  console, Map, Set, Math, JSON, Date, Error, View:class {}, DocumentView:class {},
  ...vm.runInNewContext(fs.readFileSync(new URL('./document-drag.js',import.meta.url),'utf8')
    .replace(/^import .*;\r?\n/gm,'').replace(/^export /gm,'') + '\n;({fileDocument,movement})'),
  openDocument: (doc,_cx,pane) => { opened.push(doc.source); destinations.push(pane); },
  startDocumentDrag: (doc,side) => splits.push({doc,side}),
  div:element, svg:element, h_flex:element, v_flex:element,
  props: () => propsValue, checking: () => true, theme: () => new Proxy({}, {get: (_, token) => token}), settings: () => ({zoom}),
  shared: key => shared.get(key), setShared: (key,value) => shared.set(key,value),
  bridge: async q => { jobs.push(structuredClone(q)); return bridgeReplies.length ? bridgeReplies.shift() : bridgeResult; }, jobId: () => 'id-' + ++tid,
  appHome: () => 'C:/app', writeTextFile: async (...args) => { written.push(args); }, layout: () => layoutValue,
  openOverlay: q => overlays.push(q), closeOverlay: id => closed.push(id),
  uploadRequests: (paths,directory,on) => paths.map(source => ({action:'upload',source,directory,on})),
  InputState: {new: ({value}) => ({value:() => value, set_value(next) { value = next; }, on() {}, focus() {},
    set_selected_range(range) { this.selection = range; }})},
  Button: {new: id => element().id(id)}, Input: {new:element}, EditorState:{}, Editor:{}, notify() {},
  Progress: {new: id => element().id(id)}, ProgressTrack: {new:element}, ProgressIndicator: {new:element},
  spaces:() => [], panes:() => [], focused:() => focusedPane, window:() => ({platform:'windows',active:windowActive,visible:windowVisible}),
  machines:() => [{name:'lab',layout:'ready'},{name:'elsewhere',layout:'ready'}],
  exec: async (program,args,options) => {
    if (program === 'git') { gitCalls.push(args); return gitMock ? gitMock(args,options) : {code:1}; }
    assert.equal(program,'sh');
    // One program lists every folder it is given, each as its own section.
    listingRuns++;
    let stdout = '';
    for (const path of args.slice(3)) {
      listed.push([options.on,path]);
      const entries = listings.get(path);
      stdout += 'D\0' + (entries ? 1 : 0) + '\0' + (entries instanceof Error ? `E\0${entries.message}\0` :
        (entries || []).map(e => (e.dir?'d':'f') + '\0' + e.name + '\0').join(''));
    }
    return {code:0,stdout};
  }
};
const staged = process.argv[2];
const gitModule = staged && [
  path.resolve(path.dirname(staged),'git-program.js'),
  path.resolve(path.dirname(staged),'../../common/git-program.js'),
].find(candidate=>fs.existsSync(candidate));
const gitSource = fs.readFileSync(gitModule || new URL('./git-program.js',import.meta.url),'utf8')
  .replace(/^import .*;\r?\n/gm,'').replace(/^export /gm,'');
const source = fs.readFileSync(staged || new URL('./main.js',import.meta.url),'utf8')
  .replace(/^import .*;\r?\n/gm,'').replace('export default class Files','globalThis.Files = class Files');
vm.runInNewContext(gitSource + '\n' + source,context);
function view(p = {}) {
  propsValue = p;
  const instance = new context.Files();
  instance.init(p,cx);
  return instance;
}
function render(instance, p) {
  propsValue = p; ids.clear();
  return instance.render(cx);
}
function click(id, count = 1) {
  assert.ok(ids.has(id), 'Missing control ' + id);
  ids.get(id).handlers.on_click({click_count:count},cx);
}
function runKey(el, keys) {
  const row = bindings.find(b => b.keystroke === keys && b.context === el.handlers.context);
  assert.ok(row, 'Missing scoped binding ' + keys);
  const handler = el.handlers['on_action:' + row.action];
  assert.ok(handler, 'No handler for ' + keys);
  handler({},cx);
}
async function finish() {
  while (tasks.length) await tasks.shift()(cx);
}
const both = {transfer:true, pdf:true};
function panel(root = '/project', on = 'lab', features = both) {
  const props = {folder:root,on,...features}, file = view(props);
  Object.assign(file,{root,on,context:{key:JSON.stringify({cwd:root,on,space:'pinned'}),cwd:root,on},entries:new Map([
    ['',[{name:'folder',dir:true},{name:'a.pdf',dir:false}]], ['folder',[{name:'한글.txt',dir:false}]]
  ]),folders:new Set(['folder']),marks:{}});
  return {file,props};
}
function menuAt(host,id) {
  render(host.file,host.props);
  const right = ids.get(id)?.handlers['on_mouse_down:right'];
  assert.ok(right, 'Missing context menu on ' + id);
  right({},cx);
  const p = {...overlays.at(-1).props,overlay:'menu'};
  const menu = view(p), el = render(menu,p);
  return {p,menu,el};
}
function openDialog() {
  const p = {...overlays.at(-1).props,overlay:'dialog'};
  const instance = view(p);
  render(instance,p);
  return {instance,p};
}
function fileJob() {
  const p = {...overlays.at(-1).props,overlay:'job'};
  const worker = view(p);
  worker.work(cx); worker.work(cx);
  assert.equal(tasks.length,1,'A double click must start one request');
  return {p,worker};
}
const host = panel();
render(host.file,host.props);
ids.get('file-folder').handlers.on_drop({paths:['C:/local/a.txt']},cx);
assert.equal(overlays.at(-1).props.requests[0].directory,'/project/folder');
assert.equal(overlays.at(-1).props.requests[0].on,'lab');
assert.equal(stopped,1);
const oldRow = ids.get('file-a.pdf');
host.file.root = '/changed'; host.file.on = 'other';
oldRow.handlers['on_mouse_down:right']({},cx);
const snapshot = {...overlays.at(-1).props,overlay:'menu'};
const itemMenu = view(snapshot);
render(itemMenu,snapshot);
click('download');
const download = overlays.at(-1).props.requests[0];
assert.equal(download.source,'/project/a.pdf');
assert.equal(download.on,'lab');
assert.equal(download.choose,true,'Download… must ask where to save');
bridgeResult = {ok:true,cancelled:true};
const cancelled = fileJob();
await finish();
assert.equal(cancelled.worker.busy,false);
assert.equal([...shared.keys()].some(k => k.endsWith('.changed')),false);
cancelled.worker.work(cx);
assert.equal(tasks.length,0);
bridgeResult = {ok:true,path:'/download'};

const files = panel();
let popup = menuAt(files,'file-folder/한글.txt');
runKey(popup.el,'ctrl-enter');
assert.equal(splits.at(-1).side,'right');
assert.equal(splits.at(-1).doc.source,'/project/folder/한글.txt');
popup = menuAt(files,'file-folder/한글.txt');
runKey(popup.el,'alt-shift-c');
assert.equal(copied.at(-1),'/project/folder/한글.txt');
popup = menuAt(files,'file-folder/한글.txt');
runKey(popup.el,'ctrl-k ctrl-shift-c');
assert.equal(copied.at(-1),'folder/한글.txt');
popup = menuAt(panel('C:\\repo\\',null),'file-folder/한글.txt');
click('copy-path'); assert.equal(copied.at(-1),'C:\\repo\\folder\\한글.txt');
popup = menuAt(panel('C:/my/repo',null),'file-folder/한글.txt');
click('copy-path'); assert.equal(copied.at(-1),'C:\\my\\repo\\folder\\한글.txt');
popup = menuAt(panel('//share/work',null),'file-a.pdf');
click('copy-path'); assert.equal(copied.at(-1),'\\\\share\\work\\a.pdf');
popup = menuAt(panel('/'),'file-a.pdf');
click('copy-path'); assert.equal(copied.at(-1),'/a.pdf');

// Copy and cut transfer the selected file and never replace a collision.
popup = menuAt(files,'file-a.pdf'); runKey(popup.el,'ctrl-c');
popup = menuAt(files,'file-folder'); runKey(popup.el,'ctrl-v');
let work = fileJob(); await finish();
assert.equal(jobs.at(-1).action,'copy');
assert.equal(jobs.at(-1).directory,'/project/folder');
assert.equal(jobs.at(-1).source,'/project/a.pdf');
popup = menuAt(files,'file-folder/한글.txt'); runKey(popup.el,'ctrl-x');
const other = panel('/project','other');
popup = menuAt(other,'upload-root');
const before = overlays.length; click('paste'); assert.equal(overlays.length,before);
popup = menuAt(files,'files-tree'); click('paste');
bridgeResult = {ok:false,code:'exists',error:'File exists'};
work = fileJob(); await finish(); render(work.worker,work.p);
assert.equal(jobs.at(-1).action,'move'); assert.equal(jobs.at(-1).directory,'/project');
assert.ok(!ids.has('replace-file'));
bridgeResult = {ok:true,path:'/project/한글.txt'};
popup = menuAt(files,'upload-root'); click('paste');
work = fileJob(); await finish();
popup = menuAt(files,'upload-root');
const afterMove = overlays.length; click('paste'); assert.equal(overlays.length,afterMove);

// The dismissal and confirmation stay together in a fixed, right-aligned footer.
function checkFooter(dialog, ...buttonIds) {
  const footer = dialog.contents.at(-1);
  assert.ok('justify_end' in footer.styles && 'flex_none' in footer.styles,
    'Long dialog messages must leave space for the action row');
  assert.deepEqual(footer.contents.map(button => buttonIds.find(id => ids.get(id) === button)), buttonIds);
  const [first, second] = footer.contents;
  assert.ok(first.styles.h?.[0] >= 30, 'A modal action must have a visible click target');
  if (second) {
    assert.deepEqual(first.styles.h, second.styles.h, 'Dismissal and confirmation share a height');
    assert.notEqual(first.styles.border_color?.[0], second.styles.border_color?.[0],
      'The confirmation must be distinguishable from the dismissal before hovering');
  }
  return second || first;
}
const target = {source:'/project/a.pdf',name:'a.pdf',on:'lab',dir:false};
for (const mode of ['rename','delete']) {
  const p = {mode,target,transfer:true,overlay:'edit'};
  const instance = view(p);
  instance.error = 'A long error message. '.repeat(40);
  const confirm = checkFooter(render(instance,p),'cancel-change','confirm-' + mode);
  assert.equal(confirm.styles.border_color[0], mode === 'delete' ? 'ansi1' : 'solid');
}
const uploadProps = {mode:'job',overlay:'job',transfer:true,requests:[{action:'upload',source:'a.pdf',directory:'/project',job:'upload'}]};
const uploadJob = view(uploadProps);
bridgeResult = {ok:false,error:'Connection failed'};
uploadJob.work(cx);
checkFooter(render(uploadJob,uploadProps),'close-job','cancel-job');
assert.equal(ids.get('close-job').styles.disabled[0],true);
assert.equal(ids.get('cancel-job').styles.disabled[0],false,'A running transfer can be cancelled');
await finish();
checkFooter(render(uploadJob,uploadProps),'close-job','retry-file');
bridgeResult = {ok:false,code:'exists',error:'File exists'};
const beforeRetryPaint = paints;
click('retry-file');
assert.ok(paints > beforeRetryPaint, 'Retry must repaint before the location picker or helper returns');
await finish();
const replace = checkFooter(render(uploadJob,uploadProps),'close-job','replace-file');
assert.equal(replace.styles.border_color[0],'ansi1');
bridgeResult = {ok:true,path:'/project/a.pdf'}; click('replace-file'); await finish();
assert.equal(jobs.at(-1).overwrite,true);
checkFooter(render(uploadJob,uploadProps),'close-job');

popup = menuAt(files,'file-a.pdf'); runKey(popup.el,'f2');
let dialog = openDialog(); const beforeRename = jobs.length;
assert.equal(jobs.length,beforeRename);
dialog.instance.nameInput.set_value('b.pdf');
click('confirm-rename'); click('confirm-rename'); await finish();
assert.equal(jobs.length,beforeRename+1);
assert.equal(jobs.at(-1).action,'rename'); assert.equal(jobs.at(-1).name,'b.pdf');
popup = menuAt(files,'file-a.pdf'); runKey(popup.el,'delete');
const beforeDelete = jobs.length;
dialog = openDialog(); click('cancel-change'); await finish();
assert.equal(jobs.length,beforeDelete);
popup = menuAt(files,'file-a.pdf'); click('delete');
dialog = openDialog(); click('confirm-delete'); click('confirm-delete'); await finish();
assert.equal(jobs.length,beforeDelete+1);
assert.equal(jobs.at(-1).source,'/project/a.pdf');
assert.equal(jobs.at(-1).confirmed,true);
assert.equal(jobs.at(-1).is_directory,undefined,'File deletion keeps the original helper request');

const folderHost = panel('C:/project','lab');
folderHost.file.entries.get('').push({name:'folder.v1',dir:true},{name:'junction',dir:true,link:true});
folderHost.file.entries.get('folder').push({name:'nested',dir:true});
folderHost.file.folders.add('junction');
folderHost.file.entries.set('junction',[{name:'outside',dir:true}]);
popup = menuAt(folderHost,'file-folder.v1');
assert.ok(ids.has('rename') && ids.has('delete') && ids.has('cut'),'Selected folders offer edit actions');
click('rename');
dialog = openDialog();
assert.equal(dialog.instance.nameInput.selection.end,'folder.v1'.length,'The entire folder name is selected');
assert.equal(dialog.instance.nameInput.value(),'folder.v1');
dialog.instance.nameInput.set_value('자료.v2');
bridgeResult = {ok:false,code:'exists',error:'The destination exists.'};
click('confirm-rename'); await finish();
assert.equal(dialog.instance.error,bridgeResult.error,'A naming collision keeps the dialog open');
assert.equal(dialog.instance.nameInput.value(),'자료.v2');
assert.deepEqual(jobs.at(-1),{
  action:'rename', source:'C:\\project\\folder.v1', on:'lab', job:jobs.at(-1).job, name:'자료.v2',
  is_directory:true, source_root:'C:/project'
});
bridgeResult = {ok:true,path:'C:\\project\\자료.v2'};
click('confirm-rename'); await finish();
assert.equal(closed.at(-1),'dialog');

popup = menuAt(folderHost,'file-folder'); click('delete');
dialog = openDialog();
const deletion = dialogText(render(dialog.instance,dialog.p));
assert.match(deletion,/folder and everything in it/);
assert.match(deletion,/Recycle Bin/);
const beforeFolderDelete = jobs.length;
click('cancel-change'); await finish();
assert.equal(jobs.length,beforeFolderDelete,'Cancelling a folder deletion does not call the helper');
popup = menuAt(folderHost,'file-folder'); click('delete'); openDialog();
bridgeResult = {ok:true,path:'C:\\project\\folder'};
click('confirm-delete'); click('confirm-delete'); await finish();
assert.equal(jobs.length,beforeFolderDelete+1);
assert.deepEqual(jobs.at(-1),{
  action:'delete', source:'C:\\project\\folder', on:'lab', job:jobs.at(-1).job, confirmed:true,
  is_directory:true, source_root:'C:/project'
});

for (const id of ['upload-root','file-junction','file-junction/outside']) {
  popup = menuAt(folderHost,id);
  assert.ok(!ids.has('rename') && !ids.has('delete') && !ids.has('cut'),`Edit actions must be unavailable on ${id}`);
  const beforeProtectedKeys = overlays.length;
  runKey(popup.el,'delete'); runKey(popup.el,'f2'); runKey(popup.el,'ctrl-x');
  assert.equal(overlays.length,beforeProtectedKeys,'Shortcuts cannot edit protected folders');
}

popup = menuAt(folderHost,'file-folder'); click('cut');
for (const [host,id] of [
  [folderHost,'upload-root'],[folderHost,'file-folder'],[folderHost,'file-folder/nested'],[folderHost,'file-junction'],
  [panel('c:\\PROJECT\\FOLDER', 'lab'),'upload-root'],[panel('C:/else','other'),'upload-root']
]) {
  popup = menuAt(host,id);
  const beforeInvalidPaste = overlays.length;
  click('paste'); runKey(popup.el,'ctrl-v');
  assert.equal(overlays.length,beforeInvalidPaste,`Paste cannot move a folder to ${popup.p.target.source}`);
}
const destinationHost = panel('C:/else','lab');
popup = menuAt(destinationHost,'file-folder'); click('paste');
bridgeResult = {ok:false,code:'exists',error:'The destination exists.'};
work = fileJob(); await finish();
assert.equal(work.worker.error,bridgeResult.error,'A move conflict keeps the pending cut');
assert.match(dialogText(render(work.worker,work.p)),/Move folder/);
assert.deepEqual(jobs.at(-1),{
  action:'move',source:'C:\\project\\folder',on:'lab',directory:'C:\\else\\folder',
  is_directory:true,source_root:'C:/project',destination_root:'C:/else',job:jobs.at(-1).job
});
popup = menuAt(destinationHost,'file-folder'); runKey(popup.el,'ctrl-v');
bridgeResult = {ok:true,path:'C:\\else\\folder\\folder'};
work = fileJob(); await finish();
popup = menuAt(destinationHost,'file-folder');
const afterFolderMove = overlays.length;
click('paste');
assert.equal(overlays.length,afterFolderMove,'A successful folder move clears the pending cut');

// Deliver row events, then the bubbled panel event in its own coordinate space.
const drag = panel();
drag.file.entries.get('').push({name:'archive',dir:true});
const panelBox = {x:200,y:50,width:480,height:600};
function pointer(id, type, x, y) {
  const bounds = {x:208,y:y-10,width:450,height:40};
  const event = box => ({position:{x,y},local_position:{x:x-box.x,y:y-box.y},bounds:box});
  const initial = stopped;
  if (id !== 'files') ids.get(id).handlers[type]?.(event(bounds),cx);
  if (stopped === initial) ids.get('files').handlers[type]?.(event(panelBox),cx);
}
function drawDrag() { render(drag.file,drag.props); return ids.get('file-drag-label'); }
function highlighted(id) { return ids.get(id).styles.border_color?.[0] === 'accent'; }
const down = 'on_mouse_down:left', up = 'on_mouse_up:left', move = 'on_mouse_move';
function treeKey(keystroke, {scoped = true, held = false} = {}) {
  const tree = ids.get('files-tree');
  if (!tree.styles.track_focus[0].is_focused()) return false;
  const before = stopped;
  if (scoped && bindings.some(b => b.keystroke === keystroke && b.context === tree.handlers.context)) runKey(tree,keystroke);
  if (stopped === before) tree.handlers.on_key_down({key:keystroke.split('-').at(-1),keystroke,is_held:held},cx);
  return stopped > before;
}
function selectRow(id) {
  pointer(id,down,255,275);
  pointer(id,up,255,275);
  click(id);
}
async function checkTreeRename(root, name, source) {
  const host = panel(root,null);
  host.file.entries.get('').push({name,dir:false},{name:'protected',dir:true,link:true});
  render(host.file,host.props);
  const before = overlays.length;
  assert.equal(treeKey('f2'),false,'F2 outside the focused Files tree is available to the host');
  assert.equal(overlays.length,before);
  selectRow(`file-${name}`);
  assert.equal(treeKey('shift-f2'),false,'Shift+F2 stays available to the host');
  assert.equal(overlays.length,before);
  const beforeJobs = jobs.length;
  for (const scoped of [true,false]) {
    render(host.file,host.props);
    selectRow(`file-${name}`);
    const beforeOpen = overlays.length;
    assert.ok(treeKey('f2',{scoped}),'A clicked file receives F2 even without a scoped key binding');
    assert.equal(overlays.length,beforeOpen+1,'A single F2 opens exactly one rename dialog');
    assert.equal(overlays.at(-1).props.mode,'rename');
    assert.equal(overlays.at(-1).props.target.source,source);
    const {instance} = openDialog();
    assert.equal(instance.nameInput.value(),name);
    assert.equal(instance.nameInput.selection.end,name.lastIndexOf('.'));
    click('cancel-change');
  }
  assert.equal(jobs.length,beforeJobs,'Opening and cancelling F2 never renames a file');
  render(host.file,host.props);
  selectRow(`file-${name}`);
  const beforeHeld = overlays.length;
  assert.ok(treeKey('f2',{scoped:false,held:true}));
  assert.equal(overlays.length,beforeHeld,'A held F2 does not create another dialog');
  for (const id of ['upload-root','files-tree','file-protected']) {
    render(host.file,host.props);
    pointer(id,down,255,275);
    treeKey('f2'); treeKey('f2',{scoped:false});
    assert.equal(overlays.length,beforeHeld,`F2 cannot rename the selected ${id}`);
  }
  render(host.file,host.props);
  selectRow('file-folder');
  assert.ok(treeKey('f2',{scoped:false}));
  assert.equal(overlays.at(-1).props.target.dir,true,'F2 still renames an ordinary folder');
  openDialog(); click('cancel-change');
  await finish();
}
await checkTreeRename('C:/project','문서.txt','C:\\project\\문서.txt');
zoom = 2;
drawDrag();
pointer('file-folder/한글.txt',down,250,270);
pointer('files',move,252,270);
assert.ok(!drawDrag(), 'An ordinary click has no drag label');
pointer('file-archive',move,280,310);
let label = drawDrag();
assert.ok(label, 'Dragging a file renders its basename near the pointer');
assert.ok(label.contents.includes('한글.txt'));
assert.ok(highlighted('file-archive'));
const [left] = label.styles.left, [top] = label.styles.top;
assert.ok(left > 40 && left < 70 && top > 130 && top < 160, 'Label uses panel coordinates and app zoom');
const priorPaint = paints;
pointer('file-archive',move,292,318);
assert.ok(paints > priorPaint, 'Motion within one destination repaints the label');
label = drawDrag();
assert.equal(label.styles.left[0]-left,6);
assert.equal(label.styles.top[0]-top,4);
pointer('file-folder',move,270,235);
drawDrag();
assert.ok(!highlighted('file-folder') && !highlighted('file-archive'), 'Same parent is ineligible');
pointer('upload-root',move,322,120);
drawDrag();
assert.ok(highlighted('upload-root'));
pointer('files',move,670,640);
label = drawDrag();
assert.ok(label.styles.right[0] > 5 && label.styles.bottom[0] > 5, 'Panel edges keep the label inside');
assert.ok(!highlighted('upload-root'), 'Empty panel space clears the previous destination');
pointer('upload-root',move,322,120);
drawDrag();
pointer('upload-root',up,322,120);
assert.ok(!drawDrag() && !highlighted('upload-root'));
await finish();
assert.equal(jobs.at(-1).action,'move');
assert.equal(jobs.at(-1).source,'/project/folder/한글.txt');
assert.equal(jobs.at(-1).directory,'/project');

const beforeCancel = jobs.length, beforeSplit = splits.length;
pointer('file-a.pdf',down,255,275);
pointer('file-archive',move,290,310);
drawDrag();
ids.get('files').handlers.on_key_down({key:'escape'},cx);
assert.ok(!drawDrag() && !highlighted('file-archive'));
pointer('file-archive',up,290,310);
ids.get('file-a.pdf').handlers.on_click({},cx);
assert.equal(opened.length,0,'Releasing a cancelled drag does not open the file');
ids.get('files').handlers.on_hover(false,cx);
await finish();
assert.equal(jobs.length,beforeCancel);
assert.equal(splits.length,beforeSplit);
pointer('file-a.pdf',down,255,275);
pointer('file-archive',move,290,310);
drawDrag();
ids.get('files').handlers.on_hover(false,cx);
assert.ok(!drawDrag() && !highlighted('file-archive'));
assert.equal(splits.at(-1).doc.source,'/project/a.pdf','Leaving the panel retains split drag');
pointer('file-a.pdf',down,255,275);
pointer('file-a.pdf',up,255,275);
click('file-a.pdf');
assert.equal(opened.length,0,'A single click selects a PDF and keeps the tree active');
render(drag.file,drag.props);
assert.equal(ids.get('file-a.pdf').styles.bg[0],'selected');
runKey(ids.get('files-tree'),'delete');
assert.equal(overlays.at(-1).props.mode,'delete');
assert.equal(overlays.at(-1).props.target.source,'/project/a.pdf');
assert.equal(jobs.length,beforeCancel,'Del only opens the confirmation');
pointer('file-folder/한글.txt',down,255,275);
runKey(ids.get('files-tree'),'delete');
assert.equal(overlays.at(-1).props.target.source,'/project/folder/한글.txt','A key arriving before repaint acts on the latest selection');
pointer('file-folder',down,255,275);
const beforeFolderKey = overlays.length;
runKey(ids.get('files-tree'),'delete');
assert.equal(overlays.length,beforeFolderKey+1,'Del opens confirmation for the latest folder selection');
assert.equal(overlays.at(-1).props.target.source,'/project/folder');
assert.equal(overlays.at(-1).props.target.dir,true);
focusedPane = {pane:'pane-right',tab:'tab-1'};
render(drag.file,drag.props);
pointer('file-a.pdf',down,255,275);
pointer('file-a.pdf',up,255,275);
focusedPane = null;
click('file-a.pdf',2);
assert.equal(opened.at(-1),'/project/a.pdf','Double-click opens the selected PDF');
assert.equal(destinations.at(-1),'pane-right');
focusedPane = {pane:'pane-left',tab:'tab-1'};
pointer('file-folder/한글.txt',down,255,275);
pointer('file-folder/한글.txt',up,255,275);
click('file-folder/한글.txt');
focusedPane = null;
render(drag.file,drag.props);
assert.equal(drag.file.file ?? null,null,'Selecting text keeps it in the tree');
ids.get('files-tree').handlers.on_key_down({key:'enter',keystroke:'enter'},cx);
assert.equal(opened.at(-1),'/project/folder/한글.txt');
assert.equal(destinations.at(-1),'pane-left');
zoom = 1;

const refresh = panel();
render(refresh.file,refresh.props);
pointer('file-folder/한글.txt',down,255,275);
pointer('file-folder/한글.txt',up,255,275);
listings.set('/project',[{name:'folder',dir:true},{name:'new.txt',dir:false}]);
listings.set('/project/folder',[{name:'new-child.txt',dir:false}]);
click('files-refresh');
click('files-refresh');
click('files-refresh');
await finish();
render(refresh.file,refresh.props);
assert.deepEqual(listed,[
  ['lab','/project'],['lab','/project/folder'],
  ['lab','/project'],['lab','/project/folder']
],'Repeated refresh during a scan queues one more scan on the same machine');
assert.ok(ids.has('file-new.txt') && ids.has('file-folder/new-child.txt') && !ids.has('file-a.pdf'));
assert.equal(refresh.file.selected,null,'A file removed outside the app cannot be targeted by Del');
listings.set('/project',[]);
ids.get('files-tree').handlers.on_key_down({key:'f5',keystroke:'f5'},cx);
await finish();
render(refresh.file,refresh.props);
assert.ok(!ids.has('file-folder') && !refresh.file.folders.has('folder'));
assert.equal(refresh.file.error,null,'An externally removed expanded folder is skipped');
assert.equal(listingRuns,3,'Each refresh lists all of its folders with one program');

// A reported change reads only the shown folders it touches, after a pause.
const GIT = '\0git';
const touched = (paths,root,open) => { const found = context.changedFolders(paths,root,new Set(open)); return found && [...found]; };
assert.deepEqual(touched(['/project/src/a.txt','/project/src/app/deep/x'],'/project',['src','src/app']),['src']);
assert.deepEqual(touched(['/project/new.txt'],'/project',[]),['']);
assert.deepEqual(touched(['/project/src'],'/project',['src']),['','src'],'A changed folder is read with its parent');
assert.deepEqual(touched(['/project/node_modules/x/y.js','/project/build/out/a.o'],'/project',['src']),[],'Changes out of sight read nothing');
assert.deepEqual(touched(['/project/.git/index'],'/project',[]),[GIT],'A commit or stage only updates the marks');
assert.deepEqual(touched(['C:\\Project\\Src\\A.txt'],'c:/project',['Src']),['Src'],'Windows paths compare without case or slash style');
assert.equal(touched(['/project'],'/project',['src']),null,'The root itself means read everything');
assert.equal(touched(['/elsewhere/a'],'/project',[]),null);
const watched = panel();
listings.set('/project',[{name:'folder',dir:true},{name:'a.pdf',dir:false}]);
listings.set('/project/folder',[{name:'added.txt',dir:false}]);
let runs = listingRuns, seen = listed.length;
watched.file.noteChanges(['/project/node_modules/pkg/index.js'],watched.file.context,cx);
assert.equal(timers.length,0,'Nothing is scheduled for changes out of sight');
watched.file.noteChanges(['/project/folder/added.txt'],watched.file.context,cx);
watched.file.noteChanges(['/project/folder/other.txt'],watched.file.context,cx);
assert.equal(timers.length,1,'A burst of changes shares one reading');
assert.ok(timers[0].ms >= 50 && timers[0].ms <= 2000);
timers.shift().fn(cx);
await finish();
assert.deepEqual(listed.slice(seen),[['lab','/project/folder']],'Only the touched folder is listed');
assert.equal(listingRuns,runs+1);
render(watched.file,watched.props);
assert.ok(ids.has('file-folder/added.txt') && ids.has('file-a.pdf'));
runs = listingRuns;
const gitBefore = gitCalls.length;
watched.file.refresh(cx,false,new Set([GIT]));
await finish();
assert.equal(listingRuns,runs,'A change under .git lists no folder');
assert.ok(gitCalls.length > gitBefore,'It still asks Git for the marks');
listings.set('/project',[{name:'a.pdf',dir:false}]);
watched.file.refresh(cx,false,new Set(['']));
await finish();
assert.ok(!watched.file.folders.has('folder') && !watched.file.entries.has('folder'),'A folder removed outside the app closes');
timers.length = 0;

// Git marks are skipped where the repository's own config names programs for Git to run.
const repo = panel();
listings.set('/project',[{name:'a.pdf',dir:false}]);
const configured = {scope:'local',code:0};
gitMock = args => {
  if (args[0] === 'rev-parse') return {code:0,stdout:'/project\n'};
  if (args[0] === 'config') {
    if (configured.code === 129) return args.includes('--show-scope') ? {code:129,stdout:''} : {code:configured.scope === 'local' ? 0 : 1,stdout:''};
    return configured.code ? {code:configured.code,stdout:''} : {code:0,stdout:configured.scope + '\0filter.x.clean\nprogram\0'};
  }
  return {code:0,stdout:' M a.pdf\0'};
};
const statusRuns = () => gitCalls.filter(args => args.includes('status')).length;
let statuses = statusRuns();
repo.file.requestRefresh(cx); await finish();
render(repo.file,repo.props);
assert.equal(statusRuns(),statuses,'git status does not run under the repository\'s own filters');
assert.ok(ids.has('git-marks-off') && !repo.file.marks['/project/a.pdf']);
click('git-marks-off'); await finish();
render(repo.file,repo.props);
assert.equal(statusRuns(),statuses+1,'A repository the person trusts shows its marks');
assert.ok(!ids.has('git-marks-off'));
assert.equal(repo.file.marks['/project/a.pdf'],'M');
assert.ok(gitCalls.at(-1).includes('--ignore-submodules=dirty') && gitCalls.at(-1).includes('core.fsmonitor=false'));
shared.clear();
for (const [scope,code,runs] of [['global',0,1],['system',0,1],['worktree',0,0],['local',1,1],['local',128,0],['local',129,0],['global',129,1]]) {
  Object.assign(configured,{scope,code});
  statuses = statusRuns();
  repo.file.requestRefresh(cx); await finish();
  assert.equal(statusRuns()-statuses,runs,`config scope ${scope}, exit ${code}`);
}
gitMock = null; shared.clear();

// The tree is not read while its panel is out of sight.
const tree = (hidden,active,mod) => ({id:'root',children:[{id:'panel',hidden,children:[{id:'panel-body',type:'stack',active,
  children:[{id:'files',content:{mod}},{id:'changes'}]}]}]});
const ownMod = staged ? 'herdr-kit-files' : 'personal-files';
const side = view({transfer:true,pdf:true});
propsValue = {transfer:true,pdf:true};
layoutValue = tree(true,'files',ownMod); assert.equal(side.shown(),false);
layoutValue = tree(false,'changes',ownMod); assert.equal(side.shown(),false);
layoutValue = tree(false,'files',ownMod); assert.equal(side.shown(),true);
layoutValue = tree(true,'files','files'); assert.equal(side.shown(),true,'Another mod\'s Files block says nothing about this one');
layoutValue = null; assert.equal(side.shown(),true);
propsValue = {folder:'/pinned'}; layoutValue = tree(true,'files',ownMod); assert.equal(side.shown(),true);
const paced = panel();
propsValue = {transfer:true,pdf:true}; layoutValue = tree(true,'files',ownMod);
runs = listingRuns;
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs);
assert.equal(paced.file.stale,true,'A skipped reading is made up when the panel returns');
propsValue = paced.props; layoutValue = null;
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs+1);
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs+1,'Ticks between intervals read nothing');
paced.file.refreshedAt -= 10_000; windowActive = false;
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs+1,'An inactive window is read less often');
windowActive = true;
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs+2);
paced.file.quiet = 6; paced.file.refreshedAt -= 10_000;
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs+2,'A steady listing on another machine is read every 30 seconds');
paced.file.refreshedAt -= 20_000;
paced.file.tick(cx); await finish();
assert.equal(listingRuns,runs+3);
assert.equal(paced.file.quiet,7);

// Only the first of three listing batches may start if the tab changes while it is running.
for (const {root, on, program} of [
  {root:'/batch-a',on:'lab',program:'sh'},
  {root:'C:/batch-a',on:null,program:'powershell'},
]) {
  const scan = panel(root,on);
  const folders = Array.from({length:81},(_,i)=>({name:`dir-${i}`,dir:true}));
  scan.file.folders = new Set(folders.map(folder=>folder.name));
  listings.set(root,folders);
  const beforeSwitch = [], gitRoots = [], originalExec = context.exec;
  let unblock, started;
  const firstBatch = new Promise(resolve=>{ started = resolve; });
  context.exec = async (name,args,options) => {
    if (name === 'git') { gitRoots.push(options.cwd); return {code:1}; }
    const paths = program === 'sh' ? args.slice(3) :
      JSON.parse(decodeURIComponent(args[3].match(/unescapeDataString\('([^']+)'\)/i)[1]));
    const reply = program === 'sh' ? await originalExec(name,args,options) :
      {code:0,stdout:JSON.stringify(paths.map(folder=>({entries:listings.get(folder) ?? []})))};
    if (!paths[0].startsWith(root)) return reply;
    beforeSwitch.push(paths.length);
    if (beforeSwitch.length === 1) await new Promise(resolve=>{ unblock = resolve; started(); });
    return reply;
  };
  context.checking = () => false;
  scan.file.requestRefresh(cx);
  const abandoned = tasks.shift()(cx);
  await Promise.race([firstBatch,abandoned.then(()=>assert.fail(`First ${program} batch did not start: ${scan.file.error}`))]);
  const nextRoot = root.replace(/batch-a$/,'batch-b');
  listings.set(nextRoot,[{name:'next.txt',dir:false}]);
  render(scan.file,{...scan.props,folder:nextRoot});
  await finish();
  unblock();
  await abandoned;
  assert.deepEqual(beforeSwitch,[40],`${program} skips later batches after the tab switches`);
  assert.ok(!gitRoots.includes(root),`${program} skips Git on the abandoned tab`);
  context.exec = originalExec;
  context.checking = () => true;
}

// Hidden windows defer both scheduled folder updates and polling until restored.
{
  const background = panel('/hidden-window');
  propsValue = background.props;
  listings.set('/hidden-window',[{name:'visible-again.txt',dir:false}]);
  background.file.noteChanges(['/hidden-window/new.txt'],background.file.context,cx);
  windowVisible = false;
  const beforeHidden = listingRuns;
  timers.shift().fn(cx);
  background.file.noteChanges(['/hidden-window/other.txt'],background.file.context,cx);
  background.file.refreshedAt -= 100_000;
  background.file.tick(cx);
  await finish();
  assert.equal(listingRuns,beforeHidden,'A hidden window does not start background folder reads');
  assert.equal(timers.length,0,'A hidden window does not arm new watch refreshes');
  windowVisible = true;
  context.checking = () => false;
  render(background.file,background.props);
  await finish();
  render(background.file,background.props);
  assert.ok(ids.has('file-visible-again.txt'),'Showing the window catches up on skipped changes');
  context.checking = () => true;
}

// Return to a recently shown tree before the reread has even started.
{
  const originalChecking = context.checking;
  const originalSpaces = context.spaces;
  const originalMachines = context.machines;
  const realClock = context.Date;
  let now = Date.now();
  context.Date = {now: () => now};
  let space;
  context.spaces = () => [space];
  function focus(tab, cwd, machine = 'lab', id = 'file-session') {
    space = {id,machine,active:true};
    focusedPane = {space:id,tab,pane:`${tab}-pane`,terminal:`${machine}/${tab}`,cwd};
  }
  const p = {transfer:true,pdf:true};
  listings.set('/tab-a',[{name:'src',dir:true},{name:'first.txt',dir:false}]);
  listings.set('/tab-a/src',[{name:'child.txt',dir:false}]);
  listings.set('/tab-b',[{name:'second.txt',dir:false}]);
  focus('a','/tab-a');
  context.checking = () => false;
  const file = view(p);
  await finish();
  render(file,p);
  click('file-src');
  await finish();
  render(file,p);
  assert.ok(ids.has('file-src/child.txt'));

  focus('b','/tab-b');
  render(file,p);
  assert.ok(!ids.has('file-first.txt'),'A tab with a different folder starts with no rows from the previous tab');
  await finish();
  render(file,p);
  assert.ok(ids.has('file-second.txt'));

  listings.set('/tab-a',[{name:'src',dir:true},{name:'new.txt',dir:false}]);
  focus('a','/tab-a');
  render(file,p);
  assert.ok(ids.has('file-first.txt') && ids.has('file-src/child.txt'),'Returning to a recent tab draws its previous tree immediately');
  assert.ok(!ids.has('file-second.txt'));
  assert.ok(ids.has('files-cached-status'),'A temporary listing indicates it is being refreshed');
  const warmRow = ids.get('file-first.txt');
  const previousOverlays = overlays.length;
  warmRow.handlers['on_mouse_down:right']?.({},cx);
  assert.equal(overlays.length,previousOverlays,'Unverified rows cannot open file actions');
  warmRow.handlers['on_mouse_down:left']?.({position:{x:0,y:0}},cx);
  runKey(ids.get('files-tree'),'f2');
  assert.equal(overlays.length,previousOverlays,'An unverified file cannot be selected for renaming');
  const drop = {paths:['C:/example/item.txt']}, beforeDrop = stopped;
  ids.get('file-src').handlers.on_drop?.(drop,cx);
  if (stopped === beforeDrop) ids.get('files-tree').handlers.on_drop(drop,cx);
  assert.equal(overlays.length,previousOverlays,'Dropping onto an unverified folder cannot upload to it or the root');
  await finish();
  warmRow.handlers['on_mouse_down:right']?.({},cx);
  assert.equal(overlays.length,previousOverlays,'An event queued on an unverified row stays inert after refresh');
  render(file,p);
  assert.ok(ids.has('file-new.txt') && !ids.has('file-first.txt'),'The reread replaces the previous rows');
  assert.ok(!ids.has('files-cached-status'));

  focus('b','/tab-b');
  render(file,p);
  await finish();
  listings.set('/tab-a',[{name:'src',dir:true},{name:'partial.txt',dir:false}]);
  listings.set('/tab-a/src',new Error('The subfolder is unreadable'));
  focus('a','/tab-a');
  render(file,p);
  assert.ok(ids.has('file-src/child.txt'));
  await finish();
  const partial = render(file,p);
  assert.ok(ids.has('file-partial.txt') && !ids.has('file-src/child.txt'),'A child failure keeps the verified root and removes old child rows');
  assert.match(dialogText(partial),/The subfolder is unreadable/);
  listings.set('/tab-a/src',[{name:'child.txt',dir:false}]);

  // Let a listing outlive two switches and finish after the latest listing for the same tab.
  focus('b','/tab-b');
  render(file,p);
  await finish();
  listings.set('/tab-a',[{name:'late.txt',dir:false}]);
  const run = context.exec;
  let releaseOldListing, oldListingStarted;
  const waitingForOldListing = new Promise(resolve=>{ oldListingStarted = resolve; });
  context.exec = async (...args) => {
    const reply = await run(...args);
    if (args[0] !== 'sh' || args[1][3] !== '/tab-a' || releaseOldListing) return reply;
    return new Promise(resolve=>{
      releaseOldListing = () => resolve(reply);
      oldListingStarted();
    });
  };
  focus('a','/tab-a');
  render(file,p);
  const oldListing = tasks.shift()(cx);
  await waitingForOldListing;
  focus('b','/tab-b');
  render(file,p);
  await finish();
  listings.set('/tab-a',[{name:'new.txt',dir:false}]);
  focus('a','/tab-a');
  render(file,p);
  await finish();
  releaseOldListing();
  await oldListing;
  render(file,p);
  assert.ok(ids.has('file-new.txt') && !ids.has('file-late.txt'),'A delayed listing from the previous visit cannot replace the current tree');
  context.exec = run;

  // Only the root is open, so a root-only watch update verifies the whole visible tree.
  listings.set('/tab-a',[{name:'root-watch.txt',dir:false}]);
  file.noteChanges(['/tab-a/root-watch.txt'],file.context,cx);
  timers.shift().fn(cx);
  await finish();
  focus('b','/tab-b');
  render(file,p);
  await finish();
  focus('a','/tab-a');
  render(file,p);
  assert.ok(ids.has('file-root-watch.txt'),'A watch that refreshed the entire open tree allows immediate return');
  listings.set('/tab-a',[{name:'new.txt',dir:false}]);
  await finish();

  focus('other','/tab-a','elsewhere','file-session');
  render(file,p);
  assert.ok(!ids.has('file-new.txt'),'The same path on another machine cannot use those rows');
  await finish();
  focus('other','/tab-a','lab','different-space');
  render(file,p);
  assert.ok(!ids.has('file-new.txt'),'The same path in another space starts without a saved listing');
  await finish();

  now += 61_000;
  focus('a','/tab-a');
  render(file,p);
  assert.ok(!ids.has('file-new.txt'),'The saved tree expires while away');
  await finish();

  focus('b','/tab-b');
  render(file,p);
  await finish();
  listings.delete('/tab-a');
  focus('a','/tab-a');
  render(file,p);
  assert.ok(ids.has('file-new.txt'));
  await finish();
  render(file,p);
  assert.ok(!ids.has('file-new.txt'),'A failed reread removes the temporary rows');
  listings.set('/tab-a',[{name:'delete-me.txt',dir:false}]);
  click('files-refresh');
  await finish();
  focus('b','/tab-b');
  render(file,p);
  await finish();
  listings.set('/tab-a',[{name:'after-delete.txt',dir:false}]);
  shared.set(staged ? 'herdr-kit-files.changed' : 'personal-files.changed',
    {id:'known-file-deletion',source:'/tab-a/delete-me.txt',on:'lab',isDirectory:false});
  render(file,p);
  await finish();
  focus('a','/tab-a');
  render(file,p);
  assert.ok(!ids.has('file-delete-me.txt'),'An observed change invalidates temporary rows for the affected machine');
  await finish();
  shared.clear();
  render(file,p);
  await finish();

  focus('b','/tab-b','elsewhere');
  render(file,p);
  await finish();
  context.machines = () => [{name:'lab',layout:'unavailable'},{name:'elsewhere',layout:'ready'}];
  focus('a','/tab-a');
  render(file,p);
  assert.ok(!ids.has('file-after-delete.txt'),'An unavailable machine cannot display previously listed filenames');
  await finish();

  context.checking = originalChecking;
  context.spaces = originalSpaces;
  context.machines = originalMachines;
  context.Date = realClock;
  focusedPane = null;
}

// A cold listing can paint while the repository check is still running.
const slowGit = panel('/waiting-for-git');
slowGit.file.entries.clear();
slowGit.file.folders.clear();
listings.set('/waiting-for-git',[{name:'ready.txt',dir:false}]);
let finishGit, gitStarted;
const waitingForGit = new Promise(resolve=>{ gitStarted = resolve; });
gitMock = () => new Promise(resolve=>{ finishGit = resolve; gitStarted(); });
slowGit.file.refresh(cx);
const beforeListingPaint = paints;
const scanning = tasks.shift()(cx);
await waitingForGit;
assert.ok(paints > beforeListingPaint,'A ready file list is painted without waiting on Git');
render(slowGit.file,slowGit.props);
assert.ok(ids.has('file-ready.txt'));
finishGit({code:1});
await scanning;
gitMock = null;

// A long transfer continues across helper runs, can be cancelled, and resumes after an interruption.
const jobPath = staged ? '/data/herdr-mod-kit/files/jobs/' : '/data/personal-files/jobs/';
async function reportProgress(worker, snapshot) {
  context.readTextFile = async path => path === 'C:/app' + jobPath + worker.queue[worker.index].job + '.json'
    ? JSON.stringify(snapshot) : null;
  await worker.pollProgress(cx);
}
function checkMeter(dialog, percent, bytes) {
  const meter = ids.get('transfer-progress');
  assert.ok(meter, 'A transfer with a known total must draw a progress bar');
  assert.ok(dialogText(dialog).includes(percent + '% · ' + bytes), 'The status must show the transferred and total bytes');
  assert.equal(meter.styles.value[0],percent);
  assert.equal(meter.contents[0].contents[0].styles.w[0],percent + '%','The fill and percentage must agree');
}
function checkNoMeter(dialog, message) {
  assert.match(dialogText(dialog), message);
  assert.doesNotMatch(dialogText(dialog), /%|NaN|Infinity/);
  assert.ok(!ids.has('transfer-progress'), 'Only a measured transfer can show a percentage');
}
const longProps = {mode:'job',overlay:'long',transfer:true,requests:[{action:'upload',source:'big.bin',directory:'/project',on:'lab',job:'long'}]};
function longJob(...replies) {
  bridgeReplies.push(...replies);
  const worker = view(longProps);
  worker.work(cx);
  return worker;
}
{
  const job = view(longProps);
  let polling = false;
  const timer = {every(ms) {
    assert.equal(ms,250);
    polling = true;
    return {cancel() { polling = false; }};
  }};
  job.work({...cx,timer});
  assert.ok(polling,'Start the progress timer when a transfer runs');
  await finish();
  assert.equal(polling,false,'Stop the timer before the completed dialog closes');
}
bridgeResult = {ok:true,path:'/project/big.bin'};
let sent = jobs.length;
let long = longJob({ok:true,partial:true,resume:{offset:1}},{ok:true,partial:true,resume:{offset:2}});
await finish();
assert.deepEqual(jobs.slice(sent).map(q => q.resume),[undefined,{offset:1},{offset:2}],'Each run continues from the last');
assert.equal(long.index,1);
long = longJob({ok:false,code:'cancelled',error:'Transfer cancelled.'});
await reportProgress(long,{done:9,total:12});
checkMeter(render(long,longProps),75,'9 B / 12 B');
click('cancel-job'); click('cancel-job');
assert.equal(written.length,1,'Cancel is asked once');
assert.deepEqual(written[0],['C:/app' + jobPath + 'long.cancel','1',null]);
checkNoMeter(render(long,longProps),/Cancelling/);
assert.equal(ids.get('cancel-job').styles.disabled[0],true);
await finish();
assert.ok(render(long,longProps).contents[0].contents.includes('Cancelled'));
assert.equal(long.busy,false);
long.work(cx);
assert.equal(tasks.length,0,'A cancelled transfer does not start again');
sent = jobs.length;
long = longJob({ok:true,partial:true,resume:{offset:3}});
long.cancelling = true;
await finish();
assert.deepEqual(jobs.slice(sent).map(q => q.action),['upload','discard'],'Without the cancel file, the staged part is removed between runs');
assert.deepEqual(jobs.at(-1).resume,{offset:3});
assert.equal(long.result.cancelled,true);
{
  const batchProps = {...longProps,requests:[
    {action:'upload',source:'one.bin',directory:'/project',on:'lab',job:'one'},
    {action:'upload',source:'two.bin',directory:'/project',on:'lab',job:'two'}
  ]};
  let completeFirst;
  bridgeReplies.push(new Promise(resolve => { completeFirst = resolve; }));
  const worker = view(batchProps);
  const before = jobs.length;
  worker.work(cx);
  const running = finish();
  render(worker,batchProps);
  click('cancel-job');
  completeFirst({ok:true,path:'/project/one.bin'});
  await running;
  assert.deepEqual(jobs.slice(before).map(q=>q.source),['one.bin'],'Cancel does not start the next upload');
  assert.equal(worker.result.path,'/project/one.bin','The completed transfer keeps its success result');
  assert.match(dialogText(render(worker,batchProps)),/1 of 2 operations completed/);
}
long = longJob({ok:false,code:'connection',error:'Link dropped',resume:{offset:5}});
await reportProgress(long,{done:5,total:10});
checkMeter(render(long,longProps),50,'5 B / 10 B');
let finishOldRead;
context.readTextFile = () => new Promise(resolve => { finishOldRead=resolve; });
const latePoll = long.pollProgress(cx);
await finish();
checkNoMeter(render(long,longProps),/Link dropped/);
click('retry-file');
checkNoMeter(render(long,longProps),/Connecting/);
finishOldRead(JSON.stringify({done:8,total:10}));
await latePoll;
checkNoMeter(render(long,longProps),/Connecting/);
await reportProgress(long,{done:6,total:10});
checkMeter(render(long,longProps),60,'6 B / 10 B');
await finish();
assert.deepEqual(jobs.at(-1).resume,{offset:5},'Retry continues an interrupted transfer');
assert.equal(long.index,1);
long = longJob({ok:false,code:'connection',error:'Link dropped',resume:{offset:7}});
await finish();
render(long,longProps);
sent = jobs.length;
click('close-job'); await finish();
assert.deepEqual(jobs.slice(sent).map(q => [q.action,q.resume?.offset,q.on]),[['discard',7,'lab']],'Closing removes what an interrupted transfer staged');
assert.equal(closed.at(-1),'long');
long = longJob({ok:false,code:'transfer',error:'Upload verification failed'});
await finish();
render(long,longProps);
sent = jobs.length;
click('close-job');
assert.equal(jobs.length,sent,'Nothing is staged after a failure that cannot continue');
bridgeResult = {ok:true,path:'/download'};

const windows = panel('C:\\project\\',null);
render(windows.file,windows.props);
pointer('file-a.pdf',down,255,275);
pointer('files',move,285,295);
ids.get('files').handlers.on_hover(false,cx);
assert.equal(splits.at(-1).doc.source,'C:\\project\\a.pdf','Dragging and opening use the same path at a Windows root');

if (staged) {
  popup = menuAt(panel('/project','lab',{pdf:true}),'file-a.pdf');
  assert.ok(ids.has('open-side') && !ids.has('cut') && !ids.has('download'));
  const transfer = panel('/project','lab',{transfer:true});
  popup = menuAt(transfer,'file-a.pdf');
  assert.ok(ids.has('cut') && !ids.has('open-side'));
  render(transfer.file,transfer.props);
  pointer('file-a.pdf',down,255,275);
  pointer('file-folder',move,290,310);
  render(transfer.file,transfer.props);
  assert.ok(ids.has('file-drag-label') && highlighted('file-folder'));
  const splitCount = splits.length;
  ids.get('files').handlers.on_hover(false,cx);
  render(transfer.file,transfer.props);
  assert.ok(!ids.has('file-drag-label') && !highlighted('file-folder'));
  assert.equal(splits.length,splitCount,'Transfer alone does not start a document split');
  const disabled = panel('/project','lab',{});
  render(disabled.file,disabled.props);
  assert.ok(!ids.get('file-a.pdf').handlers['on_mouse_down:right']);
  assert.ok(!ids.has('upload-root'));
  assert.ok(ids.has('files-refresh'),'Refresh also works without transfer or document features');
  pointer('file-a.pdf',down,255,275);
  click('file-a.pdf',2);
  assert.equal(disabled.file.file,'a.pdf','With PDF disabled, opening retains the built-in inline preview');
  await finish();
}
// Creation uses the chosen folder even when it is collapsed, and shows errors in the name dialog.
const creationHost = panel();
creationHost.file.folders.clear();
popup = menuAt(creationHost,'file-folder');
// At native popup scale each folder action and the upload hint need room.
const folderMenuHeight = overlays.at(-1).height;
assert.ok(folderMenuHeight >= 350 && popup.el.styles.h[0] >= 350, 'The folder upload hint must fit below all eight actions');
click('new-file');
dialog = openDialog();
assert.equal(dialog.p.target.source,'/project/folder');
assert.equal(dialog.instance.nameInput.value(),'');
let priorRequests = jobs.length;
for (const invalid of ['', '.', '../escape', 'nested/file']) {
  dialog.instance.nameInput.set_value(invalid);
  click('confirm-new-file');
  assert.ok(dialog.instance.error);
}
await finish();
assert.equal(jobs.length,priorRequests);
dialog.instance.nameInput.set_value('새 파일.txt');
bridgeResult = {ok:false,code:'exists',error:'This name already exists.'};
const closeCount = closed.length;
click('confirm-new-file'); await finish();
assert.equal(closed.length,closeCount);
assert.equal(dialog.instance.error,bridgeResult.error);
assert.equal(dialog.instance.nameInput.value(),'새 파일.txt');
bridgeResult = {ok:true,path:'/project/folder/빈 파일.txt'};
dialog.instance.nameInput.set_value('빈 파일.txt');
click('confirm-new-file'); click('confirm-new-file'); await finish();
assert.equal(jobs.length,priorRequests+2);
assert.deepEqual(jobs.at(-1),{action:'new-file',directory:'/project/folder',on:'lab',name:'빈 파일.txt',job:jobs.at(-1).job});
listings.set('/project',[{name:'folder',dir:true}]);
listings.set('/project/folder',[{name:'빈 파일.txt',dir:false}]);
context.checking = () => false;
render(creationHost.file,creationHost.props); await finish();
render(creationHost.file,creationHost.props);
assert.ok(ids.has('file-folder/빈 파일.txt'),'The new item is visible in the destination folder after creation');
context.checking = () => true;
const rootCreation = panel('C:\\repo\\',null);
popup = menuAt(rootCreation,'upload-root'); click('new-folder');
dialog = openDialog();
click('cancel-change'); await finish();
priorRequests = jobs.length;
popup = menuAt(rootCreation,'files-tree'); click('new-folder');
dialog = openDialog(); dialog.instance.nameInput.set_value('새 폴더');
click('confirm-new-folder'); await finish();
assert.equal(jobs.length,priorRequests+1);
assert.deepEqual(jobs.at(-1),{action:'new-folder',directory:'C:\\repo\\',on:null,name:'새 폴더',job:jobs.at(-1).job});

// A folder ZIP has a native Save As dialog, a compression phase, and can be cancelled or resumed.
function dialogText(element) {
  return typeof element === 'string' ? element : (element.contents || []).map(dialogText).join(' ');
}
popup = menuAt(files,'file-folder'); click('download-zip');
const zipRequest = overlays.at(-1).props.requests[0];
assert.deepEqual({...zipRequest},{action:'download-zip',source:'/project/folder',on:'lab',choose:true,job:zipRequest.job});
const zipResume = {kind:'zip',token:'selected-destination'};
bridgeResult = {ok:false,code:'exists',error:'The selected file exists.',resume:zipResume};
work = fileJob();
await reportProgress(work.worker,{phase:'archive',done:3*1048576,total:0});
let zipDialog = render(work.worker,work.p);
assert.match(dialogText(zipDialog),/ZIP/);
assert.match(dialogText(zipDialog),/3\.0/);
checkNoMeter(zipDialog,/Creating ZIP/);
checkFooter(zipDialog,'close-job','cancel-job');
await reportProgress(work.worker,{phase:'download',done:1048576,total:4*1048576});
checkMeter(render(work.worker,work.p),25,'1.0 MiB / 4.0 MiB');
await finish();
render(work.worker,work.p);
assert.ok(ids.has('keep-both') && ids.has('replace-file') && ids.has('close-job'));
bridgeResult = {ok:true,path:'C:\\Downloads\\folder.zip'};
click('replace-file'); await finish();
assert.deepEqual(jobs.at(-1).resume,zipResume);
assert.equal(jobs.at(-1).overwrite,true);
assert.match(dialogText(render(work.worker,work.p)),/folder\.zip/);
popup = menuAt(rootCreation,'files-tree'); click('download-zip');
assert.equal(overlays.at(-1).props.requests[0].source,'C:\\repo\\');
bridgeResult = {ok:true,partial:true,resume:zipResume};
work = fileJob(); render(work.worker,work.p); click('cancel-job');
const closedBeforeCancelAck=closed.length;
await finish();
assert.equal(jobs.at(-1).action,'discard');
assert.deepEqual(jobs.at(-1).resume,zipResume);
assert.equal(work.worker.result.cancelled,true);
assert.deepEqual(closed.slice(closedBeforeCancelAck),['job'],'The acknowledged download cancel dismisses its job dialog');
popup = menuAt(files,'file-a.pdf');
assert.ok(!ids.has('new-file') && !ids.has('new-folder') && !ids.has('download-zip'));
if (staged) {
  const readOnly = panel('/project','lab',{pdf:true});
  render(readOnly.file,readOnly.props);
  assert.ok(!ids.get('file-folder').handlers['on_mouse_down:right']);
  assert.ok(!ids.get('files-tree').handlers['on_mouse_down:right']);
}

// The ordinary Save As path retains the chosen destination and offers a numbered copy.
popup=menuAt(files,'file-a.pdf'); click('download');
const chosenState=JSON.stringify({kind:'destination',directory:'C:/Downloads',filename:'report.pdf'});
bridgeResult={ok:false,code:'exists',error:'Replace report.pdf?',resume:chosenState};
work=fileJob();
checkNoMeter(render(work.worker,work.p),/Choose where to save/);
await reportProgress(work.worker,{done:512,total:0});
checkNoMeter(render(work.worker,work.p),/512 B/);
await reportProgress(work.worker,{done:0,total:4096});
checkMeter(render(work.worker,work.p),0,'0 B / 4.0 KiB');
await reportProgress(work.worker,{done:4095,total:4096});
checkMeter(render(work.worker,work.p),99,'4.0 KiB / 4.0 KiB');
await reportProgress(work.worker,{done:4096,total:4096});
checkMeter(render(work.worker,work.p),100,'4.0 KiB / 4.0 KiB');
await finish();
render(work.worker,work.p);
assert.ok(ids.has('keep-both') && ids.has('replace-file') && !ids.has('retry-file'));
bridgeResult={ok:true,path:'C:/Downloads/report (1).pdf'};
click('keep-both'); await finish();
assert.equal(jobs.at(-1).keep_both,true);
assert.ok(!jobs.at(-1).overwrite);
assert.equal(jobs.at(-1).resume,chosenState);

// Both source and staged panels expose the same two-row toolbar.
const toolbar = panel('C:/repo/',null);
render(toolbar.file,toolbar.props);
const controls = ['files-new-file','files-new-folder','files-refresh','files-selection'];
assert.deepEqual(ids.get('files-toolbar')?.contents,controls.map(id=>ids.get(id)));
assert.equal(dialogText(ids.get('files-selection')),'repo');
for (const id of controls.slice(0,3)) {
  assert.equal(dialogText(ids.get(id)),'');
  assert.ok(ids.get(id).styles.accessibility_label[0]);
  assert.ok(ids.get(id).styles.tooltip[0]);
}
for (const [selection,label,destination,action] of [
  [null,'repo','C:/repo/','new-folder'],
  ['file-folder','folder','C:\\repo\\folder','new-file'],
  ['file-folder/한글.txt','한글.txt','C:\\repo\\folder','new-folder'],
  ['file-a.pdf','a.pdf','C:/repo/','new-file']
]) {
  render(toolbar.file,toolbar.props);
  if (selection) pointer(selection,down,10,10);
  render(toolbar.file,toolbar.props);
  assert.equal(dialogText(ids.get('files-selection')),label);
  click('files-'+action);
  const dialog=overlays.at(-1).props;
  assert.equal(dialog.mode,action);
  assert.equal(dialog.target.source,destination);
  assert.equal(dialog.target.dir,true);
}
if (staged) {
  const readOnly=panel('/project','lab',{pdf:true});
  render(readOnly.file,readOnly.props);
  assert.ok(!ids.has('files-new-file') && !ids.has('files-new-folder') && ids.has('files-refresh'));
  selectRow('file-a.pdf');
  const beforeRename = overlays.length;
  assert.equal(treeKey('f2'),false,'The read-only tree leaves F2 available to the host');
  assert.equal(overlays.length,beforeRename);
}
context.window = () => ({platform:'macos', active:true});
bindings.length = 0;
await checkTreeRename('/project','문서.txt','/project/문서.txt');
const macPanel = panel('/project', null);
assert.ok(bindings.some(binding => binding.keystroke === 'cmd-c'));
assert.ok(bindings.some(binding => binding.keystroke === 'cmd-v'));
const macMenu = menuAt(macPanel, 'file-a.pdf');
assert.match(dialogText(ids.get('copy')), /⌘C/);
runKey(macMenu.el, 'cmd-c');
popup = menuAt(macPanel,'file-folder');
assert.match(dialogText(ids.get('cut')), /⌘X/);
runKey(popup.el,'cmd-x');
macPanel.file.entries.get('folder').push({name:'nested',dir:true});
macPanel.file.folders.add('folder/nested');
macPanel.file.entries.set('folder/nested',[{name:'keep.txt',dir:false}]);
menuAt(macPanel,'file-folder/nested/keep.txt');
macPanel.file.file = 'folder/nested/keep.txt';
const macDestination = panel('/another-project',null);
macDestination.file.entries = new Map([['',[]]]);
macDestination.file.folders.clear();
popup = menuAt(macDestination,'upload-root');
runKey(popup.el,'cmd-v');
bridgeResult = {ok:true,path:'/another-project/folder'};
work = fileJob(); await finish();
assert.equal(jobs.at(-1).directory,'/another-project');
assert.equal(jobs.at(-1).is_directory,true);

const remotePane = panel('/project','unrelated');
listings.set('/project',[{name:'a.pdf',dir:false}]);
listings.set('/another-project',[{name:'folder',dir:true}]);
listings.delete('/project/folder');
listings.delete('/project/folder/nested');
const beforeMoveRefresh = listed.length;
const originalExec = context.exec;
const macGitQueries = [];
context.exec = async (program,args,options) => {
  if (program === '/bin/sh') {
    macGitQueries.push(['probe',options]);
    return {code:0,stdout:''};
  }
  if (program === 'git') macGitQueries.push(['git',options.on]);
  return originalExec(program,args,options);
};
context.checking = () => false;
for (const movedPanel of [macPanel,macDestination,remotePane]) {
  render(movedPanel.file,movedPanel.props);
  await finish();
}
context.checking = () => true;
context.exec = originalExec;
assert.equal(macGitQueries.length,1,'Files resolves local Git once when tools are unavailable');
assert.equal(macGitQueries[0][0],'probe','Files never invokes the local Git shim on an unsupported Mac');
assert.ok(macGitQueries[0][1].timeout > 0);
assert.deepEqual(listed.slice(beforeMoveRefresh).map(([machine])=>machine),[null,null,null,null],
  'Move refreshes the two affected panels without listing another machine');
render(macPanel.file,macPanel.props);
assert.ok(!ids.has('file-folder'),'The source tree loses the moved folder');
assert.equal(macPanel.file.file,null,'The preview does not retain a document inside the old path');
assert.equal(macPanel.file.selected,null);
assert.ok(!macPanel.file.folders.has('folder/nested') && !macPanel.file.entries.has('folder/nested'));
popup = menuAt(macDestination,'file-folder'); click('delete');
dialog = openDialog();
assert.match(dialogText(render(dialog.instance,dialog.p)),/Trash/);
click('cancel-change');
popup = menuAt(macPanel,'file-a.pdf'); click('delete');
dialog = openDialog();
assert.match(dialogText(render(dialog.instance,dialog.p)),/Trash/);
click('cancel-change');
if (process.platform !== 'win32') {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'herdr-folder-list-'));
  const run = context.exec;
  let timeout;
  context.exec = async (program,args,options) => {
    if (program === 'git') return {code:1};
    timeout = options.timeout;
    const result = spawnSync(program,args,{encoding:'utf8',timeout:15000});
    if (result.error) throw result.error;
    return {code:result.status,stdout:result.stdout,stderr:result.stderr};
  };
  try {
    for (let n = 0; n < 510; n++) fs.writeFileSync(path.join(root, `entry-${n}.txt`), '');
    fs.mkdirSync(path.join(root, 'zz-folder'));
    fs.writeFileSync(path.join(root, 'zz-folder', 'child.txt'), '');
    fs.symlinkSync('zz-folder', path.join(root, 'zz-link'));
    fs.mkdirSync(path.join(root, '.git'));
    const hidden = '.한글\\name\n.txt';
    fs.writeFileSync(path.join(root, hidden), '');

    const large = panel(root, 'lab');
    large.file.folders.clear();
    large.file.refresh(cx);
    await finish();
    assert.equal(large.file.error, null);
    assert.equal(large.file.entryAt('zz-folder')?.dir, true, 'Subfolders survive a full list of files');
    assert.equal(large.file.entryAt(hidden)?.name, hidden, 'Hidden names survive truncation and retain their spelling');
    assert.equal(large.file.entryAt('.git'), undefined);
    assert.equal(large.file.entries.get('').length, 500);
    assert.ok(large.file.limited);
    assert.ok(Number.isFinite(timeout) && timeout > 0);
    assert.ok(large.file.entryAt('zz-link')?.link, 'Linked folders are identified as such');
    large.file.toggle('zz-link',cx);
    await finish();
    assert.equal(large.file.entryAt('zz-link/child.txt')?.name, 'child.txt');
  } finally {
    context.exec = run;
    fs.rmSync(root,{recursive:true,force:true});
  }
}
console.log('Files UI checks passed', staged ? '(staged)' : '(source)');
