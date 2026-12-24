import { div } from "gpui-kit";
import { h_flex, v_flex, Textarea, TextareaState } from "gpui-base";
import { shared, setShared, settings, readTextFile, writeTextFile, notify } from "herdr";
import { bridge, jobId } from "./actions.js";

const BLUE="#087ffa", CARD="#292b30", INK="#f3f5f7";
const EDITOR_CONTEXT="HerdrKitAnnotation", SAVE_ACTION="herdr-kit-annotation-save";
const NEWLINE_ACTION="herdr-kit-annotation-newline", CANCEL_ACTION="herdr-kit-annotation-cancel";
const STORE_LIMIT=1024*1024;
const DIGEST=/^[a-f0-9]{64}$/i;
let editorKeysBound=false;
export const NOTE_HEIGHT=116;

function decodeStore(text) {
  if (text===null) return {items:[]};
  const value=JSON.parse(text);
  if (Array.isArray(value)) return {items:value,legacy:true};
  if (Array.isArray(value?.items) && typeof value.digest==="string" && DIGEST.test(value.digest) &&
      (value.owner===undefined || typeof value.owner==="string"))
    return {items:value.items,digest:value.digest.toLowerCase(),owner:value.owner};
  throw new Error("저장된 주석의 형식을 읽을 수 없습니다.");
}

function localPoint(event) {
  const scale=Number(settings().zoom)||1;
  return {x:event.local_position.x/scale,y:event.local_position.y/scale};
}

function atPoint(point,box) {
  return point.x>=box.left && point.x<=box.left+box.width &&
    point.y>=box.top && point.y<=box.top+box.height;
}

function rectAt(start,end,box) {
  const clamp=n=>Math.min(1,Math.max(0,n));
  const x1=clamp((start.x-box.left)/box.width), y1=clamp((start.y-box.top)/box.height);
  const x2=clamp((end.x-box.left)/box.width), y2=clamp((end.y-box.top)/box.height);
  const unit=n=>Math.round(n*1000000)/1000000;
  return {x:unit(Math.min(x1,x2)),y:unit(Math.min(y1,y2)),w:unit(Math.abs(x2-x1)),h:unit(Math.abs(y2-y1))};
}

function displayRect(rect,box) {
  return {left:box.left+rect.x*box.width,top:box.top+rect.y*box.height,
    width:rect.w*box.width,height:rect.h*box.height};
}

function quoteIn(rect,chars=[]) {
  const lines=[];
  let line="";
  for (const {r,t} of chars) {
    if (/\r|\n/.test(t)) { if (line.trim()) lines.push(line.trim()); line=""; continue; }
    if (!r) { if (line && !line.endsWith(" ") && /\s/.test(t)) line+=" "; continue; }
    const x=(r[0]+r[2])/2,y=(r[1]+r[3])/2;
    if (x>=rect.x && x<=rect.x+rect.w && y>=rect.y && y<=rect.y+rect.h) line+=t;
  }
  if (line.trim()) lines.push(line.trim());
  return lines.join("\n").slice(0,1200);
}

function numberDot(number) {
  return h_flex().min_w(22).h(22).px(4).items_center().justify_center().rounded_full()
    .border_1().border_color("#ffffff").bg(BLUE).text_color("#ffffff").font_semibold().text_size(11).child(String(number));
}

function action(id,label,click,primary=false,disabled=false) {
  return h_flex().id(id).h(25).px(9).rounded(12).items_center().justify_center().cursor_pointer()
    .bg(primary?(disabled?"#525861":BLUE):CARD).text_color(disabled?"#b6bcc4":INK).text_size(12)
    .hover(e=>e.bg(disabled?"#525861":primary?"#1f8cff":"#42464e"))
    .on_click((_e,cx)=>{cx.stop_propagation();if (!disabled) click(cx);}).child(label);
}

