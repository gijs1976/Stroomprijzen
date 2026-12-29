import assert from "node:assert/strict";
import test from "node:test";

import { commandState, goalCommandState, goalTarget } from "../js/car-state.js";

const requestedAt = "2026-12-29T12:00:00+00:00";
const desired = {
  desiredVersion: 1,
  manual: {
    commandId: "manual-100",
    goalSoc: 100,
    requestedAt,
    baseStatusVersion: 4,
  },
};

function actual(overrides = {}) {
  return {
    statusVersion: 5,
    lastCommandId: "ander",
    commandStatus: "confirmed",
    chargeLimit: 95,
    dataTimestamp: "2026-12-29T12:00:05+00:00",
    updatedAt: "2026-12-29T12:00:06+00:00",
    ...overrides,
  };
}

test("zonder handmatig doel is de staat idle en een nieuwe aanvraag pending", () => {
  assert.equal(goalCommandState({}, {}), "idle");
  assert.equal(goalCommandState({ manual: {} }, {}), "idle");
  assert.equal(goalCommandState(desired, null), "pending");
  assert.equal(goalCommandState(desired, actual({ statusVersion: 4 })), "pending");
});

test("een verse passende readback wordt confirmed", () => {
  const status = actual({ lastCommandId: "manual-100", chargeLimit: 100 });
  assert.equal(goalCommandState(desired, status), "confirmed");
});

test("een passende readback bevestigt ondanks oude auto-data", () => {
  const status = actual({
    lastCommandId: "manual-100",
    chargeLimit: 100,
    dataTimestamp: "2026-12-29T11:54:00+00:00",
    updatedAt: "2026-12-29T12:00:06+00:00",
  });
  assert.equal(goalCommandState(desired, status), "confirmed");
});

test("een passende fout en een verse afwijkende readback worden failed", () => {
  const mislukt = actual({
    lastCommandId: "manual-100",
    commandStatus: "failed",
    dataTimestamp: "2026-12-29T11:59:00+00:00",
    updatedAt: "2026-12-29T11:59:00+00:00",
  });
  const abweichend = actual({ lastCommandId: "manual-100", chargeLimit: 95 });
  assert.equal(goalCommandState(desired, mislukt), "failed");
  assert.equal(goalCommandState(desired, abweichend), "failed");
});

test("late versies, oude readback en oude onafhankelijke metingen bevestigen niet", () => {
  const gevallen = [
    actual({ lastCommandId: "manual-100", chargeLimit: 100, statusVersion: 4 }),
    actual({
      lastCommandId: "manual-100",
      chargeLimit: 100,
      updatedAt: "2026-12-29T11:59:59+00:00",
    }),
    actual({ chargeLimit: 100, statusVersion: 3 }),
    actual({ chargeLimit: 100, dataTimestamp: "2026-12-29T11:59:59+00:00" }),
    actual({ chargeLimit: 100, dataTimestamp: "ongeldig" }),
    actual({ chargeLimit: 100, statusVersion: "ongeldig" }),
    actual({ chargeLimit: 100, statusVersion: 5.5 }),
  ];
  for (const status of gevallen) {
    assert.equal(goalCommandState(desired, status), "pending");
  }
});

test("alleen een nieuwere onafhankelijke meting kan zonder command-ID bevestigen", () => {
  assert.equal(goalCommandState(desired, actual({ chargeLimit: 100 })), "confirmed");
  assert.equal(goalCommandState(desired, actual({ chargeLimit: 95 })), "pending");
  assert.equal(
    goalCommandState(desired, actual({ chargeLimit: 100, statusVersion: 4 })),
    "pending",
  );
});

test("running blijft pending", () => {
  const status = actual({
    lastCommandId: "manual-100",
    commandStatus: "running",
    chargeLimit: 100,
  });
  assert.equal(goalCommandState(desired, status), "pending");
});

test("een afgerond commando is idle maar het persistente doel blijft", () => {
  const status = actual({
    completedDesiredVersion: 1,
    lastCommand: { commandId: "manual-100", commandStatus: "confirmed" },
  });
  assert.equal(goalCommandState(desired, status), "idle");
  assert.equal(goalTarget({ target: { goalSoc: 97 }, manual: { goalSoc: 94 } }), 97);
  assert.equal(goalTarget({ manual: { goalSoc: 94 } }), 94);
});

test("cap en laadacties gebruiken hun eigen bevestigingsvoorwaarde", () => {
  const gevallen = [
    ["cap-limit", { capSoc: 94 }, { chargeLimit: 94 }, { chargeLimit: 97 }],
    ["charging-start", {}, { charging: true }, { charging: false }],
    ["charging-stop", {}, { charging: false }, { charging: true }],
    ["wake", {}, { asleep: false }, { asleep: true }],
  ];
  for (const [action, extra, goed, fout] of gevallen) {
    const aanvraag = {
      desiredVersion: 2,
      manual: {
        commandId: `cmd-${action}`,
        action,
        requestedAt,
        baseStatusVersion: 4,
        ...extra,
      },
    };
    const basis = actual({ lastCommandId: `cmd-${action}` });
    assert.equal(commandState(aanvraag, { ...basis, ...goed }), "confirmed");
    assert.equal(commandState(aanvraag, { ...basis, ...fout }), "failed");
    assert.equal(goalCommandState(aanvraag, { ...basis, ...goed }), "idle");
  }
});

test("goalbevestiging gebruikt de ruwe limiet en niet de weergavewaarde", () => {
  const bevestigd = actual({
    lastCommandId: "manual-100",
    chargeLimit: 97,
    rawChargeLimit: 100,
  });
  const afgekeurd = actual({
    lastCommandId: "manual-100",
    chargeLimit: 100,
    rawChargeLimit: 95,
  });
  assert.equal(goalCommandState(desired, bevestigd), "confirmed");
  assert.equal(goalCommandState(desired, afgekeurd), "failed");
});
