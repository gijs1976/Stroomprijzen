import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../js/app.js", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../css/style.css", import.meta.url), "utf8");
const html = fs.readFileSync(new URL("../index.html", import.meta.url), "utf8");

function helperContext() {
  const start = source.indexOf("function werkMeterVullingBij");
  const end = source.indexOf("function zetMeter", start);
  assert.ok(start >= 0 && end > start);
  const context = {};
  vm.createContext(context);
  vm.runInContext(source.slice(start, end), context);
  return context;
}

function fakeFill() {
  const classes = new Set();
  return {
    style: {
      setProperty(name, value) {
        this[name] = value;
      },
    },
    classList: {
      toggle(name, force) {
        if (force) classes.add(name);
        else classes.delete(name);
      },
    },
    classes,
  };
}

test("100% vulling krijgt een ronde rechterhoek en behoudt de SOC-waarde", () => {
  const context = helperContext();
  const fill = fakeFill();
  const waarde = context.werkMeterVullingBij(fill, 100);
  assert.equal(waarde, 100);
  assert.equal(fill.style.width, "100%");
  assert.equal(fill.style["--soc"], "100%");
  assert.ok(fill.classes.has("vol"));
  assert.match(css, /\.accu-meter-fill\.vol\s*\{[^}]*border-radius:\s*999px;/s);
});

test("onder 100% blijft de vulling de bestaande rechte binnenrand houden", () => {
  const context = helperContext();
  const fill = fakeFill();
  context.werkMeterVullingBij(fill, 99);
  assert.equal(fill.style.width, "99%");
  assert.ok(!fill.classes.has("vol"));
  context.werkMeterVullingBij(fill, 100);
  assert.ok(fill.classes.has("vol"));
  context.werkMeterVullingBij(fill, 99);
  assert.ok(!fill.classes.has("vol"));
});

test("doelbolletje blijft bij 100% volledig binnen de rechterrand", () => {
  const context = helperContext();
  const marker = { style: {} };
  context.zetAutoDoelMarkerLinks(marker, 100);
  assert.equal(marker.style.left, "clamp(9px, 100%, calc(100% - 9px))");
  context.zetAutoDoelMarkerLinks(marker, 50);
  assert.equal(marker.style.left, "clamp(9px, 50%, calc(100% - 9px))");
  context.zetAutoDoelMarkerLinks(marker, 0);
  assert.equal(marker.style.left, "clamp(9px, 0%, calc(100% - 9px))");
});

test("doelwaardes buiten het bereik worden voor de positionering geklemd", () => {
  const context = helperContext();
  const marker = { style: {} };
  context.zetAutoDoelMarkerLinks(marker, 120);
  assert.equal(marker.style.left, "clamp(9px, 100%, calc(100% - 9px))");
  context.zetAutoDoelMarkerLinks(marker, -10);
  assert.equal(marker.style.left, "clamp(9px, 0%, calc(100% - 9px))");
});

test("de auto-render en sleeplogica gebruiken de endpoint-bewuste marker", () => {
  const renderStart = source.indexOf("function werkCarMeterBij");
  const renderEnd = source.indexOf("// Plaatsnaam", renderStart);
  const render = source.slice(renderStart, renderEnd);
  assert.ok(render.includes("zetAutoDoelMarkerLinks(doelMarker, limiet)"));
  assert.ok(!render.includes("Math.min(96"));
  const dragStart = source.indexOf("function bindDoelMarkerDrag");
  const dragEnd = source.indexOf("bindDoelMarkerDrag(\"leap\"", dragStart);
  const drag = source.slice(dragStart, dragEnd);
  assert.ok(drag.includes("zetAutoDoelMarkerLinks(marker, pct)"));
  assert.ok(!drag.includes("Math.min(96"));
});

