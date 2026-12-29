import { View, div, svg, image } from "gpui-kit";
import { h_flex, v_flex, ScrollHandle } from "gpui-base";
import { spaces, panes, props, run, openOverlay, closeOverlay, theme, window, shared, layout, settings } from "herdr";
import * as herdr from "herdr";
import { attachGroup, hasDocumentDraft } from "../personal-files/document-drag.js";
import { jobId } from "../personal-files/actions.js";

function find(node, id) {
  if (node?.id === id) return node;
  for (const child of node?.children ?? []) {
    const found = find(child, id);
    if (found) return found;
  }
  return null;
}

// Same as the agents mod: drops a status glyph, keeps a leading bracket or quote.
const clean = (s) => (s ?? "").replace(/^[^\p{L}\p{N}\p{Ps}\p{Pi}]+/u, "").replace(/^\[ [!.] \] /, "").trim();

// A tab Herdr named (unnamed, or after its program) follows its agent's live
// title, as the agents list does; a name the person gave stays.
function label(tab, lead) {
  const prog = lead?.program?.name;
  const base = tab.named ? tab.name : prog ?? "Terminal";
  if (!lead?.program?.agent) return base;
  const live = clean(lead.title);
  // clean() would strip a path's leading ~ or /: test the title with only its status glyph gone.
  const path = /^[~/]|^[A-Za-z]:\\/.test((lead.title ?? "").replace(/^[^\p{L}\p{N}~/]+/u, ""));
  const telling = live && live !== lead.terminal && live !== prog && !path && !live.includes("@") && live.toLowerCase() !== lead.program.key;
  return (tab.name === prog || !tab.named) && telling ? live : base;
}

export default class Tabs extends View {
  init(_props, cx) {
    if (props()?.mode === "layout") {
      this.layoutIndex = 0;
      this.layoutFocus = cx.focus_handle();
      this.layoutFocus.focus();
      return;
    }
    this.pressed = null;
    this.scroll = ScrollHandle.new();
    try { this.panels = JSON.parse(localStorage.getItem("panels") ?? "{}"); } catch { this.panels = {}; }
    if (!this.panels || typeof this.panels !== "object" || Array.isArray(this.panels)) this.panels = {};
    this.swipe = { acc: 0, steps: 0, at: 0, last: 0 };
  }

  chooseLayout(action) {
    const target = props();
    closeOverlay(target.overlay);
    const space = spaces().find(s => s.active);
    if (!space?.tabs.some(t => t.active && t.id === target.tab)) return;
    const list = panes().filter(p => p.tab === target.tab);
    const pane = list.find(p => p.pane === target.pane);
    if (!pane) return;
    const zoomed = list.find(p => p.zoomed);
    if (action === "restore") {
      if (zoomed) run("pane.zoom", { pane: zoomed.pane });
      return;
    }
    if (action === "single") {
      if (!zoomed && list.length > 1) run("pane.zoom", { pane: pane.pane });
      return;
    }
    if (zoomed) run("pane.zoom", { pane: zoomed.pane });
    const args = { pane: pane.pane, direction: action };
    const files = find(layout(), "files")?.content;
    const standalone = files?.mod === "personal-files";
    if (!(files?.props?.pdf ?? standalone)) {
      run("pane.split", args);
      return;
    }
    const group = { mode: "group", groupId: jobId(), transfer: files?.props?.transfer ?? standalone,
      anchorTab: target.tab };
    const before = new Set(list.map(p => p.pane));
    run("pane.split", { ...args, mod: "personal-files", props: group });
    const created = panes().filter(p => p.tab === target.tab && p.mod === "personal-files" && !before.has(p.pane));
    if (created.length === 1) attachGroup(group, created[0]);
  }

  layoutMenu() {
    const t = theme();
    const zoomed = panes().some(p => p.tab === props().tab && p.zoomed);
    const rows = [
      zoomed ? ["restore", "unzoom", "Restore split view"] : ["single", "zoom", "Single pane view"],
      ["right", "split-right", "Split left / right"],
      ["down", "split-down", "Split top / bottom"]
    ];
    return v_flex().id("layout-menu").track_focus(this.layoutFocus).w_full().p(5).bg(t.popover)
      .on_key_down((e, cx) => {
        if (e.key === "down") this.layoutIndex = (this.layoutIndex + 1) % rows.length;
        else if (e.key === "up") this.layoutIndex = (this.layoutIndex + rows.length - 1) % rows.length;
        else if (e.key === "enter") this.chooseLayout(rows[this.layoutIndex][0]);
        else return;
        cx.stop_propagation(); cx.notify();
      })
      .child(div().px(8).py(4).text_size(11).text_color(t.dim).child("Active pane"))
      .children(rows.map(([action, icon, name], i) => h_flex().id(`layout-${action}`).h(30).px(8).gap(9)
        .rounded(6).items_center().text_size(12.8).text_color(t.foreground)
        .when(i === this.layoutIndex, el => el.bg(t.selected)).hover(el => el.bg(t.hover))
        .on_click(() => this.chooseLayout(action))
        .child(svg(`mods/pane/${icon}.svg`).size(14)).child(name)));
  }

