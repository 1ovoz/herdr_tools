import { openOverlay, shared, spaces, focused, panes, run, setShared, notify } from "herdr";
import { jobId } from "./actions.js";

const TAB_DOCS = "personal-files.document-tabs";
const PANE_DOCS = "personal-files.document-panes";
const DOCUMENTS_AT_PANE = "personal-files.pane-documents";
const GROUPS = "personal-files.file-groups";
const DOCUMENT_DRAFTS = "personal-files.document-drafts";

function groups() { return shared(GROUPS) || {}; }
export function groupState(id) { return groups()[id]; }

export function hasDocumentDraft(pane,id) {
  const ids=shared(DOCUMENT_DRAFTS)?.[pane];
  return id==null ? Boolean(ids?.length) : Boolean(ids?.includes(id));
}

export function setDocumentDraft(pane,id,protectedDraft) {
  const all={...shared(DOCUMENT_DRAFTS)};
  const ids=all[pane] || [];
  if (id==null) {
    if (!ids.length) return;
    delete all[pane];
  } else {
    if (protectedDraft===ids.includes(id)) return;
    const next=protectedDraft?[...ids,id]:ids.filter(item=>item!==id);
    if (next.length) all[pane]=next;
    else delete all[pane];
  }
  setShared(DOCUMENT_DRAFTS,all);
}

function blockDraftMove(pane,id,opened=false) {
  if (!hasDocumentDraft(pane,id)) return false;
  notify({title:opened?"Original file kept open with its draft":"Save or discard the draft before moving this file",
    level:"warning"});
  return true;
}

function closeMovedDocument(pane,doc,close) {
  const entry=Object.entries(groups()).find(([,group])=>group.pane===pane);
  const group=entry?.[1];
  const item=group?.docs.find(candidate=>doc.id?candidate.id===doc.id:sameFile(candidate,doc));
  if (group && !item) return;
  if (!group && !sameFile(shared(DOCUMENTS_AT_PANE)?.[pane],doc)) return;
  const hasOtherFiles=group?.docs.length>1;
  // The user can edit the original while Herdr is creating the destination.
  if (blockDraftMove(pane,hasOtherFiles?item.id:null,true)) return;
  if (hasOtherFiles) closePage(entry[0],item.id);
  else close();
}

function writeGroup(id, group) {
  const all = {...groups()};
  // Keep groups on briefly disconnected machines. Reclaim old, closed entries first.
  const live = new Set(panes().map(p => p.pane));
  const stale = Object.keys(all).filter(key => key !== id && !live.has(all[key].pane));
  for (const key of stale.slice(0, Math.max(0,stale.length-64))) delete all[key];
  setShared(GROUPS, {...all,[id]:group});
}

function sameFile(a,b) {
  if (!a?.source || !b?.source || (a.on ?? null) !== (b.on ?? null)) return false;
  const path = value => {
    const windows=/^(?:[a-z]:[\\/]|\\\\|\/\/)/i.test(value);
    const normal=windows ? value.replace(/\\/g,"/").toLowerCase() : value;
    const prefix=normal.startsWith("//") ? "//" : normal.startsWith("/") ? "/" : "";
    return prefix + normal.split("/").filter(part=>part && part!==".").join("/");
  };
  return path(a.source) === path(b.source);
}

function publishActive(group) {
  if (!group.pane) return;
  const current = group.docs.find(doc => doc.id === group.active);
  const single = panes().filter(p => p.tab === group.tab).length === 1;
  if (current) registerDocument({...current,split:!single},group.tab,group.pane,current.anchorTab);
  else {
    remember(DOCUMENTS_AT_PANE,group.pane,null);
    if (single) remember(TAB_DOCS,group.tab,null);
  }
}

export function attachGroup(p, pane) {
  const id = p.groupId || p.id || (pane && "pane-"+pane.pane);
  if (!id) return null;
  let group = groupState(id);
  if (!group) {
    const {opening,...document}=p;
    const seed = p.source ? {...fileDocument(p.source,p.on),...document,id:p.id || jobId()} : null;
    group = {docs:seed?[seed]:[],active:seed?.id ?? null,anchorPane:p.anchorPane,
      tab:p.anchorTab,created:Date.now()};
    if (opening) group.opening=opening;
  } else if (!pane || group.pane === pane.pane && group.tab === pane.tab) return id;
  if (pane) {
    const {opening,...attached}=group;
    group = {...attached,pane:pane.pane,tab:pane.tab};
  }
  writeGroup(id,group);
  publishActive(group);
  return id;
}

