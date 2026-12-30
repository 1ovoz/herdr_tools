"""Stage portable variants of the live Herdr mods for a Windows or Apple Silicon installer."""

from pathlib import Path
import argparse
import json
import platform
import shutil
import sys
import tempfile

work = Path(__file__).resolve().parents[1]
template = work / "herdr-mod-kit"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--macos-dir', type=Path, help='Stage a macOS development installer in a new or empty directory')
options = parser.parse_args()
macos = options.macos_dir is not None
kit = template
if macos:
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        parser.error('Build the Apple Silicon worker on an Apple Silicon Mac.')
    destination = options.macos_dir.absolute()
    if destination.is_symlink() or (destination.exists() and (not destination.is_dir() or any(destination.iterdir()))):
        parser.error('Choose a new or empty directory for the development installer.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = tempfile.TemporaryDirectory(prefix='.herdr-stage-', dir=destination.parent)
    kit = Path(staging.name)/'kit'
    (kit/'common').mkdir(parents=True, exist_ok=True)
    shutil.copy2(template/'common/kit_log.py', kit/'common/kit_log.py')
    shutil.copytree(template/'licenses', kit/'licenses')
    shutil.copy2(template/'README-macOS.md', kit/'README.md')
    for launcher in ('Install-macOS.command', 'Diagnose-macOS.command'):
        shutil.copy2(template/launcher, kit/launcher)
        (kit/launcher).chmod(0o755)
sys.path.insert(0, str(template))
from kit import COMMON_FILES, LAYOUT_MOD_FILES, MOD_FILES, SPACES_MOD, check_target, hash_file

source = work / "personal-files"
common = kit / "common"
files, pdf, tabs, usage, pane, links = (
    kit / "mods" / f"herdr-kit-{name}" for name in ("files", "pdf", "tabs", "usage", "pane", "links")
)


def read(path):
    return path.read_text(encoding="utf-8-sig")


def write(path, content):
    path.write_text(content, encoding="utf8")


def adapt(content, *edits):
    for original, replacement in edits:
        if original not in content:
            raise ValueError(f"Live implementation changed near {original!r}")
        content = content.replace(original, replacement)
    return content


for folder in (files, pdf, tabs, usage, pane):
    folder.mkdir(parents=True, exist_ok=True)
    write(folder / "mod.json", '{"place":"none"}\n')

for mod, module_files in LAYOUT_MOD_FILES.items():
    dest = kit / "mods" / mod
    dest.mkdir(parents=True, exist_ok=True)
    for filename in module_files:
        module = work / mod.removeprefix("herdr-") / filename
        if mod == SPACES_MOD and filename == "main.js":
            write(dest / filename, adapt(read(module),
                  ('../personal-files/git-program.js', './git-program.js')))
        else:
            shutil.copy2(module, dest / filename)

shutil.copy2(source / "git-program.js", common / "git-program.js")

main = read(source / "main.js")
files_main = adapt(
    main,
    ('import { div, svg }', 'import { View, div, svg }'),
    ('import { DocumentView } from "./document-view.js";\n', ''),
    ('extends DocumentView', 'extends View'),
    ('    this.transfer = true;', '    this.transfer = Boolean(props()?.transfer);'),
    ('    this.pdf = true;', '    this.pdf = Boolean(props()?.pdf);'),
    ('    if (this.mode === "pdf" || this.mode === "document" || this.mode === "group") { this.initDocument(cx); return; }\n', ''),
    ('    if(this.mode==="pdf" || this.mode==="document" || this.mode==="group") return this.renderDocument(cx);\n', ''),
    ('personal-files', 'herdr-kit-files'),
    ('fileDocument(target.source,target.on)', 'fileDocument(target.source,target.on,this.transfer)'),
    ('if (this.current(context)) startDocumentDrag(doc);', 'if (this.pdf && this.current(context)) startDocumentDrag(doc);'),
    ('.when(Boolean(file),el=>el.child(this.button("download-preview"', '.when(this.transfer && Boolean(file),el=>el.child(this.button("download-preview"'),
    ('.when(!this.file,el=>el.child(div().id("upload-root")', '.when(this.transfer && !this.file,el=>el.child(div().id("upload-root")'),
    ('.on_drop((event,cx)=>{cx.stop_propagation();if(root)this.upload(event.paths,root,on);})\n        .children',
     '.when(this.transfer,tree=>tree.on_drop((event,cx)=>{cx.stop_propagation();if(root)this.upload(event.paths,root,on);}))\n        .children'),
    ('/data/herdr-kit-files/jobs/', '/data/herdr-mod-kit/files/jobs/'),
    ('if (!await liftPane(pane,task)) notify({title:"Could not move the pane to a new tab",level:"warning"});',
     '''if (!await liftPane(pane,task)) {
              console.error("[herdr-kit/tabs] pane_move_failed");
              notify({title:"Could not move the pane to a new tab",level:"warning"});
            }'''),
    ('notify({title:"Could not move the pane to a new tab",body:String(error),level:"warning"});',
     '''console.error("[herdr-kit/tabs] pane_move_failed");
            notify({title:"Could not move the pane to a new tab",body:String(error),level:"warning"});'''),
)
write(files / "main.js", "// Adapted from Herdr Files (Apache-2.0).\n" + files_main)

for icon in ("file-plus.svg", "folder-plus.svg", "refresh.svg"):
    shutil.copy2(source / icon, files / icon)

document = adapt(
    read(source / "document-view.js"),
    ('export class DocumentView extends View {\n  initDocument(cx) {',
     'export default class DocumentView extends View {\n  init(_props,cx) { this.initDocument(cx); }\n  render(cx) { return this.renderDocument(cx); }\n  initDocument(cx) {'),
    ('mod:"personal-files",kind:"dialog"', 'mod:"herdr-kit-files",kind:"dialog"'),
    ('this.transfer = p.transfer ?? true;', 'this.transfer = Boolean(p.transfer);'),
    ('.when(!compact && (!hasHtml || g.viewportWidth>480),el=>el.child(this.button("document-download"',
     '.when(this.transfer && !compact && (!hasHtml || g.viewportWidth>480),el=>el.child(this.button("document-download"'),
    ('"Preview unavailable for this file. Use Download to open it."',
     'this.transfer ? "Preview unavailable for this file. Use Download to open it." : "Preview unavailable for this file."'),
)
write(pdf / "main.js", document)
shutil.copy2(source / "pdf-geometry.js", pdf / "pdf-geometry.js")
for module in ("document-annotations.js", "document-play.js"):
    shutil.copy2(source / module, pdf / module)

drag = adapt(
    read(source / "document-drag.js"),
    ('personal-files', 'herdr-kit-pdf'),
    ('mod:"herdr-kit-pdf",kind:"window"', 'mod:"herdr-kit-files",kind:"window"'),
    ('fileDocument(source,on)', 'fileDocument(source,on,transfer)'),
    ('return {source,on,mode:', 'return {source,on,transfer,mode:'),
    ('name:doc.name,position:doc.position,id,anchorTab', 'name:doc.name,transfer:doc.transfer,position:doc.position,id,anchorTab'),
    ('mode:doc.mode,name:doc.name,split:true', 'mode:doc.mode,name:doc.name,transfer:doc.transfer,split:true'),
)
write(common / "document-drag.js", drag)
shutil.copy2(source / "document-flow.js", common / "document-flow.js")

tabs_main = adapt(
    read(work / "personal-tabs" / "main.js"),
    ('../personal-files/', './'),
    ('"personal-tabs"', '"herdr-kit-tabs"'),
    ('personal-files', 'herdr-kit-pdf'),
    ('mod:"herdr-kit-pdf",kind:"window"', 'mod:"herdr-kit-files",kind:"window"'),
)
write(tabs / "main.js", "// Adapted from Herdr Tabs (Apache-2.0).\n" + tabs_main)

pane_main = adapt(
    read(work / "personal-pane" / "main.js"),
    ('mod:"personal-files",kind:"window"', 'mod:"herdr-kit-files",kind:"window"'),
    ('p.mod === "personal-files"', 'p.mod === "herdr-kit-pdf"'),
    ('"personal-files.pane-documents"', '"herdr-kit-pdf.pane-documents"'),
    ('"personal-pane-lift"', '"herdr-kit-pane-lift"'),
)
write(pane / "main.js", "// Adapted from Herdr Pane (Apache-2.0).\n" + pane_main)

links.mkdir(parents=True, exist_ok=True)
link_source = work / "personal-terminal-links"
write(links / "mod.json", json.dumps(json.loads(read(link_source / "mod.json")), indent=2) + "\n")
link_main = adapt(
    read(link_source / "link.js"),
    ('import { exec, notify }', 'import { exec, layout, notify, shared }'),
    ('../personal-files/document-drag.js','./document-drag.js'),
    ('  if (link.kind !== "file" || !source.space)', '  if (shared("layout") !== "herdr-mod-kit" || link.kind !== "file" || !source.space)'),
    ('  routeDocument({name,', '''  const filesPanel = findFilesPanel(layout());
  routeDocument({name,'''),
    ('source:path,on:source.machine,mode:', 'source:path,on:source.machine,transfer:Boolean(filesPanel?.content?.props?.transfer),mode:'),
    ('    if (!path) {\n      notify', '    if (!path) {\n      console.error("[herdr-kit/pdf] link_resolution_failed");\n      notify'),
)
write(links / "link.js", link_main + '''

function findFilesPanel(block) {
  if (block?.id === "files") return block;
  for (const child of block?.children || []) {
    const panel = findFilesPanel(child);
    if (panel) return panel;
  }
  return null;
}
''')

actions = adapt(
    read(source / "actions.js"),
    ('"personal-files.changed"', '"herdr-kit-files.changed"'),
    ('/mods/personal-files/', '/data/herdr-mod-kit/helpers/'),
    ('''  const config = JSON.parse(await readTextFile''', '''  const feature = ["revision","preview","render","image","text","save-text","edit-prepare","edit-discard","edit-take","html-preview","html-open","html-play","annotation-store","annotation-clip"].includes(request.action) ? "pdf" : "transfer";
  try {
    const config = JSON.parse(await readTextFile'''),
    ('''  const result = await exec''', '''    const result = await exec'''),
    ('''  if (result.code !== 0) throw new Error("File helper stopped. Check the host connection and retry.");
  try { return JSON.parse(result.stdout); }
  catch { throw new Error("The file helper did not return a valid result."); }''',
     '''    if (result.code !== 0) throw new Error("Helper stopped");
    return JSON.parse(result.stdout);
  } catch {
    console.error(`[herdr-kit/${feature}] helper_unavailable action=${request.action}`);
    throw new Error("File helper unavailable. Run the kit diagnostics and retry.");
  }'''),
)
write(common / "actions.js", actions)

bridge = adapt(
    read(source / "bridge.py"),
    ('import ctypes\n', 'import ctypes\nfrom kit_log import record\n'),
    ("str(Path(__file__).parent/'vendor')", "str(Path(__file__).parents[3]/'mods'/'herdr-kit-pdf'/'vendor')"),
    ("'personal-files'", "'herdr-mod-kit'/'files'"),
    ("Check the personal-files helper.", "Run the PDF diagnostics."),
    ('    parser=argparse.ArgumentParser()', '    global active_log\n    parser=argparse.ArgumentParser()'),
    ("    unfinished=False\n    try:", """    unfinished=False
    feature = 'pdf' if action in ('preview', 'render', 'revision', 'image', 'text', 'save-text', 'edit-prepare', 'edit-discard', 'edit-take', 'html-preview', 'html-open', 'html-play','annotation-store','annotation-clip') else 'transfer'
    active_log = (args.home, feature, action, job)
    log_request = action != 'revision' and (action != 'html-play' or q.get('op') in ('start', 'close'))
    if log_request:
        record(args.home, feature, action, 'start', job)
    try:"""),
    ("    print(json.dumps({'ok':True,**result},ensure_ascii=False,separators=(',',':')))",
     """    if log_request:
        record(args.home, feature, action, 'partial' if unfinished else 'ok', job)
    print(json.dumps({'ok':True,**result},ensure_ascii=False,separators=(',',':')))"""),
    ("    try:main()", "    active_log = None\n    try:main()"),
    ("    except Exception as e:\n        print(json.dumps({'ok':False,",
     """    except Exception as e:
        if active_log:
            root, feature, action, job = active_log
            record(root, feature, action, getattr(e, 'code', type(e).__name__), job)
        print(json.dumps({'ok':False,"""),
)
write(common / "bridge.py", bridge.replace("import sys\n","import sys\nsys.dont_write_bytecode = True\n",1))
shutil.copy2(source / "file_host.py",common / "file_host.py")
write(common / "html_preview.py",read(source / "html_preview.py").replace(
    "import sys\n","import sys\nsys.dont_write_bytecode = True\n",1))
decoder_sources = ('pdf_sandbox.py', 'macos_decoder.py') if macos else ('pdf_sandbox.py', 'pdf_worker.cs')
for name in decoder_sources:
    shutil.copyfile(source/name,common/name)

usage_main = adapt(
    read(work / "lab-usage" / "main.js"),
    ('lab-weekly-usage', 'herdr-kit-usage'),
    ('return {machine:"lab", python:"python3"};',
     'return JSON.parse(await readTextFile(`${appHome()}/data/herdr-mod-kit/helpers/runtime.json`));'),
    ('    if (code !== "ok") console.error(`[${MOD}] ${provider} ${code}`);', '''    this.reported ??= {};
    const key = cacheKey(provider, host);
    if (this.reported[key] === code) return;
    this.reported[key] = code;
    const fallback = () => console.error(`[herdr-kit/usage] ${provider} ${code}`);
    const home = appHome();
    exec(this.config.python, ["-X", "utf8", `${home}/data/herdr-mod-kit/helpers/kit_log.py`, home, "usage", provider, code], {on:null, timeout:5000})
      .then(result => { if (result.code !== 0) fallback(); }, fallback);'''),
)
write(usage / "main.js", usage_main)
for icon in ("codex.svg", "gemini.svg", "gemini-claude.svg"):
    shutil.copy2(work / "lab-usage" / icon, usage / icon)
collector = adapt(
    read(work / "lab-usage" / "collect.py"),
    ('Run on lab', 'Run on the configured usage host'),
    ('Herdr-Lab-Usage/1.0', 'Herdr-Mod-Kit-Usage/1.1'),
    ("{'error': '구독 로그인 필요'}", "{'error': 'Subscription login required', 'code': 'login_required'}"),
    ("{'error': '응답 크기 초과'}", "{'error': 'Usage response too large', 'code': 'response_too_large'}"),
    ("{'error': 'lab 로그인 파일 없음'}", "{'error': 'Login file missing', 'code': 'login_file_missing'}"),
    ("{'error': 'Rate limited', 'status': 429", "{'error': 'Rate limited', 'code': 'http_429', 'status': 429"),
    ("{'error': {401: 'lab 재로그인 필요', 403: '사용량 조회 거부', 429: '요청 제한 · 잠시 후 재시도'}.get(error.code, '조회 오류 HTTP ' + str(error.code))}",
     "{'code': f'http_{error.code}', 'error': {401: 'Sign in again', 403: 'Usage access denied'}.get(error.code, f'Usage HTTP {error.code}')}"),
    ("{'error': '주간 사용량 확인 불가'}", "{'error': 'Weekly usage unavailable', 'code': 'weekly_unavailable'}"),
    ("{'error': 'lab 사용량 연결 실패'}", "{'error': 'Usage request failed', 'code': 'network_error'}"),
)
write(usage / "collect.py", collector)

# The vendor lock is reviewed with a wheel update. Extra files in the working folder never enter a kit.
vendor = {} if macos else json.loads(read(Path(__file__).with_name('vendor-lock.json')))
for name, digest in vendor.items():
    item = source/'vendor'/name
    check_target(source,item)
    target = pdf/'vendor'/name
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(item,target)
    if hash_file(target)!=digest:
        raise ValueError(f'Vendored PDFium file changed: {name}')
common_files = COMMON_FILES
if macos:
    sys.path.insert(0, str(source))
    from macos_decoder import build_worker
    build_worker(common/'macos_decoder')
    common_files = tuple(name for name in COMMON_FILES if name not in ('pdf_worker.cs', 'default-windows-keys.json'))
    common_files += ('macos_decoder.py', 'macos_decoder')
entries = [common/name for name in common_files]
entries.extend(kit/'mods'/mod/name for mod,names in MOD_FILES.items() for name in names)
entries.extend(pdf/'vendor'/name for name in vendor)
manifest={entry.relative_to(kit).as_posix():hash_file(entry) for entry in entries}
(kit/'payload.json').write_bytes((json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode())

if macos:
    installer = adapt(read(template/'kit.py'),
                      ("PACKAGE_TARGET = 'windows-x64'", "PACKAGE_TARGET = 'macos-arm64'"),
                      ('PAYLOAD_SHA256 = None', f"PAYLOAD_SHA256 = '{hash_file(kit/'payload.json')}'"))
    write(kit/'kit.py', installer)
    kit.replace(destination)
    staging.cleanup()
    print(f'macOS development installer: {destination}')