export class DocumentAnnotations {
  static key({source,on}) {
    const path=/^(?:[a-z]:[\\/]|\\\\|\/\/)/i.test(source) ? source.replace(/\\/g,"/").toLowerCase() : source;
    return "personal-files.notes."+JSON.stringify([on ?? null,path]);
  }
  constructor(doc,onClose) {
    this.onClose=onClose;
    this.doc=doc;
    this.storage=DocumentAnnotations.key(doc);
    this.items=[];
    this.includePaths=false;
    this.detachedText="";
    this.failures=0;
  }
  open(cx,revision) {
    revision ||= this.pendingOpen?.revision || this.binding?.revision;
    if (this.pendingOpen && this.pendingOpen.revision===revision) return;
    if (this.ready && revision===this.binding.revision && this.seen===shared(this.revisionKey)) return;
    // A newer request invalidates an in-flight read or the pending write check.
    this.pendingOpen={revision};
    this.ready=false;
    this.load(cx);
  }
  load(cx) {
    if (this.loading || this.saving) return;
    this.loading=true;
    cx.spawn(async task=>{
      try {
        while (this.pendingOpen) {
          const request=this.pendingOpen;
          const current=()=>this.pendingOpen===request;
          try {
            const binding=this.binding && this.binding.revision===request.revision?
              this.binding:await this.sourceStore(request.revision,false);
            if (!current()) continue;
            let legacy;
            const state=await this.transact(binding,current,({path,original,record})=>{
              const changed=record.digest && record.digest!==binding.digest;
              // Shared rows are only eligible before the original store is bound to a document.
              legacy=!record.digest && path===binding.path?shared(this.storage):null;
              if (changed) return [];
              if (Array.isArray(legacy) && legacy.length) {
                const known=new Set(record.items.map(note=>note.id));
                return [...record.items,...legacy.filter(note=>!known.has(note.id))];
              }
              if (original!==null && (record.legacy || record.owner!==binding.owner)) return record.items;
            },true);
            if (!current()) continue;
            if (!state.deferredLegacy && Array.isArray(legacy) &&
                JSON.stringify(shared(this.storage))===JSON.stringify(legacy))
              setShared(this.storage,null);
            if (state.deferredLegacy && !this.deferredLegacy)
              notify({title:"이전 주석 형식을 유지했습니다",
                body:"저장 용량이 부족합니다. 주석을 삭제하거나 내용을 줄이면 새 형식으로 저장됩니다.",level:"warning"});
            if (this.binding && this.binding.digest!==binding.digest) {
              const text=this.draft?this.input.value():"";
              if (text) this.detachedText=[this.detachedText,text].filter(Boolean).join("\n\n");
              this.cancel(task);
            }
            this.binding=binding;
            this.publish(state);
            this.failures=0;
            this.ready=true;
          } catch (error) {
            if (!current()) continue;
            this.failures++;
            if (this.failures===1)
              notify({title:"주석을 읽을 수 없습니다",body:String(error),level:"warning"});
          }
          if (current()) this.pendingOpen=null;
        }
      } finally {
        this.loading=false;
        task.notify();
      }
    });
  }
  refresh(cx) {
    if (this.ready && !this.loading && !this.saving && this.seen!==shared(this.revisionKey))
      this.open(cx,this.binding.revision);
  }
  async sourceStore(revision,verifyOnly) {
    const result=await bridge({action:"annotation-store",job:jobId(),key:this.storage,
      source:this.doc.source,on:this.doc.on,revision,verifyOnly});
    if (!result.ok || !result.path || typeof result.revision!=="string" ||
        (revision && revision!==result.revision) ||
        (!verifyOnly && (typeof result.digest!=="string" || !DIGEST.test(result.digest))))
      throw new Error(result.error || "문서의 현재 내용을 확인할 수 없습니다. 다시 열어 확인하세요.");
    if (!verifyOnly) result.digest=result.digest.toLowerCase();
    return result;
  }
  async readStore(path) {
    const revisionKey="herdr-kit.notes-revision."+path.split(/[\\/]/).pop();
    const seen=shared(revisionKey);
    const original=await readTextFile(path);
    const record=decodeStore(original);
    if (record.legacy && this.deferredLegacy && path===this.path) {
      record.digest=this.binding.digest;
      record.owner=this.binding.owner;
    }
    return {path,revisionKey,seen,original,record};
  }
  async transact(binding,current,update,allowDeferredLegacy=false) {
    for (let attempt=0;attempt<3;attempt++) {
      let state=await this.readStore(binding.path);
      if (state.record.owner && state.record.owner!==binding.owner) {
        if (!binding.variantPath) throw new Error("이 문서의 주석 저장 위치를 확인할 수 없습니다.");
        state=await this.readStore(binding.variantPath);
        if (state.record.owner && state.record.owner!==binding.owner)
          throw new Error("이 문서의 주석 저장 위치를 확인할 수 없습니다.");
      }
      if (!current()) return;
      const items=update(state);
      if (items===undefined) return {...state,items:state.record.items};
      const text=JSON.stringify({owner:binding.owner,digest:binding.digest,items});
      const overLimit=text.length>STORE_LIMIT || encodeURIComponent(text).replace(/%[0-9a-f]{2}/gi,"x").length>STORE_LIMIT;
      if (overLimit && !(allowDeferredLegacy && state.record.legacy))
        throw new Error("이 문서의 주석 저장 용량을 초과했습니다.");
      const verified=await this.sourceStore(binding.revision,true);
      if (!current()) return;
      if (verified.path!==binding.path || verified.owner!==binding.owner || verified.variantPath!==binding.variantPath)
        throw new Error("이 문서의 주석 저장 위치가 바뀌었습니다. 다시 열어 확인하세요.");
      if (overLimit) return {...state,items:state.record.items,deferredLegacy:true};
      // Another window can edit the sidecar while the source check is running.
      try { await writeTextFile(state.path,text,state.original); }
      catch (error) { if (attempt===2) throw error; continue; }
      const seen=jobId();
      setShared(state.revisionKey,seen);
      return {...state,seen,items};
    }
  }
  publish({path,revisionKey,seen,items,deferredLegacy=false}) {
    this.path=path;
    this.revisionKey=revisionKey;
    this.seen=seen;
    this.items=items;
    this.deferredLegacy=deferredLegacy;
  }
  commit(update,cx,afterWrite,failureTitle="주석을 저장할 수 없습니다") {
    if (!this.ready || this.saving) return;
    const binding=this.binding;
    const current=()=>!this.pendingOpen && this.binding===binding;
    this.saving=true;
    cx.spawn(async task=>{
      try {
        const state=await this.transact(binding,current,({record})=>{
          if (record.digest && record.digest!==binding.digest)
            throw new Error("다른 창에서 문서가 변경되었습니다. 다시 열어 확인하세요.");
          return update(record.items);
        });
        if (state) {
          if (current()) this.publish(state);
          // A queued reload still needs the editor to acknowledge the completed write.
          afterWrite?.(state.items,task);
        }
      } catch (error) {
        if (current()) notify({title:failureTitle,body:String(error),level:"warning"});
      } finally {
        this.saving=false;
        if (this.pendingOpen) this.load(task);
        task.notify();
      }
    });
  }
  clearAll(snapshot,cx) {
    this.commit(rows=>{
      if (JSON.stringify(rows)!==snapshot)
        throw new Error("다른 창에서 주석을 변경했습니다. 목록을 확인한 뒤 다시 시도하세요.");
      return [];
    },cx,null,"주석을 모두 삭제할 수 없습니다");
  }
  copyDraft(cx) {
    if (!this.detachedText) return;
    cx.write_to_clipboard(this.detachedText);
    notify({title:"초안을 복사했습니다"});
  }
  all() { return this.items; }
  nextNumber() { return this.all().reduce((n,note)=>Math.max(n,note.number),0)+1; }

