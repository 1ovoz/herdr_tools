import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const staged = process.argv[2];
const shipped = process.argv.includes("--shipped");
const mod = staged ? "herdr-kit-usage" : "lab-weekly-usage";
const code = fs.readFileSync(staged || new URL("./main.js", import.meta.url), "utf8")
  .replace(/^import .*;\r?\n/gm, "").replace("export default class LabUsage", "globalThis.Usage = class LabUsage");
if (!shipped) {
  const schedule = platform => vm.runInNewContext(code + "\nreading", {View:class {}, window:()=>({platform})});
  const mac = schedule("macos"), win = schedule("windows");
  assert.equal(mac("antigravity",{groups:{}},null,0).next,300);
  assert.equal(mac("antigravity",{code:"agy_missing"},null,0).next,600);
  assert.equal(mac("codex",{via:"cli"},null,0).next,300);
  assert.equal(mac("codex",{used:25},null,0).next,0);
  assert.equal(win("antigravity",{groups:{}},null,0).next,0);
}
const config = {machine: staged ? null : "lab", python: "C:/installed/python.exe"};
const store = new Map(), calls = [], overlays = [], logs = [], messages = [];
let machines = [{name:null, layout:"ready"}, {name:"lab", layout:"ready"}, {name:"office", layout:"ready"}];
let now = 1800000000000;
let foreground = true;
class Clock extends Date { static now() { return now; } }

function element() {
  const el = {childrenList:[], styles:new Map()};
  const proxy = new Proxy(el, {get(target,key) {
    if (key in target) return target[key];
    if (key === "child") return child => { el.childrenList.push(child); return proxy; };
    if (key === "children") return children => { el.childrenList.push(...children); return proxy; };
    if (key === "when") return (condition, build) => { if (condition) build(proxy); return proxy; };
    if (key === "id") return id => { el.control = id; return proxy; };
    if (key === "on_click") return click => { el.click = click; return proxy; };
    return (...args) => { el.styles.set(key, args); return proxy; };
  }});
  return proxy;
}

function start(props = {}) {
  const tree = {timers:[], controls:new Map(), elements:[], reads:[], notifications:0};
  const cx = {
    timer:{every:(ms, fn) => tree.timers.push([ms,fn])},
    spawn: fn => fn(cx),
    notify() { tree.notifications++; }
  };
  const context = {
    View:class {}, Date:Clock, console:{error: message => messages.push(message)}, div:element, svg:element, image:element, h_flex:element, v_flex:element,
    appHome:() => "/app", checking:() => false, props:() => props, theme:() => ({}), machines:() => machines,
    window:() => foreground === null ? null : {active:foreground},
    shared:key => structuredClone(store.get(key)), setShared:(key,value) => store.set(key, structuredClone(value)),
    openOverlay: spec => overlays.push(structuredClone(spec)), closeOverlay() {},
    readTextFile: async path => {
      tree.reads.push(path);
      return path.endsWith("/runtime.json") ? JSON.stringify(config) : "collector fixture";
    },
    exec: async (command,args,{on}) => {
      const commandAt = args.indexOf("-c");
      const fileAt = args.findIndex(arg => arg.endsWith("/collect.py"));
      if (commandAt < 0 && fileAt < 0) { logs.push(args.slice(-2)); return {code:0}; }
      return new Promise(resolve => calls.push({host:on, command, providers:Array.from(args.slice(commandAt < 0 ? fileAt+1 : commandAt+2)),
        isolated:args.indexOf("-I") >= 0 && args.indexOf("-I") < Math.max(commandAt,fileAt), file:args[fileAt],
        reply: value => resolve({code:0,stdout:JSON.stringify(value)}), fail: () => resolve({code:1,stdout:""})}));
    }
  };
  vm.runInNewContext(code,context);
  const view = new context.Usage();
  view.init(props, cx);
  tree.render = () => {
    tree.controls.clear();
    tree.elements.length = 0;
    const strings = [];
    function walk(node) {
      if (typeof node === "string") { strings.push(node); return; }
      if (!node?.childrenList) return;
      tree.elements.push(node);
      if (typeof node.control === "string") tree.controls.set(node.control,node);
      node.childrenList.forEach(walk);
    }
    walk(view.render(cx));
    return strings.join(" | ");
  };
  tree.click = id => {
    tree.render();
    assert.ok(tree.controls.has(id), "Missing control " + id);
    tree.controls.get(id).click({},cx);
  };
  tree.poll = () => tree.timers.find(([ms]) => ms === 120000)[1](cx);
  tree.countdown = () => tree.timers.find(([ms]) => ms === 60000)[1](cx);
  tree.focus = () => tree.timers.find(([ms]) => ms === 3000)[1](cx);
  tree.resize = width => {
    tree.render();
    tree.elements[0].styles.get("on_size_change")[0]({width,height:28}, cx);
    return tree.render();
  };
  return tree;
}

