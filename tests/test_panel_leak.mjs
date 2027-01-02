/**
 * "When there's a leak" on the page: the card while a leak holds things off, the
 * setting, and the answer "Try it" gives. What switches is the backend's and is
 * held in tests/test_leak_response.py.
 *
 * Run standalone:  node tests/test_panel_leak.mjs
 */

import fs from "node:fs";
import path from "node:path";
import { PANEL_PATH, assert, assertEqual, makePanel, runTests, test } from "./_panel_harness.mjs";

const SINCE = "2026-10-01T02:14:00+00:00";

const HOLD = {
  since: SINCE,
  wet: [{ id: "water", label: "Water change leak sensor", entityId: "binary_sensor.floor", at: SINCE }],
  items: {
    "switch.return": { id: "rp", label: "Return pump", wasOn: true, offAt: SINCE, byHand: false },
    "switch.heat": { id: "heat", label: "Heater", wasOn: true, offAt: SINCE, byHand: false },
  },
  mixing: false, dosing: false, waterChange: false,
};

const STATES = {
  "binary_sensor.floor": "on", "switch.return": "off", "switch.heat": "off", "switch.ato": "on", "switch.lamp": "on",
};

const EQUIPMENT = {
  rp: { label: "Return pump", type: "return_pump", armed: true, switch_entity_id: "switch.return" },
  heat: { label: "Heater", type: "heater", armed: true, switch_entity_id: "switch.heat" },
  ato: { label: "Top-up", type: "ato", armed: true, switch_entity_id: "switch.ato" },
  lamp: { label: "Lamp", type: "lighting", armed: false, switch_entity_id: "switch.lamp" },
};

async function tank(leakResponse = {}, states = {}, config = {}) {
  const panel = await makePanel({
    equipment: structuredClone(EQUIPMENT), sensors: {}, interlocks: {}, alerts: {}, activity: [],
    automaticWaterChange: { safety: { leakEntity: "binary_sensor.floor" } },
    leakResponse: structuredClone(leakResponse), ...config,
  });
  panel._hass = { states: Object.fromEntries(Object.entries({ ...STATES, ...states })
    .filter(([, state]) => state !== null).map(([id, state]) => [id, { state }])) };
  panel._settingsSections = { leakResponse: true };
  panel._healthSections = {};
  panel._renders = 0;
  panel._render = () => { panel._renders += 1; };
  return panel;
}

const text = (html) => html.replace(/<[^>]+>/g, " ").replaceAll("&#039;", "'").replace(/\s+/g, " ").replace(/ ([.,:])/g, "$1").trim();

// --- the card ------------------------------------------------------------------

test("an owner with no leak, or with none of this saved, sees no card and asks nothing", async () => {
  for (const settings of [undefined, { enabled: false }, { enabled: false, equipment: {}, hold: null }]) {
    const panel = await tank(settings);
    if (settings === undefined) delete panel._config.leakResponse;
    let asked = 0;
    panel._callWS = async () => { asked += 1; return {}; };
    panel._watchLeak();
    assertEqual(panel._leakCard(), "");
    assertEqual(asked, 0);
  }
});

test("the card says what was wet, since when, what is off, and has one button", async () => {
  const panel = await tank({ enabled: true, hold: HOLD });
  const html = panel._leakCard();
  const words = text(html);
  assert(words.startsWith("Leak: Water change leak sensor"), words);
  assert(words.includes(`Wet since ${panel._formatActivityTime(SINCE)}. Still wet.`), words);
  assert(words.includes("Off: Return pump and Heater."), words);
  assertEqual((html.match(/<button/g) || []).length, 1);
});

test("it never calls a plug off that isn't", async () => {
  const panel = await tank({ enabled: true, hold: HOLD }, { "switch.heat": "on", "switch.return": "unavailable" });
  const words = text(panel._leakCard());
  assert(words.includes("Still on: Heater. Switch it off at the plug."), words);
  assert(words.includes("Not answering: Return pump. Check it yourself."), words);
  assert(!/ Off:/.test(words), words);
  const gone = text((await tank({ hold: HOLD }, { "switch.heat": null })) ._leakCard());
  assert(gone.includes("Not answering: Heater"), gone);
});