function fakeClassList() {
  const classes = new Set();
  return {
    classes,
    toggle(name, force) {
      if (force) classes.add(name);
      else classes.delete(name);
    },
    add(name) {
      classes.add(name);
    },
    remove(name) {
      classes.delete(name);
    },
  };
}

function carMeterContext() {
  const start = source.indexOf("function werkMeterVullingBij");
  const end = source.indexOf("// Plaatsnaam", start);
  assert.ok(start >= 0 && end > start);
  const context = {
    doelVerwacht: { leap: null, tesla: null },
    el: { leapSlim: { checked: true }, teslaSlim: { checked: true } },
    laadBlokken: { leap: null, tesla: null },
    HOUR_MS: 60 * 60 * 1000,
  };
  vm.createContext(context);
  vm.runInContext(source.slice(start, end), context);
  return context;
}

function fakeCarMeter() {
  const homeEl = { hidden: true, classList: fakeClassList() };
  const plugEl = { hidden: true, classList: fakeClassList(), querySelector: () => null };
  const marker = { hidden: true, style: {}, textContent: "", classList: fakeClassList() };
  const meter = {
    hidden: true,
    querySelector(selector) {
      if (selector === ".accu-home") return homeEl;
      if (selector === ".accu-plug") return plugEl;
      if (selector === ".accu-marker-doel") return marker;
      return null;
    },
  };
  return { meter, homeEl };
}

function fakeSocEl() {
  return { hidden: true, textContent: "", classList: fakeClassList() };
}

test("thuisicoon gebruikt de opgeloste thuiswaarde ook bij ontbrekende locatiedata", () => {
  const context = carMeterContext();
  const { meter, homeEl } = fakeCarMeter();
  const data = { soc: 35, chargeLimit: 90, charging: false, plugged: true, thuis: null, powerKw: 0 };
  context.werkCarMeterBij(meter, fakeFill(), fakeSocEl(), data, false, "tesla", true);
  assert.equal(homeEl.hidden, false);
  assert.ok(!homeEl.classList.classes.has("home-off"));
  context.werkCarMeterBij(meter, fakeFill(), fakeSocEl(), data, false, "tesla", false);
  assert.ok(homeEl.classList.classes.has("home-off"));
});

test("beide auto-renders geven de opgeloste thuiswaarde aan de meter door", () => {
  for (const naam of ["leap", "tesla"]) {
    const start = source.indexOf(`werkCarMeterBij(el.${naam}Meter`);
    const end = source.indexOf(");", start);
    assert.ok(start >= 0 && end > start);
    assert.ok(source.slice(start, end).includes(`"${naam}", thuis`));
  }
});

test("alle percentagevakken hebben de vaste breedte van 100%", () => {
  const start = css.indexOf(".car-soc {");
  const end = css.indexOf("}", start);
  assert.ok(start >= 0 && end > start);
  const block = css.slice(start, end);
  assert.match(block, /width:\s*40px;/);
  assert.match(block, /flex-shrink:\s*0;/);
  assert.doesNotMatch(block, /min-width:/);
  assert.match(block, /text-align:\s*right;/);
});

test("alle accubalken hebben niet-interactieve stippellijnen op 25, 50 en 75 procent", () => {
  const start = css.indexOf(".accu-meter::before");
  const end = css.indexOf("}", start);
  assert.ok(start >= 0 && end > start);
  const block = css.slice(start, end);
  assert.match(block, /repeating-linear-gradient\(to bottom,/);
  assert.equal((block.match(/#fff 0 2px/g) || []).length, 3);
  assert.doesNotMatch(block, /rgba\(127, 127, 127/);
  assert.match(block, /pointer-events:\s*none;/);
  for (const pct of [25, 50, 75]) {
    assert.ok(block.includes(`${pct}% 0 / 1px 100% no-repeat`));
  }
  for (const naam of ["leap", "tesla", "accu"]) {
    assert.ok(html.includes(`id="${naam}-meter" class="accu-meter car-meter"`));
  }
});