const tick = () => new Promise(resolve => setImmediate(resolve));
async function update(panel) { await tick(); panel.render(); await tick(); }

const panel = start();
await update(panel);
assert.equal(calls.length, 1, "Same-machine providers share one collector");
assert.equal(calls[0].host, config.machine);
assert.deepEqual(calls[0].providers, ["codex", "claude", "antigravity"]);
assert.equal(calls[0].isolated, true, "The token reader takes no modules from its working directory");
if (staged) {
  assert.equal(calls[0].command, config.python);
  if (!shipped) {
    assert.equal(calls[0].file, "/app/mods/herdr-kit-usage/collect.py");
    assert.ok(panel.reads.every(path => path.endsWith("/runtime.json")), "Local usage executes the installed file without reading it into JS");
  }
}
calls[0].reply({at:now/1000,codex:{used:12,reset:now/1000+86400},claude:{used:35,reset:now/1000+3600,fable:{used:5,reset:now/1000+120}},antigravity:{groups:{gemini:{five_hour:{used:32,reset:now/1000+3660},weekly:{used:12,reset:now/1000+604800}},claude_gpt:{five_hour:{used:68,reset:now/1000-60},weekly:{used:45,reset:null}}}}});
await update(panel);
panel.click("weekly-claude");
assert.deepEqual(overlays.at(-1).props,{details:true});
const details = start(overlays.at(-1).props);
await tick();
assert.match(details.render(), /Gemini Models.*5H.*32%.*W.*12%.*Claude & GPT Models.*5H.*68%.*W.*45%/);
assert.match(panel.render(), /5H.*32%.*W.*12%.*5H.*68%.*W.*45%/);
assert.match(panel.render(), /12% \| 1d 0h.*35% \| 1h 0m.*5% \| 2m.*32% \| 1h 1m.*12% \| 7d 0h.*68% \| Due.*45% \| —/);
assert.match(panel.resize(430), /5H.*32%.*W.*12%.*5H.*68%.*W.*45%/);
assert.match(panel.resize(400), /^Usage \|/);
panel.click("usage-compact");
assert.deepEqual(overlays.at(-1).props,{details:true});
assert.match(panel.resize(560), /5H.*32%.*W.*12%.*5H.*68%.*W.*45%/);
now += 60000;
assert.match(panel.render(), /32% \| 1h 0m/);
panel.click("ag-claude_gpt");
details.click("details-sources");
assert.equal(overlays.at(-1).mod, mod);
assert.equal(overlays.at(-1).kind, "popup");
const sources = start(overlays.at(-1).props);
assert.match(sources.render(), /AG Claude & GPT \| On.*Loading….*Close/,
  "Display controls are usable while machine configuration is loading");
assert.ok(sources.controls.has("enabled-codex") && sources.controls.has("sources-close"));
await tick();
assert.match(sources.render(),/Install default/);
sources.click("source-antigravity-1");
sources.click("source-codex-1"); // explicit local
sources.click("source-claude-2"); // registered lab
await update(panel);
const split = calls.at(-1);
assert.equal(calls.length, 2, "Changing one effective host only fetches the affected provider");
assert.equal(split.host, staged ? "lab" : null);
assert.deepEqual(split.providers, staged ? ["claude"] : ["codex","antigravity"]);
assert.doesNotMatch(details.render(),staged ? /35% used/ : /12% used/, "Old host's reading must disappear immediately");
split.reply({[split.providers[0]]:{used:41}});
await update(panel);
assert.match(details.render(), /41% used/);

// New mod instances read the saved choices, including a previously selected offline machine.
machines = [{name:null,layout:"ready"}];
const reopened = start({sources:true});
await tick();
assert.match(reopened.render(),/lab/);
assert.match(reopened.render(), /unavailable/i);
assert.doesNotMatch(reopened.render(),/office/);
machines = [{name:null,layout:"ready"},{name:"lab",layout:"ready"},{name:"office",layout:"ready"}];

// Two hosts can complete independently. A late response cannot replace the selected host's reading.
now += 600000;
panel.poll();
await update(panel);
const [local,lab] = calls.slice(-2);
assert.equal(local.host,null); assert.equal(lab.host,"lab");
assert.deepEqual(local.providers,["codex","antigravity"]); assert.deepEqual(lab.providers,["claude"]);
if (staged) { assert.equal(local.command,config.python); assert.equal(lab.command,"python3"); }
local.reply({codex:{used:18}});
await update(panel);
assert.match(details.render(), /18% used/);
sources.click("source-claude-3");
await update(panel);
assert.equal(calls.at(-1).host,"office");
calls.at(-1).reply({claude:{used:67,fable:{used:9}}});
await update(panel);
lab.reply({claude:{used:99}});
await update(panel);
assert.match(details.render(), /67% used/);
assert.doesNotMatch(details.render(), /99% used/);

