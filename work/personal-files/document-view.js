import { View, div, image } from "gpui-kit";
import { v_flex, h_flex, Button, Editor, EditorState, TextView, ScrollHandle } from "gpui-base";
import { theme, settings, props, checking, focused, panes, run, notify, openOverlay, window as appWindow } from "herdr";
import { bridge, jobId, prepareTabDraft, takeTabDraft } from "./actions.js";
import { fileDrag, startFileDrag, dropFileTab, updateFileDrag, movingDocument, splitFileTarget, commitFileTab, hasDocumentDraft } from "./document-drag.js";
import { hitChar, selectedText, selectionRects, wheelPosition } from "./pdf-geometry.js";
import { pageFlow, visiblePages, pageAt, restorePosition } from "./document-flow.js";
import { attachGroup, choosePage, closePage, groupState, groupPaneFor, saveDocumentPosition, setDocumentDraft } from "./document-drag.js";

import { DocumentAnnotations, NOTE_HEIGHT } from "./document-annotations.js";
import { DocumentPlay } from "./document-play.js";

const modes = { ts:"js", tsx:"js", jsx:"js", ps1:"powershell", yml:"yaml", jsonc:"json", md:"markdown", htm:"html" };
const POLL_MS = 2000;
const NOTE_READ_ATTEMPTS = 3;
const MIN_ZOOM = 0.5, MAX_ZOOM = 2, ZOOM_STEP = 0.25;
const PAGE_LEFT = 12;
// Pages one helper run renders together, and how far it reads ahead once the screen is complete.
const PAGE_BATCH = 3, PAGE_AHEAD = 2;
// Rendered pages kept after they scroll away. The helper protects their bitmaps for ten minutes.
const PAGE_KEEP = 12, PAGE_KEEP_CHARS = 150000, PAGE_STALE_MS = 480000;
// A visible page that fails is asked again after these waits, then left until zoom, reload or a click.
const PAGE_RETRY_MS = [2000, 8000, 30000];
const RETAINED_VIEWS = 4;
// The parent can protect a retained page without reading its editor or token.
const editorPins = new Map();
// Local to this pane runtime. Retained native editor handles never cross panes.
const retainedPages = new Map();
const incomingDrafts = new Map();

function hasNoteEdit(page) {
  return Boolean(page?.notes?.draft || page?.notes?.saving || page?.notes?.detachedText);
}

