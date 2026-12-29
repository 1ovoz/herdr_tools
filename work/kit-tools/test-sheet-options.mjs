import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import vm from "node:vm";

const staged = process.argv.includes("--staged");
const stagedRoot = staged && process.argv[process.argv.indexOf("--staged") + 1];
const work = new URL("../", import.meta.url);
const sourcePath = (name, source) => stagedRoot ? resolve(stagedRoot, `mods/herdr-kit-${name}/main.js`)
  : new URL(staged ? `herdr-mod-kit/mods/herdr-kit-${name}/main.js` : `${source}/main.js`, work);
const gitModule = stagedRoot && [
  resolve(stagedRoot,"mods/herdr-kit-spaces/git-program.js"), resolve(stagedRoot,"common/git-program.js"),
].find(existsSync);
const gitSource = readFileSync(gitModule || new URL("personal-files/git-program.js",work),"utf8")
  .replace(/^import .*;\r?\n/gm,"").replace(/^export /gm,"");
const ids = new Map();
const calls = [];
const sharedValues = new Map();
const stored = new Map();
let options = {};
let props = {};
let agentRows = [];
let terminalRows = [];
let rooms = [];
let spaceReads = 0, colorReads = 0, machineReads = 0;
let active = true;
let platform = "windows";
let windowPresent = true;
let now = 1800000000000;
class Clock extends Date { static now() { return now; } }
let machineCommand, execCommand;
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
    Date: Clock, layout: () => layout, window: () => windowPresent ? { platform, active } : null, props: () => props,
    hc: args => machineCommand([...args]),
    exec: (program,args,options) => execCommand(program,args,options),
    theme: () => ({}), shared: key => {
      if (key === "space.colors") colorReads++;
      return sharedValues.get(key);
    }, setShared: (key, value) => sharedValues.set(key, value),
    run: (command, args) => calls.push([command, { ...args }]),
    localStorage: {
      getItem: key => stored.get(key),
      removeItem: key => stored.delete(key),
      setItem: (key, value) => stored.set(key, value),
    },
    herdr: { layoutOptions: () => options, setShared: (key, value) => sharedValues.set(key, value) },
    spaces: () => { spaceReads++; return rooms; }, panes: () => [],
    machines: () => { machineReads++; return []; }, agents: () => agentRows, terminals: () => terminalRows,
    focused: () => null, setAgentOrder() {},
  };
  const Type = vm.runInNewContext((name === "spaces" ? gitSource + "\n" : "") + code + "\nTestView", context);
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
platform = "macos";
for (const candidate of ["", "/opt/homebrew/bin/git"]) {
  const gitView = loadView("spaces","kit-spaces");
  gitView.refreshMachines = () => {};
  gitView.watch = () => {};
  gitView.init({},cx);
  const programs = [];
  let resolveProbe;
  execCommand = (program,args,{on,timeout}) => {
    programs.push({program,on});
    if (program === "/bin/sh") {
      assert.ok(timeout > 0);
      return new Promise(resolve => { resolveProbe = resolve; });
    }
    const output = {
      "--show-toplevel":"/workspace/project\n",
      "--git-common-dir":"/workspace/project/.git\n",
      "HEAD":"refs/heads/main\n",
      "HEAD...@{upstream}":"0 0\n",
    };
    return Promise.resolve({code:0,stdout:output[args.at(-1)],stderr:""});
  };
  const local = JSON.stringify([null,"/workspace/project"]);
  const second = JSON.stringify([null,"/workspace/second"]);
  const bothLocal = [gitView.check(local,cx),gitView.check(second,cx)];
  assert.deepEqual(programs,[{program:"/bin/sh",on:undefined}],
    "Concurrent Spaces checks start one preflight and avoid the Apple Git shim");
  resolveProbe({code:0,stdout:candidate ? candidate + "\n" : ""});
  await Promise.all(bothLocal);
  await gitView.check(local,cx);
  assert.deepEqual(new Set(programs.map(call=>call.program)),new Set(["/bin/sh",...(candidate ? [candidate] : [])]));
  assert.equal(gitView.git[local]?.branch,candidate ? "main" : undefined,"Homebrew Git still supplies local branch information");
  assert.equal(gitView.unsure.has(local),false,"An unavailable local tool does not retry as a disconnected machine");
  const remote = JSON.stringify(["lab","/workspace/project"]);
  await gitView.check(remote,cx);
  assert.equal(gitView.git[remote].branch,"main");
  assert.deepEqual(programs.slice(-4),Array(4).fill({program:"git",on:"lab"}));
}
platform = "windows";
if (!staged || stagedRoot) {
  platform = "macos";
  const idle = loadView("spaces", "kit-spaces");
  idle.refreshMachines = () => {};
  let next, delay;
  const timerCx = {timer:{after:(ms,fn)=>{ delay=ms; next=fn; }}, notify() {}};
  idle.init({}, timerCx);
  next(timerCx);
  assert.equal(delay,1000,"An idle Mac Spaces view checks once per second");
  platform = "windows";
}
const manySpaces = loadView("spaces", "kit-spaces");
manySpaces.refreshMachines = () => {};
rooms = Array.from({ length: 24 }, (_, i) => ({id:"local/"+i, name:"Space "+i, tabs:[]}));
manySpaces.init(props, cx);
manySpaces.machines = [{ name: "lab", state: "connected" }];
for (const width of [268, 44]) {
  sidebar.size.px = width;
  manySpaces.pressed = rooms[0].id;
  rooms[2].active = width === 268;
  rooms[4].active = width === 44;
  spaceReads = colorReads = machineReads = 0;
  paint(manySpaces);
  assert.deepEqual([spaceReads, colorReads, machineReads], [1, 1, 1], "One host snapshot per Spaces render");
  assert.equal(manySpaces.activeAt, width === 268 ? 3 : 5, "Focus changes still reach the sidebar");
}
sidebar.size.px = 268;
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