now += 600000;
panel.poll(); await update(panel);
calls.at(-2).fail();
calls.at(-1).reply({claude:{error:"Rate limited",status:429,retry_after:1400}});
await update(panel);
assert.match(details.render(), /Check usage host/);
assert.match(details.render(), /Rate limited/);
assert.match(details.render(), /67% used/);
assert.match(details.render(), /F .*9% used/);
if (staged) assert.ok(logs.some(entry => entry[0] === "codex" && entry[1] === "collector_unreachable"));
now += 900000;
const beforeRetry = calls.length;
panel.poll(); await update(panel);
assert.equal(calls.length,beforeRetry+1);
assert.deepEqual(calls.at(-1).providers,["codex","antigravity"]);
calls.at(-1).reply({codex:{used:24}});
await update(panel);
sources.click("source-claude-0");
await update(panel);
assert.equal(calls.at(-1).host, config.machine, "Reset uses the installer or standalone default");
assert.deepEqual(calls.at(-1).providers, ["claude"]);
calls.at(-1).reply({claude:{used:29}});
await update(panel);
assert.match(details.render(), /29% used/);
assert.doesNotMatch(details.render(), /67% used/);
if (staged) {
  // Changing only runtime.json must still take effect in the running Windows installation.
  config.machine = "updated-default";
  now += 600000;
  panel.poll();
  await update(panel);
  const [codex, claude] = calls.slice(-2);
  assert.equal(claude.host, "updated-default");
  assert.deepEqual(claude.providers, ["claude"]);
  assert.equal(codex.host, null, "Explicit local remains local when the install default changes");
  codex.reply({codex:{used:2}});
  claude.reply({claude:{used:3}});
  await update(panel);
}
// Same-host batches also isolate malformed provider results. A manual refresh respects Codex Retry-After.
sources.click("source-claude-1");
await update(panel);
if (calls.at(-1).providers.join() === "claude") calls.at(-1).reply({claude:{used:15}});
await update(panel);
now += 600000;
panel.poll();
await update(panel);
const batch = calls.at(-1);
assert.equal(batch.host, null);
assert.deepEqual(batch.providers, ["codex", "claude", "antigravity"]);
batch.reply({codex:{error:"Rate limited",status:429,retry_after:1400},claude:{unexpected:true}});
await update(panel);
assert.match(details.render(), /Rate limited/);
assert.match(details.render(), /Check usage host/);
if (!staged) assert.ok(messages.some(message => message.includes("claude collector_unreachable")));
now += 800000;
const beforeManual = calls.length;
details.click("details-refresh");
await update(panel);
await update(panel);
assert.equal(calls.length, beforeManual + 1);
assert.deepEqual(calls.at(-1).providers, ["claude","antigravity"]);
calls.at(-1).reply({claude:{used:7},antigravity:{error:"Install Antigravity CLI"}});
await update(panel);
assert.match(details.render(), /7% used/);
assert.match(details.render(), /Install Antigravity CLI/);

// Upgraded profiles show all four groups by default and keep their own choices.
assert.match(sources.render(), /Codex.*Claude Code.*AG Gemini.*AG Claude & GPT/);
const toggles = ["codex", "claude", "gemini", "claude_gpt"];
for (const group of toggles) sources.click("enabled-" + group);
await update(panel);
assert.doesNotMatch(panel.render(), /5H|\bW\b|\bF\b/);
assert.doesNotMatch(details.render(), /Gemini Models|Claude & GPT Models|\bused\b/);
assert.equal(details.controls.has("details-refresh"), false);
const beforeDisabled = calls.length;
now += 1800000;
panel.poll();
store.set(mod + ".refresh", "all groups disabled");
await update(panel);
await update(panel);
assert.equal(calls.length, beforeDisabled, "All groups off suppresses polling and shared refresh");
panel.click("usage-sources");
assert.deepEqual(overlays.at(-1).props,{sources:true});
const afterDisable = start(overlays.at(-1).props);
await tick();
assert.match(afterDisable.render(), /Codex \| Off.*Claude Code \| Off.*AG Gemini \| Off.*AG Claude & GPT \| Off/);