export function choosePage(id,page) {
  const group=groupState(id);
  if (!group || !group.docs.some(doc=>doc.id===page)) return;
  if (group.active!==page) {
    const next={...group,active:page};
    writeGroup(id,next);
    publishActive(next);
  }
}

export function closePage(id,page) {
  const group=groupState(id);
  if (!group) return;
  const index=group.docs.findIndex(doc=>doc.id===page);
  if (index<0) return;
  const docs=group.docs.filter(doc=>doc.id!==page);
  const active=group.active===page ? docs[Math.min(index,docs.length-1)]?.id ?? null : group.active;
  const next={...group,docs,active};
  writeGroup(id,next);
  publishActive(next);
}

export function groupPaneFor(p) {
  const all=groups(), group=all[p.groupId || p.id];
  const list=panes().filter(entry=>entry.mod==="personal-files");
  const known=group?.pane || documentPane(p.id);
  if (known) return list.find(entry=>entry.pane===known);
  const opening=group?.opening || p.opening;
  if (opening) return openingPane(opening);
  // Old link-created tabs may have no document id. Prefer their persisted pane registration.
  const old=shared(DOCUMENTS_AT_PANE) || {};
  const matching=list.find(entry=>old[entry.pane] && sameFile(old[entry.pane],p) &&
    (!p.id || old[entry.pane].id===p.id));
  if (matching) return matching;
  const current=focused();
  return list.find(entry=>entry.pane===current?.pane && !Object.values(all).some(g=>g.pane===entry.pane));
}

function openingPane(opening) {
  const space=spaces().find(s=>s.id===opening.space);
  const tabs=space?.tabs.filter(t=>opening.tab ? t.id===opening.tab :
    !opening.before.includes(t.id) && t.name===opening.name);
  if (!tabs?.length) return undefined;
  const attached=new Set(Object.values(groups()).map(group=>group.pane));
  const candidates=panes().filter(p=>p.mod==="personal-files" && !attached.has(p.pane) &&
    tabs.some(t=>t.id===p.tab) && (!opening.tab || !opening.before.includes(p.pane)));
  return candidates.length===1 ? candidates[0] : undefined;
}

export function routeDocument(doc,spaceId,tabId,paneId,{reuseWorkspace=false}={}) {
  const space=spaces().find(s=>s.id===spaceId);
  if (!space || !doc?.source) return false;
  const tabs=new Set(space.tabs.map(t=>t.id));
  const live=panes().filter(p=>tabs.has(p.tab));
  const tab=tabs.has(tabId)?tabId:space.tabs.find(t=>t.active)?.id;
  const owner=live.find(p=>p.tab===tab && p.pane===paneId) ||
    live.find(p=>p.tab===tab && (p.focused || p.pane===focused()?.pane)) || live.find(p=>p.tab===tab);
  const all=Object.entries(groups());
  const assigned=p=>all.find(([,g])=>g.tab===p.tab && g.pane===p.pane);
  function focus(p) {
    if (!space.active) run("space.select",{id:space.id});
    if (focused()?.tab!==p.tab) run("tab.select",{id:p.tab});
    const zoomed=live.find(item=>item.tab===p.tab && item.zoomed && item.pane!==p.pane);
    if (zoomed) run("pane.zoom",{pane:zoomed.pane});
    run("pane.focus",{pane:p.pane});
  }
  const old=shared(DOCUMENTS_AT_PANE) || {};
  const documents=live.filter(p=>p.mod==="personal-files" && p.pane!==owner?.pane);
  if (owner?.mod==="personal-files") documents.unshift(owner);
  for (const p of documents) {
    const entry=assigned(p);
    const hit=entry?.[1].docs.find(item=>sameFile(item,doc));
    if (hit || !entry && sameFile(old[p.pane],doc)) {
      if (hit) choosePage(entry[0],hit.id);
      focus(p);
      return true;
    }
  }
  const now=Date.now();
  const pending=all.filter(([,g])=>{
    if (g.pane) return false;
    const recent=now-g.created<10000;
    const opening=g.opening;
    if (!opening) return recent && tabs.has(g.tab);
    return opening.space===space.id && (!opening.tab || tabs.has(opening.tab)) &&
      (recent || Boolean(openingPane(opening)));
  });
  function focusPending(id,group) {
    const pane=group.opening && openingPane(group.opening);
    if (pane) {
      attachGroup({groupId:id},pane);
      focus(pane);
    }
  }
  for (const [id,group] of pending) {
    const hit=group.docs.find(item=>sameFile(item,doc));
    if (hit) {
      choosePage(id,hit.id);
      focusPending(id,group);
      return true;
    }
  }

  const reusable=p=>assigned(p) || old[p.pane];
  const target=reuseWorkspace ? documents.find(p=>p.tab===tab && reusable(p)) || documents.find(reusable) :
    owner?.mod==="personal-files" ? owner : undefined;
  let id=target && (assigned(target)?.[0] || (old[target.pane] && attachGroup(old[target.pane],target)));
  if (!id && owner && !reuseWorkspace) id=all.find(([,g])=>g.tab===tab && g.anchorPane===owner.pane &&
    documents.some(p=>p.pane===g.pane))?.[0];
  if (!id) id=pending.find(([,g])=>reuseWorkspace || g.anchorPane===owner?.pane && g.tab===tab)?.[0];
  const page={...doc,id:jobId()};
  if (id) {
    const group=groupState(id);
    const next={...group,docs:[...group.docs,page],active:page.id};
    writeGroup(id,next);
    publishActive(next);
    if (next.pane) focus(next);
    else focusPending(id,next);
    return true;
  }
  id=jobId();
  const opening={space:space.id,tab:owner?.tab,name:doc.name,
    before:owner ? live.filter(p=>p.tab===tab).map(p=>p.pane) : [...tabs]};
  const p={...page,groupId:id,anchorPane:owner?.pane,anchorTab:tab,opening};
  // The document view can mount within run() or after a later layout update.
  attachGroup(p);
  try {
    if (owner) run("pane.split",{pane:owner.pane,direction:"right",mod:"personal-files",props:p});
    else run("tab.new",{space:space.id,name:doc.name,mod:"personal-files",props:p});
  } catch (error) {
    const current={...groups()};
    if (!current[id]?.pane) {
      delete current[id];
      setShared(GROUPS,current);
    }
    throw error;
  }
  if (!groupState(id)?.pane) {
    const created=openingPane(opening);
    if (created) attachGroup(p,created);
  }
  return true;
}

