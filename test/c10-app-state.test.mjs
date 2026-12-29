import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { commandState, goalCommandState, goalTarget } from "../js/car-state.js";

const source = fs.readFileSync(new URL("../js/app.js", import.meta.url), "utf8");
const swSource = fs.readFileSync(new URL("../sw.js", import.meta.url), "utf8");

function fragment(startMark, endMark) {
  const start = source.indexOf(startMark);
  const end = source.indexOf(endMark, start);
  assert.ok(start >= 0 && end > start, `${startMark} moet afgrensbaar zijn`);
  return source.slice(start, end);
}

function classList() {
  const values = new Set();
  return {
    add: (...names) => names.forEach(name => values.add(name)),
    remove: (...names) => names.forEach(name => values.delete(name)),
    contains: name => values.has(name),
    toggle: (name, force) => {
      const enabled = force === undefined ? !values.has(name) : force;
      if (enabled) values.add(name);
      else values.delete(name);
    },
  };
}

const desired = {
  desiredVersion: 2,
  target: { goalSoc: 97 },
  manual: {
    commandId: "cmd-97",
    goalSoc: 97,
    requestedAt: "2026-12-29T12:00:00+00:00",
    baseStatusVersion: 7,
  },
  slim: { enabled: true },
};

function actual(overrides = {}) {
  return {
    statusVersion: 7,
    chargeLimit: 97,
    rawChargeLimit: 94,
    dataTimestamp: "2026-12-29T11:56:37+00:00",
    updatedAt: "2026-12-29T12:00:00+00:00",
    ...overrides,
  };
}

function context(desiredState, actualState, pending = null) {
  const storage = new Map();
  const nuEl = { textContent: "", classList: classList() };
  const inputEl = { value: "" };
  const knopEl = { classList: classList() };
  const stops = [];
  const context = {
    console,
    Date,
    el: { leapDoelNu: nuEl, leapDoelInput: inputEl, leapDoelOpslaan: knopEl },
    lastC10Desired: desiredState,
    lastC10Actual: actualState,
    lastLeapData: actualState,
    doelVerwacht: { leap: pending, tesla: null },
    doelDesync: { leap: null, tesla: null },
    DOEL_BEVESTIG_MS: 600000,
    LEAP_DOEL_KEY: "doel-key",
    goalCommandState,
    goalTarget,
    setDoel: (nu, input, key, value) => {
      input.value = String(value);
      storage.set(key, String(value));
    },
    werkDoelKnopBij: () => {},
    bewaarDoelVerwacht: () => {},
    stopDoelWatch: naam => stops.push(naam),
  };
  vm.createContext(context);
  vm.runInContext(fragment("function verwerkC10DoelState", "\nfunction verwerkDoelLimiet"), context);
  return { context, nuEl, inputEl, stops, storage };
}

test("app gebruikt de nieuwe status-, desired- en dispatch-bestanden", () => {
  assert.match(source, /workflows\/c10-driver\.yml\/dispatches/);
  assert.match(source, /workflows\/c10-desired\.yml\/dispatches/);
  assert.match(source, /LEAP_STATUS_FILE = "actual\/c10\.json"/);
  assert.match(source, /LEAP_DESIRED_FILE = "desired\/c10\.json"/);
  assert.match(source, /goalSoc: String\(waarde\)/);
  assert.match(source, /LEAP_COMMAND_URL = "https:\/\/api\.github\.com\/repos\/gijs1976\/Stroomprijzen\/actions\/workflows\/c10-desired\.yml\/dispatches"/);
  assert.ok(!source.includes("leapmotor-command.yml"));
  assert.ok(!source.includes('workflow.name === "Leapmotor status"'));
  assert.match(source, /\["C10 driver", "C10 desired"\]/);
  assert.ok(!source.includes('haalStatusBestand("leap-status.json")'));
  const render = fragment("function renderLeapStatus", "\nasync function forceLeapPoll");
  assert.equal(render.split("verwerkC10DoelState(data)").length - 1, 1);
  assert.ok(render.indexOf("verwerkC10DoelState(data)") < render.indexOf("const leapView"));
  assert.ok(render.indexOf("verwerkC10ActieState(data)") < render.indexOf("werkLeapChargeKlasseBij(data, leapView)"));
  assert.ok(render.indexOf("werkLeapChargeKlasseBij(data, leapView)") < render.indexOf("const klaar = !leapChargePending"));
  assert.match(swSource, /"\.\/js\/car-state\.js\?v=\d+"/);
  assert.match(swSource, /\/actual\/c10\.json/);
  assert.match(swSource, /\/desired\/c10\.json/);
});