afterDisable.click("enabled-gemini");
await update(panel);
assert.equal(calls.length, beforeDisabled + 1);
assert.deepEqual(calls.at(-1).providers, ["antigravity"]);
const agReading = {antigravity:{groups:{
  gemini:{five_hour:{used:33.25,reset:now/1000+3660},weekly:{used:20,reset:now/1000+604800}},
  claude_gpt:{five_hour:{used:74,reset:now/1000+3600},weekly:{used:100,reset:now/1000+86340}}
}}};
calls.at(-1).reply(agReading);
await update(panel);
assert.match(panel.render(), /5H.*33%.*1h 1m.*W.*20%.*7d 0h/);
assert.match(details.render(), /Gemini Models.*33\.25% used/);
assert.doesNotMatch(details.render(), /Claude & GPT Models/);
for (const label of ["5H", "W"]) {
  const cell = panel.elements.find(el => el.childrenList.includes(label));
  assert.ok(cell?.styles.has("whitespace_nowrap"), label + " stays on one line");
}
assert.ok(panel.elements.some(el => el.styles.has("line_height") && el.styles.get("h")?.[0] >= 13),
  "Compact quota rows have a defined line height and room to draw it");
assert.ok(panel.elements.some(el => el.styles.has("flex_1") && el.styles.get("h")?.[0] === 4),
  "The meter gives up available width before text");

afterDisable.click("enabled-claude_gpt");
await update(panel);
assert.equal(calls.length, beforeDisabled + 1, "A second AG group shares the current reading");
assert.match(details.render(), /Claude & GPT Models.*74% used/);
assert.match(panel.resize(430), /100% \| 23h 59m/);
now += 120000;
details.click("details-refresh");
await update(panel);
await update(panel);
assert.equal(calls.length, beforeDisabled + 2);
assert.deepEqual(calls.at(-1).providers, ["antigravity"], "Both AG groups still use one collector");
calls.at(-1).reply(agReading);
await update(panel);
afterDisable.click("enabled-gemini");
now += 120000;
panel.poll();
await update(panel);
assert.deepEqual(calls.at(-1).providers, ["antigravity"]);
assert.doesNotMatch(details.render(), /Gemini Models/);
calls.at(-1).reply(agReading);
await update(panel);

// Disabling a provider after queuing also excludes it from the actual command.
afterDisable.click("enabled-codex");
panel.render();
afterDisable.click("enabled-codex");
await tick();
assert.equal(calls.length, beforeDisabled + 3);
afterDisable.click("enabled-claude");
await update(panel);
assert.deepEqual(calls.at(-1).providers, ["claude"]);
calls.at(-1).reply({claude:{used:17}});
await update(panel);
assert.match(details.render(), /17% used/);
if (staged) {
  const previousPython = config.python;
  config.python = null;
  const invalidConfig = start({sources:true});
  await tick();
  config.python = previousPython;
  assert.match(invalidConfig.render(), /AG Claude & GPT \| On.*Check usage configuration.*Close/);
  invalidConfig.click("enabled-claude_gpt");
  assert.match(invalidConfig.render(), /AG Claude & GPT \| Off/);
}

if (!shipped) await checkBackground();

async function checkBackground() {
  foreground = null;
  store.clear();
  const dormant = start();
  const beforeBackground = calls.length;
  dormant.poll();
  dormant.countdown();
  await update(dormant);
  assert.equal(calls.length, beforeBackground, "Headless native checks do not start a collector");
  foreground = false;
  dormant.poll();
  dormant.countdown();
  store.set(mod + ".source.codex", {host:null});
  store.set(mod + ".refresh", "queued refresh");
  await update(dormant);
  assert.equal(calls.length, beforeBackground, "Background startup, polling and shared changes start no collector");
  assert.deepEqual(dormant.reads, [], "Background polling does not read configuration or collector files");
  assert.equal(dormant.notifications, 0, "Background polling does not repaint the countdown");
  foreground = true;
  dormant.focus();
  await update(dormant);
  assert.ok(calls.length > beforeBackground, "Focus resumes collection with pending choices");
  const foregroundCall = calls.slice(beforeBackground).find(call => call.providers.includes("codex"));
  assert.equal(foregroundCall.host, null);
  assert.equal(foregroundCall.file, `/app/mods/${mod}/collect.py`);
  for (const call of calls.slice(beforeBackground)) call.reply({});
  await update(dormant);
  now += 1800000;
  foreground = false;
  dormant.focus();
  const afterForeground = [calls.length, dormant.reads.length, dormant.notifications];
  dormant.poll();
  dormant.countdown();
  await update(dormant);
  assert.deepEqual([calls.length, dormant.reads.length, dormant.notifications], afterForeground,
    "A previously active window performs no idle background work");
}
console.log("Usage Sources passed for " + mod);
