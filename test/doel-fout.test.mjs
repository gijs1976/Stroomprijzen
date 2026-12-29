import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../js/app.js", import.meta.url), "utf8");

function fragment(startMark, endMark) {
  const start = source.indexOf(startMark);
  const end = source.indexOf(endMark, start);
  assert.ok(start >= 0 && end > start, `${startMark} moet uniek en afgrensbaar zijn`);
  return source.slice(start, end);
}

const functions = [
  fragment("function setDoel", "\nconst DOEL_CHECK_SVG"),
  fragment("function werkDoelKnopBij", "\nfunction verwerkDoelLimiet"),
  fragment("function verwerkDoelLimiet", "\nfunction leesDoelInvoer"),
  fragment("function faalDoel", "\nfunction isActueleDoelGeneratie"),
].join("\n");

function classList() {
  const values = new Set();
  return {
    add: (...names) => names.forEach(name => values.add(name)),
    remove: (...names) => names.forEach(name => values.delete(name)),
    contains: name => values.has(name),
    toggle: (name, force) => {
      if (force === undefined) {
        if (values.has(name)) values.delete(name);
        else values.add(name);
      } else if (force) values.add(name);
      else values.delete(name);
      return values.has(name);
    },
  };
}

function maakContext(naam) {
  const key = `${naam}-key`;
  const nuEl = { textContent: "", classList: classList() };
  const inputEl = { value: "100", placeholder: "95" };
  const knopEl = { innerHTML: "", disabled: false, classList: classList() };
  const meter = { querySelector: () => null };
  const storage = new Map([[key, "95"]]);
  const data = { chargeLimit: 95, updatedAt: "2026-12-29T10:16:51+00:00" };
  const context = {
    console,
    Date,
    WeakMap,
    document: { activeElement: null },
    localStorage: {
      getItem: item => storage.has(item) ? storage.get(item) : null,
      setItem: (item, value) => storage.set(item, String(value)),
      removeItem: item => storage.delete(item),
    },
    el: {
      [`${naam}DoelNu`]: nuEl,
      [`${naam}DoelInput`]: inputEl,
      [`${naam}DoelOpslaan`]: knopEl,
      leapMeter: meter,
      teslaMeter: meter,
    },
    DOEL_CFG: {
      [naam]: {
        nuEl: () => nuEl,
        inputEl: () => inputEl,
        knopEl: () => knopEl,
        key,
      },
    },
    DOEL_PENDEL_SVG: "pending",
    DOEL_CHECK_SVG: "check",
    doelSaveSvg: new WeakMap(),
    doelTijdPending: { [naam]: null },
    doelVerwacht: { [naam]: { waarde: 100, tot: Date.now() + 60000, gestart: Date.now() } },
    doelDesync: { [naam]: null },
    lastLeapData: { ...data },
    lastTeslaData: { ...data },
    leapWatchStop: null,
    teslaWatchStop: null,
    bewaarDoelVerwacht: () => {},
    stopDoelWatch: () => {},
  };
  const renderStatus = () => {
    const actueel = naam === "leap" ? context.lastLeapData : context.lastTeslaData;
    context.verwerkDoelLimiet(naam, nuEl, inputEl, knopEl, key, actueel.chargeLimit, actueel.updatedAt);
  };
  context.renderLeapStatus = renderStatus;
  context.renderTeslaStatus = renderStatus;
  context.renderStatus = renderStatus;
  vm.createContext(context);
  vm.runInContext(functions, context);
  return { context, nuEl, inputEl, knopEl, key };
}

for (const naam of ["leap", "tesla"]) {
  test(`${naam}: mislukt doel blijft zichtbaar tot de auto het bevestigt`, () => {
    const { context, nuEl, inputEl, key } = maakContext(naam);
    const melding = "versturen mislukt: Failed to issue certificate";

    context.faalDoel(naam, 100, melding);

    assert.equal(context.doelVerwacht[naam], null);
    assert.equal(context.doelDesync[naam].verwacht, 100);
    assert.equal(context.doelDesync[naam].echt, 95);
    assert.equal(Number(inputEl.value), 95);
    assert.equal(context.localStorage.getItem(key), "95");
    assert.equal(nuEl.textContent, melding);
    assert.ok(nuEl.classList.contains("fout"));

    context.renderStatus();

    assert.equal(Number(inputEl.value), 95);
    assert.equal(nuEl.textContent, melding);
    assert.ok(nuEl.classList.contains("fout"));

    const bevestigd = { chargeLimit: 100, updatedAt: "2026-12-29T10:20:00+00:00" };
    context.lastLeapData = { ...bevestigd };
    context.lastTeslaData = { ...bevestigd };
    context.renderStatus();
    context.renderStatus();

    assert.equal(context.doelDesync[naam], null);
    assert.equal(Number(inputEl.value), 100);
    assert.equal(context.localStorage.getItem(key), "100");
    assert.equal(nuEl.textContent, "");
    assert.ok(!nuEl.classList.contains("fout"));
  });
}