test("pending wordt pas bevestigd door de nieuwe actual-state", () => {
  const { context: ctx, inputEl, stops } = context(desired, actual());
  ctx.verwerkC10DoelState(actual());
  assert.equal(ctx.doelVerwacht.leap.commandId, "cmd-97");
  assert.equal(ctx.doelVerwacht.leap.waarde, 97);
  assert.equal(ctx.doelDesync.leap, null);
  const eerstePending = ctx.doelVerwacht.leap;
  ctx.verwerkC10DoelState(actual());
  assert.equal(ctx.doelVerwacht.leap, eerstePending);
  assert.equal(ctx.doelVerwacht.leap.gestart, Date.parse(desired.manual.requestedAt));

  const bevestigd = actual({
    statusVersion: 8,
    lastCommandId: "cmd-97",
    commandStatus: "confirmed",
    rawChargeLimit: 97,
    chargeLimit: 97,
    updatedAt: "2026-12-29T12:01:00+00:00",
  });
  ctx.lastC10Actual = bevestigd;
  ctx.verwerkC10DoelState(bevestigd);
  assert.equal(ctx.doelVerwacht.leap, null);
  assert.equal(inputEl.value, "97");
  assert.deepEqual(stops, ["leap"]);
});

test("failed toont de ruwe waarde en de fout", () => {
  const mislukt = actual({
    statusVersion: 8,
    lastCommandId: "cmd-97",
    commandStatus: "failed",
    error: "goal not confirmed",
    limietVerlaagd: true,
  });
  const { context: ctx, nuEl, inputEl, stops } = context(desired, mislukt);
  ctx.verwerkC10DoelState(mislukt);
  assert.equal(ctx.doelDesync.leap.verwacht, 97);
  assert.equal(ctx.doelDesync.leap.echt, 94);
  assert.equal(inputEl.value, "94");
  assert.equal(nuEl.textContent, "goal not confirmed");
  assert.ok(nuEl.classList.contains("fout"));
  assert.equal(mislukt.chargeLimit, 94);
  assert.equal(mislukt.limietVerlaagd, false);
  assert.deepEqual(stops, ["leap"]);
});

test("een afgeronde cap is geen nieuwe commando-fout", () => {
  const afgerond = actual({
    statusVersion: 9,
    completedDesiredVersion: 2,
    lastCommand: { commandId: "cmd-97", commandStatus: "confirmed" },
    rawChargeLimit: 94,
    chargeLimit: 97,
    updatedAt: "2026-12-29T12:02:00+00:00",
  });
  const { context: ctx, nuEl, inputEl } = context(desired, afgerond);
  ctx.verwerkC10DoelState(afgerond);
  assert.equal(ctx.doelVerwacht.leap, null);
  assert.equal(ctx.doelDesync.leap, null);
  assert.equal(inputEl.value, "97");
  assert.equal(nuEl.textContent, "");
  assert.equal(afgerond.chargeLimit, 97);
});

test("oude desired-state overschrijft een nieuw lokaal commando niet", () => {
  const pending = { commandId: "nieuw-lokaal", waarde: 98, tot: Date.now() + 60000, gestart: Date.now() };
  const { context: ctx } = context(desired, actual(), pending);
  ctx.verwerkC10DoelState(actual());
  assert.equal(ctx.doelVerwacht.leap, pending);
});

test("een mislukt niet-doelcommando stopt de watch en toont de fout", () => {
  const desiredAction = {
    desiredVersion: 2,
    manual: {
      commandId: "cmd-start",
      action: "charging-start",
      requestedAt: "2026-12-29T12:00:00+00:00",
      baseStatusVersion: 7,
    },
  };
  const failed = actual({
    statusVersion: 8,
    lastCommandId: "cmd-start",
    commandStatus: "failed",
    error: "start failed",
  });
  let stops = 0;
  const context = {
    lastC10Desired: desiredAction,
    lastC10Actual: failed,
    commandState,
    el: { leapText: { textContent: "" }, leapDot: { classList: classList() } },
    leapPolling: true,
    stopLeapWatch: () => { stops += 1; },
  };
  vm.createContext(context);
  vm.runInContext(fragment("function verwerkC10ActieState", "\nfunction verwerkDoelLimiet"), context);
  context.verwerkC10ActieState(failed);
  assert.equal(stops, 1);
  assert.equal(context.el.leapText.textContent, "start failed");
});