  // One tab per wheel notch. A touchpad or smooth-scrolling mouse sends many
  // small events per gesture: a short swipe or one smoothed notch (about
  // 25 px) switches one tab, a longer swipe keeps going a tab per 60 px, at
  // most one every 100 ms so each shows.
  wheel(e) {
    if (e.delta_lines) {
      if (e.delta_lines.y) run(e.delta_lines.y > 0 ? "tab.prev" : "tab.next");
      return;
    }
    const s = this.swipe, now = Date.now();
    // Phases often arrive only as moves (a macOS touchpad included): a pause
    // or a turn starts a new gesture.
    if (e.touch_phase === "started" || now - s.at > 250 || e.delta.y * s.acc < 0) Object.assign(s, { acc: 0, steps: 0 });
    s.at = now;
    s.acc += e.delta.y;
    const need = s.steps ? 60 : 20;
    if (Math.abs(s.acc) < need || now - s.last < 100) return;
    s.acc -= Math.sign(s.acc) * need;
    s.steps++;
    s.last = now;
    run(e.delta.y > 0 ? "tab.prev" : "tab.next");
  }

  // The side panel is remembered per space: switching shows that space's choice
  // (closed if it never had one), and opening or closing it records it.
  syncPanel(space, panel, body, enabled) {
    if (!space || !panel) return;
    const now = panel.hidden ? null : body?.active ?? null;
    if (space.id !== this.space) {
      const first = this.space === undefined;
      this.space = space.id; this.pending = null;
      if (!(first && !(space.id in this.panels))) {
        const stored = this.panels[space.id] ?? null, want = enabled.includes(stored) ? stored : null;
        if (want !== now) {
          this.pending = { want, until: Date.now() + 1000 };
          if (want) { run("layout.select", { stack: "panel-body", child: want }); run("layout.show", { id: "panel" }); }
          else run("layout.hide", { id: "panel" });
          return;
        }
      }
    }
    // Until the restore lands (or something else won), the old state isn't a choice.
    if (this.pending) {
      if (this.pending.want !== now && Date.now() < this.pending.until) return;
      this.pending = null;
    }
    if (this.panels[space.id] === now) return;
    this.panels[space.id] = now;
    localStorage.setItem("panels", JSON.stringify(this.panels));
  }

  syncSheetSidebar(sidebar, w) {
    const mode = herdr.layoutOptions?.()?.sidebar_button === "hide" ? "hide" : "rail";
    const previous = this.sheetSidebarMode;
    this.sheetSidebarMode = mode;
    if (previous === mode || herdr.checking?.()) return;
    const width = sidebar.size?.px ?? 268;
    const key = JSON.stringify(["sidebar.width", shared("layout")]);
    if (mode === "hide" && previous === "rail" && width < 160) {
      const remembered = shared(key);
      run("layout.hide", { id: "sidebar" });
      run("layout.show", { id: "sheet-left-margin" });
      run("layout.resize", { id: "sidebar", px: remembered >= 160 ? remembered : 268 });
    } else if (mode === "rail" && previous === "hide" && sidebar.hidden) {
      if (width >= 160) herdr.setShared(key, width);
      run("layout.resize", { id: "sidebar", px: w?.platform === "macos" ? 76 : 44 });
      run("layout.show", { id: "sidebar" });
      run("layout.hide", { id: "sheet-left-margin" });
    }
  }