  down(event,boxes,cx) {
    cx.stop_propagation();
    if (!this.ready || this.draft || !event.local_position) return;
    const start=localPoint(event),box=boxes.find(b=>atPoint(start,b));
    this.drag=box ? {page:box.key,start,end:start} : null;
    cx.notify();
  }
  move(event,cx) {
    if (!this.drag || !event.local_position) return;
    this.drag.end=localPoint(event);
    cx.notify();
  }
  up(event,boxes,cx) {
    cx.stop_propagation();
    const drag=this.drag;
    this.drag=null;
    if (!drag || !event.local_position) {cx.notify();return;}
    const box=boxes.find(b=>b.key===drag.page);
    if (!box) {cx.notify();return;}
    const end=localPoint(event),rect=rectAt(drag.start,end,box);
    const existing=[...this.all()].reverse().find(n=>n.page===box.key && atPoint(end,displayRect(n.rect,box)));
    if (rect.w*box.width>=4 && rect.h*box.height>=4) {
      const note={id:jobId(),number:this.nextNumber(),page:box.key,rect,text:"",quote:quoteIn(rect,box.chars)};
      if (box.image) {
        const r=displayRect(rect,box),sx=box.image.scale;
        note.snapshot={path:box.image.path,pixels:[r.left,r.top,r.width,r.height].map((v,i)=>
          Math.round((v-(i===0?box.image.left:i===1?box.image.top:0))/sx))};
      }
      this.edit(note,false,cx);
    } else if (existing) this.edit(existing,true,cx);
    else cx.notify();
  }
  edit(note,saved,cx) {
    if (!this.ready) return;
    if (!this.input) {
      this.input=TextareaState.new({rows:2,placeholder:"변경 사항을 설명하거나 질문하세요…"});
      this.input.set_soft_wrap(true);
      this.input.on("change",(_e,task)=>task.notify());
      this.editorFocus=cx.focus_handle();
    }
    if (!editorKeysBound) {
      // Match the native Input context so Enter is handled before its line break.
      const context=EDITOR_CONTEXT+" > Input";
      editorKeysBound=cx.bind_keys([
        {keystroke:"enter",action:SAVE_ACTION,context},
        {keystroke:"shift-enter",action:NEWLINE_ACTION,context},
        {keystroke:"escape",action:CANCEL_ACTION,context}
      ])===3;
    }
    this.input.set_value(note.text);
    this.draft={...note,saved};
    cx.notify();
    this.focusDraft(cx);
  }
  focusDraft(cx) {
    const draft=this.draft;
    // The retained textarea must be mounted before GPUI can focus its IME.
    cx.timer.after(30,()=>{if (this.draft===draft) this.input.focus();});
  }
  save(cx) {
    const typed=this.input?.value(), text=typed?.trim();
    if (!text || !this.draft) return;
    const draft=this.draft, {saved,...note}=draft;
    this.commit(rows=>{
      if (saved) {
        const current=rows.find(n=>n.id===note.id);
        if (!current) throw new Error("이 주석이 이미 삭제됐습니다.");
        if (current.text!==note.text) throw new Error("다른 창에서 수정했습니다. 다시 열어 확인하세요.");
      }
      const updated={...note,text};
      if (!saved) updated.number=rows.reduce((max,n)=>Math.max(max,n.number),0)+1;
      return saved?rows.map(n=>n.id===note.id?updated:n):[...rows,updated];
    },cx,(rows,task)=>{
      if (this.draft!==draft) return;
      if (this.input.value()===typed) this.cancel(task);
      else this.draft={...rows.find(n=>n.id===note.id),saved:true};
    });
  }
  cancel(cx) {
    const wasEditing=Boolean(this.draft);
    this.draft=null;
    this.drag=null;
    if (wasEditing) this.onClose?.(cx);
    cx.notify();
  }
  remove(cx) {
    if (this.draft?.saved) this.removeNote(this.draft,cx);
  }
  removeNote(note,cx) {
    const {id,text}=note;
    const closingDraft=this.draft?.id===id?this.draft:null;
    this.commit(rows=>{
      const current=rows.find(n=>n.id===id);
      if (current && current.text!==text) throw new Error("다른 창에서 수정했습니다. 다시 열어 확인하세요.");
      return rows.filter(n=>n.id!==id);
    },cx,(_rows,task)=>{
      if (closingDraft && this.draft===closingDraft) this.cancel(task);
    },"주석을 삭제할 수 없습니다");
  }
  copyOptions() {
    return action("annotation-path-option",this.includePaths?"경로 포함 ✓":"경로 제외",task=>{
      this.includePaths=!this.includePaths; task.notify();
    });
  }
  copy(list,cx) {
    if (!list.length) return;
    const includePaths=this.includePaths;
    cx.spawn(async task=>{
      const pct=v=>Number((v*100).toFixed(2))+"%";
      const name=this.doc.source.split(/[\\/]/).pop();
      const lines=["문서 수정 요청",includePaths?this.doc.source:name];
      if (includePaths) lines.push("머신: "+(this.doc.on ?? "local"));
      let expired=false;
      for (const n of list) {
        const page=typeof n.page==="number"?(n.page+1)+"쪽":includePaths?n.page:String(n.page).split(/[?#]/)[0].split(/[\\/]/).pop();
        const {x,y,w,h}=n.rect;
        lines.push("",`#${n.number} · ${page}`,`영역 (왼쪽, 위, 너비, 높이): ${[x,y,w,h].map(pct).join(", ")}`);
        if (n.quote) lines.push("선택한 문구: "+n.quote);
        if (includePaths && n.snapshot) {
          try {
            const clip=await bridge({action:"annotation-clip",job:jobId(),image:n.snapshot.path,pixels:n.snapshot.pixels});
            if (!clip.path) throw new Error("Image unavailable");
            lines.push("선택 영역 이미지: "+clip.path);
          } catch { expired=true; }
        }
        lines.push("요청: "+n.text);
      }
      task.write_to_clipboard(lines.join("\n"));
      notify({title:"주석 "+list.length+"개 복사됨",body:expired?"이미지 캐시가 만료되었거나 영역을 잘라낼 수 없어 텍스트만 복사했습니다.":"CLI 입력창에 붙여넣으세요."});
    });
  }
  mark(note,box,selected) {
    const r=displayRect(note.rect,box);
    return div().absolute().left(r.left).top(r.top).w(r.width).h(r.height).border(1.5).border_dashed()
      .border_color(selected?BLUE:"#4b9fff").bg(selected?"#458fff24":"#458fff15")
      .child(div().absolute().top(-10).right(-9).child(numberDot(note.number)));
  }
  surface(boxes,width,height,afterEdit) {
    const all=this.all(), marks=[];
    for (const box of boxes) {
      for (const n of all) if (n.page===box.key && n.id!==this.draft?.id) marks.push(this.mark(n,box,false));
      if (this.draft?.page===box.key) marks.push(this.mark(this.draft,box,true));
      if (this.drag?.page===box.key) {
        const rect=rectAt(this.drag.start,this.drag.end,box);
        marks.push(this.mark({rect,number:this.nextNumber()},box,true));
      }
    }
    return div().id("annotation-surface").absolute().left(0).top(0).w(width).h(height).cursor_crosshair().children(marks)
      .on_mouse_down("left",(e,cx)=>this.down(e,boxes,cx))
      .on_mouse_move((e,cx)=>this.move(e,cx))
      .on_mouse_up("left",(e,cx)=>{
        const previous=this.draft;
        this.up(e,boxes,cx);
        if (!previous && this.draft) afterEdit?.(cx);
      }).on_hover((inside,cx)=>{if (!inside && this.drag) {this.drag=null;cx.notify();}});
  }
  cardBox(boxes,width) {
    const page=this.draft && boxes.find(b=>b.key===this.draft.page);
    if (!page) return null;
    const r=displayRect(this.draft.rect,page),w=Math.min(328,Math.max(1,width-8));
    const text=this.input.value();
    const controlsWidth=this.draft.saved?146:86;
    const long=text.includes("\n") || Array.from(text).length>Math.max(14,(w-controlsWidth)/11);
    return {left:Math.max(4,Math.min(width-w-4,r.left)),top:r.top+r.height+8,width:w,
      height:long?68:44};
  }
  card(box) {
    const n=this.draft, text=this.input.value(), empty=!text.trim();
    const icon=(id,glyph,label,click,primary=false)=>h_flex().id(id).size(28).flex_none().rounded_full()
      .items_center().justify_center().text_size(glyph.length===1?17:11).font_semibold().cursor_pointer().tooltip(label)
      .bg(primary?(empty?"#55585d":BLUE):CARD).text_color(primary?"#ffffff":"#d0d3d7")
      .hover(el=>el.bg(primary && !empty?"#247fdd":"#44474c"))
      .on_click((_e,cx)=>{cx.stop_propagation();if(!primary || !empty)click(cx);}).child(glyph);
    const row=h_flex().w_full().flex_1().min_h(0).items_center().gap(2)
      .child(Textarea.new(this.input).flex_1().min_w(0).h(box.height-12)
        .px(6).py(5).bg(CARD).text_color(INK).text_size(13))
      .when(n.saved,el=>el
        .child(icon("annotation-copy-one","복사","주석 복사",cx=>this.copy([{...n,text:this.input.value()}],cx)))
        .child(icon("annotation-delete","삭제","주석 삭제",cx=>this.remove(cx))))
      .child(icon("annotation-cancel","×","취소 · Esc",cx=>this.cancel(cx)))
      .child(icon("annotation-save","✓","저장 · Enter",cx=>this.save(cx),true));
    return v_flex().id("annotation-editor").absolute().left(box.left).top(box.top).w(box.width).h(box.height)
      .px(7).py(5).rounded(22).shadow_lg().border_1().border_color("#46484d").bg(CARD).text_color(INK)
      .track_focus(this.editorFocus).key_context(EDITOR_CONTEXT)
      .on_action(SAVE_ACTION,(_e,cx)=>{cx.stop_propagation();this.save(cx);})
      .on_action(NEWLINE_ACTION,(_e,cx)=>{cx.stop_propagation();this.input.replace("\n");})
      .on_action(CANCEL_ACTION,(_e,cx)=>{cx.stop_propagation();this.cancel(cx);})
      .on_mouse_down("left",(_e,cx)=>cx.stop_propagation()).on_mouse_up("left",(_e,cx)=>cx.stop_propagation())
      .child(row);
  }
}