test("een mislukt startcommando omzeilt de optimistische watch niet", async () => {
  const nu = Date.now();
  const desiredAction = {
    desiredVersion: 2,
    manual: {
      commandId: "cmd-start",
      action: "charging-start",
      requestedAt: new Date(nu - 1000).toISOString(),
      baseStatusVersion: 7,
    },
  };
  const failed = {
    statusVersion: 8,
    lastCommandId: "cmd-start",
    commandStatus: "failed",
    charging: false,
    dataTimestamp: new Date(nu).toISOString(),
    updatedAt: new Date(nu).toISOString(),
  };
  let tick;
  let renders = 0;
  const context = {
    console,
    Date,
    commandState,
    lastC10Desired: desiredAction,
    lastC10Actual: failed,
    leapWatchTimer: null,
    leapWatchStop: null,
    leapPolling: false,
    doelVerwacht: { leap: null },
    el: { leapDot: { classList: classList() }, leapText: { textContent: "" } },
    clearInterval: () => {},
    pollEvery: fn => { tick = fn; return 1; },
    leesLeapState: async () => failed,
    renderLeapStatus: () => { renders += 1; },
    loadLeapStatus: async () => failed,
  };
  vm.createContext(context);
  vm.runInContext(fragment("function watchLeapStatus", "\nlet leapCommandQueue"), context);
  context.watchLeapStatus("oud", "charging", true);
  assert.equal(typeof tick, "function");
  await tick();
  assert.equal(renders, 1);
  assert.equal(context.leapPolling, false);
  assert.equal(context.leapWatchTimer, null);
});

test("C10 slimDecision werkt de laadblokken uit actual bij", () => {
  const context = {
    slimCentraal: {
      c10DecisionUpdatedAt: "",
      laadblokken: { leap: null },
      laatsteSoc: { leap: null },
      laatsteLimiet: { leap: null },
      teLangzaam: { leap: "" },
      appLaden: { leap: false },
      laatsteSlimStop: { leap: null },
      laatsteSlimStopSoc: { leap: null },
    },
  };
  vm.createContext(context);
  vm.runInContext(fragment("function werkC10SlimDecisionBij", "\nfunction renderLeapStatus"), context);
  context.werkC10SlimDecisionBij({
    slimDecision: {
      updatedAt: "2026-12-29T12:05:00+00:00",
      laadblokken: { uren: [123, 456], melding: "", nodig: 2 },
      laatsteSoc: 95,
      laatsteLimiet: 97,
      appLaden: false,
    },
  });
  assert.equal(context.slimCentraal.c10DecisionUpdatedAt, "2026-12-29T12:05:00+00:00");
  assert.deepEqual([...context.slimCentraal.laadblokken.leap.uren], [123, 456]);
  assert.equal(context.slimCentraal.laatsteSoc.leap, 95);
  assert.equal(context.slimCentraal.laatsteLimiet.leap, 97);
});

test("wake wacht op een verse actual in plaats van de oude status", async () => {
  const oud = { updatedAt: "2026-12-29T11:59:00+00:00" };
  const vers = { updatedAt: "2026-12-29T12:01:00+00:00" };
  let calls = 0;
  const context = {
    el: { leapText: { textContent: "" }, teslaText: { textContent: "" } },
    loadLeapStatus: async () => (++calls === 1 ? oud : vers),
    loadTeslaStatus: async () => { throw new Error("Tesla niet verwacht"); },
    lastC10Desired: null,
    lastC10Actual: null,
    commandState,
    setTimeout: resolve => resolve(),
    Date,
  };
  vm.createContext(context);
  vm.runInContext(fragment("async function leesStatusNaWake", "\nfunction bindWakeKnop"), context);
  await context.leesStatusNaWake("leap", Date.parse("2026-12-29T12:00:00+00:00"));
  assert.equal(calls, 2);
  assert.equal(context.el.leapText.textContent, "");
});

test("resterende C10-acties gebruiken ook c10-desired", async () => {
  const calls = [];
  const context = {
    LEAP_COMMAND_URL: "https://example.test/desired",
    leapCommandQueue: Promise.resolve(),
    stopLeapWatch: () => {},
    readLeapPat: () => null,
    dispatchWorkflow: async (url, inputs) => {
      calls.push({ url, inputs });
      return { ok: true };
    },
  };
  vm.createContext(context);
  vm.runInContext(fragment("function dispatchLeapCommand", "\nasync function leapCommand"), context);
  await context.dispatchLeapCommand({ actie: "charging-start" }, false, "cmd-start");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://example.test/desired");
  assert.equal(calls[0].inputs.action, "charging-start");
  assert.equal(calls[0].inputs.commandId, "cmd-start");
  assert.equal(calls[0].inputs.goalSoc, "");
  assert.ok(!("actie" in calls[0].inputs));
  assert.ok(!("clientId" in calls[0].inputs));
});