// Keep fenced code literal. Other blocks use native Markdown without embedded HTML or image requests.
function markdownBlocks(source) {
  const blocks=[], lines=[];
  let marker="", language="";
  function flush() {
    const body=lines.join("\n");
    lines.length=0;
    if (!body.trim()) return;
    if (marker) {
      const longest=(body.match(/~+/g)||[]).reduce((n,s)=>Math.max(n,s.length),2);
      const fence="~".repeat(longest+1);
      blocks.push(fence+language+"\n"+body+"\n"+fence);
    } else {
      blocks.push(body.replace(/</g,"&lt;").replace(/!(?=\[)/g,"&#33;"));
    }
  }
  for (const line of source.split(/\r?\n/)) {
    const match=/^ {0,3}(\x60{3,}|~{3,})(.*)$/.exec(line);
    if (match && !marker) {
      flush(); marker=match[1]; language=/^[\w.+-]+$/.test(match[2].trim())?match[2].trim():"";
    } else if (match && match[1][0]===marker[0] && match[1].length>=marker.length && !match[2].trim()) {
      flush(); marker="";
    } else lines.push(line);
    if (blocks.length>=256) return [...blocks,"Preview limit reached. Select Source to keep reading."];
  }
  flush();
  return blocks;
}

export class DocumentView extends View {
  initDocument(cx) {
    this.groupProps = props() || {};
    this.tabScroll = ScrollHandle.new();
    this.openViews = new Map();
    this.editorGroup = jobId();
    retainedPages.set(this.editorGroup,new Map());
    this.tabFocus = cx.focus_handle();
    if (!checking()) this.groupId=attachGroup(this.groupProps,groupPaneFor(this.groupProps));
  }

  syncOpenViews(cx) {
    this.mountPending=false;
    if (!groupState(this.groupId)?.pane) {
      this.groupId=attachGroup(this.groupProps,groupPaneFor(this.groupProps));
    }
    const group=groupState(this.groupId);
    if (group?.pane && this.draftPane!==group.pane) {
      this.draftPane=group.pane;
      // A page can be edited before its split pane has been registered.
      // Clear stale metadata, then attach retained pages without losing input.
      setDocumentDraft(group.pane,null,false);
      for (const view of this.openViews.values())
        view.set_props({pane:group.pane,tab:group.tab});
    }
    const index=group?.docs.findIndex(doc=>doc.id===group.active) ?? -1;
    const active=group?.docs[index];
    if (this.incoming && group?.docs.some(doc=>doc.id===this.incoming.id)) {
      this.openViews.set(this.incoming.id,this.incoming.view);
      this.incoming=null;
    }
    for (const [id,view] of this.openViews) {
      if (!group?.docs.some(doc=>doc.id===id)) {
        this.openViews.delete(id);
        view.set_props({closing:true});
        view.release();
      }
    }
    if ((active?.id ?? null)===this.pageId) return;
    if (active) {
      this.page=this.openViews.get(active.id);
      if (!this.page && this.makeRoom())
        this.page=cx.new(GroupPage,{...active,groupId:this.groupId,tab:group.tab,pane:group.pane,editorGroup:this.editorGroup});
      if (this.page) {
        this.openViews.delete(active.id);
        this.openViews.set(active.id,this.page);
      }
      this.tabScroll.scroll_to_item(index);
    } else this.page=null;
    this.pageId=active?.id ?? null;
    cx.notify();
  }

  makeRoom(receiving=false) {
    if (this.openViews.size+(this.incoming ? 1 : 0)<RETAINED_VIEWS) return true;
    const pins=editorPins.get(this.editorGroup);
    const retained=retainedPages.get(this.editorGroup);
    const oldest=[...this.openViews].find(([id])=>!pins?.has(id) &&
      !hasNoteEdit(retained?.get(id)) && (!receiving || id!==this.pageId));
    if (!oldest) return false;
    const [id,view]=oldest;
    this.openViews.delete(id);
    view.set_props({closing:true});
    view.release();
    return true;
  }

  releaseIncoming() {
    if (!this.incoming) return;
    this.incoming.view.set_props({closing:true});
    this.incoming.view.release();
    this.incoming=null;
  }

  close() {
    this.closed=true;
    this.dragTimeout?.cancel();
    this.releaseIncoming();
    retainedPages.delete(this.editorGroup);
    for (const view of this.openViews?.values() || []) {
      view.set_props({closing:true});
      view.release();
    }
    this.openViews?.clear();
    editorPins.delete(this.editorGroup);
  }

  async sendTab(request,cx) {
    let drag=request,ticket,split,done=false;
    try {
      let state=movingDocument(drag);
      if (!state || fileDrag()?.nonce!==drag.nonce) return;
      const page=retainedPages.get(this.editorGroup)?.get(drag.id);
      const busy=()=>page?.closing || page?.editSaving || page?.editReloading ||
        hasNoteEdit(page);
      if (busy()) {
        notify({title:"Finish the current edit before moving this tab.",level:"warning"});
        return;
      }
      const dirty=page?.editToken && page.code?.value()!==page.editBaseline;
      if (!dirty && hasDocumentDraft(state.from.pane,drag.id)) return;
      const snapshot=dirty ? {nonce:drag.nonce,id:drag.id,source:state.item.source,on:state.item.on??null,
        text:page.code.value(),baseline:page.editBaseline,editToken:page.editToken,
        revision:page.revision,conflict:Boolean(page.editConflict),showSource:Boolean(page.showSource),
        selection:page.code.selected_range?.()} : null;
      if (snapshot) ticket=await prepareTabDraft(snapshot);
      if (fileDrag()?.nonce!==drag.nonce || this.closed) return;
      if (drag.side) {
        split=await splitFileTarget(drag,cx);
        if (!split) return;
        drag={...drag,to:split,retainEmpty:drag.from===drag.to};
      }
      if (!updateFileDrag(drag,{to:drag.to,retainEmpty:drag.retainEmpty,stage:"offer",ticket})) return;
      for (let i=0;i<160;i++) {
        const current=fileDrag();
        if (this.closed || current?.nonce!==drag.nonce || current.stage==="reject") return;
        if (current.stage==="ready") {
          if (busy() || !movingDocument(current)) return;
          // A keystroke, save, or reload during transfer must never be lost.
          if (snapshot ? page.code?.value()!==snapshot.text || page.editToken!==snapshot.editToken ||
              Boolean(page.editConflict)!==snapshot.conflict : hasDocumentDraft(state.from.pane,drag.id)) return;
          const position=page?.sizes?.length ? {anchor:page.anchor(),zoom:page.zoom,x:page.scroll.x} :
            page?.code ? {selection:page.code.selected_range?.(),showSource:Boolean(page.showSource)} : null;
          done=commitFileTab(current,position);
          return;
        }
        await cx.sleep(40);
      }
    } finally {
      const current=fileDrag();
      if (current?.nonce===request.nonce) updateFileDrag(current,null);
      if (!done) {
        const empty=split && groupState(split);
        if (empty?.pane && !empty.docs.length && panes().some(p=>p.pane===empty.pane && p.tab===empty.tab))
          run("pane.close",{pane:empty.pane});
        if (ticket) await bridge({action:"edit-discard",ticket,job:jobId()}).catch(()=>{});
        notify({title:"Tab move cancelled. The original was kept.",level:"warning"});
      }
    }
  }

  async receiveTab(drag,cx) {
    try {
      const draft=drag.ticket ? await takeTabDraft(drag.ticket) : null;
      const state=movingDocument(drag);
      if (!state || this.closed || fileDrag()?.nonce!==drag.nonce || this.incoming ||
          this.openViews.has(drag.id) || !this.makeRoom(true)) return;
      if (draft) {
        if (draft.nonce!==drag.nonce || draft.id!==drag.id || draft.source!==state.item.source ||
            draft.on!==(state.item.on??null) || typeof draft.text!=="string" ||
            typeof draft.baseline!=="string" || typeof draft.revision!=="string" || !draft.editToken) return;
        incomingDrafts.set(drag.nonce,draft);
        const view=cx.new(GroupPage,{...state.item,groupId:this.groupId,editorGroup:this.editorGroup,
          tab:state.to.tab,pane:state.to.pane,incoming:drag.nonce});
        this.incoming={view,id:drag.id,nonce:drag.nonce};
        // A native host can defer child init until the current callback returns.
        await cx.sleep(20);
        const page=retainedPages.get(this.editorGroup)?.get(drag.id);
        if (!page?.editDirty || page.code.value()!==draft.text) { this.releaseIncoming();return; }
      }
      if (updateFileDrag(drag,{stage:"ready"})) return;
      this.releaseIncoming();
    } finally {
      incomingDrafts.delete(drag.nonce);
      updateFileDrag(drag,{stage:"reject"});
    }
  }

  watchTabMove(drag,group,cx) {
    if (this.incoming && drag?.nonce!==this.incoming.nonce && !group?.docs.some(d=>d.id===this.incoming.id))
      cx.timer.after(1,()=>{if (this.incoming && fileDrag()?.nonce!==this.incoming.nonce &&
        !groupState(this.groupId)?.docs.some(d=>d.id===this.incoming.id)) this.releaseIncoming();});
    if (!drag || this.handledDrag===drag.nonce) return;
    const send=drag.stage==="request" && drag.from===this.groupId;
    if (!send && !(drag.stage==="offer" && drag.to===this.groupId)) return;
    this.handledDrag=drag.nonce;
    cx.timer.after(1,task=>task.spawn(async worker=>{
      try {
        if (send) await this.sendTab(drag,worker);
        else await this.receiveTab(drag,worker);
      } catch { updateFileDrag(drag,null); }
    }));
  }

  tabPointerMove(event,cx,windowEvent=false) {
    const press=this.tabPress;
    if (!press || press.nonce) return;
    if ((windowEvent || event.pressed_button!=null) && event.pressed_button!=="left") {
      this.tabPress=null;return;
    }
    if (Math.hypot(event.position.x-press.x,event.position.y-press.y)<5) return;
    press.nonce=startFileDrag(this.groupId,press.id);
    if (!press.nonce) return;
    this.ignoreClick=press.id;
    this.dragTimeout?.cancel();
    this.dragTimeout=cx.timer.after(19900,()=>this.cancelTabPress(press));
  }

  cancelTabPress(press) {
    if (!press || press!==this.tabPress) return;
    this.tabPress=null;
    const current=fileDrag();
    if (current?.stage==="drag" && current.nonce===press.nonce) updateFileDrag(current,null);
  }

  tabDropZone(t,drag) {
    const zone=(id,label,side)=>h_flex().id("file-drop-"+id)
      .flex_1().min_w(0).min_h(0).items_center().justify_center().rounded(6)
      .border(1).border_color(t.border).bg("#17203388").text_color(t.foreground)
      .hover(s=>s.bg("#2563eb99").border_color(t.accent)).text_size(12)
      .on_mouse_up("left",(_e,cx)=>{
        cx.stop_propagation();
        if (!side && drag.from===this.groupId) updateFileDrag(drag,null);
        else dropFileTab(drag,this.groupId,null,side);
      }).child(div().truncate().px(4).py(3).bg(t.raised).rounded(4).child(label));
    return v_flex().absolute().top(0).left(0).size_full().gap(2).p(3)
      .child(zone("up","↑ Split","up"))
      .child(h_flex().w_full().flex_1().min_h(0).gap(2)
        .child(zone("left","← Split","left"))
        .child(zone("middle",drag.from===this.groupId?"Cancel":"Move here"))
        .child(zone("right","Split →","right")))
      .child(zone("down","↓ Split","down"));
  }

  renderDocument(cx) {
    const t=theme();
    const group=this.groupId && groupState(this.groupId);
    const active=group?.docs.find(doc=>doc.id===group.active);
    const drag=checking() ? null : fileDrag();
    this.watchTabMove(drag,group,cx);
    const closed=[...(this.openViews?.keys() || [])].some(id=>!group?.docs.some(doc=>doc.id===id));
    if (!checking() && !this.mountPending && (!group?.pane || this.draftPane!==group.pane ||
        closed || (active?.id ?? null)!==this.pageId)) {
      this.mountPending=true;
      // A spawned callback starts synchronously. Mount retained pages after this render.
      cx.timer.after(1,task=>this.syncOpenViews(task));
    }
    const select=(doc,closing,event)=>{
      event.stop_propagation();
      if (group.pane) run("pane.focus",{pane:group.pane});
      this.tabFocus?.focus();
      if (closing) {
        const pin=editorPins.get(this.editorGroup)?.get(doc.id);
        if (pin) {
          choosePage(this.groupId,doc.id);
          const title=pin==="saving"?"File save in progress":pin==="reloading"?"File reload in progress":"Unsaved file changes";
          notify({title,
            body:"Save or discard the draft before closing this file.",level:"warning"});
          return;
        }
        closePage(this.groupId,doc.id);
      }
      else choosePage(this.groupId,doc.id);
    };
    const strip=h_flex().id("pane-file-tabs").w_full().h(32).flex_none().items_center().gap(2)
      .px(4).bg(t.chrome).border_b(1).border_color(t.border).overflow_x_scroll().track_scroll(this.tabScroll)
      .on_mouse_up("left",(_e,ctx)=>{
        const current=fileDrag();
        if (current?.stage==="drag") { ctx.stop_propagation();dropFileTab(current,this.groupId); }
      });
    if (this.tabFocus) strip.track_focus(this.tabFocus);
    for (const [index,doc] of (group?.docs || []).entries()) {
      const selected=doc.id===group.active;
      strip.child(h_flex().id("file-tab-"+doc.id).h(27).flex_none().max_w(210).px(7).gap(5).rounded(4)
        .items_center().cursor_pointer().bg(selected?t.selected:t.chrome).text_color(selected?t.foreground:t.muted)
        .tooltip(doc.source)
        .when(drag?.stage==="drag",el=>el.border(1).border_color(drag.id===doc.id?t.accent:t.border)
          .hover(s=>s.border_color(t.accent).bg(t.hover)))
        .on_mouse_down("left",(e,ctx)=>{
          this.ignoreClick=null;
          this.tabPress={id:doc.id,x:e.position.x,y:e.position.y};
          ctx.notify();
        })
        .on_mouse_up("left",(e,ctx)=>{
          const current=fileDrag();
          if (current?.stage!=="drag") return;
          ctx.stop_propagation();
          const after=e.local_position && e.bounds && e.local_position.x>=e.bounds.width/2;
          dropFileTab(current,this.groupId,after?group.docs[index+1]?.id:doc.id);
        })
        .on_click((_e,c)=>{if (this.ignoreClick!==doc.id) select(doc,false,c);})
        .child(div().min_w(0).truncate().text_size(12).child(doc.name))
        .child(div().id("close-file-tab-"+doc.id).w(17).h(19).flex().items_center().justify_center().rounded(3)
          .hover(el=>el.bg(t.hover)).tooltip("Close file").on_mouse_down("left",(_e,c)=>c.stop_propagation())
          .on_click((_e,c)=>select(doc,true,c)).child("×")));
    }
    const view=v_flex().id("document-group").size_full().min_h(0).bg(t.background).text_color(t.foreground);
    if (typeof view.on_window_mouse_move==="function" && typeof view.on_window_mouse_up==="function") {
      if (this.tabPress) view.on_window_mouse_move((e,c)=>this.tabPointerMove(e,c,true))
        .on_window_mouse_up("left",(_e,c)=>{
          const press=this.tabPress;
          // Let the receiving pane handle the release before cancelling a missed drop.
          c.timer.after(80,()=>this.cancelTabPress(press));
        });
    } else view.on_mouse_up("left",()=>this.cancelTabPress(this.tabPress));
    return view.on_mouse_move((e,c)=>this.tabPointerMove(e,c))
      .on_key_down((e,c)=>{if(e.key==="escape" && this.tabPress){c.stop_propagation();this.cancelTabPress(this.tabPress);}})
      .on_mouse_down("left",()=>{if (group?.pane && focused()?.pane!==group.pane) run("pane.focus",{pane:group.pane});})
      .child(strip).child(div().relative().flex_1().min_h(0).overflow_hidden()
        .when(Boolean(this.page && active?.id===this.pageId),el=>el.child(this.page))
        .when(Boolean(active && active.id===this.pageId && !this.page),el=>el.child(div().p(12).text_color(t.muted)
          .child("Save or discard a draft in another file tab to open this file.")))
        .when(!active,el=>el.child(div().p(12).text_color(t.muted).child("Open a file from Files")))
        .when(drag?.stage==="drag",el=>el.child(this.tabDropZone(t,drag))));
  }

  initPage(p,cx) {
    this.document = { source:p.source, on:p.on ?? null, mode:p.mode ?? "pdf" };
    this.transfer = p.transfer ?? true;
    this.documentId = p.id;
    this.groupId = p.groupId;
    this.editorGroup = p.editorGroup;
    this.viewerPane = p.pane;
    this.viewerTab = p.tab;
    this.isPicture=/\.(?:png|jpe?g)$/i.test(p.source || "");
    this.isHtml=/\.html?$/i.test(p.source || "");
    const name = (p.source || "").split(/[\\/]/).pop();
    this.editableType=/^(?:\.env(?:\..*)?|.*\.(?:md|markdown|txt))$/i.test(name);
    this.editEpoch=0;
    this.editInputVersion=0;
    if (this.isHtml) this.htmlNoteScroll=ScrollHandle.new();
    this.width = 850;
    this.height = 720;
    this.zoom = p.position?.zoom ?? 1;
    this.pendingPosition = p.position;
    this.scroll = { x:0, y:0 };
    this.pages = new Map();
    this.sizes = [];
    this.requestVersion = 0;
    this.renderingPage = false;
    this.failed = new Map();
    this.docFocus = cx.focus_handle();
    if (checking() || !p.source) return;
    const draft=p.incoming && incomingDrafts.get(p.incoming);
    if (draft) {
      this.applyText({text:draft.text,revision:[draft.revision],editToken:draft.editToken},cx);
      this.editBaseline=draft.baseline;
      this.editConflict=draft.conflict;
      this.showSource=draft.showSource;
      if (draft.selection) this.code.set_selected_range?.(draft.selection);
      this.syncEditor(cx);
    } else this.checkForChanges(cx);
    this.changePoll=cx.timer.every(POLL_MS,tick=>{
      if (this.isShown() && appWindow()?.visible!==false) this.checkForChanges(tick);
    });
  }

  isShown() {
    if (this.groupId && groupState(this.groupId)?.active!==this.documentId) return false;
    const id = focused()?.tab;
    if (this.viewerTab) return id === this.viewerTab;
    return true;
  }

  request(action, fields={}) {
    const {source,on} = this.document;
    const request={action,source,on,job:jobId(),...fields};
    if ((action==="text" && this.isHtml) || (action==="preview" && fields.sizes))
      request.noteKey=DocumentAnnotations.key(this.document);
    return bridge(request).then(result => {
      if (!result.ok) throw Object.assign(new Error(result.error || "File preview failed"),{code:result.code});
      return result;
    });
  }

  checkForChanges(cx) {
    const now=Date.now();
    if (this.checkingFile || this.editSaving || this.editReloading || !this.document?.source || now<this.nextPoll) return;
    const afterIdle=now-(this.lastPoll || now)>300000;
    this.lastPoll=now;
    this.checkingFile = true;
    const epoch=this.editEpoch;
    cx.spawn(async task => {
      const previousWarning=this.documentWarning;
      let refreshed=false;
      try {
        if (this.revision || this.isHtml) {
          const revision = (await this.request("revision")).revision.join(":");
          if (this.closing || epoch!==this.editEpoch) return;
          const unchanged=revision===this.revision;
          if (!unchanged && this.editToken && (this.editDirty || this.editFocused || this.editConflict)) {
            if (!this.editConflict) {
              this.editConflict=true;
              task.notify();
            }
            return;
          }
          if (!unchanged && (this.isHtml || this.document.mode==="pdf")) {
            this.noteConfirmation=null;
            if (this.isHtml) this.setHtmlRevision(revision,task);
            else this.pendingPdfRevision=revision;
            this.syncNotes(task,revision);
            task.notify();
          }
          if (unchanged && this.notes?.failures) this.syncNotes(task,revision,{retry:"poll"});
          if (unchanged && !(this.isHtml && this.documentWarning)) {
            this.pollDelay=Math.min(16000,(this.pollDelay || POLL_MS)*2);
            this.documentWarning = null;
            // The file is unchanged, but cached bitmaps expire while a tab is away: ask again for what is shown.
            if (this.document.mode === "pdf") this.queuePages(task);
            else if (this.isPicture && afterIdle) { this.picture=await this.request("image"); refreshed=true; }
            else if (this.isHtml && afterIdle) { this.htmlAttemptKey=null; this.queueHtmlPreview(task); }
            return;
          }
        }
        if (this.document.mode === "pdf") await this.readPdf(task);
        else if (this.isPicture) {
          this.picture=await this.request("image");
          this.revision=this.picture.revision.join(":");
        }
        else await this.readText(task);
        if (this.closing || epoch!==this.editEpoch) return;
        refreshed=true;
        this.pollDelay=POLL_MS;
        this.documentWarning = null;
      } catch (error) {
        if (this.closing || epoch!==this.editEpoch) return;
        this.pollDelay=16000;
        this.documentWarning = this.editableType?"Could not read this file.":String(error).replace(/^Error:\s*/, "");
      } finally {
        this.nextPoll=Date.now()+this.pollDelay;
        this.checkingFile = false;
        if(!this.closing && (refreshed || previousWarning!==this.documentWarning)) task.notify();
      }
    });
  }

  async readText(cx) {
    const epoch=this.editEpoch;
    const result=await this.request("text").catch(error=>{
      if (this.isHtml) {
        this.code?.release();
        this.code=null;
        this.html=null;
      }
      throw error;
    });
    if (this.closing || epoch!==this.editEpoch) return;
    if (this.editToken && (this.editDirty || this.editFocused || this.editConflict)) {
      this.editConflict=result.revision.join(":")!==this.revision || this.editConflict;
      return;
    }
    this.applyText(result,cx);
  }

  applyText({text,revision,html,hasAnnotations,editToken},cx) {
    this.html = html ?? null;
    if (this.isHtml) {
      this.setHtmlRevision(revision.join(":"),cx);
      this.syncNotes(cx,this.revision,{hasAnnotations});
    } else this.revision=revision.join(":");
    const firstOpen=!this.code;
    this.code?.release();
    this.code=null;
    this.editToken=null;
    this.editBaseline=null;
    this.editDirty=false;
    this.editFocused=false;
    this.editConflict=false;
    this.editError=null;
    this.editSaved=false;
    if (typeof text!=="string" || text.includes("\0")) {
      this.markdown=null;
      this.textStatus = "Preview unavailable for this file. Use Download to open it.";
      return;
    }
    const ext = this.document.source.split('.').pop().toLowerCase();
    const t = theme();
    const displayed=text.length>400000 ? text.slice(0,400000)+"\n… (file truncated)" : text;
    this.updateMarkdown(displayed,ext);
    const editable=this.editableType && displayed===text && typeof editToken==="string" && editToken.length>0;
    this.code = EditorState.new({language:modes[ext] || ext,readonly:!editable,font_family:settings().font_family,font_size:12,
      value:displayed,
      syntax:{keyword:t.ansi5,string:t.ansi2,comment:t.dim,function:t.ansi4,type:t.ansi3,number:t.ansi1,constant:t.ansi6}});
    this.textStatus = null;
    if (firstOpen) {
      this.showSource=this.pendingPosition?.showSource ?? Boolean(editable && this.markdown);
      const range=this.pendingPosition?.selection;
      if (range && range.start>=0 && range.end<=displayed.length) this.code.set_selected_range?.(range);
      this.pendingPosition=null;
    }
    if (!editable) return;
    this.editToken=editToken;
    this.editBaseline=this.code.value();
    this.editFocus ??= cx.focus_handle();
    this.code.on("change",(_event,task)=>{
      this.editInputVersion++;
      this.editError=null;
      this.editSaved=false;
      this.editDiscardPrompt=false;
      this.syncEditor(task);
    });
    this.code.on("focus",(_event,task)=>{
      this.editInputVersion++;
      this.editFocused=true;
      this.syncEditor(task);
    });
    this.code.on("blur",(_event,task)=>{this.editFocused=false;this.syncEditor(task);});
  }

  updateMarkdown(text,ext=this.document.source.split('.').pop().toLowerCase()) {
    this.markdown=["md","markdown","mdown"].includes(ext) ? markdownBlocks(text) : null;
  }

  pinEditor(state) {
    if (!this.editorGroup) return;
    const pinned=editorPins.get(this.editorGroup);
    const previous=pinned?.get(this.documentId);
    const hasDraft=Boolean(state && state!=="focus");
    if (this.viewerPane && hasDraft!==Boolean(previous && previous!=="focus"))
      setDocumentDraft(this.viewerPane,this.documentId,hasDraft);
    if (state) {
      if (pinned) pinned.set(this.documentId,state);
      else editorPins.set(this.editorGroup,new Map([[this.documentId,state]]));
    } else if (pinned) {
      pinned.delete(this.documentId);
      if (!pinned.size) editorPins.delete(this.editorGroup);
    }
  }

  syncEditor(cx) {
    this.editDirty=Boolean(this.editToken && this.code.value()!==this.editBaseline);
    this.pinEditor(this.editSaving?"saving":this.editReloading?"reloading":this.editDirty?"dirty":this.editFocused?"focus":null);
    cx.notify();
  }

  saveText(cx) {
    if (!this.editToken || this.editSaving || this.editReloading || this.editConflict) return;
    const text=this.code.value();
    if (text===this.editBaseline) return;
    this.editSaving=true;
    this.editEpoch++;
    this.editDiscardPrompt=false;
    this.editError=null;
    this.syncEditor(cx);
    cx.spawn(async task=>{
      try {
        const result=await this.request("save-text",{editToken:this.editToken,text});
        if (this.closing) return;
        this.editToken=result.editToken;
        this.revision=result.revision.join(":");
        this.editBaseline=text;
        this.editSaved=true;
        if (!this.showSource) this.updateMarkdown(this.code.value());
      } catch (error) {
        if (error.code==="edit_conflict") this.editConflict=true;
        else this.editError=error.code==="edit_limit"?"File exceeds the 256 KiB save limit.":"Save failed. Your draft is still here.";
      } finally {
        this.editSaving=false;
        if (!this.closing) this.syncEditor(task);
      }
    });
  }

  reloadText(cx) {
    if (this.editSaving || this.editReloading) return;
    if ((this.editDirty || this.editFocused) && !this.editDiscardPrompt) {
      this.editDiscardPrompt=true;
      cx.notify();
      return;
    }
    this.code.blur();
    const inputVersion=this.editInputVersion;
    this.editDiscardPrompt=false;
    this.editReloading=true;
    this.editEpoch++;
    this.editError=null;
    this.syncEditor(cx);
    cx.spawn(async task=>{
      try {
        const result=await this.request("text");
        if (this.closing || this.editInputVersion!==inputVersion) return;
        if (typeof result.text!=="string" || result.text.includes("\0"))
          throw new Error("File is no longer readable as text");
        this.applyText(result,task);
      } catch {
        this.editError="Reload failed. Your draft is still here.";
      } finally {
        this.editReloading=false;
        if (!this.closing) this.syncEditor(task);
      }
    });
  }

  editToolbar(t) {
    const busy=this.editSaving || this.editReloading;
    const disabled=busy || !this.editDirty || this.editConflict;
    const shortcut=appWindow()?.platform==="macos"?"⌘S":"Ctrl+S";
    const status=this.editSaving?"Saving…":this.editReloading?"Reading file…":this.editError ||
      (this.editConflict?"File changed on disk. Reload to view the current file.":
        this.editDirty?"Unsaved changes · Save before closing":this.editSaved?"Saved":"Editable");
    return h_flex().w_full().min_h(32).flex_none().flex_wrap().gap(5).px(8).items_center().bg(t.surface)
      .child(Button.new("document-save").accessibility_label("Save").disabled(disabled)
        .flex_none().px(9).py(5).rounded(5).tooltip("Save · "+shortcut)
        .bg(disabled?t.chrome:t.solid).text_color(disabled?t.dim:t.solid_foreground)
        .on_click((_event,cx)=>this.saveText(cx)).child("Save"))
      .child(div().id("document-edit-status").role("status").min_w(0).max_w_full()
        .text_color(this.editConflict || this.editError?t.blocked:t.muted).child(status))
      .when(this.editDirty || this.editConflict,bar=>bar.child(this.button("document-reload-text",
        this.editDiscardPrompt?"Discard draft and reload":this.editConflict?"Reload file":"Discard changes",
        cx=>this.reloadText(cx),busy).flex_none()))
      .when(this.editDirty && this.editConflict,bar=>bar.child(this.button("document-copy-draft","Copy draft",
        cx=>cx.write_to_clipboard(this.code.value())).flex_none()));
  }

  textEditor() {
    const editor=Editor.new(this.code).flex_1().min_h(0);
    if (!this.editToken) return editor;
    return v_flex().id("document-editor").flex_1().min_h(0).track_focus(this.editFocus)
      .on_key_down((event,cx)=>{
        const chord=appWindow()?.platform==="macos"?"cmd-s":"ctrl-s";
        if (!this.editFocused || event.keystroke!==chord) return;
        cx.stop_propagation();
        if (!event.is_held) this.saveText(cx);
      }).child(editor);
  }

  setHtmlRevision(revision,cx) {
    if (revision===this.revision) return;
    const restart=this.playing;
    this.revision=revision;
    this.noteConfirmation=null;
    this.htmlFrame=null;
    this.pausedFrame=null;
    if (restart) {
      this.play.close();
      if (!this.showSource) this.play.open(this.htmlViewport(),cx);
    }
    this.queueHtmlPreview(cx);
  }

  htmlViewport() {
    if (!this.htmlSize || !this.htmlSize.width || !this.htmlSize.height) return null;
    const zoom=Number(settings().zoom) || 1;
    const width=Math.max(1,Math.round(this.htmlSize.width/zoom));
    // The annotation controls change the scrollable area without changing the page's CSS viewport.
    const saved=this.annotationHtmlSize;
    const available=saved?saved.height+this.height-saved.paneHeight:this.htmlSize.height;
    const height=Math.max(1,Math.round(available/zoom));
    return {width,height,key:[width,height,this.revision].join("/")};
  }

  queueHtmlPreview(cx) {
    const viewport=this.htmlViewport();
    if (!viewport || this.showSource || this.playing || this.htmlCapturing) return;
    const {width,height,key}=viewport;
    if (key===this.htmlTimerKey) return;
    this.htmlTimer?.cancel();
    this.htmlTimer=null;
    this.htmlTimerKey=null;
    if (key===this.htmlAttemptKey) return;
    this.htmlTimerKey=key;
    this.htmlTimer=cx.timer.after(220,tick=>{
      this.htmlTimerKey=null;
      this.htmlTimer=null;
      if (this.showSource || this.playing || !this.isShown() || this.htmlViewport()?.key!==key) return;
      this.htmlAttemptKey=key;
      this.htmlCapturing=true;
      tick.spawn(async task=>{
        try {
          const frame=await this.request("html-preview",{width,height});
          const latest=this.htmlViewport();
          // Source may finish loading during the capture. Accept a matching revision and layout only.
          if (latest?.width===width && latest.height===height &&
              (!this.revision || frame.revision.join(":")===this.revision)) {
            this.htmlFrame=frame;
            this.htmlError=null;
            this.htmlAttemptKey=latest.key;
          }
        } catch (error) {
          if (this.htmlViewport()?.key===key) {
            this.htmlError=String(error).replace(/^Error:\s*/,"");
            this.htmlFrame=null;
          }
        } finally {
          this.htmlCapturing=false;
          task.notify();
        }
      });
    });
  }

  openHtml(cx) {
    if (this.openingHtml) return;
    this.openingHtml=true;
    cx.spawn(async task=>{
      try { await this.request("html-open"); }
      catch (error) { notify({title:"Could not open HTML in browser",body:String(error),level:"warning"}); }
      finally { this.openingHtml=false; task.notify(); }
    });
  }

  toggleNotes(cx) {
    if (this.annotating && !this.canLeaveNote()) return;
    if (this.listOpen) this.setNoteList(false,cx);
    this.annotating=!this.annotating;
    this.annotationHtmlSize=this.annotating && this.htmlSize?{height:this.htmlSize.height,paneHeight:this.height}:null;
    this.selecting=false;
    this.selection=null;
    if (this.annotating) {
      this.syncNotes(cx,this.pendingPdfRevision || this.revision,{retry:"manual"});
      this.pausedFrame=this.playing?this.play.frame:null;
    } else this.notes?.cancel(cx);
    cx.notify();
  }

  syncNotes(cx,revision,{retry,hasAnnotations}={}) {
    if (typeof hasAnnotations==="boolean") this.hasAnnotations=hasAnnotations;
    const notes=this.notes;
    const stored=notes?.ready ? notes.all().length : this.hasAnnotations;
    if (!revision || !(hasAnnotations || stored || this.annotating || notes?.draft || notes?.detachedText)) return;
    if (revision===this.notesRevision) {
      if (!retry || !notes?.failures || notes.loading || notes.saving) return;
      if (retry==="poll" && this.noteReadAttempts>=NOTE_READ_ATTEMPTS) return;
    } else this.noteReadAttempts=0;
    if (revision!==this.notesRevision || retry==="poll") this.noteReadAttempts++;
    this.notes ||= new DocumentAnnotations(this.document,task=>{
      if (this.annotating) this.docFocus?.focus();
      if (this.document.mode==="pdf" && this.scroll.y>this.flow().maxY)
        this.moveTo(this.scroll.x,this.flow().maxY,task);
    });
    this.notesRevision=revision;
    this.notes.open(cx,revision);
  }

  notesReady() {
    return Boolean(this.notes?.ready && this.notesRevision===this.revision && !this.pendingPdfRevision);
  }

  notesStatus() {
    if (!this.notes?.failures || this.notes.loading) return "주석을 불러오는 중…";
    return this.noteReadAttempts>=NOTE_READ_ATTEMPTS?"주석 모드를 다시 열어 재시도하세요.":"주석을 다시 확인 중…";
  }

  togglePlay(cx) {
    if (this.annotating) {
      if (!this.canLeaveNote()) return;
      this.setNoteList(false,cx);
      this.annotating=false;
      this.annotationHtmlSize=null;
      this.notes?.cancel(cx);
    } else if (this.playing) {
      this.playing=false;
      this.play.close();
      this.queueHtmlPreview(cx);
      cx.notify();
      return;
    }
    this.playing=true;
    if (!this.play) {
      this.play=new DocumentPlay(q=>this.request("html-play",q),(frame,op)=>{
        if (this.annotating && (!this.notes?.draft || this.followNote) && (!this.pausedFrame || op==="scroll" || op==="resize"))
          this.pausedFrame=frame;
        if (op==="scroll") this.followNote=false;
      });
      this.playPoll=cx.timer.every(1000,tick=>{
        const win=appWindow();
        const windowShown=win?.visible ?? (win?.platform === "macos");
        const visible=this.playing && !this.annotating && !this.showSource && this.isShown() && win?.active && windowShown;
        this.play.tick(visible,tick);
      });
    }
    if (this.play.error) this.play.close();
    this.play.open(this.htmlViewport(),cx);
    this.docFocus?.focus();
    cx.notify();
  }

  sendPlayKey(event,cx) {
    if (!this.play?.session || this.annotating || this.showSource) return;
    const key=event.key?.toLowerCase(),mods=event.modifiers || {};
    if (mods.control || mods.platform || mods.alt) {
      if ((mods.control || mods.platform) && key==="v") {
        const text=cx.read_from_clipboard();
        if (text) this.play.push({op:"text",text:text.slice(0,2048)},cx);
        cx.stop_propagation();
      }
      return;
    }
    const keyNames={enter:"Enter",return:"Enter",tab:"Tab",escape:"Escape",backspace:"Backspace",delete:"Delete",
      up:"ArrowUp",down:"ArrowDown",left:"ArrowLeft",right:"ArrowRight",pageup:"PageUp",pagedown:"PageDown",home:"Home",end:"End",space:"Space"};
    if (keyNames[key]) this.play.push({op:"key",key:keyNames[key],shift:Boolean(mods.shift)},cx);
    else if (event.key_char) this.play.push({op:"text",text:event.key_char},cx);
    else return;
    cx.stop_propagation();
  }

  htmlPointer(event,frame,scale) {
    const zoom=(Number(settings().zoom)||1)*scale;
    const point=event.local_position || {x:0,y:0};
    return {x:Math.max(0,Math.min(frame.width-1,Math.round(point.x/zoom))),
      y:Math.max(0,Math.min(frame.height-1,Math.round(point.y/zoom)))};
  }

  htmlPreview(cx,t) {
    this.queueHtmlPreview(cx);
    const live=this.playing;
    const body=v_flex().id("html-preview").relative().flex_1().min_h(0).w_full()
      .when(!live || this.annotating,el=>el.overflow_y_scrollbar().track_scroll(this.htmlNoteScroll))
      .when(live && !this.annotating,el=>el.overflow_hidden())
      .on_size_change((size,task)=>{
        const before=this.lastHtmlViewport;
        this.htmlSize=size;
        if (this.annotating && size.height>0) this.annotationHtmlSize ||={height:size.height,paneHeight:this.height};
        const current=this.htmlViewport();
        this.lastHtmlViewport=current;
        if (!live) this.queueHtmlPreview(task);
        else if (current && !this.play.error) {
          if (!this.play.session && !this.play.busy) this.play.open(current,task);
          else if (before?.width!==current.width || before?.height!==current.height)
            this.play.push({op:"resize",width:current.width,height:current.height},task);
        }
      });
    if (live && this.play.error) return body.p(12).gap(8)
      .child(div().text_color(t.muted).child(this.play.error))
      .child(this.button("play-retry","재생 다시 시작",task=>{
        this.play.close();this.play.open(this.htmlViewport(),task);task.notify();
      }));
    const frame=live?(this.annotating && this.pausedFrame || this.play.frame):this.htmlFrame;
    if (frame) {
      const width=this.htmlViewport()?.width || frame.width,scale=width/frame.width,height=frame.height*scale;
      const img=image(frame.image).w(width).h(height).flex_none();
      if (this.annotating && this.notesReady()) {
        const page=live?frame.pagePath:null;
        const box={key:page || this.document.source.split(/[\\/]/).pop(),
          left:-(frame.scrollX||0)*scale,top:-(frame.scrollY||0)*scale,
          width:(frame.documentWidth || frame.width)*scale,height:(frame.documentHeight || frame.height)*scale,
          image:{path:frame.image,left:0,top:0,scale}};
        const boxes=[box],card=this.notes.cardBox(boxes,width);
        const sheet=div().relative().w(width).h(Math.max(height,card?card.top+card.height+4:0)).flex_none()
          .child(img.absolute().left(0).top(0)).child(this.notes.surface(boxes,width,height,task=>{
            task.timer.after(20,()=>this.htmlNoteScroll.scroll_to_item(1));
          }));
        if (live) sheet.on_scroll_wheel((e,task)=>{
          if (!this.notes.draft) this.scrollPlay(e,frame,scale,task);
        });
        body.child(sheet);
        if (card) body.child(this.notes.card(card));
      } else if (live && !this.annotating) {
        body.child(div().id("html-play-surface").relative().w(width).h(height).flex_none()
          .child(img).on_mouse_down("left",(_e,task)=>{this.docFocus.focus();task.stop_propagation();})
          .on_mouse_up("left",(e,task)=>{
            this.play.push({op:"click",...this.htmlPointer(e,frame,scale)},task);
            task.stop_propagation();
          }).on_scroll_wheel((e,task)=>this.scrollPlay(e,frame,scale,task)));
      } else body.child(img);
      return body.when(!live && frame.truncated,el=>el.child(div().p(8).text_color(t.muted).child("Open in browser to see the rest of this page.")));
    }
    if (live || !this.htmlError) return body.child(div().p(12).text_color(t.muted).child(live?"재생 화면을 여는 중…":"Rendering HTML preview…"));
    return body.px(18).py(12).gap(8)
      .child(div().text_color(t.muted).child("Browser preview unavailable. "+this.htmlError))
      .when(Boolean(this.html),el=>el.child(TextView.html("html-body",this.html).selectable(true).scrollable(false).w_full()));
  }

  scrollPlay(event,frame,scale,cx) {
    const lines=event.delta_lines,delta=lines || event.delta;
    const unit=lines?28:1/((Number(settings().zoom)||1)*scale);
    const sideways=event.modifiers?.shift && !delta.x;
    this.play.push({op:"scroll",...this.htmlPointer(event,frame,scale),
      deltaX:Math.round(-(sideways?delta.y:delta.x)*unit),deltaY:Math.round(-(sideways?0:delta.y)*unit)},cx);
    cx.stop_propagation();
  }

  flow() {
    const scale = Number(settings().zoom) || 1;
    const height=this.pdfViewportHeight ?? Math.max(0,this.height/scale-106);
    const g=pageFlow(this.sizes,this.width/scale,height,this.zoom);
    if (this.annotating && this.notesReady() && this.notes.draft) g.maxY+=NOTE_HEIGHT+12;
    return g;
  }

  anchor(y = this.scroll.y) {
    const flow = this.flow();
    const index = pageAt(flow,y);
    const page = flow.pages[index];
    return [index,page ? (y-page.top)/page.height : 0];
  }

  async readPdf(task) {
    const requestedPage = (this.pendingPosition?.anchor || this.anchor())[0];
    const width = this.rasterWidth();
    const value = await this.request("preview",{page:requestedPage,width,sizes:true});
    // The user can keep scrolling while a changed document is being rendered.
    const [index,fraction] = this.pendingPosition?.anchor || this.anchor();
    this.requestVersion++;
    const revision=value.revision.join(":");
    if (this.revision!==revision) this.noteConfirmation=null;
    this.revision=revision;
    this.pendingPdfRevision=null;
    this.syncNotes(task,revision,{hasAnnotations:value.hasAnnotations});
    this.cachedPdf = value.pdf;
    this.sizes = value.sizes;
    this.pages = new Map([[value.page,{...value,rasterWidth:width,at:Date.now()}]]);
    this.failed = new Map();
    this.selection = null;
    this.scroll.y = index || fraction > 0 ? restorePosition(this.flow(),index,fraction) : 0;
    if (this.pendingPosition?.x) this.scroll.x=Math.min(this.flow().maxX,this.pendingPosition.x);
    this.pendingPosition = null;
    this.queuePages(task);
  }

  rasterWidth(flow = this.flow()) {
    const appZoom = Number(settings().zoom) || 1;
    // Render at 2x display size. Buckets let nearby pane sizes reuse the same bitmap.
    const pixels = Math.max(1100*this.zoom, flow.pageWidth*appZoom*2);
    return Math.min(4096, Math.ceil(pixels/128)*128);
  }

  queuePages(cx) {
    if (this.renderingPage || !this.sizes.length) return;
    const flow = this.flow(), width = this.rasterWidth(flow), now = Date.now();
    const failed = this.failed ||= new Map();
    const wanted = i => {
      const miss = failed.get(i), data = this.pages.get(i);
      if (miss && now < miss.until) return false;
      return !data || data.rasterWidth < width || now-data.at > PAGE_STALE_MS;
    };
    const visible = visiblePages(flow,this.scroll.y);
    const center = this.scroll.y+flow.viewportHeight*.35;
    visible.sort((a,b)=>Math.abs(flow.pages[a].top-center)-Math.abs(flow.pages[b].top-center));
    // Every page missing from the screen goes into one helper run, nearest the reading position first.
    let batch = visible.filter(wanted).slice(0,PAGE_BATCH);
    if (!batch.length && this.isShown()) {
      // The screen is complete: read one page ahead in the direction of travel, so it is ready on arrival.
      const step = this.scrollDirection || 1;
      const edge = step > 0 ? Math.max(...visible) : Math.min(...visible);
      // A dense page can be evicted as soon as it arrives. Read ahead only once at each edge.
      const edgeKey = [this.requestVersion, width, edge, step].join("/");
      if (this.prefetchEdge !== edgeKey) {
        this.prefetchEdge = edgeKey;
        this.prefetchDistance = 0;
      }
      while (this.prefetchDistance < PAGE_AHEAD && !batch.length) {
        const i = edge + step * ++this.prefetchDistance;
        if (i >= 0 && i < this.sizes.length && wanted(i)) batch = [i];
      }
    }
    if (!batch.length) {
      const retry = Math.min(...visible.map(i=>failed.get(i)?.until ?? Infinity));
      if (Number.isFinite(retry) && !this.retryTimer) {
        this.retryTimer = cx.timer?.after(Math.max(250,retry-now),task=>{ this.retryTimer = null; this.queuePages(task); });
      }
      return;
    }
    const version = this.requestVersion;
    this.renderingPage = true;
    cx.spawn(async task => {
      try {
        const remote = this.document.on !== null;
        const asked = batch.map(i=>!this.pages.get(i)?.chars);
        const fields = {pages:batch,width,chars:asked};
        let result;
        try {
          result=await this.request(remote ? "render" : "preview",{source:this.cachedPdf,on:null,...fields});
        } catch (error) {
          if (!remote || error.code!=="cache_miss") throw error;
          result=await this.request("preview",fields);
          if (version===this.requestVersion && result.revision.join(":")!==this.revision) {
            await this.readPdf(task); return;
          }
        }
        if (version !== this.requestVersion) return;
        const rendered = remote || result.revision?.join(":")===this.revision ? result.rendered || [] : [];
        const at = Date.now();
        for (const page of rendered) {
          const previous = this.pages.get(page.page);
          const chars = asked[batch.indexOf(page.page)] ? page.chars : previous?.chars ?? page.chars;
          this.pages.set(page.page,{...page,chars:chars || [],rasterWidth:width,at});
          failed.delete(page.page);
        }
        // A reply may stop early at its text budget; those pages are simply asked for again.
        if (!rendered.length) this.failPages(batch);
        this.trimPages();
      } catch (error) {
        if (version === this.requestVersion) {
          this.failPages(batch);
          this.documentWarning=String(error);
        }
      } finally {
        this.renderingPage=false;
        task.notify();
        this.queuePages(task);
      }
    });
  }

  failPages(pages) {
    const now = Date.now(), failed = this.failed ||= new Map();
    const shown = new Set(visiblePages(this.flow(),this.scroll.y));
    for (const i of pages) {
      // A page read ahead waits until it is on screen. A visible one is retried a few times, further apart.
      const count = shown.has(i) ? (failed.get(i)?.count || 0)+1 : 0;
      const wait = count ? PAGE_RETRY_MS[count-1] : 15000;
      failed.set(i,{count,until:wait === undefined ? Infinity : now+wait});
    }
  }

  // Pages scrolled out of view stay known, so scrolling back starts no helper. The farthest go first.
  trimPages() {
    const flow = this.flow();
    const shown = new Set(visiblePages(flow,this.scroll.y));
    const here = pageAt(flow,this.scroll.y);
    const spare = [...this.pages.keys()].filter(i=>!shown.has(i)).sort((a,b)=>Math.abs(b-here)-Math.abs(a-here));
    let chars = 0;
    for (const data of this.pages.values()) chars += data.chars?.length || 0;
    for (const i of spare) {
      if (this.pages.size <= PAGE_KEEP && chars <= PAGE_KEEP_CHARS) break;
      chars -= this.pages.get(i).chars?.length || 0;
      this.pages.delete(i);
    }
  }

  moveTo(x,y,cx,flow=this.flow()) {
    const next = {x:Math.max(0,Math.min(flow.maxX,x)),y:Math.max(0,Math.min(flow.maxY,y))};
    if (next.y !== this.scroll.y) this.scrollDirection = next.y > this.scroll.y ? 1 : -1;
    this.scroll = next;
    this.queuePages(cx);
    if (this.viewerPane && this.sizes.length) {
      this.savePositionTimer?.cancel();
      this.savePositionTimer=cx.timer.after(120,()=>{
        if(this.viewerTab)saveDocumentPosition(this.viewerTab,this.viewerPane,this.documentId,{anchor:this.anchor(),zoom:this.zoom,x:this.scroll.x});
      });
    }
    cx.notify();
  }

  changeZoom(zoom,cx,point) {
    const next = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, zoom));
    if (next === this.zoom) return;
    const appZoom = Number(settings().zoom) || 1;
    const offsetY = (point?.y ?? 0)/appZoom;
    const [index,fraction] = this.anchor(this.scroll.y + offsetY);
    let x = this.scroll.x;
    if (point) {
      const offsetX = point.x/appZoom - PAGE_LEFT;
      x = (x + offsetX)*next/this.zoom - offsetX;
    }
    this.zoom = next;
    this.failed = new Map();
    this.moveTo(x,restorePosition(this.flow(),index,fraction,offsetY),cx);
  }

  jump(index,cx) {
    this.moveTo(this.scroll.x,restorePosition(this.flow(),Math.max(0,index),0),cx);
  }

  wheel(event,cx) {
    cx.stop_propagation();
    if (event.modifiers?.control || (event.modifiers?.platform && appWindow()?.platform === 'macos')) {
      const dy = (event.delta_lines ?? event.delta).y;
      if (dy) this.changeZoom(this.zoom + Math.sign(dy)*ZOOM_STEP,cx,event.local_position);
      return;
    }
    const flow=this.flow();
    const next=wheelPosition(this.scroll,event,flow,Number(settings().zoom)||1);
    this.moveTo(next.x,next.y,cx,flow);
  }

  scrollTrack(g,t) {
    const length=g.viewportHeight-4;
    const height=Math.min(length,Math.max(30,length*g.viewportHeight/(g.viewportHeight+g.maxY)));
    const travel=length-height;
    const top=2+this.scroll.y/g.maxY*travel;
    return div().id("pdf-scroll-track").absolute().right(0).top(0).w(15).h(g.viewportHeight)
      .cursor_pointer().hover(el=>el.bg(t.hover))
      .on_mouse_down("left",(event,cx)=>{
        cx.stop_propagation();
        if (!event.local_position || travel<=0) return;
        this.selecting=false;
        if (!this.notes?.draft) this.docFocus?.focus();
        const y=event.local_position.y/(Number(settings().zoom)||1);
        const offset=y>=top && y<=top+height ? y-top : height/2;
        this.scrollDrag={offset,travel};
        this.dragScroll(event,cx,g);
      })
      .child(div().absolute().right(3).top(top).w(8).h(height).rounded(4).bg(t.muted));
  }

  dragScroll(event,cx,g) {
    if (!this.scrollDrag || !event.local_position) return;
    const {offset,travel}=this.scrollDrag;
    const y=event.local_position.y/(Number(settings().zoom)||1);
    this.moveTo(this.scroll.x,(y-2-offset)*g.maxY/travel,cx,g);
  }

  scrollEvents(view,g) {
    const globalDrag=typeof view.on_window_mouse_move==="function" && typeof view.on_window_mouse_up==="function";
    const finish=(event,cx)=>{
      this.dragScroll(event,cx,g);
      this.scrollDrag=null;
    };
    if (globalDrag && this.scrollDrag) {
      view.on_window_mouse_move((event,cx)=>{
        if (!this.scrollDrag) return;
        if (event.pressed_button!=="left") { this.scrollDrag=null; cx.notify(); }
        else this.dragScroll(event,cx,g);
      }).on_window_mouse_up("left",finish);
    }
    return view.on_mouse_move((event,cx)=>{
      if (!this.scrollDrag) this.extendSelection(event,cx);
      else if (!globalDrag) this.dragScroll(event,cx,g);
    }).on_mouse_up("left",(event,cx)=>{
      if (this.scrollDrag) finish(event,cx);
      else this.extendSelection(event,cx);
      this.selecting=false;
      cx.stop_propagation();
    }).on_hover(inside=>{
      if (!inside) {
        this.selecting=false;
        if (!globalDrag) this.scrollDrag=null;
      }
    });
  }

  point(event,strict) {
    const point=event.local_position;
    if (!point) return null;
    const scale=Number(settings().zoom)||1, flow=this.flow();
    const y=point.y/scale+this.scroll.y, index=pageAt(flow,y), page=flow.pages[index];
    const data=this.pages.get(index);
    if (!page || !data) return null;
    const x=(point.x/scale+this.scroll.x-PAGE_LEFT)/page.width;
    const row=(y-page.top)/page.height;
    if (strict && (x<0 || x>1 || row<0 || row>1)) return null;
    const char=hitChar(data.chars,x,row,strict);
    return char<0 ? null : {index,char};
  }

  startSelection(event,cx) {
    if (this.viewerPane && focused()?.pane!==this.viewerPane) run("pane.focus",{pane:this.viewerPane});
    this.docFocus?.focus();
    // A click on the page also retries pages that stopped loading.
    if (this.failed?.size) { this.failed = new Map(); this.queuePages(cx); }
    const start=this.point(event,true);
    this.selecting=Boolean(start);
    this.selection=start ? {start,end:start} : null;
    cx.stop_propagation();
    cx.notify();
  }

  extendSelection(event,cx) {
    if (!this.selecting) return;
    const end=this.point(event,false);
    if (end && this.selection && (end.index!==this.selection.end.index || end.char!==this.selection.end.char)) {
      this.selection.end=end;
      cx.notify();
    }
  }

  range(index) {
    if (!this.selection) return null;
    let {start,end}=this.selection;
    if (start.index>end.index) [start,end]=[end,start];
    if (index < start.index || index > end.index) return null;
    return [index===start.index ? start.char : 0,index===end.index ? end.char : (this.pages.get(index)?.chars.length||0)-1];
  }

  copyDocumentText(cx) {
    if (!this.selection) return;
    const {start,end}=this.selection, chunks=[];
    for(let index=Math.min(start.index,end.index);index<=Math.max(start.index,end.index);index++) {
      const data=this.pages.get(index), range=this.range(index);
      if (!data || !range) continue;
      const text=selectedText(data.chars,...range);
      if (text) chunks.push(text);
    }
    if (chunks.length) cx.write_to_clipboard(chunks.join("\n"));
  }

  keyDocument(event,cx) {
    const key=event.key?.toLowerCase();
    if(key==='c' && (event.modifiers?.control || (event.modifiers?.platform && appWindow()?.platform === 'macos'))) { this.copyDocumentText(cx);cx.stop_propagation();return; }
    const g=this.flow();
    const delta={pagedown:g.viewportHeight*.85,pageup:-g.viewportHeight*.85,down:45,up:-45}[key];
    if(delta || key==='home' || key==='end') {
      this.moveTo(this.scroll.x,key==='home'?0:key==='end'?g.maxY:this.scroll.y+delta,cx);
      cx.stop_propagation();
    }
  }

  pageImage(index, page, t) {
    const left=PAGE_LEFT-this.scroll.x, top=page.top-this.scroll.y;
    const data=this.pages.get(index);
    const el=div().id(`doc-page-${index}`).absolute().left(left).top(top).w(page.width).h(page.height).bg("#ffffff");
    if (!data) return el.child(div().px(10).py(6).text_color("#606060").child(`Page ${index+1}`));
    const range=this.range(index);
    return el.child(image(data.image).absolute().inset_0().w(page.width).h(page.height))
      .children((range?selectionRects(data.chars,...range):[]).map(r=>div().absolute().left(r[0]*page.width).top(r[1]*page.height)
        .w((r[2]-r[0])*page.width).h(Math.max(2,(r[3]-r[1])*page.height)).bg("#60a5fa66")));
  }

  pdfNoteBoxes(g) {
    return visiblePages(g,this.scroll.y).map(i=>({key:i,left:PAGE_LEFT-this.scroll.x,
      top:g.pages[i].top-this.scroll.y,width:g.pages[i].width,height:g.pages[i].height,chars:this.pages.get(i)?.chars}));
  }

  pdfNotes(view,g) {
    const boxes=this.pdfNoteBoxes(g);
    view.child(this.notes.surface(boxes,g.viewportWidth,g.viewportHeight,cx=>{
      const card=this.notes.cardBox(boxes,g.viewportWidth);
      if (card && card.top+card.height>g.viewportHeight) {
        this.moveTo(this.scroll.x,this.scroll.y+card.top+card.height+4-g.viewportHeight,cx);
      }
    }));
    const card=this.notes.cardBox(boxes,g.viewportWidth);
    if (card) view.child(this.notes.card(card));
    return view;
  }

  setNoteList(open,cx) {
    this.listOpen=open;
    this.noteConfirmation=null;
    this.scrollDrag=null;
    cx.notify();
  }

  canLeaveNote() {
    if (this.notes?.saving) return false;
    if (!this.notes?.draft || this.notes.input.value()===this.notes.draft.text) return true;
    notify({title:"작성 중인 주석을 먼저 저장하거나 취소하세요.",level:"warning"});
    return false;
  }

  openNote(note,cx) {
    if (!note || !this.notesReady() || this.notes.saving) return;
    const draft=this.notes.draft;
    const resume=draft && draft.id===note.id;
    if (!resume && !this.canLeaveNote()) return;
    if (resume) note=draft;
    const pdf=this.document.mode==="pdf";
    const frame=this.playing ? this.pausedFrame || this.play.frame : this.htmlFrame;
    const pageKey=frame?.pagePath || this.document.source.split(/[\\/]/).pop();
    if (!note.rect || (pdf ? !this.sizes[note.page] : !frame || note.page!==pageKey)) {
      notify({title:"현재 화면에서 주석 위치를 찾을 수 없습니다.",level:"warning"});
      return;
    }
    if (resume) this.notes.focusDraft(cx);
    else this.notes.edit(note,true,cx);
    const rect=note.rect;
    if (pdf) {
      const g=this.flow(), page=g.pages[note.page];
      const x=PAGE_LEFT+(rect.x+rect.w/2)*page.width-g.viewportWidth/2;
      const y=page.top+(rect.y+rect.h)*page.height-Math.max(8,(g.viewportHeight-NOTE_HEIGHT)/2);
      this.moveTo(x,y,cx,g);
    } else {
      if (this.playing) {
        const dx=(rect.x+rect.w/2)*(frame.documentWidth || frame.width)-(frame.scrollX || 0)-frame.width/2;
        const dy=(rect.y+rect.h)*(frame.documentHeight || frame.height)-(frame.scrollY || 0)-frame.height/2;
        this.followNote=true;
        const distance=value=>Math.max(-100000,Math.min(100000,Math.round(value)));
        this.play.push({op:"scroll",deltaX:distance(dx),deltaY:distance(dy)},cx);
      }
      cx.timer.after(30,()=>this.htmlNoteScroll.scroll_to_item(1));
    }
  }

  canClearNotes() {
    return this.notesReady() && !this.notes.loading && !this.notes.saving && !this.notes.draft && !this.notes.detachedText;
  }

  notePanel(t) {
    const notes=this.notes, ready=this.notesReady(), items=ready?notes.all():[];
    const confirmation=this.noteConfirmation;
    const canClear=this.canClearNotes() && items.length>0;
    const paneHeight=this.height/(Number(settings().zoom)||1);
    const contentHeight=44+Math.max(1,items.length)*56+(confirmation?32:0);
    const panelHeight=Math.max(1,Math.min(200,contentHeight,Math.floor(paneHeight*.48)));
    // A definite height gives GPUI a scroll viewport even when the native pane is small.
    const panel=v_flex().id("annotation-list").w_full().h(panelHeight).flex_none().flex_shrink(1).min_h(0)
      .overflow_hidden().border_b(1).border_color(t.border).bg(t.surface);
    const list=v_flex().id("annotation-rows").w_full().flex_1().min_h(0).overflow_y_scrollbar();
    const rows=v_flex().w_full().flex_none().p(5).gap(3);
    if (!items.length) rows.child(div().p(8).text_color(t.muted).child(ready?"저장된 주석이 없습니다.":this.notesStatus()));
    for (const note of items) {
      const label=typeof note.page==="number" ? (note.page+1)+"쪽" : String(note.page || "HTML").split(/[?#]/)[0].split(/[\\/]/).pop();
      const text=String(note.text ?? "");
      const selected=notes.draft?.id===note.id;
      rows.child(h_flex().w_full().flex_none().items_center().rounded(5).bg(selected?t.selected:t.surface)
        .child(v_flex().id("annotation-row-"+note.id).flex_1().min_w(0).p(8).gap(4).cursor_pointer()
          .hover(el=>el.bg(t.hover)).tooltip(text).on_click((_e,cx)=>this.openNote(note,cx))
          .child(div().text_size(11).text_color(t.muted).truncate().child("#"+note.number+" · "+label))
          .child(div().text_size(13).truncate().child(text.replace(/\s+/g," "))))
        .child(this.button("annotation-remove-"+note.id,"삭제",cx=>{
          if (this.notesReady() && this.canLeaveNote()) notes.removeNote(note,cx);
        },notes.saving).flex_none().text_size(12).tooltip("주석 #"+note.number+" 삭제")));
    }
    return panel.child(list.child(h_flex().flex_none().flex_wrap().min_h(32).items_center().px(7).gap(3)
      .child(div().flex_1().flex_basis(58).min_w(0).truncate().font_semibold().child("주석 "+items.length+"개"))
      .when(!confirmation,row=>row
        .child(this.button("annotation-add","+ 추가",cx=>{
          if (!this.notesReady() || !this.canLeaveNote()) return;
          notes.cancel(cx);
          this.setNoteList(false,cx);
          notify({title:"주석을 추가할 영역을 드래그하세요."});
        },!ready || notes.saving).flex_none())
        .child(this.button("annotation-clear-all","전체 삭제",cx=>{
          if (!this.canClearNotes()) return;
          const saved=notes.all();
          if (!saved.length) return;
          this.noteConfirmation={snapshot:JSON.stringify(saved),count:saved.length};
          cx.notify();
        },!canClear).flex_none().tooltip("작성 중인 주석을 저장하거나 취소한 뒤 전체 삭제할 수 있습니다.")))
      .child(this.button("annotation-list-close","×",cx=>this.setNoteList(false,cx)).flex_none().tooltip("주석 목록 닫기")))
      .when(Boolean(confirmation),el=>el.child(h_flex().flex_none().flex_wrap().items_center().px(7).gap(3).text_size(12)
        .child(div().max_w_full().text_color(t.blocked).child("저장된 주석 "+confirmation.count+"개를 삭제할까요?"))
        .child(this.button("annotation-clear-confirm","삭제",cx=>{
          if (this.noteConfirmation!==confirmation || !this.canClearNotes()) return;
          this.noteConfirmation=null;
          notes.clearAll(confirmation.snapshot,cx);
          cx.notify();
        },!canClear).flex_none())
        .child(this.button("annotation-clear-cancel","취소",cx=>{
          this.noteConfirmation=null;
          cx.notify();
        }).flex_none())))
      .child(rows));
  }

  noteToolbar(t) {
    const notes=this.notes, ready=this.notesReady(), all=ready?notes.all():[];
    const draft=ready?notes.draft:null;
    return h_flex().id("annotation-tools").w_full().flex_wrap().flex_none().gap(3).px(7).py(2)
      .items_center().bg(t.chrome).text_size(11)
      .child(this.button("annotation-list-toggle","주석 목록 "+all.length,cx=>this.setNoteList(!this.listOpen,cx))
        .flex_none().bg(this.listOpen?t.selected:t.chrome).tooltip("주석 목록 열기 또는 닫기"))
      .child((notes?notes.copyOptions():this.button("annotation-path-option","경로 제외",()=>{},true)).flex_none().max_w_full().truncate())
      .child(this.button("annotation-copy-all","CLI용 복사",cx=>{
        if (this.notesReady()) notes.copy(notes.all(),cx);
      },!all.length).flex_none().tooltip("저장한 영역과 요청을 복사해 CLI에 붙여넣기"))
      .when(Boolean(draft),row=>row.child(this.button("annotation-resume","편집 중 #"+draft.number,
        cx=>this.openNote(draft,cx)).flex_none().tooltip("작성 중인 주석으로 이동 · Enter 저장 · Shift+Enter 줄바꿈")))
      .when(!draft,row=>row.child(div().flex_1().flex_basis(110).min_w(0).truncate().text_color(t.muted)
        .child(ready?"영역을 드래그하세요":this.notesStatus())));
  }

  noteRecovery(t) {
    return h_flex().id("annotation-recovery").w_full().flex_wrap().flex_none().items_center().px(7).gap(3).bg(t.surface)
      .child(div().max_w_full().text_color(t.blocked).child("문서 변경 전에 작성한 초안이 있습니다."))
      .child(this.button("annotation-copy-draft","초안 복사",cx=>this.notes.copyDraft(cx)).flex_none())
      .child(this.button("annotation-dismiss-draft","초안 닫기",cx=>{
        this.notes.detachedText="";
        cx.notify();
      }).flex_none());
  }

  resizePdfViewport(size,cx) {
    const height=size.height/(Number(settings().zoom)||1);
    if (height===this.pdfViewportHeight) return;
    this.pdfViewportHeight=height;
    this.scrollDrag=null;
    this.moveTo(this.scroll.x,this.scroll.y,cx);
  }

  renderPage(cx) {
    if (this.annotating && this.notesReady()) this.notes.refresh(cx);
    const t=theme(), {source,on,mode}=this.document;
    const isPdf=mode==="pdf", caption=source?.split(/[\\/]/).pop()||"Document";
    const g=this.flow(), index=pageAt(g,this.scroll.y+1), data=this.pages.get(index);
    const hasHtml = this.isHtml;
    const hasPreview = hasHtml || Boolean(this.markdown);
    const compact=g.viewportWidth<320;
    const narrow=g.viewportWidth<205;
    const picture=this.picture;
    const scale=picture ? Math.max(0.01,Math.min(1,(g.viewportWidth-16)/picture.width,
      (this.height/(Number(settings().zoom)||1)-58)/picture.height)) : 1;
    return v_flex().id("file-document").size_full().min_h(0).bg(t.background).text_color(t.foreground).text_size(13)
      .on_size_change((size,cx)=>{
        if(this.width===size.width && this.height===size.height)return;
        const anchor=this.anchor();this.width=size.width;this.height=size.height;
        this.moveTo(this.scroll.x,restorePosition(this.flow(),...anchor),cx);
      })
      .track_focus(this.docFocus).on_key_down((e,cx)=>{
        if (this.annotating && this.notes?.draft) return;
        if (isPdf) this.keyDocument(e,cx);
        else if (this.playing) this.sendPlayKey(e,cx);
      })
      .child(h_flex().min_h(42).flex_none().flex_wrap().px(10).py(2).gap(5).items_center().bg(t.chrome)
        .child(div().flex_1().flex_basis(52).min_w(0).truncate().font_semibold().child(caption))
        .when(hasHtml && !this.showSource,el=>el.child(this.button("html-play",this.playing && !this.annotating?"정지":"재생",cx=>this.togglePlay(cx))
          .flex_none().tooltip("HTML 재생 · 클릭, 입력 및 스크롤")))
        .when((isPdf || hasHtml) && !this.showSource,el=>el.child(this.button("document-annotate","주석",cx=>this.toggleNotes(cx))
          .flex_none().bg(this.annotating?"#235798":t.chrome).text_color(this.annotating?"#ffffff":t.foreground).tooltip("영역 주석")))
        .when(hasPreview,el=>el.child(this.button(hasHtml?"html-toggle":"markdown-toggle",this.showSource?"Preview":"Source",cx=>{
          this.showSource=!this.showSource;
          if (!this.showSource && this.markdown && this.editToken) this.updateMarkdown(this.code.value());
          if (!this.showSource && this.htmlError) this.htmlAttemptKey=null;
          cx.notify();
        }).flex_none()))
        .when(hasHtml,el=>el.child(this.button("html-open",compact?"Browser":on?"브라우저 미리보기":"Open in browser",cx=>this.openHtml(cx))
          .flex_none().tooltip(on?"기본 브라우저에서 스크립트 없이 보기 · 버튼과 메뉴는 탭의 재생으로 사용":"기본 브라우저에서 로컬 HTML 열기")))
        .when(!compact && (!hasHtml || g.viewportWidth>480),el=>el.child(this.button("document-download","Download",()=>this.job([{action:"download",source,on,job:jobId()}]),!source)))
        .when(isPdf && !compact,el=>el.child(this.button("pdf-copy","Copy text",cx=>this.copyDocumentText(cx),!this.selection)))
        )
      .when(this.annotating && !this.showSource,el=>el.child(this.noteToolbar(t)))
      .when(this.annotating && this.listOpen && !this.showSource,el=>el.child(this.notePanel(t)))
      .when(Boolean(this.editToken),el=>el.child(this.editToolbar(t)))
      .when(this.editableType && Boolean(this.code) && !this.editToken,el=>el.child(div().id("document-edit-status")
        .px(8).py(4).text_color(t.muted).child("Read only")))
      .when(Boolean(this.notes?.detachedText),el=>el.child(this.noteRecovery(t)))
      .when(hasHtml && !this.showSource,el=>el.child(this.htmlPreview(cx,t)))
      .when(!isPdf && this.markdown && !this.showSource,el=>el.child(v_flex().id("markdown-preview").flex_1().min_h(0)
        .overflow_y_scrollbar().px(18).py(12).gap(8).children(this.markdown.map((block,i)=>
          TextView.markdown("markdown-block-"+i,block).selectable(true).scrollable(false).w_full()
            .on_link_click((url,cx)=>{if (/^https?:\/\/[^\s\\/]+(?:[/?#]|$)/i.test(url)) cx.open_url(url);})))) )
      .when(this.isPicture,el=>el.child(div().flex_1().min_h(0).flex().items_center().justify_center()
        .child(picture && !this.documentWarning ? image(picture.image).w(picture.width*scale).h(picture.height*scale)
          : div().text_color(t.dim).child(this.documentWarning||"Loading image…"))))
      .when(!isPdf && !this.isPicture && (!hasPreview || this.showSource),el=>el.child(this.code ? this.textEditor()
        : div().p(12).text_color(t.dim).child(this.documentWarning||this.textStatus||"Loading file…")))
      .when(isPdf,el=>el
        .child(h_flex().min_h(40).flex_none().flex_wrap().px(9).gap(4).items_center().bg(t.surface)
          .child(this.button("pdf-prev",compact?"‹":"‹ Prev",cx=>this.jump(index-1,cx),index===0))
          .child(div().text_color(t.muted).child(this.sizes.length?`${index+1} / ${this.sizes.length}`:"PDF"))
          .child(this.button("pdf-next",compact?"›":"Next ›",cx=>this.jump(index+1,cx),index>=this.sizes.length-1))
          .child(div().flex_1())
          .when(!narrow,bar=>bar
            .child(this.button("pdf-zoom-out","−",cx=>this.changeZoom(this.zoom-ZOOM_STEP,cx),this.zoom<=MIN_ZOOM))
            .child(this.button("pdf-fit",`${Math.round(this.zoom*100)}%`,cx=>this.changeZoom(1,cx)))
            .child(this.button("pdf-zoom-in","+",cx=>this.changeZoom(this.zoom+ZOOM_STEP,cx),this.zoom>=MAX_ZOOM))))
        .child(this.scrollEvents(div().id("pdf-scroll").relative().flex_1().min_h(0).w_full().overflow_hidden(),g)
          .on_size_change((size,cx)=>this.resizePdfViewport(size,cx))
          .on_scroll_wheel((event,cx)=>this.wheel(event,cx))
          .on_mouse_down("left",(event,cx)=>{if (!this.annotating)this.startSelection(event,cx);})
          .children(visiblePages(g,this.scroll.y).map(i=>this.pageImage(i,g.pages[i],t)))
          .when(this.annotating && this.notesReady() && g.viewportHeight>0,view=>this.pdfNotes(view,g))
          .when(g.maxY>0 && g.viewportHeight>4,view=>view.child(this.scrollTrack(g,t))))
        .when(!this.annotating,el=>el.child(div().h(24).flex_none().px(12).text_size(11).truncate().text_color(this.documentWarning?t.blocked:t.muted)
          .child(this.documentWarning||(!data?"Loading PDF…":data.chars.some(item=>item.r)?"Drag to select text and copy":"No text layer on this page")))));
  }
}

// Each retained page owns its timers, editor and bitmaps. Hidden pages skip
// polling and are released on close or when evicted from the pane's four recent views.
class GroupPage extends DocumentView {
  init(p,cx) {
    this.initPage(p,cx);
    retainedPages.get(this.editorGroup)?.set(this.documentId,this);
  }
  update(p) {
    if (p?.pane && !this.closing) {
      const pin=editorPins.get(this.editorGroup)?.get(this.documentId);
      const protectedDraft=Boolean(pin && pin!=="focus");
      if (protectedDraft && this.viewerPane && this.viewerPane!==p.pane)
        setDocumentDraft(this.viewerPane,this.documentId,false);
      this.viewerPane=p.pane;
      this.viewerTab=p.tab;
      if (protectedDraft) setDocumentDraft(p.pane,this.documentId,true);
    }
    if (!p?.closing) return;
    retainedPages.get(this.editorGroup)?.delete(this.documentId);
    this.closing=true;
    this.pinEditor(null);
    this.code?.release();
    this.code=null;
    this.editToken=null;
    this.editBaseline=null;
    this.playing=false;
    this.play?.close();
    for (const timer of [this.changePoll,this.playPoll,this.retryTimer,this.htmlTimer,this.savePositionTimer])
      timer?.cancel();
  }
  render(cx) { return this.renderPage(cx); }
  button(id,label,action,disabled=false) {
    const t=theme();
    return div().id(id).max_w_full().truncate().px(9).py(5).rounded(5).text_color(disabled?t.dim:t.foreground)
      .cursor_pointer().hover(el=>el.bg(disabled?t.surface:t.hover))
      .on_click((_e,cx)=>{if (!disabled) action(cx);}).child(label);
  }
  job(requests) {
    openOverlay({mod:"personal-files",kind:"dialog",width:520,height:300,props:{mode:"job",requests}});
  }
}
