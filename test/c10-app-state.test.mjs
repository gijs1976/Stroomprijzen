import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { goalCommandState, goalTarget } from "../js/car-state.js";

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
  assert.ok(!source.includes('haalStatusBestand("leap-status.json")'));
  const render = fragment("function renderLeapStatus", "\nasync function forceLeapPoll");
  assert.equal(render.split("verwerkC10DoelState(data)").length - 1, 1);
  assert.ok(render.indexOf("verwerkC10DoelState(data)") < render.indexOf("const leapView"));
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

test("wake wacht op een verse actual in plaats van de oude status", async () => {
  const oud = { updatedAt: "2026-12-29T11:59:00+00:00" };
  const vers = { updatedAt: "2026-12-29T12:01:00+00:00" };
  let calls = 0;
  const context = {
    el: { leapText: { textContent: "" }, teslaText: { textContent: "" } },
    loadLeapStatus: async () => (++calls === 1 ? oud : vers),
    loadTeslaStatus: async () => { throw new Error("Tesla niet verwacht"); },
    setTimeout: resolve => resolve(),
    Date,
  };
  vm.createContext(context);
  vm.runInContext(fragment("async function leesStatusNaWake", "\nfunction bindWakeKnop"), context);
  await context.leesStatusNaWake("leap", Date.parse("2026-12-29T12:00:00+00:00"));
  assert.equal(calls, 2);
  assert.equal(context.el.leapText.textContent, "");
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
    inputs: { goalSoc: "97", commandId: "cmd-97", requestedAt: "2026-12-29T12:00:00Z" },
  }]);
});