export function fileDocument(source,on) {
  return {source,on,mode:/\.pdf$/i.test(source)?"pdf":"document",name:source.split(/[\\/]/).pop()};
}

export function documentsByTab() { return shared(TAB_DOCS) || {}; }
export function documentPane(id) { return id ? shared(PANE_DOCS)?.[id] : null; }

function remember(key,id,value) {
  const entries=Object.entries(shared(key)||{}).filter(([name])=>name!==id).slice(-99);
  setShared(key,Object.fromEntries([...entries,[id,value]]));
}

export function registerDocument(doc, tab, pane, anchorTab) {
  if (doc?.id) remember(PANE_DOCS,doc.id,pane);
  if (doc?.source && pane) remember(DOCUMENTS_AT_PANE,pane,{...doc,anchorTab,tab});
  if (!doc?.split && doc?.source && tab) remember(TAB_DOCS,tab,{...doc,anchorTab,tab});
}

export function saveDocumentPosition(tab, pane, id, position) {
  const location=Object.entries(groups()).find(([,g])=>g.pane===pane && g.docs.some(doc=>doc.id===id));
  if (location) {
    const [key,group]=location;
    writeGroup(key,{...group,docs:group.docs.map(doc=>doc.id===id ? {...doc,position} : doc)});
  }
  const placed=shared(DOCUMENTS_AT_PANE)?.[pane];
  if (placed && (placed.id??null)===(id??null)) remember(DOCUMENTS_AT_PANE,pane,{...placed,position});
  const entry=documentsByTab()[tab];
  if (entry && (entry.id??null)===(id??null)) remember(TAB_DOCS,tab,{...entry,position});
}

async function newDocumentTab(doc,space,anchorTab,cx) {
  const before=new Set(space.tabs.map(tab=>tab.id));
  const id=jobId();
  const next={source:doc.source,on:doc.on,mode:doc.mode,name:doc.name,position:doc.position,id,anchorTab};
  run("tab.new",{name:doc.name,space:space.id,mod:"personal-files",props:next});
  for(let retry=0;retry<40;retry++) {
    const shown=spaces().find(s=>s.id===space.id);
    if (!shown) return false;
    const tab=shown.tabs.find(t=>!before.has(t.id) && t.name===doc.name && t.active);
    const pane=panes().find(p=>p.tab===tab?.id && p.mod==="personal-files");
    if (pane) {
      attachGroup(next,pane);
      return true;
    }
    await cx.sleep(50);
  }
  return false;
}

export function openDocument(doc,cx,paneId) {
  const space=spaces().find(s=>s.active);
  const current=focused();
  if (space) return routeDocument(doc,space.id,current?.tab,paneId || current?.pane,{reuseWorkspace:true});
  return false;
}

