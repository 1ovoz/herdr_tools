import { View, div, image, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { theme, machines, exec, appHome, readTextFile, checking, openOverlay, closeOverlay, props, shared, setShared, window } from "herdr";

function remaining(reset, compact = false) {
  if (!Number.isFinite(reset) || reset <= 0) return compact ? "—" : "Reset unavailable";
  const minutes = Math.ceil((reset * 1000 - Date.now()) / 60000);
  if (minutes <= 0) return compact ? "Due" : "Reset pending";
  if (minutes >= 1440) return `${Math.floor(minutes / 1440)}d ${Math.floor(minutes % 1440 / 60)}h`;
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`;
}

const MOD = "lab-weekly-usage";
const PROVIDERS = ["codex", "claude", "antigravity"];
const LABELS = {codex:"Codex", claude:"Claude Code", antigravity:"Antigravity"};
const REFRESH = MOD + ".refresh";
const ENABLED = MOD + ".enabled.";

async function readConfig() {
  return {machine:"lab", python:"python3"};
}

function choice(provider) {
  const saved = shared(MOD + ".source." + provider);
  return saved?.host === null || typeof saved?.host === "string" ? saved.host : undefined;
}

function enabled(group) {
  return shared(ENABLED + group) !== false;
}

function providerEnabled(provider) {
  return provider === "antigravity" ? AG_GROUPS.some(group => enabled(group.key)) : enabled(provider);
}

function sourceHost(provider, config) {
  const override = choice(provider);
  return override === undefined ? config.machine : override;
}

function hostLabel(host) { return host === null ? "local" : host; }

function cacheKey(provider, host) {
  return MOD + ".quota." + provider + "." + JSON.stringify(host);
}

function cached(provider, host) {
  const current = shared(cacheKey(provider, host));
  if (current) return current;
  const old = shared(MOD + ".snapshot");
  const oldHost = old && "host" in old ? old.host : "lab";
  return oldHost === host && old?.[provider] ? {item:{...old[provider], at:old.at}} : {};
}

function usesMacCli(provider, item) {
  return window()?.platform === "macos" && (provider === "antigravity" || item?.via === "cli");
}

function reading(provider, incoming, previous, now) {
  if (incoming.status === 429) {
    const retries = (previous?.retries || 0) + 1;
    const delay = Math.max(Math.min(3600, 600 * 2 ** Math.min(retries - 1, 3)), incoming.retry_after || 0);
    return {...previous, ...incoming, next:now + delay, retries};
  }
  let next = provider === "claude" ? now + 300 : 0;
  if (usesMacCli(provider, incoming)) next = now + (incoming.code === "agy_missing" ? 600 : 300);
  if (incoming.code === "collector_unreachable") return {...previous, ...incoming, next, status:null, retries:0};
  return {...incoming, at:Number.isFinite(incoming.at) ? incoming.at : now, next, retries:0};
}

const CODEX_COLOR = "#72ADFA";
const CLAUDE_COLOR = "#F0A477";
const FABLE_COLOR = "#C6A4F5";

const AG_GROUPS = [
  {key:"gemini", label:"Gemini Models", toggle:"AG Gemini", icon:"gemini.svg", color:"#8DD7BF"},
  {key:"claude_gpt", label:"Claude & GPT Models", toggle:"AG Claude & GPT", icon:"gemini-claude.svg", color:"#BDACFB"}
];

const ICON_WIDTH = 15;
const ICON_GAP = 3;
const WINDOW_LABEL_WIDTH = 15;
const PERCENT_WIDTH = 27;
const RESET_WIDTH = 40;
const ROW_GAP = 1;
const METER_WIDTH = 24;
const GROUP_GAP = 3;
const STATUS_PADDING = 4;
const REFRESH_WIDTH = 14;
const SINGLE_ROW_WIDTH = ICON_WIDTH + ICON_GAP + PERCENT_WIDTH + RESET_WIDTH + 2 * ROW_GAP;
const LABELED_ROW_WIDTH = SINGLE_ROW_WIDTH + WINDOW_LABEL_WIDTH + ROW_GAP;

function agIcon(group) {
  return image(`mods/${MOD}/${group.icon}`).size(ICON_WIDTH).flex_none();
}

function usagePercent(item) {
  return Number.isFinite(item?.used) ? Math.max(0, Math.min(100, item.used)) : null;
}

function meter(t, item, color, width, height) {
  const percent = usagePercent(item);
  return div().flex_1().min_w(0).max_w(width).h(height).rounded(height/2).overflow_hidden()
    .bg(t.hover || t.border)
    .when(percent > 0, bar => bar.child(div().w(`${percent}%`).h_full().rounded(height/2).bg(color)));
}

function usageRow(t, label, item, color, compact = false) {
  const percent = usagePercent(item);
  const height = compact ? 13 : 17;
  const reset = percent !== null ? remaining(item.reset) : item?.status === 429 ? `Retry ${remaining(item.next)}` : item?.error || "—";
  const tooltip = percent !== null && Number.isFinite(item.reset) && item.reset > Date.now() / 1000 ? `Resets in ${reset}` : reset;
  const amount = percent === null ? "—" : compact ? `${Math.round(percent)}%` : `${percent}% used`;
  return h_flex().w_full().min_w(0).tooltip(tooltip).h(height).line_height(`${height}px`)
    .gap(compact ? ROW_GAP : 7).items_center().text_size(compact ? 10 : 11.5).text_color(t.muted)
    .when(Boolean(label), row => row.child(div().w(compact ? WINDOW_LABEL_WIDTH : 18).flex_none()
      .whitespace_nowrap().text_center().font_semibold().text_color(color).child(label)))
    .child(meter(t,item,color,compact ? METER_WIDTH : 145,compact ? 4 : 6))
    .child(div().w(compact ? PERCENT_WIDTH : 76).flex_none().whitespace_nowrap()
      .text_right().text_color(t.foreground).child(amount))
    .child(compact
      ? div().w(RESET_WIDTH).flex_none().whitespace_nowrap().text_center().child(remaining(item?.reset, true))
      : div().max_w(115).flex_none().truncate().child(reset));
}

function agRows(t, group, item, compact) {
  const limits = item?.groups?.[group.key];
  return v_flex().min_w(0).gap(compact ? 0 : 4)
    .child(usageRow(t,"5H",limits?.five_hour,group.color,compact))
    .child(usageRow(t,"W",limits?.weekly,group.color,compact));
}

function statusGroup(id, label, showDetails, icon, rows, width) {
  return h_flex().id(id).flex_1().min_w(width).max_w(width + METER_WIDTH).gap(ICON_GAP)
    .items_center().cursor_pointer().tooltip(label).on_click(showDetails)
    .child(icon).child(rows.flex_1().min_w(0));
}

function showSources() {
  if (props()?.overlay) closeOverlay(props().overlay);
  openOverlay({mod:MOD, props:{sources:true}, kind:"popup", width:510, height:440});
}

export default class LabUsage extends View {
  init(_props, cx) {
    this.panel = !props()?.sources && !props()?.details;
    this.hosts = {};
    this.request = shared(REFRESH);
    if (checking()) return;
    this.active = window()?.active;
    const interval = this.panel ? 120000 : 60000;
    if (this.active) this.loadConfig(cx);
    cx.timer.every(interval, cx => { if (window()?.active) this.loadConfig(cx); });
    if (this.panel) cx.timer.every(60000, cx => {
      if (window()?.active && PROVIDERS.some(providerEnabled)) cx.notify();
    });
    cx.timer.every(3000, cx => {
      const active = window()?.active;
      if (active && !this.active) {
        if (!this.config || Date.now() - this.configAt >= interval) this.loadConfig(cx);
        else cx.notify();
      }
      this.active = active;
    });
  }

  loadConfig(cx) {
    if (this.loadingConfig) return;
    this.loadingConfig = true;
    cx.spawn(async cx => {
      try {
        this.config = await readConfig();
        if (!this.config?.python || !(this.config.machine === null || typeof this.config.machine === "string")) {
          throw new Error("Invalid usage configuration");
        }
        this.configError = false;
        this.pollRequested = this.panel;
      } catch {
        this.config = null;
        this.configError = true;
      } finally {
        this.loadingConfig = false;
        this.configAt = Date.now();
      }
      if (window()?.active) cx.notify();
    });
  }

  refresh(cx, providers, manual = false) {
    const now = Date.now() / 1000;
    const id = String(now) + "-" + Math.random();
    const groups = new Map();
    for (const provider of providers) {
      const host = sourceHost(provider, this.config);
      const last = cached(provider, host);
      const retryCli = manual && usesMacCli(provider, last.item) && last.item?.status !== 429;
      if ((!retryCli && last.item?.next > now) || last.flight?.until > now) continue;
      setShared(cacheKey(provider, host), {...last, flight:{id, until:now + 35}});
      if (!groups.has(host)) groups.set(host, []);
      groups.get(host).push(provider);
    }
    if (!groups.size) return;
    const path = `${appHome()}/mods/${MOD}/collect.py`;
    const remoteScript = groups.size > Number(groups.has(null)) ? readTextFile(path) : null;
    const python = this.config.python;
    for (const [host, batch] of groups) {
      cx.spawn(async cx => {
        let active = batch;
        let result;
        try {
          const source = await (host === null ? null : remoteScript);
          const foreground = window()?.active;
          if (!foreground) this.pollRequested = true;
          active = batch.filter(provider => {
            const last = cached(provider, host);
            if (last.flight?.id !== id) return false;
            if (foreground && providerEnabled(provider)) return true;
            setShared(cacheKey(provider, host), {item:last.item});
            return false;
          });
          if (active.length) {
            if (host !== null && !source) throw new Error("Collector missing");
            // -I: the collector reads login tokens, and its working directory must not supply its modules.
            const target = host === null ? [path] : ["-c", source];
            const response = await exec(host === null ? python : "python3",
              ["-I", "-X", "utf8", ...target, ...active], {on:host, timeout:25000});
            if (response.code === 0) result = JSON.parse(response.stdout);
          }
        } catch {}
        for (const provider of active) {
          const last = cached(provider, host);
          if (last.flight?.id !== id) continue;
          if (!providerEnabled(provider)) {
            setShared(cacheKey(provider, host), {item:last.item});
            continue;
          }
          const entry = result?.[provider];
          const item = (provider === "antigravity" && AG_GROUPS.some(g => entry?.groups?.[g.key])) || Number.isFinite(entry?.used) || typeof entry?.error === "string"
            ? entry : {error:"Check usage host", code:"collector_unreachable"};
          this.logResult(host, provider, item.code || (item.error ? "usage_unavailable" : "ok"));
          setShared(cacheKey(provider, host), {item:reading(provider, item, last.item, Date.now() / 1000)});
        }
        if (window()?.active) cx.notify();
      });
    }
  }

  logResult(host, provider, code) {
    if (code !== "ok") console.error(`[${MOD}] ${provider} ${code}`);
  }

  sources(t, loading) {
    const toggle = (group, label, color) => {
      const active = enabled(group);
      return h_flex().id("enabled-" + group).flex_1().min_w(0).h(28).px(8).gap(6)
        .items_center().rounded(5).bg(t.hover).cursor_pointer()
        .hover(el => el.bg(t.selected)).on_click(() => setShared(ENABLED + group, !enabled(group)))
        .child(div().flex_1().truncate().child(label))
        .child(div().flex_none().text_color(active ? color : t.muted).child(active ? "On" : "Off"));
    };
    return v_flex().size_full().p(16).gap(12).bg(t.popover).text_color(t.foreground).text_size(13)
      .child(div().font_semibold().child("Usage sources"))
      .child(v_flex().gap(4)
        .child(h_flex().gap(8)
          .child(toggle("codex", LABELS.codex, CODEX_COLOR))
          .child(toggle("claude", LABELS.claude, CLAUDE_COLOR)))
        .child(h_flex().gap(8).children(AG_GROUPS.map(group => toggle(group.key, group.toggle, group.color)))))
      .child(this.config ? this.sourceMachines(t) : div().flex_1().text_color(t.muted).child(loading))
      .child(div().id("sources-close").cursor_pointer().on_click(() => closeOverlay(props().overlay)).child("Close"));
  }

  sourceMachines(t) {
    const choices = PROVIDERS.map(choice);
    const remotes = new Map(machines().filter(machine => typeof machine.name === "string")
      .map(machine => [machine.name, machine.layout]));
    for (const host of choices) {
      if (typeof host === "string" && !remotes.has(host)) remotes.set(host, "unavailable");
    }
    const rows = [undefined, null, ...remotes.keys()];
    return v_flex().flex_1().min_h(0).gap(12)
      .child(h_flex().items_center().text_color(t.muted)
        .child(div().flex_1().child("Machine"))
        .children(PROVIDERS.map(provider => div().w(90).text_center().child(LABELS[provider]))))
      .child(v_flex().id("source-machines").min_h(0).flex_1().overflow_y_scroll().children(rows.map((host, row) => {
        const label = host === undefined ? `Install default (${hostLabel(this.config.machine)})` : hostLabel(host);
        const state = remotes.get(host);
        return h_flex().h(36).flex_none().gap(2).items_center()
          .child(div().flex_1().min_w(0).truncate().tooltip(label)
            .child(state && state !== "ready" ? label + " · " + state : label))
          .children(PROVIDERS.map((provider, column) => {
            const selected = choices[column] === host;
            return div().id(`source-${provider}-${row}`).w(88).py(4).rounded(5).text_center().cursor_pointer()
              .bg(selected ? t.selected : t.hover)
              .text_color(selected ? (provider === "codex" ? CODEX_COLOR : CLAUDE_COLOR) : t.muted)
              .hover(el => el.bg(t.selected)).tooltip(`${LABELS[provider]} · ${label}`)
              .on_click(() => setShared(MOD + ".source." + provider, host === undefined ? null : {host}))
              .child(selected ? "Selected" : "Select");
          }));
      })));
  }

  render(cx) {
    const t = theme();
    const data = {}, hosts = {};
    const groups = AG_GROUPS.filter(group => enabled(group.key));
    const providers = PROVIDERS.filter(provider => provider === "antigravity" ? groups.length > 0 : enabled(provider));
    let busy = false;
    const request = shared(REFRESH);
    const canRefresh = this.panel && !checking() && window()?.active;
    if (canRefresh && this.request !== request) {
      this.request = request;
      this.manualRefresh = true;
      this.loadConfig(cx);
    }
    if (this.config) {
      const changed = [];
      for (const provider of providers) {
        const host = sourceHost(provider, this.config);
        const state = cached(provider, host);
        data[provider] = state.item;
        hosts[provider] = host;
        if (state.flight?.until > Date.now() / 1000) busy = true;
        if (this.hosts[provider] !== host || this.pollRequested) changed.push(provider);
      }
      if (canRefresh) {
        this.hosts = hosts;
        this.pollRequested = false;
        // The status bar owns collection so closing a popup cannot cancel the user's request.
        if (changed.length) {
          this.refresh(cx, changed, this.manualRefresh);
          this.manualRefresh = false;
        }
      }
    }
    const loading = this.configError ? "Check usage configuration" : "Loading…";
    if (props()?.sources) return this.sources(t, loading);
    const requestRefresh = () => setShared(REFRESH, String(Date.now()) + "-" + Math.random());
    if (props()?.details) {
      return v_flex().size_full().id("usage-details").overflow_y_scroll().p(16).gap(10).bg(t.popover).text_color(t.foreground).text_size(13)
        .child(div().font_semibold().child("Usage"))
        .when(!providers.length, el => el.child(div().text_color(t.muted).child("No usage groups enabled")))
        .children(providers.map(provider => {
          const item = data[provider], reset = item?.reset;
          const label = this.config ? `${LABELS[provider]} · ${hostLabel(hosts[provider])}` : LABELS[provider];
          if (provider === "antigravity") {
            return v_flex().gap(5)
              .child(div().font_semibold().child(label + " · Used"))
              .when(!item || item.error, el => el.child(div().text_color(t.muted).child(item?.error || loading)))
              .children(groups.map(group => v_flex().gap(3)
                .child(h_flex().gap(6).items_center().child(agIcon(group))
                  .child(div().font_semibold().text_color(group.color).child(group.label)))
                .child(agRows(t,group,item,false))));
          }
          return v_flex().gap(4)
            .child(div().font_semibold().text_color(provider === "codex" ? CODEX_COLOR : CLAUDE_COLOR).child(label))
            .when(Number.isFinite(item?.used), el => el.child(usageRow(t,"W",item,provider === "codex" ? CODEX_COLOR : CLAUDE_COLOR)))
            .when(!Number.isFinite(item?.used), el => el.child(div().child(item?.error || loading)))
            .when(item?.status===429, el=>el.child(div().text_color(t.muted).child(`Rate limited · retry ${remaining(item.next)}`)))
            .when(item?.code === "collector_unreachable" && Number.isFinite(item.used),
              el => el.child(div().text_color(t.muted).child(item.error + " · showing last reading")))
            .when(provider === "claude" && Number.isFinite(item?.used) && !item.fable, el => el.child(div().text_color(t.muted).child("Fable: unavailable")))
            .when(provider === "claude" && Number.isFinite(item?.fable?.used), el => el.child(usageRow(t,"F",item.fable,FABLE_COLOR)))
            .when(Number.isFinite(reset), el => el.child(div().text_color(t.muted).child(`Reset: ${new Date(reset * 1000).toLocaleString()}`)))
            .when(Number.isFinite(item?.at), el => el.child(div().text_color(t.dim).text_size(11).child(`Updated: ${new Date(item.at * 1000).toLocaleString()}`)));
        }))
        .when(providers.length > 0, el => el.child(div().text_color(t.dim)
          .child("Codex & Antigravity every 2 min · Claude Code at least 5 min apart")))
        .child(h_flex().gap(20)
          .when(providers.length > 0, el => el.child(div().id("details-refresh").cursor_pointer()
            .on_click(requestRefresh).child(busy ? "Loading…" : "Refresh")))
          .child(div().id("details-sources").cursor_pointer().on_click(showSources).child("Sources"))
          .child(div().id("details-close").cursor_pointer().on_click(() => closeOverlay(props().overlay)).child("Close")));
    }
    const showDetails = () => openOverlay({ mod: MOD, props: { details: true }, kind: "popup", width: 510, height: 515 });
    const status = h_flex().size_full().min_w(0).px(STATUS_PADDING).gap(GROUP_GAP).items_center().justify_end()
      .bg(t.chrome).border_t(1).border_color(t.border).text_size(11.5).text_color(t.muted)
      .on_size_change(({width}, cx) => {
        if (this.statusWidth === width) return;
        this.statusWidth = width;
        cx.notify();
      });
    if (!providers.length) {
      return status.child(div().id("usage-sources").cursor_pointer().whitespace_nowrap()
        .tooltip("Usage sources").on_click(showSources).child("Usage sources"));
    }
    const codex = providers.includes("codex"), claude = providers.includes("claude");
    const minimum = 2 * STATUS_PADDING + REFRESH_WIDTH
      + (codex ? SINGLE_ROW_WIDTH + GROUP_GAP : 0)
      + (groups.length + Number(claude)) * (LABELED_ROW_WIDTH + GROUP_GAP);
    if (this.statusWidth < minimum) {
      status.child(div().id("usage-compact").cursor_pointer().whitespace_nowrap()
        .tooltip("Usage details").on_click(showDetails).child("Usage"));
    } else {
      if (codex) status.child(statusGroup("weekly-codex", "Codex usage details", showDetails,
        svg(`mods/${MOD}/codex.svg`).size(ICON_WIDTH).flex_none().text_color(CODEX_COLOR),
        usageRow(t,null,data.codex,CODEX_COLOR,true), SINGLE_ROW_WIDTH));
      if (claude) status.child(statusGroup("weekly-claude", "Claude and Fable usage details", showDetails,
        svg("icons/claude.svg").size(ICON_WIDTH).flex_none().text_color(CLAUDE_COLOR),
        v_flex().child(usageRow(t,"W",data.claude,CLAUDE_COLOR,true))
          .child(usageRow(t,"F",data.claude?.fable,FABLE_COLOR,true)), LABELED_ROW_WIDTH));
      status.children(groups.map(group => statusGroup("ag-" + group.key, "Antigravity · " + group.label,
        showDetails, agIcon(group), agRows(t,group,data.antigravity,true), LABELED_ROW_WIDTH)));
    }
    return status.child(div().id("lab-refresh").w(REFRESH_WIDTH).flex_none().text_center()
      .cursor_pointer().tooltip("Refresh usage").on_click(requestRefresh).child(busy ? "…" : "↻"));
  }
}
