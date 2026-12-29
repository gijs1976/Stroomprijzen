import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../js/app.js", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../css/style.css", import.meta.url), "utf8");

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