export async function liftPane(paneId,cx) {
  const layoutPanes=panes();
  const source=layoutPanes.find(p=>p.pane===paneId);
  const space=spaces().find(s=>s.active);
  if (!source || !space?.tabs.some(tab=>tab.id===source.tab) ||
      layoutPanes.filter(p=>p.tab===source.tab).length<2) return false;

  if (source.mod==="personal-files") {
    const doc=shared(DOCUMENTS_AT_PANE)?.[paneId];
    if (!doc || blockDraftMove(paneId,doc.id) || !await newDocumentTab(doc,space,source.tab,cx)) return false;
    if (panes().some(p=>p.pane===paneId && p.tab===source.tab))
      closeMovedDocument(paneId,doc,()=>run("pane.close",{pane:paneId}));
    return true;
  }

  const terminal=source.terminal;
  if (!terminal) return false;
  run("terminal.park",{terminal});
  for (let attempt=0;attempt<100 && panes().some(p=>p.terminal===terminal);attempt++) await cx.sleep(100);
  if (panes().some(p=>p.terminal===terminal)) return false;
  if (!spaces().some(s=>s.id===space.id && s.active)) run("space.select",{id:space.id});
  run("terminal.keep",{terminal,place:"tab"});
  for (let attempt=0;attempt<100;attempt++) {
    const moved=panes().find(p=>p.terminal===terminal && p.tab!==source.tab);
    if (moved) {
      if (source.name) run("tab.rename",{id:moved.tab,name:source.name});
      return true;
    }
    await cx.sleep(100);
  }
  throw new Error("The terminal is still running. Open it from Agents and choose Keep as tab.");
}

export function startDocumentDrag(doc, side) {
  openOverlay({mod:"personal-files",kind:"window",key:"personal-files-drag",frame:"none",
    width:1,height:1,at:{x:0,y:0},props:{mode:"drop",drag:doc,side}});
}

export function movement(start,event) {
  return Math.hypot(event.position.x-start.x,event.position.y-start.y)>5;
}

export async function splitDocument(doc,side,cx) {
  const space=spaces().find(s=>s.active);
  if (!space) return false;
  const sourcePanes=doc.tab?panes().filter(p=>p.tab===doc.tab):[];
  const canMove=sourcePanes.length===1 && sourcePanes[0].mod==="personal-files";
  if (canMove && blockDraftMove(sourcePanes[0].pane,doc.id)) return false;
  const listed=space.tabs.filter(tab=>tab.id!==doc.tab);
  const target=listed.find(tab=>tab.active)||listed.find(tab=>tab.id===doc.anchorTab)||[...listed].reverse().find(tab=>panes().some(p=>p.tab===tab.id && p.terminal))||listed.at(-1);
  if (!target) {
    notify({title:"Open a workspace tab to split beside",level:"info"});
    return false;
  }
  if (!target.active) run("tab.select",{id:target.id});
  for(let retry=0;retry<20 && focused()?.tab!==target.id;retry++) await cx.sleep(40);
  const current=focused();
  const list=panes().filter(p=>p.tab===target.id);
  const anchor=side==="left"?list[0]:list.at(-1);
  if (!anchor || current?.tab!==target.id) return false;
  if (canMove && blockDraftMove(sourcePanes[0].pane,doc.id)) return false;
  const seen=new Set(list.map(p=>p.pane));
  const next={source:doc.source,on:doc.on,mode:doc.mode,name:doc.name,split:true,id:jobId(),position:doc.position};
  run("pane.split",{pane:anchor.pane,direction:"right",mod:"personal-files",props:next});
  let created;
  for(let retry=0;retry<45;retry++) {
    created=panes().find(p=>p.tab===target.id && !seen.has(p.pane) && p.mod==="personal-files");
    if (created) break;
    await cx.sleep(55);
  }
  if (!created) return false;
  attachGroup(next,created);
  if (side==="left") run("pane.swap",{pane:created.pane,target:anchor.pane});
  const remaining=canMove?panes().filter(p=>p.tab===doc.tab):[];
  if (remaining.length===1 && remaining[0].pane===sourcePanes[0].pane && remaining[0].mod==="personal-files") {
    closeMovedDocument(remaining[0].pane,doc,()=>run("tab.close",{id:doc.tab,confirmed:true}));
  }
  run("pane.focus",{pane:created.pane});
  return true;
}