test("something switched on by hand is not called still on, and dosing is only stopped once it is", async () => {
  const hold = structuredClone(HOLD);
  hold.items["switch.heat"].byHand = true;
  hold.dosing = true;
  const panel = await tank({ hold }, { "switch.heat": "on" });
  panel._leakFor = panel._config;
  panel._leak = { hold: { ...hold, items: Object.entries(hold.items).map(([entityId, item]) => ({ ...item, entityId, comesBack: "" })), dosingRunning: ["Alk pump"] } };
  const words = text(panel._leakCard());
  assert(words.includes("On by hand: Heater. OpenReef leaves it on."), words);
  assert(!words.includes("Still on"), words);
  assert(words.includes("Dosing may still be running: Alk pump."), words);
  assert(!words.includes("Stopped: dosing"), words);
  panel._leak.hold.dosingRunning = [];
  assert(text(panel._leakCard()).includes("Stopped: dosing."));
});

test("it says what comes back by itself, what is the owner's, and why it can't be cleared", async () => {
  const panel = await tank({ hold: HOLD });
  panel._leakFor = panel._config;
  panel._leak = { hold: { ...HOLD, cannotClear: "Water change leak sensor still reads wet.", items: [
    { ...HOLD.items["switch.return"], entityId: "switch.return", comesBack: "", yours: true },
    { id: "mixing:rodiBooster", label: "RODI booster", entityId: "switch.ato", wasOn: true, offAt: SINCE, byHand: false, comesBack: "", yours: false },
    { ...HOLD.items["switch.heat"], entityId: "switch.heat", comesBack: "when Feed mode ends", yours: false },
  ], mixing: true, resumes: ["Dosing follows its own schedule again."] } };
  const html = panel._leakCard();
  const words = text(html);
  assert(words.includes("Clearing switches nothing on."), words);
  assert(words.includes("Heater comes back on when Feed mode ends."), words);
  assert(words.includes("For you to switch on: Return pump."), words);
  assert(words.includes("Dosing follows its own schedule again."), words);
  assert(words.includes("Still on: RODI booster.") && !words.includes("Stopped: mixing"), words);
  assert(words.includes("You can't clear it yet. Water change leak sensor still reads wet."), words);
  assert(/data-action="leak-clear" disabled/.test(html), html);
  panel._leak.hold.cannotClear = "";
  assert(!/data-action="leak-clear" disabled/.test(panel._leakCard()));
});

test("names from the tank are escaped", async () => {
  const hold = structuredClone(HOLD);
  hold.wet[0].label = "<img src=x>";
  hold.items["switch.heat"].label = "<b>Heater</b>";
  const html = (await tank({ hold }))._leakCard();
  assert(!html.includes("<img") && !html.includes("<b>"), html);
});

test("it turns up at once on a page that isn't being redrawn", async () => {
  const panel = await tank({ enabled: true, hold: null });
  const box = { innerHTML: "" };
  panel.shadowRoot = { querySelector: (query) => query === "[data-leak-card]" ? box : null };
  panel._configDirty = true;
  panel._activeTab = "settings";
  panel._entryId = "one";
  panel._queueExternalConfigRefresh = () => {};
  panel._leakCardHtml = "";
  panel._callWS = async ({ type }) => {
    assertEqual(type, "openreef/leak_status");
    return { hold: { ...HOLD, items: [] } };
  };
  panel._handleConfigUpdatedEvent({ event: { data: { entry_id: "one" } } });
  await new Promise((done) => setTimeout(done, 0));
  assert(box.innerHTML.includes("Water change leak sensor"), box.innerHTML);
  assertEqual(panel._renders, 0, "unsaved settings are not redrawn");
});

test("it asks again when a sensor or a plug changes, and not otherwise", async () => {
  const panel = await tank({ enabled: true, equipment: { ato: "Top-up" }, hold: null });
  let asked = 0;
  panel._callWS = async () => { asked += 1; return { hold: null }; };
  const look = async () => { panel._watchLeak(); await new Promise((done) => setTimeout(done, 0)); return asked; };
  assertEqual(await look(), 1);
  assertEqual(await look(), 1);
  panel._hass.states["switch.ato"] = { state: "off" };
  assertEqual(await look(), 2, "a screen that slept through the leak sees its plug gone off");
  panel._hass.states["binary_sensor.floor"] = { state: "off" };
  assertEqual(await look(), 3);
});