function checkAgentTree() {
  agentRows = Array.from({length: 24}, (_, i) => ({
    address: `root${i}`, tab: `t${i}`, space_name: "Project", status: "idle",
  }));
  let parentReads = 0;
  terminalRows = agentRows.flatMap(({address}) => [null, address, address + "-child"].map((parent, i) => ({
    address: [address, address + "-child", address + "-leaf"][i],
    get parent() { parentReads++; return parent; },
    state: "live", status: "idle",
  })));
  paint(reopened);
  assert.equal([...ids.keys()].filter(id => id.startsWith("sub-")).length, 48);
  console.log(`Agent tree: ${parentReads} parent reads for ${terminalRows.length} terminals and ${agentRows.length} agent rows.`);
  assert.ok(parentReads <= terminalRows.length * 2, "Rendering many agent trees must use bounded reads per terminal");

  agentRows = [{address: "a", status: "idle"}, {address: "b", status: "idle"}];
  terminalRows = [
    {address: "a", parent: "b", state: "live", status: "idle"},
    {address: "b", parent: "a", state: "live", status: "idle"},
    {address: "c", parent: "b", state: "live", status: "working"},
  ];
  paint(reopened);
  assert.ok(ids.has("ag-a") && ids.has("sub-b") && ids.has("sub-c"), "A cyclic link leaves the first listed agent and its helpers accessible");
  assert.ok(!ids.has("ag-b") && !ids.has("sub-a"), "A tree never includes its own root");
  sidebar.size.px = 44;
  paint(reopened);
  assert.ok(ids.has("ag-a") && ids.has("ag-b") && !ids.has("sub-c"), "The rail shows both listed agents individually");
  sidebar.size.px = 268;
  terminalRows[0].parent = "a";
  terminalRows[1].parent = null;
  terminalRows[2].state = "ended";
  paint(reopened);
  assert.ok(ids.has("ag-a") && ids.has("ag-b") && !ids.has("sub-a") && !ids.has("sub-c"),
    "The next render reflects changed parents and ended helpers, including a self-link");

  // Every kept helper has a row in the rail. A blocked leaf raises the
  // priority of each ancestor without materializing the same long branch for each.
  sidebar.size.px = 44;
  agentRows = Array.from({length: 48}, (_, i) => ({address: `kept${i}`, status: "idle"}));
  agentRows.unshift({address: "unrelated", status: "working"});
  let addressReads = 0;
  terminalRows = agentRows.slice(1).map(({address}, i) => ({
    get address() { addressReads++; return address; },
    parent: i ? `kept${i - 1}` : null,
    state: "live", status: "idle",
  }));
  terminalRows.push({address: "issue", parent: "kept47", state: "live", status: "error"});
  paint(reopened);
  assert.ok([...ids.keys()].indexOf("ag-unrelated") > [...ids.keys()].indexOf("ag-kept47"));
  console.log(`Agent rail: ${addressReads} terminal address reads for a 48-agent chain.`);
  assert.ok(addressReads <= terminalRows.length * 12, "Ranking a chain of kept helpers in the rail requires linear work");
  sidebar.size.px = 268;
  agentRows[2].pinned = true;
  paint(reopened);
  assert.ok(ids.has("ag-kept1") && ids.has("sub-kept1"), "A pinned helper keeps both its top-level row and tree position");
}
checkAgentTree();