// The drag crosses separate pane runtimes. Only identifiers and the one-use
// handoff ticket travel through Herdr. Never publish editor contents here.
const FILE_DRAG="personal-files.file-tab-drag";
export function fileDrag() {
  const drag=shared(FILE_DRAG);
  return drag && Date.now()<drag.expires ? drag : null;
}

export function startFileDrag(from,id) {
  const source=groupState(from);
  if (!source?.pane || !source.docs.some(item=>item.id===id)) return;
  const current=fileDrag();
  if (current && current.stage!=="drag") return;
  const drag={nonce:jobId(),from,id,stage:"drag",expires:Date.now()+20000};
  setShared(FILE_DRAG,drag);
  return drag.nonce;
}

export function updateFileDrag(drag,next) {
  const previous=shared(FILE_DRAG);
  if (!drag || previous?.nonce!==drag.nonce || previous.stage!==drag.stage) return false;
  setShared(FILE_DRAG,next ? {...drag,...next,expires:Date.now()+15000} : null);
  return true;
}

export function dropFileTab(drag,to,before,side) {
  const source=groupState(drag.from), target=groupState(to);
  if (!source?.pane || !target?.pane || target.tab!==source.tab || drag.stage!=="drag") return;
  if (drag.from===to && !side) {
    if (!updateFileDrag(drag,null)) return;
    const item=source.docs.find(doc=>doc.id===drag.id);
    if (!item || drag.id===before) return;
    const docs=source.docs.filter(doc=>doc!==item);
    const index=before ? docs.findIndex(doc=>doc.id===before) : docs.length;
    if (index<0) return;
    docs.splice(index,0,item);
    writeGroup(to,{...source,docs});
    return;
  }
  updateFileDrag(drag,{to,before,side,stage:"request"});
}

export function movingDocument(drag) {
  const all=groups(), from=all[drag.from], to=all[drag.to];
  const item=from?.docs.find(doc=>doc.id===drag.id);
  if (!item || !to || from.tab!==to.tab || focused()?.tab!==from.tab) return;
  const live=panes().filter(p=>p.tab===from.tab && p.mod==="personal-files");
  if (![from,to].every(g=>live.some(p=>p.pane===g.pane))) return;
  if (drag.from!==drag.to && to.docs.some(doc=>sameFile(doc,item))) return;
  return {all,from,to,item};
}

export async function splitFileTarget(drag,cx) {
  const state=movingDocument(drag);
  if (!state || !["left","right","up","down"].includes(drag.side)) return;
  const anchor=state.to.pane;
  const before=new Set(panes().map(p=>p.pane));
  const groupId=jobId();
  const p={mode:"group",groupId,anchorTab:state.to.tab,transfer:state.item.transfer};
  const direction=["up","down"].includes(drag.side)?"down":"right";
  run("pane.split",{pane:anchor,direction,mod:"personal-files",props:p});
  for (let i=0;i<120;i++) {
    if (fileDrag()?.nonce!==drag.nonce) return;
    const added=panes().filter(row=>row.tab===state.to.tab && row.mod==="personal-files" && !before.has(row.pane));
    const pane=added.find(row=>row.pane===groupState(groupId)?.pane) || (added.length===1 && added[0]);
    if (pane) {
      if (Object.entries(groups()).some(([key,g])=>key!==groupId && g.pane===pane.pane)) return;
      attachGroup(p,pane);
      if (drag.side==="left" || drag.side==="up") run("pane.swap",{pane:pane.pane,target:anchor});
      return groupId;
    }
    await cx.sleep(50);
  }
}

// Write both memberships together. No intermediate frame can lose the tab.
export function commitFileTab(drag,position) {
  const state=movingDocument(drag);
  if (!state || drag.from===drag.to || fileDrag()?.nonce!==drag.nonce) return false;
  const {all,from,to,item}=state;
  const docs=[...to.docs], index=drag.before ? docs.findIndex(doc=>doc.id===drag.before) : docs.length;
  if (index<0) return false;
  const rest=from.docs.filter(doc=>doc!==item);
  const active=from.active!==item.id ? from.active : rest[Math.min(rest.length-1,from.docs.indexOf(item))]?.id ?? null;
  const old={...from,docs:rest,active};
  docs.splice(index,0,{...item,groupId:drag.to,position:position || item.position});
  const next={...to,docs,active:item.id};
  setShared(GROUPS,{...all,[drag.from]:old,[drag.to]:next});
  publishActive(old);
  publishActive(next);
  updateFileDrag(drag,null);
  run("pane.focus",{pane:to.pane});
  if (!rest.length && !drag.retainEmpty && !groupState(drag.from)?.docs.length)
    run("pane.close",{pane:from.pane});
  return true;
}