test("settings read after the last answer bring their own leak", async () => {
  const panel = await tank({ enabled: true, hold: null });
  panel._callWS = async () => ({ hold: null });
  await panel._loadLeak();
  assertEqual(panel._leakCard(), "");
  panel._config = { ...panel._config, leakResponse: { enabled: true, hold: structuredClone(HOLD) } };
  assert(text(panel._leakCard()).includes("Off: Return pump and Heater."));
});

test("the saved record is shown when OpenReef can't be asked", async () => {
  const panel = await tank({ enabled: true, hold: HOLD });
  panel._callWS = async () => { throw new Error("offline"); };
  await panel._loadLeak();
  assert(text(panel._leakCard()).includes("Off: Return pump and Heater."));
});

test("clearing keeps unsaved settings, and a refusal says why", async () => {
  const panel = await tank({ enabled: true, hold: HOLD });
  panel._configDirty = true;
  panel._config.leakResponse.waitSeconds = 42;
  panel._callWS = async () => { throw { message: "Water change leak sensor still reads wet." }; };
  await panel._clearLeak();
  assert(text(panel._leakCard()).includes("Not cleared. Water change leak sensor still reads wet."));
  panel._callWS = async ({ type }) => {
    assertEqual(type, "openreef/leak_clear");
    return { config: { activity: [{ message: "The leak is cleared. Switch Heater on yourself." }] }, leak: { hold: null } };
  };
  await panel._clearLeak();
  assertEqual(panel._leakCard(), "");
  assertEqual(panel._message, "The leak is cleared. Switch Heater on yourself.");
  assertEqual(panel._config.leakResponse.waitSeconds, 42);
  assertEqual(panel._config.leakResponse.hold, null);
});

test("Mission Control, the wall, a mode and a manual switch all say there is a leak", async () => {
  const panel = await tank({ enabled: true, hold: HOLD });
  const rows = panel._missionIssues([], [], [], [], []);
  assert(rows.some((row) => row.severity === "critical" && row.detail === "Return pump and Heater"), JSON.stringify(rows));
  assertEqual(panel._pulseAlertState().status, "critical");
  panel._controlConfirm = "heat";
  assert(panel._controlConfirmModal().includes("A leak is holding this off"));
  panel._controlConfirm = "ato";
  assert(!panel._controlConfirmModal().includes("A leak is holding this off"));

  const source = fs.readFileSync(path.join(path.dirname(PANEL_PATH), "..", "const.py"), "utf8");
  const reason = source.match(/LEAK_HOLD_CHOSEN\s*=\s*"([^"]+)"/)?.[1];
  panel._callWS = async ({ type }) => type === "openreef/apply_mode"
    ? { applied: [], skipped_locked: [{ equipment_id: "heat", reason }], skipped_missing: [] } : {};
  await panel._applyMode("running");
  assert(panel._message.endsWith("1 stays off because of a leak"), panel._message);
});

// --- the setting -----------------------------------------------------------------

test("it is off, with nothing ticked, until an owner chooses", async () => {
  const panel = await tank();
  delete panel._config.leakResponse;
  const html = panel._leakSettings();
  assert(!/ checked/.test(html), html);
  assert(html.includes('data-id="rp"') && html.includes('data-id="heat"') && html.includes('data-id="ato"'));
  assert(!html.includes('data-id="lamp"'), "only armed equipment is offered");
  assert(!html.includes("stopMixing") && !html.includes("stopDosing"), "not offered without a station or a dosing pump");
});

test("a ticked thing that can't be switched any more stays listed, with the reason", async () => {
  const panel = await tank({ enabled: true, equipment: { lamp: "Lamp", old: "Old pump" } });
  const words = text(panel._leakSettings());
  assert(words.includes("Lamp Not armed, so a leak can't switch it off."), words);
  assert(words.includes("Old pump No longer in OpenReef, so a leak can't switch it off."), words);
});

test("ticking, unticking and the wait land in the config, within their limits", async () => {
  const panel = await tank();
  delete panel._config.leakResponse;
  panel._setLeakField("equipment", true, "heat");
  panel._setLeakField("enabled", true);
  panel._setLeakField("waitSeconds", 9999);
  assertEqual(JSON.stringify(panel._config.leakResponse), JSON.stringify({
    enabled: true, waitSeconds: 300, equipment: { heat: "Heater" }, stopMixing: false, stopDosing: false, hold: null }));
  panel._setLeakField("equipment", false, "heat");
  assertEqual(Object.keys(panel._config.leakResponse.equipment).length, 0);
});

