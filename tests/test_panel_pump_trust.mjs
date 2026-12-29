/**
 * The dosing pump cards name a calibration in the unit the pump keeps.
 *
 * A stepper is calibrated in steps per ml from 100 revolutions. A standard
 * (brushed) head and a smart-plug pump are calibrated in ml per second from a
 * 30 s burst. The settings card says which, for the status line, the run
 * button and each row of the calibration history.
 *
 * Run standalone:  node tests/test_panel_pump_trust.mjs
 */

import { assert, makePanel, runTests, test } from "./_panel_harness.mjs";

const AT = "2026-01-01T09:00:00+00:00";
const EARLIER = "2025-12-01T09:00:00+00:00";

function channel(driverType, calibration) {
  return {
    name: "Pump", chemical: "food", enabled: true,
    driver: { type: driverType, entities: {} },
    schedule: { enabled: true, mlPerDay: 20 },
    guards: {}, reservoir: {}, wear: {}, ramp: {},
    calibration,
  };
}

const FLOW_CAL = {
  mlPerS: 1.5, stepsPerMl: 0, measuredMl: 45, calibratedAt: AT,
  history: [
    { mlPerS: 1.5, stepsPerMl: 0, measuredMl: 45, calibratedAt: AT },
    { mlPerS: 1.4, stepsPerMl: 0, measuredMl: 42, calibratedAt: EARLIER },
  ],
};
const STEP_CAL = {
  stepsPerMl: 11851, mlPerS: 0, measuredMl: 27, calibratedAt: AT,
  history: [{ stepsPerMl: 11851, mlPerS: 0, measuredMl: 27, calibratedAt: AT }],
};

async function settingsCard(driverType, calibration) {
  const panel = await makePanel({ dosing: { enabled: true, channels: { pump: channel(driverType, calibration) } } });
  panel._settingsSections = new Set(["dosing"]);
  return panel._doserChannelSettingsCard("pump");
}

for (const driver of ["openreef_esphome_brushed", "ha_switch_timed"]) {
  test(`${driver}: a stored flow calibration reads as calibrated, in ml/s`, async () => {
    const html = await settingsCard(driver, FLOW_CAL);
    assert(html.includes("Calibrated: 1.50 ml/s (30 s burst)"), "the status line states the flow");
    assert(!html.includes("Not calibrated yet"), "a calibrated pump is not called uncalibrated");
    assert(html.includes(">Run 30 s burst</button>"), "the run button names the burst this pump runs");
    assert(!html.includes("Run 100 revolutions"), "no revolutions on a pump that has none");
  });

  test(`${driver}: calibration history rows are in ml/s`, async () => {
    const html = await settingsCard(driver, FLOW_CAL);
    assert(html.includes("<span>1.50 ml/s</span>") && html.includes("<span>1.40 ml/s</span>"), "each row states its flow");
    assert(html.includes("<span>45.0 ml / 30 s</span>"), "each row states the burst it was measured from");
    assert(!html.includes("steps/ml") && !html.includes("100 rev"), "no stepper units on a flow pump");
  });

  test(`${driver}: no flow calibration still says so`, async () => {
    const html = await settingsCard(driver, { mlPerS: 0, stepsPerMl: 11851, history: [] });
    assert(html.includes("Not calibrated yet — run the 30 s burst into a measuring jug and enter the ml."),
      "a figure in the other unit is not this pump's calibration");
  });
}

test("a stepper keeps steps per ml and its 100 revolutions", async () => {
  const html = await settingsCard("openreef_esphome_stepper", STEP_CAL);
  assert(html.includes("Calibrated: 11851.0 steps/ml (0.270 ml/rev)"), "the status line states steps per ml");
  assert(html.includes(">Run 100 revolutions</button>"), "the run button");
  assert(html.includes("<span>11851.0 steps/ml</span>") && html.includes("<span>27.0 ml / 100 rev</span>"), "history row");
  const bare = await settingsCard("openreef_esphome_stepper", { stepsPerMl: 0, mlPerS: 1.5, history: [] });
  assert(bare.includes("Not calibrated yet — scheduled dosing is blocked until calibration is stored."),
    "an uncalibrated stepper still says so");
});