if (!staged || stagedRoot) await checkReconnect();

async function checkReconnect() {
  const machineCalls = [];
  const pending = [];
  let notifyCount = 0;
  let timer;
  const machineCx = {
    timer: { every(_, fn) { timer = fn; }, after(_, fn) { timer = fn; } },
    notify() { notifyCount++; }, stop_propagation() {}, spawn(fn) { pending.push(fn(machineCx)); },
  };
  const drain = async () => {
    while (pending.length) await Promise.all(pending.splice(0));
  };
  const registration = {name:"lab", target:"user@lab:2222", session:"tools", state:"unreachable", why:'a different core answers there ("private-core-id")'};
  const registry = new Map([[registration.name, registration]]);
  let listResponse;
  let addSucceeds = false;
  let addRegistration = registration;
  let rollbackFails = false;
  let cleanupFails = false;
  machineCommand = async args => {
    machineCalls.push(args);
    const [, action, , delimiter, ...names] = args;
    if (action === "ls") return listResponse ?? {code:0, stdout:JSON.stringify({machines:[...registry.values()]})};
    assert.equal(args[2], "--json");
    if (action === "rename") {
      assert.equal(delimiter, "--");
      const [from, to] = names;
      assert.ok(registry.has(from));
      assert.ok(!registry.has(to));
      if (rollbackFails && to === "lab") return {code:1};
      registry.set(to, {...registry.get(from), name:to});
      registry.delete(from);
    }
    if (action === "rm") {
      assert.equal(delimiter, "--");
      assert.ok(registry.has(names[0]));
      if (cleanupFails) return {code:1};
      registry.delete(names[0]);
    }
    if (action === "add") {
      const target = addRegistration.via ? ["--via=ssh -J jump user@lab"] : ["--", "user@lab:2222"];
      assert.deepEqual(args, ["machine", "add", "--json", "--name=lab", "--session=tools", ...target]);
      assert.ok(!registry.has("lab"));
      const record = stored.get("machines.reconnecting");
      if (registry.size) assert.doesNotMatch(record, /user@lab|private-core-id|tools|command|error|jump/);
      if (!addSucceeds) return {code:1, stderr:"private ssh diagnostic"};
      registry.set("lab", {...addRegistration, state:"connected", why:undefined});
    }
    return {code:0};
  };

  active = false;
  windowPresent = false;
  rooms = [];
  const machineView = loadView("spaces", "kit-spaces");
  machineView.init({}, machineCx);
  timer(machineCx);
  await drain();
  assert.equal(machineCalls.length, 0, "Headless native checks do not start machine lookup");
  windowPresent = true;
  timer(machineCx);
  await drain();
  assert.equal(machineCalls.length, 0, "A background window starts no machine lookup");
  active = true;
  let resolveList;
  listResponse = new Promise(resolve => { resolveList = resolve; });
  timer(machineCx);
  now += 16000;
  timer(machineCx);
  assert.equal(machineCalls.length, 1, "A slow machine lookup cannot overlap another lookup");
  resolveList({code:0, stdout:JSON.stringify({machines:[registration]})});
  await drain();
  listResponse = undefined;
  assert.equal(notifyCount, 1);
  now += 16000;
  timer(machineCx);
  await drain();
  assert.equal(notifyCount, 1, "An unchanged machine list causes no repaint");

  now += 16000;
  listResponse = new Promise(resolve => { resolveList = resolve; });
  timer(machineCx);
  active = false;
  rooms = [{id:"background/new", name:"New background space", tabs:[]}];
  timer(machineCx);
  rooms = [];
  registry.set("lab", {...registration, keeps_running_after_logout:true});
  resolveList({code:0, stdout:JSON.stringify({machines:[...registry.values()]})});
  await drain();
  assert.equal(notifyCount, 1, "A newly arrived snapshot or space does not repaint in the background");
  listResponse = undefined;
  active = true;
  timer(machineCx);
  await drain();
  assert.equal(notifyCount, 2, "A changed machine list repaints once after focus returns");

  const clickMachine = (view = machineView) => {
    paint(view);
    ids.get("machine-connect-lab").click(null, machineCx);
  };
  machineCalls.length = 0;
  clickMachine();
  assert.equal(machineCalls.length, 0, "Replacing a Core requires explicit confirmation");
  clickMachine();
  await drain();
  assert.deepEqual([...registry.keys()], ["lab"], "Failed registration rolls back the original name");
  assert.equal(registry.get("lab").state, "unreachable");
  assert.ok(!machineCalls.some(([, action]) => action === "rm"));
  assert.doesNotMatch(texts(paint(machineView)).join(" "), /private ssh diagnostic/);

  addSucceeds = true;
  clickMachine();
  clickMachine();
  await drain();
  assert.deepEqual([...registry.keys()], ["lab"]);
  assert.equal(registry.get("lab").state, "connected");
  assert.equal(stored.has("machines.reconnecting"), false);

  addSucceeds = false;
  rollbackFails = true;
  registry.set("lab", registration);
  now += 16000;
  timer(machineCx);
  await drain();
  clickMachine();
  clickMachine();
  await drain();
  const [backup] = registry.keys();
  assert.match(backup, /^herdr-reconnect-/);
  assert.match(stored.get("machines.reconnecting"), new RegExp(backup));
  registry.set(backup, {...registry.get(backup), why:"SSH unavailable"});
  const interrupted = loadView("spaces", "kit-spaces");
  interrupted.init({}, machineCx);
  await drain();
  rollbackFails = false;
  paint(interrupted);
  ids.get("machine-restore-lab").click(null, machineCx);
  await drain();
  assert.deepEqual([...registry.keys()], ["lab"], "Restart can restore the preserved registration without connecting");
  assert.equal(stored.has("machines.reconnecting"), false);

  addSucceeds = true;
  addRegistration = {...registration, via:true, target:"ssh -J jump user@lab"};
  registry.set("lab", addRegistration);
  now += 16000;
  timer(machineCx);
  await drain();
  clickMachine(interrupted);
  clickMachine(interrupted);
  await drain();
  assert.equal(registry.get("lab").state, "connected", "A jump command reaches hc as one --via argument");

  cleanupFails = true;
  registry.set("lab", addRegistration);
  now += 16000;
  timer(machineCx);
  await drain();
  clickMachine(interrupted);
  clickMachine(interrupted);
  await drain();
  const remoteRoom = {...room, name:"Lab Project", machine:"lab"};
  rooms = [remoteRoom];
  interrupted.ordered = () => [{w:remoteRoom, i:0}];
  assert.ok(texts(paint(interrupted)).includes("Lab Project"), "A backup cleanup failure leaves the connected machine's spaces visible");
  const abandoned = [...registry.keys()].find(name => name !== "lab");
  assert.match(stored.get("machines.reconnecting"), new RegExp(abandoned));
  registry.delete(abandoned);
  now += 16000;
  timer(machineCx);
  await drain();
  assert.equal(stored.has("machines.reconnecting"), false, "A backup removed in Settings clears the saved repair marker");
  cleanupFails = false;
  rooms = [];

  registry.clear();
  addRegistration = registration;
  stored.set("machines.reconnecting", JSON.stringify({lab:{machine:registration, removed:true, busy:true, error:"private ssh diagnostic"}}));
  const migrated = loadView("spaces", "kit-spaces");
  migrated.init({}, machineCx);
  await drain();
  assert.doesNotMatch(stored.get("machines.reconnecting"), /private-core-id|private ssh diagnostic|busy/);
  paint(migrated);
  ids.get("machine-connect-lab").click(null, machineCx);
  paint(migrated);
  ids.get("machine-connect-lab").click(null, machineCx);
  await drain();
  assert.equal(registry.get("lab").state, "connected", "An already removed legacy registration remains recoverable");
  assert.equal(stored.has("machines.reconnecting"), false);
}

console.log("Sheet sidebar restoration, view preferences, and applicable machine regressions passed.");