  render() {
    if (props()?.mode === "layout") return this.layoutMenu();
    const t = theme();
    const space = spaces().find(p => p.active);
    const shown = space?.tabs ?? [];
    const active = shown.findIndex(tab => tab.active);
    const selected = shown[active]?.id;
    if (selected !== this.selected || active !== this.selectedIndex) {
      this.selected = selected;
      this.selectedIndex = active;
      if (active >= 0) this.scroll.scroll_to_item(active);
    }
    const stop = (_e, cx) => cx.stop_propagation();
    const button = (id, label, action) => div().id(id).size(26).flex_none().flex().items_center().justify_center().rounded(6).text_color(t.dim).hover(s => s.bg(t.hover).text_color(t.foreground))
      .on_mouse_down("left", stop).on_click(action).child(label);
    // A host read copies every pane. Share the snapshot only within this render.
    const byTab = new Map();
    for (const pane of panes()) {
      const list = byTab.get(pane.tab);
      if (list) list.push(pane);
      else byTab.set(pane.tab, [pane]);
    }
    let documents;
    const item = (c, i) => {
      const tabPanes = byTab.get(c.id) ?? [];
      const lead = tabPanes.find(p => p.program?.agent) ?? tabPanes[0];
      let doc;
      if (tabPanes.length === 1 && lead?.mod === "personal-files") {
        documents ??= shared("personal-files.document-tabs") ?? {};
        doc = documents[c.id];
      }
      const drag=()=>{
        if (this.documentPress?.id!==c.id) return;
        this.documentPress=null;
        this.pressed=null;
        openOverlay({mod:"personal-files",kind:"window",key:"personal-files-drag",frame:"none",width:1,height:1,
          at:{x:0,y:0},props:{mode:"drop",drag:doc}});
      };
      const program = lead?.program;
      const name = label(c, lead);
      return h_flex().id(`tab-${c.id}`).h(29).px(10).gap(7).rounded(7).items_center().flex_none().text_size(12.8)
        // A rename or status dot on this or an earlier tab can push the active one out.
        .when(i <= active, el => el.on_size_change((_size, cx) => { this.scroll.scroll_to_item(active); cx.notify(); }))
        .border(1).border_color(c.active ? t.border : t.chrome).bg(c.active ? t.raised : t.chrome).text_color(c.active ? t.foreground : t.muted)
        .hover(s => s.bg(t.hover))
        .on_mouse_down("left", (e, cx) => { cx.stop_propagation(); this.pressed = i; this.documentPress=doc?{id:c.id,point:e.position}:null;if (e.click_count === 2) { this.documentPress=null;run("tab.rename", { id: c.id }); } })
        .when(Boolean(doc),el=>el.tooltip('Drag this document tab down into the work area to split')
          .on_mouse_move(event=>{
            const press=this.documentPress;
            if(press?.id!==c.id)return;
            const dx=event.position.x-press.point.x,dy=event.position.y-press.point.y;
            if(dy>5)drag();
            else if(Math.abs(dx)>7 && Math.abs(dx)>3*Math.abs(dy))press.horizontal=true;
          })
          .on_hover(hovered=>{if(!hovered && !this.documentPress?.horizontal)drag();}))
        .on_mouse_up("left", () => {
          this.documentPress=null;
          const from = this.pressed; this.pressed = null;
          if (from !== null && from !== i) run("tab.move", { id: shown[from].id, index: space.tabs.findIndex(x => x.id === c.id) + 1 });
          else run("tab.select", { id: c.id });
        })
        .on_mouse_down("right", (_e, cx) => { cx.stop_propagation(); openOverlay({ mod: "menu", kind: "popup", width: 200, props: { tab: "tab", target: { id: c.id, space: space.id } } }); })
        .when(Boolean(program?.icon), el => el.child(program.tint ? svg(program.icon).size(14).text_color(t.muted) : image(program.icon).size(14)))
        .child(div().max_w(170).truncate().child(c.zoomed ? `${name} Z` : name))
        .when(c.status === "working", el => el.child(svg("mods/workspace-chrome/spinner.svg").size(12).flex_none().text_color(t.working).spin(900)))
        .when(c.status === "blocked" || c.status === "done", el => el.child(div().size(6).rounded(3).bg(t[c.status])))
        .when(c.active, el => el.child(div().id(`close-${c.id}`).text_color(t.dim).on_mouse_down("left", stop).on_click((_e, cx) => {
          cx.stop_propagation();
          if (panes().some(pane => pane.tab === c.id && pane.mod === "personal-files" && hasDocumentDraft(pane.pane))) {
            herdr.notify({title:"Save or discard file drafts before closing this tab",level:"warning"});
            return;
          }
          run("tab.close", { id: c.id });
        }).child(svg("mods/pane/close.svg").size(12))));
    };
    const root = layout(), sidebar = find(root, "sidebar"), w = window();
    const sheetSidebar = sidebar && find(root, "sheet-left-margin");
    if (sheetSidebar) this.syncSheetSidebar(sidebar, w);
    const currentPanes = byTab.get(selected) ?? [];
    const target = currentPanes.find(p => p.zoomed) ?? currentPanes.find(p => p.focused)
      ?? currentPanes.find(p => p.pane === this.layoutPane) ?? currentPanes[0];
    this.layoutPane = target?.pane;
    // Old saved rails and a dragged-narrow sidebar can be smaller than the window buttons.
    const lightsPadding = w?.platform === "macos" && w.titlebar === "none" && !w.fullscreen && root?.traffic_lights
      ? Math.max(10, (root.traffic_lights[0] + 64) / settings().zoom - (sidebar?.hidden ? 0 : sidebar?.size?.px ?? 0))
      : 10;
    const panel = find(root, "panel"), body = find(root, "panel-body");
    const enabled = shared("workspace.panels") ?? ["files", "changes"];
    this.syncPanel(space, panel, body, enabled);
    const panelButton = (id, label, icon) => {
      const on = panel && !panel.hidden && body?.active === id;
      return h_flex().id(`panel-${id}`).h(26).px(8).gap(5).flex_none().items_center().rounded(6)
        .text_size(12).bg(on ? t.selected : t.chrome).text_color(on ? t.foreground : t.muted)
        .hover(s => s.bg(t.hover)).on_mouse_down("left", stop)
        .on_click(() => {
          if (on) run("layout.hide", { id: "panel" });
          else { run("layout.select", { stack: "panel-body", child: id }); run("layout.show", { id: "panel" }); }
        }).child(svg(icon).size(14)).child(label);
    };
    return h_flex().size_full().min_w(0).px(10).pl(lightsPadding).gap(3).items_center().bg(t.chrome).border_b(1).border_color(t.border)
      .on_mouse_up("left", () => { this.pressed = null; this.documentPress=null; })
      .on_scroll_wheel(e => this.wheel(e))
      .when(sheetSidebar && sidebar.hidden, el => el.child(button("show-sidebar", svg("mods/workspace-chrome/sidebar.svg").size(15), () => {
        const remembered = shared(JSON.stringify(["sidebar.width", shared("layout")]));
        if ((sidebar.size?.px ?? 0) < 160) run("layout.resize", { id: "sidebar", px: remembered >= 160 ? remembered : 268 });
        run("layout.show", { id: "sidebar" });
        run("layout.hide", { id: "sheet-left-margin" });
      }).accessibility_label("Show sidebar").tooltip("Show sidebar")))
      .child(h_flex().id("tab-scroll").flex_1().min_w(0).h_full().items_center().gap(3).overflow_x_scrollbar().track_scroll(this.scroll)
        .on_size_change((_size, cx) => { if (active >= 0) { this.scroll.scroll_to_item(active); cx.notify(); } })
        .children(shown.map(item)))
      .child(button("tab-new", "+", () => openOverlay({ mod: "new-menu", kind: "popup", width: 250, height: 512 })))
      .when(Boolean(target), el => el.child(h_flex().id("pane-layout").h(26).px(8).gap(5).flex_none()
        .items_center().rounded(6).text_size(12).text_color(t.muted).hover(s => s.bg(t.hover))
        .tooltip("Choose a layout for the active pane").on_mouse_down("left", stop)
        .on_click(() => openOverlay({ mod: find(root, "tabs")?.content?.mod ?? "personal-tabs", kind: "popup", width: 182, height: 126,
          props: { mode: "layout", tab: selected, pane: target.pane } }))
        .child(svg("mods/pane/split-right.svg").size(14)).child("Layout")))
      .when(enabled.includes("files"), el => el.child(panelButton("files", "Files", "mods/files/file.svg")))
      .when(enabled.includes("changes"), el => el.child(panelButton("changes", "Changes", "mods/changes/changes.svg")))
      .when(w?.buttons, el => el.child(button("minimize", w.platform === "windows" ? svg("mods/tabs/win-min.svg").size(16) : "−", () => run("window.minimize")))
        .child(button("maximize", w.platform === "windows" ? svg(`mods/tabs/${w.maximized ? "win-restore" : "win-max"}.svg`).size(16) : "□", () => run("window.maximize")))
        .child(button("close-window", w.platform === "windows" ? svg("mods/tabs/win-close.svg").size(16) : svg("mods/pane/close.svg").size(13), () => run("window.close"))));
  }
}