test("the pump card treats a pump as calibrated only in its own unit", async () => {
  for (const [driver, calibration, expected] of [
    ["ha_switch_timed", { mlPerS: 1.5 }, true],
    ["openreef_esphome_brushed", { mlPerS: 1.5 }, true],
    ["openreef_esphome_stepper", { stepsPerMl: 11851 }, true],
    ["ha_switch_timed", { stepsPerMl: 11851 }, false],
    ["openreef_esphome_brushed", { stepsPerMl: 11851 }, false],
    ["openreef_esphome_stepper", { mlPerS: 1.5 }, false],
  ]) {
    const panel = await makePanel({ dosing: { enabled: true, channels: { pump: channel(driver, calibration) } } });
    const html = panel._doserChannelCard("pump", null, { bound: 1, total: 1 });
    assert(html.includes("Not calibrated") === !expected, `${driver} ${JSON.stringify(calibration)}`);
  }
});

async function saveCalibration(driverType, typed) {
  const panel = await makePanel({ dosing: { enabled: true, channels: { pump: channel(driverType, {}) } } });
  const said = {};
  panel.shadowRoot = { querySelector: () => ({ value: typed }) };
  panel._render = () => {};
  panel._doserCall = async (msg, okMessage) => { said.sent = msg; said.ok = okMessage; };
  await panel._doserCalibrateSave("pump");
  return { ...said, refused: panel._doserMessage };
}

test("saving a flow calibration reports ml/s, never steps", async () => {
  for (const driver of ["openreef_esphome_brushed", "ha_switch_timed"]) {
    const { sent, ok } = await saveCalibration(driver, "45");
    assert(sent.measured_ml === 45, "the measured volume is sent");
    assert(ok === "Calibration stored (1.50 ml/s) — verify with a small dose.", `${driver}: ${ok}`);
    const { refused } = await saveCalibration(driver, "");
    assert(refused === "Run the 30 s burst, measure the output, then enter the ml.", `${driver}: ${refused}`);
  }
});

test("saving a stepper calibration still reports steps per ml", async () => {
  const { ok } = await saveCalibration("openreef_esphome_stepper", "27");
  assert(ok === "Calibration stored (11852 steps/ml) — verify with a small dose.", ok);
  const { refused } = await saveCalibration("openreef_esphome_stepper", "");
  assert(refused === "Run the 100-revolution calibration, measure the output, then enter the ml.", refused);
});

// The verdict comes with the pump summary. Until it has arrived the card has
// nothing to base "honest" on, and must not say it.
test("the pump card gives no verdict before the summary has arrived", async () => {
  const panel = await makePanel({ dosing: { enabled: true, channels: { pump: channel("ha_switch_timed", FLOW_CAL) } } });
  const waiting = panel._doserChannelCard("pump", null, { bound: 1 });
  assert(!waiting.includes("look honest"), "it called the pump honest with no verdict");
  assert(waiting.includes("Checking calibration and delivery"), waiting);
  const trusted = panel._doserChannelCard("pump", { integrity: { status: "ok", reasons: [] }, calibration: FLOW_CAL }, { bound: 1 });
  assert(trusted.includes("Calibration and delivery look honest"), "a pump with a clean verdict still says so");
  const old = panel._doserChannelCard("pump", { integrity: { status: "attention", reasons: ["Calibration is 90 days old — recalibrate."] }, calibration: FLOW_CAL }, { bound: 1 });
  assert(old.includes("Calibration is 90 days old") && !old.includes("look honest"), "and a warning still shows");
});

// Home Assistant refuses a command with a plain {code, message} object, not an
// Error. The pump's notice has to carry the reason either way.
for (const [shape, refusal] of [
  ["home_assistants_plain_object", { code: "busy", message: "The pump is already running" }],
  ["an_error", new Error("The pump is already running")],
]) {
  test(`a refused pump press says why when it is refused with ${shape}`, async () => {
    const panel = await makePanel({ dosing: { enabled: true, channels: { pump: channel("ha_switch_timed", {}) } } });
    panel._hass = {};
    panel._configDirty = false;
    panel._render = () => {};
    panel._doserLoadSummary = async () => {};
    panel._callWS = async () => { throw refusal; };
    await panel._doserCall({ type: "openreef/dosing_prime", channel_id: "pump", seconds: 5 }, "One bounded prime requested.");
    assert(panel._doserMessage === "Failed: The pump is already running", panel._doserMessage);
  });
}

await runTests();