test("a sensor that isn't answering is said to be no use, and so is having none", async () => {
  const silent = text((await tank({}, { "binary_sensor.floor": "unavailable" }))._leakSettings());
  assert(silent.includes("Water change leak sensor: not answering. OpenReef can't rely on it"), silent);
  const none = text((await tank({}, {}, { automaticWaterChange: {} }))._leakSettings());
  assert(none.includes("You have no leak sensor in OpenReef, so nothing can set this off."), none);
});

test("both sensors are listed, and one bound twice only once", async () => {
  const own = { leak: { label: "Cabinet", enabled: true, entity_id: "binary_sensor.cabinet" } };
  const panel = await tank({}, { "binary_sensor.cabinet": "off" }, { sensors: own });
  assertEqual(panel._leakSensors().map((row) => `${row.label}=${row.reading}`).join(), "Water change leak sensor=wet,Cabinet=dry");
  own.leak.entity_id = "binary_sensor.floor";
  assertEqual(panel._leakSensors().length, 1);
});

test("the page reads a sensor as the backend does", async () => {
  const source = fs.readFileSync(path.join(path.dirname(PANEL_PATH), "..", "health.py"), "utf8");
  const words = (name) => [...source.match(new RegExp(`${name} = frozenset\\(\\(([^)]*)\\)`))[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
  const panel = await tank();
  const reads = (state) => { panel._hass.states.probe = { state }; return panel._leakReading("probe"); };
  for (const word of [...words("BINARY_ACTIVE"), "open", "Wet"]) assertEqual(reads(word), "wet", word);
  for (const word of [...words("BINARY_CLEAR"), "closed"]) assertEqual(reads(word), "dry", word);
  for (const word of ["unavailable", "unknown", ""]) assertEqual(reads(word), "silent", word);
  assertEqual(reads("calibrating"), "unclear");
});

// --- "Try it" ----------------------------------------------------------------------

test("it says what would switch off, and what wouldn't and why", async () => {
  const panel = await tank({ enabled: true, stopDosing: true, stopMixing: true });
  const row = (label, would) => ({ id: label, label, would });
  const words = text(panel._leakTryAnswer({
    sensors: [{ label: "Floor", reading: "dry" }], mixing: "none", dosing: "ready", waterChange: true, hold: null,
    rows: [row("Return pump", "switch_off"), row("Heater", "switch_off"), row("Skimmer", "already_off"), row("Fan", "unavailable"),
      row("Lamp", "not_armed"), row("Old pump", "gone")],
  }));
  for (const line of ["Would switch off: Return pump and Heater.", "Off already, and would be kept off: Skimmer.",
    "Might stay on: Fan. No answer from the plug.", "Would not switch off: Lamp. Not armed.",
    "Would not switch off: Old pump. No longer in OpenReef.", "Would not stop: the mixing station.", "Would stop: all dosing.",
    "Would stop: the water change that is running.", "Nothing was switched."]) assert(words.includes(line), `${line}\n${words}`);
});

test("turned off, with nothing ticked or with a silent sensor, it says so", async () => {
  const answer = (over = {}) => ({ sensors: [{ label: "Floor", reading: "dry" }], rows: [], mixing: "none", dosing: "none", waterChange: false, hold: null, ...over });
  const off = text((await tank({ enabled: false }))._leakTryAnswer(answer()));
  assert(off.includes("a leak would switch nothing off") && off.includes("Nothing is ticked."), off);
  const silent = text((await tank({ enabled: true }))._leakTryAnswer(answer({ sensors: [{ label: "Floor", reading: "silent" }] })));
  assert(silent.includes("Floor can't be relied on right now."), silent);
});

test("it only asks, and answers for what is saved", async () => {
  const panel = await tank({ enabled: true });
  const sent = [];
  panel._callWS = async (message) => { sent.push(message.type); return { sensors: [], rows: [], mixing: "none", dosing: "none", waterChange: false, hold: null }; };
  await panel._tryLeak();
  assertEqual(sent.join(), "openreef/leak_status");
  assert(panel._leakSettings().includes("If there were a leak now"));
  panel._configDirty = true;
  const html = panel._leakSettings();
  assert(!html.includes("If there were a leak now") && /data-action="leak-try" disabled/.test(html), html);
});

await runTests();
