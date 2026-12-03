import { View, div, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import * as herdr from "herdr";
import { props, theme, shared, setShared, openOverlay, closeOverlay, run, window, focused, checking } from "herdr";
import { accumulate, acknowledge, unreadCount, recent } from "./unread.js";
import { renderToast } from "./toast.js";

const KEY = "herdr-kit.unread";
function entries() {
  const stored=shared(KEY) || [];
  const list=recent(stored);
  if (!Array.isArray(stored) || stored.length!==list.length || list.some((item,i)=>item!==stored[i])) setShared(KEY,list);
  return list;
}
const badge = count => count > 99 ? "99+" : String(count);

export default class KitVersion extends View {
  init(_props, cx) {
    const p = props() || {};
    if (checking() || p.inbox) return;
    if (p.overlay) {
      const next = accumulate(entries(), p);
      this.toastKey = next[0].key;
      setShared(KEY, next);
    }
  }
  render() {
    const p = props() || {}, t = theme();
    if (p.inbox) return this.inbox(t, p);
    if (p.overlay) return renderToast.call(this, () => setShared(KEY, acknowledge(entries(), this.toastKey, false)));
    let list = entries();
    const selected = focused();
    if (window()?.active && (selected?.agent || selected?.terminal)) {
      const remaining = list.filter(item => !item.terminal || (item.terminal !== selected.agent && item.terminal !== selected.terminal));
      if (remaining.length !== list.length) { list = remaining; setShared(KEY, list); }
    }
    const count = unreadCount(list);
    if (!checking() && this.last !== count) {
      this.last = count;
      herdr.setBadge?.(count ? badge(count) : null);
    }
    return h_flex().id("kit-notifications").size_full().items_center().justify_between().pl(6).pr(4)
      .bg(t.chrome).border_t(1).border_color(t.border).cursor_pointer()
      .tooltip(count ? `${count} unread notifications` : "Notifications")
      .on_click(() => openOverlay({mod:"herdr-kit-version",kind:"dialog",width:360,height:260,props:{inbox:true}}))
      .child(div().min_w(0).truncate().text_color(t.muted).text_size(10).child(p.version ? `mod ${p.version}` : ""))
      .child(h_flex().relative().w(29).h(23).flex_none().items_center().pl(5)
        .child(svg("mods/herdr-kit-version/bell.svg").size(16).flex_none().text_color(t.muted))
        .when(count > 0, icon => icon.child(h_flex().absolute().top(0).right(0).h(12).min_w(13).px(2)
          .items_center().justify_center().rounded(6).bg(t.accent).text_color(t.chrome)
          .text_size(8.5).line_height("10px").whitespace_nowrap().child(badge(count)))));
  }
  inbox(t, p) {
    const list = entries();
    return v_flex().size_full().p(10).gap(6).bg(t.popover).text_color(t.foreground)
      .child(h_flex().items_center().gap(6)
        .child(div().flex_1().font_semibold().child("Notifications"))
        .when(list.length > 0, el => el.child(div().id("read-all").cursor_pointer().text_size(12).text_color(t.accent)
          .on_click(() => setShared(KEY, [])).child("Mark all read")))
        .child(div().id("close-notifications").px(6).cursor_pointer().tooltip("Close").text_color(t.muted)
          .on_click(()=>closeOverlay(p.overlay)).child("×")))
      .child(v_flex().flex_1().min_h(0).overflow_y_scrollbar()
        .when(!list.length, el => el.child(div().py(8).text_size(12).text_color(t.dim).child("No unread notifications")))
        .children(list.map((item,i) => h_flex().id("unread-"+i).gap(6).py(6).items_center().cursor_pointer()
          .on_click(() => {
            setShared(KEY, acknowledge(entries(), item.key, true));
            if (item.terminal) run("agent.focus", {terminal:item.terminal});
            closeOverlay(p.overlay);
          }).child(div().flex_1().truncate().text_size(13).child(item.title))
          .child(div().text_color(t.dim).text_size(12).child(String(item.count))))));
  }
}
