import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const staged = process.argv.includes("--staged");
const work = new URL("../", import.meta.url);
const sourcePath = (name, source) => new URL(staged ? `herdr-mod-kit/mods/herdr-kit-${name}/main.js` : `${source}/main.js`, work);
const ids = new Map();
const calls = [];
const sharedValues = new Map();
const stored = new Map();
let options = {};
let props = {};
let agentRows = [];
let terminalRows = [];
let rooms = [];
const sidebar = { id: "sidebar", size: { px: 268 } };
const leftMargin = { id: "sheet-left-margin", hidden: true };
const layout = { children: [sidebar, leftMargin] };
const cx = { timer: { every() {}, after() {} }, notify() {}, stop_propagation() {} };

function element() {
  const data = { nodes: [] };
  const view = new Proxy(data, {
    get(target, key) {
      if (Reflect.has(target, key)) return target[key];
      if (key === "id") return id => { ids.set(id, view); return view; };
      if (key === "when") return (enabled, paint) => { if (enabled) paint(view); return view; };
      if (key === "child") return child => { data.nodes.push(child); return view; };
      if (key === "children") return children => { data.nodes.push(...children); return view; };
      if (key === "on_click") return callback => { data.click = callback; return view; };
      if (key === "click") return undefined;
      return () => view;
    },
  });
  return view;
}

const texts = node => typeof node === "string" ? [node] : node?.nodes?.flatMap(texts) ?? [];
function loadView(name, source) {
  const code = readFileSync(sourcePath(name, source), "utf8")
    .replace(/^import .*;\r?\n/gm, "")
    .replace(/^export function /gm, "function ")
    .replace(/^export default class (\w+)/m, "globalThis.TestView = class $1");
  const context = {
    View: class {}, div: element, h_flex: element, v_flex: element, svg: element, image: element,
    ScrollHandle: { new: () => ({ scroll_to_item() {} }) },
    layout: () => layout, window: () => ({ platform: "windows" }), props: () => props,
    theme: () => ({}), shared: key => sharedValues.get(key), setShared: (key, value) => sharedValues.set(key, value),
    run: (command, args) => calls.push([command, { ...args }]),
    localStorage: {
      getItem: key => stored.get(key),
      removeItem: key => stored.delete(key),
      setItem: (key, value) => stored.set(key, value),
    },
    herdr: { layoutOptions: () => options, setShared: (key, value) => sharedValues.set(key, value) },
    spaces: () => rooms, panes: () => [], machines: () => [], agents: () => agentRows, terminals: () => terminalRows,
    focused: () => null, setAgentOrder() {},
  };
  const Type = vm.runInNewContext(code + "\nTestView", context);
  return new Type();
}

function paint(view) {
  ids.clear();
  return view.render(cx);
}

const tabs = loadView("tabs", "personal-tabs");
sharedValues.set("layout", "herdr-mod-kit");
const widthKey = JSON.stringify(["sidebar.width", "herdr-mod-kit"]);
sharedValues.set(widthKey, 312);
sidebar.size.px = 44;
options.sidebar_button = "rail";
tabs.init(props, cx);
paint(tabs);
assert.ok(!ids.has("show-sidebar"));
options.sidebar_button = "hide";
paint(tabs);
assert.deepEqual(calls.splice(0), [
  ["layout.hide", { id: "sidebar" }], ["layout.show", { id: "sheet-left-margin" }],
  ["layout.resize", { id: "sidebar", px: 312 }],
], "Changing a collapsed rail to hide mode keeps its saved expanded width.");
sidebar.hidden = true;
paint(tabs);
ids.get("show-sidebar").click();
assert.deepEqual(calls.splice(0), [
  ["layout.resize", { id: "sidebar", px: 312 }], ["layout.show", { id: "sidebar" }],
  ["layout.hide", { id: "sheet-left-margin" }],
]);
sidebar.size.px = 312;
options.sidebar_button = "rail";
paint(tabs);
assert.deepEqual(calls.splice(0), [
  ["layout.resize", { id: "sidebar", px: 44 }], ["layout.show", { id: "sidebar" }],
  ["layout.hide", { id: "sheet-left-margin" }],
]);

const spaces = loadView("spaces", "kit-spaces");
const room = { id: "local/a", active: true, name: "Project", tabs: [] };
rooms = [room];
spaces.refreshMachines = () => {};
spaces.ordered = () => [{ w: room, i: 0 }];
spaces.init(props, cx);
sidebar.hidden = false;
options.space_marks = "letter";
assert.ok(texts(paint(spaces)).includes("P"));
options.space_marks = "color";
assert.ok(!texts(paint(spaces)).includes("P"));
room.name = "🔵 Project";
assert.ok(texts(paint(spaces)).includes("🔵"));
sidebar.size.px = 44;
room.name = "Project";
assert.ok(!texts(paint(spaces)).includes("1"), "Sheet rail also uses the selected space mark.");
options.space_marks = undefined;
assert.ok(texts(paint(spaces)).includes("1"), "The classic rail continues to display space numbers.");

props = { part: "agents" };
options.helpers = "folded";
sidebar.size.px = 268;
agentRows = [{ address: "parent", tab: "t1", space_name: "Project", status: "working" }];
terminalRows = [{ address: "helper", parent: "parent", state: "live", status: "working" }];
const agents = loadView("agents", "kit-agents");
agents.init(props, cx);
paint(agents);
assert.ok(!ids.has("sub-helper"), "A new helper starts folded under the Sheet preference.");
ids.get("fold-parent").click(null, cx);
assert.deepEqual(JSON.parse(stored.get("helpers.folded")), { parent: false });
const reopened = loadView("agents", "kit-agents");
reopened.init(props, cx);
paint(reopened);
assert.ok(ids.has("sub-helper"), "An explicit choice survives reopening the agents view.");
ids.get("fold-parent").click(null, cx);
options.helpers = "show";
paint(reopened);
assert.ok(!ids.has("sub-helper"), "Changing the default respects an explicit fold.");
terminalRows[0].status = "error";
paint(reopened);
assert.ok(ids.has("sub-helper"), "A blocked helper remains visible independently of the fold decision.");
assert.equal(ids.get("fold-parent").click, undefined);

console.log("Sheet sidebar restoration, space marks, and helper fold preferences passed.");