function chargeContext(dispatch) {
  const chargeClasses = classList();
  const context = {
    console,
    Date,
    el: {
      leapToken: { hidden: true },
      leapPat: { focus() {} },
      leapText: { textContent: "" },
      leapCharge: {
        classList: chargeClasses,
        title: "",
        setAttribute(name, value) { this[name] = value; },
      },
      leapDot: { classList: classList() },
      leapSlim: { checked: false },
    },
    leapBusy: false,
    leapChargePending: null,
    leapCharging: false,
    leapKlaar: false,
    leapStopGezien: false,
    lastLeapData: { charging: false, plugged: true, asleep: false },
    lastLeapUpdatedAt: null,
    LEAP_APPLADEN_KEY: "app-laden",
    LEAP_SLIM_KEY: "slim",
    readLeapPat: () => "token",
    stopLeapWatch: () => {},
    dispatchLeapCommand: dispatch,
    schrijfAppLaden: () => {},
    setSlim: () => {},
    startLaadMonitor: () => {},
    watchLeapStatus: () => {},
    leesStatusNaWake: async () => {},
  };
  vm.createContext(context);
  vm.runInContext(fragment("function werkLeapChargeKlasseBij", "\nfunction renderLeapStatus"), context);
  vm.runInContext(fragment("async function leapCommand", "\nfunction leapToggleCharge"), context);
  return { context, chargeClasses };
}

test("C10 start geeft direct groene feedback en blokkeert herhaalde tikken", async () => {
  const calls = [];
  let resolveDispatch;
  const { context, chargeClasses } = chargeContext((...args) => {
    calls.push(args);
    return new Promise(resolve => { resolveDispatch = resolve; });
  });
  const command = context.leapCommand("charging-start");
  assert.equal(chargeClasses.contains("on"), true);
  assert.equal(chargeClasses.contains("off"), false);
  assert.equal(context.el.leapText.textContent, "Laden wordt gestart…");
  assert.equal(context.leapChargePending, "charging-start");
  await context.leapCommand("charging-stop");
  assert.equal(calls.length, 1);
  assert.equal(calls[0][1], true);
  resolveDispatch({ ok: true });
  await command;
  assert.equal(context.leapChargePending, "charging-start");
});

test("C10 stop geeft direct feedback en herstelt bij een fout", async () => {
  const { context, chargeClasses } = chargeContext(async () => ({ ok: true }));
  context.lastLeapData.charging = true;
  context.leapCharging = true;
  chargeClasses.add("on");
  const command = context.leapCommand("charging-stop");
  assert.equal(chargeClasses.contains("on"), false);
  assert.equal(context.el.leapText.textContent, "Laden wordt gestopt…");
  assert.equal(context.leapChargePending, "charging-stop");
  await command;
  assert.equal(context.leapChargePending, "charging-stop");

  const failed = chargeContext(async () => ({ ok: false, status: 500 }));
  failed.context.lastLeapData.charging = true;
  failed.context.leapCharging = true;
  failed.chargeClasses.add("on");
  await failed.context.leapCommand("charging-stop");
  assert.equal(failed.context.leapChargePending, null);
  assert.equal(failed.chargeClasses.contains("on"), true);
  assert.match(failed.context.el.leapText.textContent, /500/);
});

test("C10 desired dispatcht goalSoc, commandId en requestedAt", async () => {
  const calls = [];
  const context = {
    LEAP_DESIRED_URL: "https://example.test/desired",
    nieuwCommandId: () => "generated-id",
    dispatchWorkflow: async (url, inputs) => {
      calls.push({ url, inputs });
      return { ok: true };
    },
    Date,
  };
  vm.createContext(context);
  vm.runInContext(fragment("function dispatchC10Doel", "\nfunction dispatchDoelCommando"), context);
  await context.dispatchC10Doel(97, { commandId: "cmd-97", requestedAt: "2026-12-29T12:00:00Z" });
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [{
    url: "https://example.test/desired",
    inputs: {
      action: "set-goal",
      goalSoc: "97",
      commandId: "cmd-97",
      commandSource: "manual",
      requestedAt: "2026-12-29T12:00:00Z",
    },
  }]);
});
