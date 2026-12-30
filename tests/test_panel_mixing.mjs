/**
 * Mixing Station presentation: how the panel paints the station's state.
 *
 * The batch clocks and dose maths are Python and covered by test_mixing.py.
 * This suite pins the screen's promises: every backend status has an explicit
 * label and a renderable diagram, the diagram draws the layout it was told
 * (dual shows the RODI store, single doesn't), the animations follow the
 * stage, and nothing ever leaks a placeholder. Statuses are read out of
 * const.py's own tuple so backend and panel cannot drift.
 *
 * Renderers schedule a summary refetch when their cache is stale, so
 * `_mixingSummaryLoading` is pinned true — no test may reach for the network.
 *
 * Run standalone:  node tests/test_panel_mixing.mjs
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { assert, makePanel, runTests, test } from "./_panel_harness.mjs";

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

/** The statuses the backend is allowed to hand the panel, read from its own tuple. */
function backendStatuses() {
  const source = fs.readFileSync(path.join(ROOT, "custom_components", "openreef", "const.py"), "utf8");
  const block = source.match(/MIXING_STATUSES\s*=\s*\(([\s\S]*?)\)/);
  const found = block ? [...block[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]) : [];
  assert(found.length >= 6 && found.includes("idle") && found.includes("salting"),
    `could not read MIXING_STATUSES from const.py: got ${JSON.stringify(found)}`);
  return found;
}

function mixConfig(over = {}) {
  return {
    enabled: true,
    layout: "dual",
    vessels: {
      rodi: { volumeLitres: 50, estimatedLitres: 40, levelSensorEntity: "" },
      mix: { volumeLitres: 50, estimatedLitres: 0, contents: "empty", levelSensorEntity: "" },
    },
    switches: {
      rodiBooster: { switchEntity: "" }, mixPumpA: { switchEntity: "" },
      mixPumpB: { switchEntity: "" }, heater: { switchEntity: "" },
    },
    rodi: { rateLph: 0, fillCapMin: 240 },
    salt: { brand: "nyos_pure", targetPpt: 35, mixHours: 0, customGPerL: 0 },
    heat: { enabled: true, targetC: 25, tempSensorEntity: "" },
    storage: { circulateEveryH: 6, circulateForMin: 10, retestAfterDays: 7 },
    batch: { state: "idle", type: "salt", litres: 0, usedLitres: 0 },
    ...over,
  };
}

function summaryBlob(over = {}) {
  return {
    enabled: true,
    layout: "dual",
    batch: {
      status: "idle", contents: "empty", litres: 0, remainingLitres: 0,
      stages: ["heating", "salting", "ready", "storing"],
      mix: { percent: null, hoursLeft: null, testUnlocked: false },
      ageDays: null, retestDue: false, loggedPpt: 0,
      ...over.batch,
    },
    levels: over.levels || {
      rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
      mix: { litres: 0, volumeLitres: 50, percent: 0, contents: "empty", estimated: true },
    },
    dose: over.dose || { available: true, grams: 1950, gPerL: 39.0 },
    mixHours: 2.0,
    brand: { id: "nyos_pure", label: "NYOS Pure", useWithinH: 0 },
    brands: [{ id: "nyos_pure", label: "NYOS Pure" }, { id: "custom", label: "Custom / other" }],
    targetPpt: 35,
    salinityUnit: over.salinityUnit || "ppt",
    targetSg: 1.0264,
    rodi: over.rodi || {
      rateLph: 0, calibratedAt: "", litresProcessed: 0,
      filters: [], filterDue: false, draw: null, calibration: null,
    },
  };
}

async function mixingPanel(config = {}, summary = summaryBlob()) {
  const panel = await makePanel({ mixingStation: mixConfig(config) });
  panel._mixingSummaryLoading = true;  // never let a renderer schedule a fetch
  panel._mixingSummary = summary;
  panel._mixingSummaryAt = Date.now();
  panel._hass = { states: {} };
  // The calibration explainer sits in a closed "How this works" block (0.7.176); open it so the hint assertions still read it.
  panel._healthSections = { "how-mixing-rate": true };
  return panel;
}

function noPlaceholders(html, where) {
  assert(!/undefined|NaN|Infinity|\[object/.test(html), `${where} leaked a placeholder value`);
}

test("every backend status has an explicit label — no silent fallthrough to Idle", async () => {
  const panel = await mixingPanel();
  for (const status of backendStatuses()) {
    const label = panel._mixingStatusLabel(status);
    assert(typeof label === "string" && label.length,
      `status ${status} produced no label`);
    if (status !== "idle") {
      assert(label !== "Idle", `status ${status} fell through to the Idle fallback`);
    }
  }
});

test("every backend status renders a diagram without placeholders", async () => {
  const panel = await mixingPanel();
  for (const status of backendStatuses()) {
    for (const layout of ["dual", "single"]) {
      const svg = panel._mixingDiagramSvg(
        mixConfig({ layout }), { status, type: "salt" }, summaryBlob().levels);
      assert(svg.includes("<svg"), `status ${status}/${layout} rendered no svg`);
      noPlaceholders(svg, `diagram ${status}/${layout}`);
    }
  }
});

test("dual layout draws the RODI store and the transfer valve; single does not", async () => {
  const panel = await mixingPanel();
  const dual = panel._mixingDiagramSvg(mixConfig(), { status: "idle" }, summaryBlob().levels);
  assert(dual.includes("RODI store"), "dual layout lost its RODI store");
  assert(dual.includes("manual ball valve"), "dual layout lost the transfer valve");
  const single = panel._mixingDiagramSvg(
    mixConfig({ layout: "single" }), { status: "idle" },
    { mix: { litres: 0, volumeLitres: 50, percent: 0, estimated: true } });
  assert(!single.includes("RODI store"), "single layout drew a phantom RODI store");
  assert(!single.includes("manual ball valve"), "single layout drew a phantom transfer valve");
});

test("animations follow the stage: fill flows, salting spins and snows", async () => {
  const panel = await mixingPanel();
  const levels = summaryBlob().levels;
  const filling = panel._mixingDiagramSvg(mixConfig(), { status: "filling" }, levels);
  assert(filling.includes("mix-flow"), "filling did not animate the feed line");
  const salting = panel._mixingDiagramSvg(mixConfig(), { status: "salting" }, levels);
  assert(salting.includes("mix-spin"), "salting did not spin the impellers");
  assert(salting.includes("mix-snow"), "salting lost its salt snow");
  const idle = panel._mixingDiagramSvg(mixConfig(), { status: "idle" }, levels);
  assert(!idle.includes('class="mix-flow"'), "idle animated a flow it should not");
});

test("heating glows only when a heater is configured and heating", async () => {
  const panel = await mixingPanel();
  const levels = summaryBlob().levels;
  const heating = panel._mixingDiagramSvg(mixConfig(), { status: "heating" }, levels);
  assert(heating.includes("mix-glow"), "heating did not glow the heater");
  const noHeater = panel._mixingDiagramSvg(
    mixConfig({ heat: { enabled: false } }), { status: "salting" }, levels);
  assert(!noHeater.includes("Heater"), "heat-disabled setup still drew a heater");
});

test("levels drive the fill rectangles; retest and ready badge honestly", async () => {
  const panel = await mixingPanel();
  const svg = panel._mixingDiagramSvg(mixConfig(),
    { status: "storing", type: "salt", retestDue: true },
    summaryBlob().levels);
  assert(svg.includes('height="96"'), "80% RODI level did not draw a 96-tall fill");
  assert(svg.includes("RETEST"), "an aged batch lost its RETEST badge");
  const ready = panel._mixingDiagramSvg(mixConfig(),
    { status: "ready", type: "salt", loggedPpt: 35.1 }, summaryBlob().levels);
  assert(ready.includes("35.1 ppt"), "a tested batch did not show its logged ppt");
});

test("the tab renders idle state with the dose guide and no placeholders", async () => {
  const panel = await mixingPanel();
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("Saltwater Mixing Station"), "tab lost its title");
  assert(html.includes("1,950") || html.includes("1950"), "dose guide lost its grams");
  assert(html.includes("Salt &amp; mix") || html.includes("Salt & mix"),
    "progress rail lost the mix stage");
  assert(html.includes("nothing here forces the next step"),
    "an empty idle vessel lost its each-process-on-its-own line");
  noPlaceholders(html, "mixing tab");
});

test("the independent processes surface as their own controls", async () => {
  // Empty vessel, dual: the transfer row is there, Start mixing is not yet.
  const empty = await mixingPanel();
  empty._activeTab = "mixing";
  let html = empty._mixingTab();
  assert(html.includes('data-action="mixing-transfer"'), "idle lost its transfer row");
  assert(!html.includes('data-action="mixing-start"'),
    "an empty vessel offered Start mixing with nothing to mix");
  // RODI water on hand: Start mixing appears with the litres named.
  const rodiWater = await mixingPanel(
    { vessels: { rodi: { volumeLitres: 50, estimatedLitres: 10, levelSensorEntity: "" },
                 mix: { volumeLitres: 50, estimatedLitres: 40, contents: "rodi", levelSensorEntity: "" } } },
    summaryBlob({ batch: { contents: "rodi", remainingLitres: 40 },
                  levels: { rodi: { litres: 10, volumeLitres: 50, percent: 20, estimated: true },
                            mix: { litres: 40, volumeLitres: 50, percent: 80, contents: "rodi", estimated: true } } }));
  rodiWater._activeTab = "mixing";
  html = rodiWater._mixingTab();
  assert(html.includes('data-action="mixing-start"'), "RODI water on hand lost Start mixing");
  assert(html.includes("Start mixing 40"), "Start mixing lost the vessel's litres");
  assert(html.includes("RODI water on hand"), "the card head lost the water-on-hand line");
  // Single layout: no transfer row — the vessel fills from the RODI unit.
  const single = await mixingPanel({ layout: "single" },
    summaryBlob({ levels: { mix: { litres: 0, volumeLitres: 50, percent: 0, contents: "empty", estimated: true } } }));
  single._activeTab = "mixing";
  assert(!single._mixingTab().includes('data-action="mixing-transfer"'),
    "single layout offered a transfer with no store");
});

test("salting offers the dilution transfer; a stored batch does not", async () => {
  const salting = await mixingPanel({ batch: { state: "salting", litres: 40 } },
    summaryBlob({ batch: { status: "salting", contents: "salt", litres: 40, remainingLitres: 40,
                           mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } } }));
  salting._activeTab = "mixing";
  const html = salting._mixingTab();
  assert(html.includes("dilute"), "salting lost its dilution hint");
  assert(html.includes('data-action="mixing-transfer"'), "salting lost the dilution transfer row");
  const stored = await mixingPanel({ batch: { state: "storing", litres: 40 } },
    summaryBlob({ batch: { status: "storing", contents: "salt", litres: 40, remainingLitres: 40 } }));
  stored._activeTab = "mixing";
  assert(!stored._mixingTab().includes('data-action="mixing-transfer"'),
    "a stored batch offered a transfer over standing saltwater");
});

test("salting tab shows the countdown; unlocked window asks for the test", async () => {
  const saltingSummary = summaryBlob({
    batch: { status: "salting", litres: 50, remainingLitres: 50,
             mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } },
  });
  const panel = await mixingPanel({ batch: { state: "salting", type: "salt", litres: 50 } }, saltingSummary);
  panel._activeTab = "mixing";
  let html = panel._mixingTab();
  assert(/1(\.0)? h left/.test(html), "salting tab lost its countdown");
  const done = summaryBlob({
    batch: { status: "salting", litres: 50, remainingLitres: 50,
             mix: { percent: 100, hoursLeft: 0, testUnlocked: true } },
  });
  panel._mixingSummary = done;
  html = panel._mixingTab();
  assert(html.includes("salinity"), "an unlocked window did not ask for the test");
});

test("nav gates on the master switch; the Water hub card renders", async () => {
  const on = await mixingPanel();
  const water = on._navGroups().find((g) => g.id === "water");
  assert(water.pages.some(([id]) => id === "mixing"), "enabled station missing from Water group");
  const off = await makePanel({ mixingStation: mixConfig({ enabled: false }) });
  const waterOff = off._navGroups().find((g) => g.id === "water");
  assert(!waterOff.pages.some(([id]) => id === "mixing"), "disabled station still in Water group");
  const hub = on._hubTab("water");
  assert(hub.includes("Mixing Station"), "Water hub lost the mixing card");
  noPlaceholders(hub, "water hub");
});

test("settings body offers the four plugs and keeps the stored brand before the summary lands", async () => {
  const panel = await mixingPanel();
  const body = panel._mixingSettingsBody(mixConfig());
  for (const role of ["rodiBooster", "mixPumpA", "mixPumpB", "heater"]) {
    assert(body.includes(`data-id="${role}"`), `settings lost the ${role} picker`);
  }
  assert(body.includes("nyos_pure"), "settings lost the stored brand");
  noPlaceholders(body, "mixing settings");
  // Before any summary: the stored brand must still render as an option.
  const cold = await makePanel({ mixingStation: mixConfig() });
  cold._mixingSummaryLoading = true;
  cold._hass = { states: {} };
  const coldBody = cold._mixingSettingsBody(mixConfig());
  assert(coldBody.includes('value="nyos_pure"'), "cold settings dropped the stored brand");
});

test("each run stage offers exactly its one next action", async () => {
  const expectations = [
    ["heating", "mixing-advance", null],
    ["salting", "mixing-log", "data-mixing-ppt"],
  ];
  for (const [status, action, input] of expectations) {
    const panel = await mixingPanel({ batch: { state: status, litres: 40 } },
      summaryBlob({ batch: { status, contents: "salt", litres: 40, remainingLitres: 40 } }));
    panel._activeTab = "mixing";
    const html = panel._mixingTab();
    assert(html.includes(`data-action="${action}"`), `${status} lost its ${action} button`);
    if (input) assert(html.includes(input), `${status} lost its ${input} input`);
    assert(html.includes('data-action="mixing-abort"'), `${status} lost its stop/discard`);
    noPlaceholders(html, `controls ${status}`);
  }
});

test("stopping heat keeps its own label; discard names the loss; idle empty offers neither", async () => {
  const heating = await mixingPanel({ batch: { state: "heating", litres: 40 } },
    summaryBlob({ batch: { status: "heating", contents: "rodi", litres: 40, remainingLitres: 40 } }));
  heating._activeTab = "mixing";
  assert(heating._mixingTab().includes("Stop heating"),
    "heating's stop must say heating — the water survives it");
  const ready = await mixingPanel({ batch: { state: "ready", litres: 40 } },
    summaryBlob({ batch: { status: "ready", contents: "salt", litres: 40, remainingLitres: 40, loggedPpt: 35.1 } }));
  ready._activeTab = "mixing";
  assert(ready._mixingTab().includes("Discard batch"), "ready batch lost its Discard");
  const idle = await mixingPanel();
  idle._activeTab = "mixing";
  assert(!idle._mixingTab().includes("mixing-abort"), "an empty idle vessel offered a discard");
});

test("the correction message renders where the keeper can read it", async () => {
  const panel = await mixingPanel({ batch: { state: "salting", type: "salt", litres: 40 } },
    summaryBlob({ batch: { status: "salting", litres: 40, remainingLitres: 40 } }));
  panel._activeTab = "mixing";
  panel._mixingMessage = "Low — add about 89 g of salt, let it dissolve, retest.";
  const html = panel._mixingTab();
  assert(html.includes("89 g of salt"), "the correction message did not render");
});

test("simulate mode announces itself on the batch card and in settings", async () => {
  const panel = await mixingPanel({ simulate: true });
  panel._activeTab = "mixing";
  assert(panel._mixingTab().includes("Simulate is on"), "sim mode was silent on the tab");
  const body = panel._mixingSettingsBody(mixConfig({ simulate: true }));
  assert(/data-field="simulate"[^>]*checked/.test(body), "settings lost the armed sim toggle");
});

test("a stored batch offers usage, retest and the reminder seed", async () => {
  const panel = await mixingPanel({ batch: { state: "storing", litres: 40 } },
    summaryBlob({ batch: { status: "storing", contents: "salt", litres: 40, remainingLitres: 25 } }));
  panel._activeTab = "mixing";
  let html = panel._mixingTab();
  assert(html.includes("data-mixing-used"), "storing lost its usage input");
  assert(html.includes('data-action="mixing-mark-used"'), "storing lost Log usage");
  assert(html.includes('data-action="mixing-log"'), "storing lost Log retest");
  assert(html.includes('data-action="mixing-add-retest-reminder"'),
    "no reminder task yet — the seed button should offer itself");
  panel._config.maintenance = { tasks: { mixing_retest: { label: "Retest" } } };
  html = panel._mixingTab();
  assert(!html.includes('data-action="mixing-add-retest-reminder"'),
    "task exists — the seed button must stand down");
});

test("the storing card tells the circulation rhythm honestly", async () => {
  const still = await mixingPanel({ batch: { state: "storing", type: "salt", litres: 40 } },
    summaryBlob({ batch: { status: "storing", type: "salt", litres: 40, remainingLitres: 40, circulating: false } }));
  still._activeTab = "mixing";
  assert(/stir 10 min every 6 h/.test(still._mixingTab()), "quiet storage lost its cadence line");
  const stirring = await mixingPanel({ batch: { state: "storing", type: "salt", litres: 40 } },
    summaryBlob({ batch: { status: "storing", type: "salt", litres: 40, remainingLitres: 40, circulating: true } }));
  stirring._activeTab = "mixing";
  assert(stirring._mixingTab().includes("Stirring now"), "a live burst went unannounced");
});

test("below the lowest level the card says why, and offers nothing that starts a pump", async () => {
  const vessels = (litres) => ({
    rodi: { volumeLitres: 50, estimatedLitres: 40 },
    mix: { volumeLitres: 50, estimatedLitres: litres, contents: "salt", lowestLitres: 8 },
  });
  const levels = (litres, contents) => ({
    rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
    mix: { litres, volumeLitres: 50, percent: litres * 2, contents, estimated: true },
  });
  const starts = ["mixing-start", "mixing-stir-now"];
  for (const [status, contents] of [["idle", "rodi"], ["heating", "rodi"], ["salting", "salt"], ["ready", "salt"], ["storing", "salt"]]) {
    for (const litres of [5, 20]) {
      const isLow = litres < 8;
      const sum = summaryBlob({ levels: levels(litres, contents),
        batch: { status, contents, litres, remainingLitres: litres, circulating: false, nextCirculateAt: new Date(Date.now() + 3600e3).toISOString() } });
      sum.lowWater = isLow ? { litres, lowestLitres: 8 } : null;
      const panel = await mixingPanel({ batch: { state: status }, vessels: vessels(litres) }, sum);
      panel._activeTab = "mixing";
      const html = panel._mixingTab();
      const where = `${status} at ${litres} L`;
      noPlaceholders(html, where);
      assert(html.includes("data-mixing-low>") === isLow, `${where}: the notice is wrong`);
      assert(html.includes("Below your lowest level of 8 L") === isLow, `${where}: the hero card is wrong`);
      assert(html.includes("data-mixing-lowest"), `${where}: the diagram lost its line`);
      if (isLow) {
        assert(/holds 5 L and your lowest level is 8 L/.test(html), `${where}: the figures are missing`);
        assert(!starts.some((action) => html.includes(`data-action="${action}"`)), `${where}: offers a start`);
        assert(!/data-action="mixing-advance" (?!disabled)/.test(html), `${where}: "At temperature" is live`);
        assert(!["mix-spin", "mix-glow", "mix-snow"].some((moving) => html.includes(`class="${moving}"`)), `${where}: draws something running`);
        assert(!html.includes("Next stir"), `${where}: promises a stir`);
      }
    }
  }
});

test("settings carries the lowest level, and a station without one draws no line", async () => {
  const panel = await mixingPanel({ vessels: { rodi: { volumeLitres: 50 }, mix: { volumeLitres: 50, lowestLitres: 7.5 } } });
  assert(/data-id="mix" data-field="lowestLitres" value="7.5"/.test(panel._mixingSettingsBody(panel._mixingCfg())), "the setting lost its value");
  const without = await mixingPanel();
  without._activeTab = "mixing";
  const html = without._mixingTab();
  assert(!html.includes("data-mixing-lowest") && !html.includes("data-mixing-low"), "an unset level still shows");
  assert(/data-field="lowestLitres" value="0"/.test(without._mixingSettingsBody(without._mixingCfg())), "unset should read 0");
});

test("a circulation burst spins the impellers without salting's snow", async () => {
  const panel = await mixingPanel();
  const svg = panel._mixingDiagramSvg(mixConfig(),
    { status: "storing", type: "salt", circulating: true }, summaryBlob().levels);
  assert(svg.includes('class="mix-spin"'), "the burst did not spin the impellers");
  assert(!svg.includes('class="mix-snow"'), "a storage stir must not snow salt");
});

test("level corrections follow the layout — both vessels own a ledger now", async () => {
  const dual = await mixingPanel({ batch: { state: "storing", litres: 40 } },
    summaryBlob({ batch: { status: "storing", contents: "salt", litres: 40, remainingLitres: 40 } }));
  dual._activeTab = "mixing";
  const html = dual._mixingTab();
  assert(html.includes('data-mixing-level="rodi"'), "dual layout lost the RODI correction");
  assert(html.includes('data-mixing-level="mix"'), "the mix vessel lost its correction");
  const idleSingle = await mixingPanel({ layout: "single" },
    summaryBlob({ levels: { mix: { litres: 0, volumeLitres: 50, percent: 0, contents: "empty", estimated: true } } }));
  idleSingle._activeTab = "mixing";
  const idleHtml = idleSingle._mixingTab();
  assert(!idleHtml.includes('data-mixing-level="rodi"'), "single layout offered a phantom RODI correction");
  assert(idleHtml.includes('data-mixing-level="mix"'),
    "an idle vessel can still hold water — its correction must stay");
});

test("the seed button writes the keeper's retest chore from the storage setting", async () => {
  const panel = await mixingPanel({ storage: { circulateEveryH: 6, circulateForMin: 10, retestAfterDays: 5 } });
  panel._setDirty = () => { panel._dirtied = true; };
  panel._recordActivity = () => {};
  panel._render = () => {};
  panel._mixingSeedRetestReminder();
  const task = panel._config.maintenance.tasks.mixing_retest;
  assert(task && task.enabled === true, "seed did not create the chore");
  assert(task.cadenceDays === 5 && task.criticalAfterDays === 10,
    "cadence did not follow retestAfterDays");
  assert(panel._dirtied, "seeding must mark the config dirty");
});

test("settings carries the AWC guard with the stored mode selected", async () => {
  const panel = await mixingPanel();
  const body = panel._mixingSettingsBody(mixConfig({ integrations: { awcGuard: "block", atoFromRodi: false } }));
  assert(body.includes('data-field="awcGuard"'), "settings lost the AWC guard select");
  assert(/value="block"\s+selected/.test(body), "the stored guard mode was not selected");
  noPlaceholders(body, "guard settings");
});

test("the Water hub card reads the vessel ledger", async () => {
  const panel = await mixingPanel({
    batch: { state: "storing", litres: 40 },
    vessels: { rodi: { volumeLitres: 50, estimatedLitres: 40, levelSensorEntity: "" },
               mix: { volumeLitres: 50, estimatedLitres: 25, contents: "salt", levelSensorEntity: "" } },
  });
  const hub = panel._hubTab("water");
  assert(hub.includes("25") && hub.includes("L ready"), "hub card lost the remaining litres");
  assert(hub.includes("tested saltwater on hand"), "hub card lost its vouching line");
  // Plain RODI water on hand tells its own story.
  const rodi = await mixingPanel({
    vessels: { rodi: { volumeLitres: 50, estimatedLitres: 40, levelSensorEntity: "" },
               mix: { volumeLitres: 50, estimatedLitres: 30, contents: "rodi", levelSensorEntity: "" } },
  });
  const rodiHub = rodi._hubTab("water");
  assert(rodiHub.includes("30") && rodiHub.includes("L RODI"), "hub card lost the RODI-on-hand line");
});

test("no mixing action button ever renders classless — the invisible-button regression", async () => {
  // A bare <button> has no panel styling (browser white + inherited light
  // text = unreadable). Every mixing button must carry a class.
  const states = ["idle", "filling", "transferring", "heating", "salting", "ready", "storing"];
  for (const status of states) {
    const panel = await mixingPanel({ batch: { state: status, type: "salt", litres: 40 } },
      summaryBlob({ batch: { status, litres: 40, remainingLitres: 40 } }));
    panel._activeTab = "mixing";
    const html = panel._mixingTab();
    assert(!/<button\s+data-action=/.test(html),
      `${status} rendered a classless (invisible) button`);
  }
});

test("the RODI card offers a draw and a calibration when the unit is quiet", async () => {
  const panel = await mixingPanel();
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("RODI on demand"), "the RODI card lost its title");
  assert(html.includes('data-action="mixing-rodi-draw"'), "the draw button is missing");
  assert(html.includes('data-action="mixing-cal-prep"'), "the calibrate button is missing");
  assert(html.includes('value="store"'), "dual layout lost the store destination");
  assert(html.includes('value="external"'), "the T-off destination is missing");
  assert(html.includes("Flow rate unknown"), "an unknown rate must say so, not guess");
  noPlaceholders(html, "rodi card idle");
  // Single vessel: external is the only destination — the vessel fills via a batch.
  const single = await mixingPanel({ layout: "single" },
    summaryBlob({ levels: { mix: { litres: 0, volumeLitres: 50, percent: 0, estimated: true } } }));
  single._activeTab = "mixing";
  const singleHtml = single._mixingTab();
  assert(!singleHtml.includes('value="store"'), "single layout offered a phantom store destination");
  assert(singleHtml.includes('value="external"'), "single layout lost its T-off destination");
});

test("a live draw shows its progress and a Stop — and the diagram runs the right line", async () => {
  const drawSummary = summaryBlob({ rodi: {
    rateLph: 120, calibratedAt: "", litresProcessed: 200, filterRatedL: 0,
    filterChangedAt: "", filterDue: false, calibration: null,
    draw: { litres: 10, destination: "external", litresDone: 5, percent: 50, minutesLeft: 3 },
  } });
  const panel = await mixingPanel({}, drawSummary);
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes('data-action="mixing-rodi-stop"'), "a live draw lost its Stop");
  assert(html.includes("5") && html.includes("10"), "the draw progress lost its litres");
  noPlaceholders(html, "rodi card drawing");
  // External run: the T-off flows, the vessel feed does not.
  const extSvg = panel._mixingDiagramSvg(mixConfig(), { status: "idle" },
    summaryBlob().levels, drawSummary.rodi);
  assert(extSvg.includes("T-off"), "an external draw did not draw the T-off");
  assert(extSvg.includes('class="mix-flow"'), "an external draw did not flow");
  // Store draw: flows down the feed line, no T-off.
  const storeSvg = panel._mixingDiagramSvg(mixConfig(), { status: "idle" },
    summaryBlob().levels, { ...drawSummary.rodi, draw: { ...drawSummary.rodi.draw, destination: "store" } });
  assert(!storeSvg.includes("T-off"), "a store draw drew a phantom T-off");
  assert(storeSvg.includes('class="mix-flow"'), "a store draw did not flow the feed line");
  // Quiet unit: nothing flows.
  const quiet = panel._mixingDiagramSvg(mixConfig(), { status: "idle" },
    summaryBlob().levels, summaryBlob().rodi);
  assert(!quiet.includes('class="mix-flow"'), "a quiet RODI unit animated a flow");
});

test("a stopped calibration asks for the measured litres; a running one jugs the diagram", async () => {
  const calSummary = summaryBlob({ rodi: {
    rateLph: 0, calibratedAt: "", litresProcessed: 0, filterRatedL: 0,
    filterChangedAt: "", filterDue: false, draw: null,
    calibration: { startedAt: "2026-08-28T12:00:00+00:00", elapsedMin: 4.2,
                   stopped: true, elapsedSeconds: 252, productionSeconds: 252 },
  } });
  const panel = await mixingPanel({}, calSummary);
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("data-mixing-cal-litres"), "the stopped run lost its litres input");
  assert(html.includes('data-action="mixing-cal-finish"'), "the stopped run lost Set the rate");
  assert(html.includes('data-action="mixing-cal-cancel"'), "the stopped run lost its cancel");
  noPlaceholders(html, "rodi card measuring");
  const svg = panel._mixingDiagramSvg(mixConfig(), { status: "idle" },
    summaryBlob().levels, calSummary.rodi);
  assert(svg.includes("measuring jug"), "a calibration run did not label the jug");
});

const FILTER_SET = [
  { id: "f1", label: "Sediment 5µm", type: "sediment", ratedLitres: 2000,
    litresProcessed: 500, percentLeft: 75, due: false, changedAt: "" },
  { id: "f2", label: "", type: "carbon", ratedLitres: 2000,
    litresProcessed: 2100, percentLeft: 0, due: true, changedAt: "" },
  { id: "f3", label: "DI resin", type: "di", ratedLitres: 0,
    litresProcessed: 300, percentLeft: null, due: false, changedAt: "" },
];

test("the filter train draws a canister per stage and shouts only when due", async () => {
  const panel = await mixingPanel({}, summaryBlob({ rodi: {
    rateLph: 100, calibratedAt: "", litresProcessed: 5000,
    filters: FILTER_SET, filterDue: true, draw: null, calibration: null,
  } }));
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert((html.match(/rx="7"/g) || []).length === 3, "expected three filter canisters");
  assert(html.includes("75%"), "a tracked stage lost its life percentage");
  assert(html.includes('stroke-dasharray'), "an untracked stage must draw hollow, not full");
  assert(html.includes("Filter service due"), "a spent stage went unannounced");
  assert(html.includes("carbon"), "the due notice must name the stage");
  assert((html.match(/data-action="mixing-filters-changed"/g) || []).length === 3,
    "every stage gets its own Changed button");
  assert(html.includes('data-id="f2"'), "Changed buttons must address the stage by id");
  assert(html.includes("5,000") || html.includes("5000"), "the lifetime odometer went missing");
  noPlaceholders(html, "filter train");
  // No stages configured: an honest hint, never an empty diagram.
  const bare = await mixingPanel();
  bare._activeTab = "mixing";
  const bareHtml = bare._mixingTab();
  assert(bareHtml.includes(">Add filter stages<"), "no-stage setups lost the settings affordance");
  assert(!bareHtml.includes('rx="7"'), "no-stage setups drew phantom canisters");
});

test("the filter card resets honestly — New RODI unit and the metered-since story", async () => {
  // A stamped odometer tells its date; the whole-unit reset is always offered.
  const stamped = await mixingPanel({}, summaryBlob({ rodi: {
    rateLph: 100, calibratedAt: "", litresProcessed: 122,
    meteredSince: "2026-08-01T00:00:00+00:00",
    filters: FILTER_SET, filterDue: false, draw: null, calibration: null,
  } }));
  stamped._activeTab = "mixing";
  let html = stamped._mixingTab();
  assert(html.includes('data-action="mixing-unit-replaced"'), "the whole-unit reset went missing");
  assert(html.includes("metered since"), "a stamped odometer must tell its date");
  assert(html.includes("starts true at its next real swap"),
    "never-swapped stages must warn that their clocks predate OpenReef");
  // An inherited odometer (no stamp) refuses to invent a birthday.
  const inherited = await mixingPanel({}, summaryBlob({ rodi: {
    rateLph: 0, calibratedAt: "", litresProcessed: 122,
    filters: [], filterDue: false, draw: null, calibration: null,
  } }));
  inherited._activeTab = "mixing";
  html = inherited._mixingTab();
  assert(html.includes("not when the unit was new"), "an inherited count must say it is partial");
  assert(html.includes('data-action="mixing-unit-replaced"'), "no-stage setups still replace units");
  noPlaceholders(html, "filter card footer");
});

// --- The 0.7.97 layout: hero cards up top, sections in the water's order ----

test("hero cards read in the water's flow order and jump to their sections", async () => {
  const panel = await mixingPanel({}, summaryBlob({
    batch: { status: "idle", contents: "rodi", remainingLitres: 0 },
    levels: {
      rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
      mix: { litres: 40, volumeLitres: 50, percent: 80, contents: "rodi", estimated: true },
    },
    rodi: { rateLph: 120, calibratedAt: "2026-08-20T00:00:00+00:00", litresProcessed: 122,
            filters: FILTER_SET, filterDue: true, draw: null, calibration: null },
  }));
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  const grid = html.slice(html.indexOf('class="summary-grid"'), html.indexOf("or-mixing-live"));
  assert(grid.length > 0, "the hero summary grid went missing");
  const order = [...grid.matchAll(/data-scroll="or-mixing-([a-z]+)"/g)].map((m) => m[1]);
  assert(JSON.stringify(order) === JSON.stringify(["rodi", "transfer", "vessel", "filters"]),
    `hero cards out of flow order: ${order.join(" → ")}`);
  assert(/120(\.0)? L\/h/.test(grid), "the unit card lost its calibrated rate");
  assert(/40(\.0)? L RODI/.test(grid), "the vessel card lost its RODI litres");
  assert(grid.includes("Service due"), "a due filter train must headline on its hero card");
  assert(grid.includes('summary-card warning'), "the due filters card must wear warning");
  noPlaceholders(grid, "hero cards");
  // Single layout: no store card, three heroes.
  const single = await mixingPanel({ layout: "single" }, summaryBlob({
    levels: { mix: { litres: 0, volumeLitres: 50, percent: 0, contents: "empty", estimated: true } },
  }));
  single._activeTab = "mixing";
  const singleGrid = single._mixingTab().match(/summary-card/g) || [];
  assert(singleGrid.length === 3, `single layout should show 3 hero cards, got ${singleGrid.length}`);
});

test("the page reads in flow order — make, move, salt, health, guide", async () => {
  const panel = await mixingPanel();
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  const at = (s) => { const i = html.indexOf(s); assert(i >= 0, `section missing: ${s}`); return i; };
  assert(at("Make water") < at("Move water"), "the RODI unit must lead — water is made first");
  assert(at("Move water") < at("Salt &amp; mix"), "transfer comes before the mix run");
  assert(at("Salt &amp; mix") < at("RODI unit health"), "the mix run comes before unit health");
  assert(at("RODI unit health") < at("Salt dose guide"), "the dose guide closes the page");
  assert(at('id="or-mixing-live"') < at('id="or-mixing-rodi"'), "the live view anchors the page");
  assert(/<details>[\s\S]{0,200}Correct the levels/.test(html), "level corrections lost their fold");
  assert(html.includes('data-mixing-level="rodi"'), "the fold must still hold the correction inputs");
  noPlaceholders(html, "flow-order tab");
});

test("the transfer card owns the move — and says why when it's paused", async () => {
  const transferSlice = (h) => h.slice(h.indexOf('id="or-mixing-transfer"'), h.indexOf('id="or-mixing-vessel"'));
  const idle = await mixingPanel();
  idle._activeTab = "mixing";
  let slice = transferSlice(idle._mixingTab());
  assert(slice.includes('data-action="mixing-transfer"'), "idle transfer lost its log form");
  assert(slice.includes("Move water"), "the transfer card lost its eyebrow");
  // Standing saltwater: the guard shows itself instead of an input.
  const stored = await mixingPanel({ batch: { state: "storing" } }, summaryBlob({
    batch: { status: "storing", contents: "salt", remainingLitres: 38, loggedPpt: 35,
             stages: ["heating", "salting", "ready", "storing"] },
    levels: { rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
              mix: { litres: 38, volumeLitres: 50, percent: 76, contents: "salt", estimated: true } },
  }));
  stored._activeTab = "mixing";
  slice = transferSlice(stored._mixingTab());
  // Standing saltwater: the transfer becomes a TOP-UP, said out loud (doc §32) —
  // its own action, so the plain transfer never lands on saltwater.
  assert(slice.includes('data-action="mixing-transfer-topup"'), "standing salt must offer the top-up transfer");
  assert(!slice.includes('data-action="mixing-transfer"'), "the plain transfer must never land on saltwater");
  assert(slice.includes("tops it up with fresh RODI") && slice.includes("goes off target"),
    "the top-up transfer must say what it does to the batch");
  assert(slice.includes("data-mixing-transfer"), "the top-up transfer needs its litres input");
  noPlaceholders(slice, "top-up transfer card");
  // Heating: the card is paused and says why.
  const heating = await mixingPanel({ batch: { state: "heating", litres: 40 } }, summaryBlob({
    batch: { status: "heating", contents: "rodi", litres: 40, remainingLitres: 40,
             stages: ["heating", "salting", "ready", "storing"] },
    levels: { rodi: { litres: 10, volumeLitres: 50, percent: 20, estimated: true },
              mix: { litres: 40, volumeLitres: 50, percent: 80, contents: "rodi", estimated: true } },
  }));
  heating._activeTab = "mixing";
  slice = transferSlice(heating._mixingTab());
  assert(slice.includes("Transfers are paused"), "heating must pause the card");
  assert(!slice.includes("data-mixing-transfer"), "a paused card must not offer the input");
  // Single layout has no store — and no transfer card at all.
  const single = await mixingPanel({ layout: "single" });
  single._activeTab = "mixing";
  assert(!single._mixingTab().includes("or-mixing-transfer"),
    "single layout must not draw a transfer card");
});

test("settings offers the per-stage filter editor and the alert fields", async () => {
  const panel = await mixingPanel();
  const body = panel._mixingSettingsBody(mixConfig({ rodi: {
    rateLph: 0, fillCapMin: 240, alertPct: 80, externalVolumeL: 20,
    filters: [{ id: "f1", label: "Sediment 5µm", type: "sediment",
                ratedLitres: 2000, litresProcessed: 500, changedAt: "" }],
  } }));
  assert(body.includes('data-scope="mixing-filter"'), "settings lost the stage editor");
  assert(body.includes('value="Sediment 5µm"'), "the stage label did not render");
  assert(body.includes('value="2000"'), "the stage rated life did not render");
  assert(body.includes('data-action="mixing-filter-remove"'), "stages lost their Remove");
  assert(body.includes('data-action="mixing-filter-add"'), "settings lost Add filter stage");
  assert(body.includes('data-field="alertPct"'), "settings lost the near-full alert threshold");
  assert(body.includes('data-field="externalVolumeL"'), "settings lost the T-off container volume");
  assert(body.includes("nearly-done heads-up"), "the hint must tell timed draws they warn on their own target");
  assert(body.includes('data-field="freshFromVessel"'),
    "settings lost the fresh-fills-from-vessel toggle");
  assert(body.includes('data-field="maintenanceFromVessel"'),
    "settings lost the hand-logged-changes-draw-from-vessel toggle");
  assert(body.includes('data-field="hatcheryFromVessel"'),
    "settings lost the hatchery-draws-from-vessel toggle");
  assert(body.includes('value="80"') && body.includes('value="20"'),
    "the stored alert settings did not render");
  noPlaceholders(body, "rodi settings");
});

test("an idle tab refetches a stale summary — a settings save elsewhere must reach the dose guide", async () => {
  const panel = await mixingPanel();
  let called = 0;
  panel._mixingLoadSummary = () => { called += 1; };
  panel._mixingSummaryLoading = false;
  panel._mixingSummaryAt = Date.now() - 9000;          // stale cache, idle batch
  panel._activeTab = "mixing";
  panel._mixingTab();
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert(called >= 1, "a stale idle summary was never refetched — vessel edits go unseen");
  called = 0;
  panel._mixingSummaryAt = Date.now();                 // fresh cache: stay quiet
  panel._mixingTab();
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert(called === 0, "a fresh summary was refetched needlessly");
});

const SG_SALT = { brand: "nyos_pure", targetPpt: 35, unit: "sg", mixHours: 0, customGPerL: 0 };

test("the panel's SG anchor cannot drift from mixing.py", async () => {
  const py = fs.readFileSync(path.join(ROOT, "custom_components", "openreef", "mixing.py"), "utf8");
  const anchor = Number(py.match(/REFERENCE_SG\s*=\s*([\d.]+)/)?.[1]);
  assert(anchor > 1.02 && anchor < 1.03, `could not read REFERENCE_SG from mixing.py: ${anchor}`);
  const panel = await mixingPanel({ salt: SG_SALT });
  assert(Math.abs(panel._mixingPptToSg(35) - anchor) < 0.0002,
    "the panel's ppt→SG anchor drifted from the Python");
  assert(Math.abs(panel._mixingSgToPpt(anchor) - 35) < 0.05,
    "the panel's SG→ppt anchor drifted from the Python");
});

test("an SG keeper reads and types SG everywhere on the tab", async () => {
  const panel = await mixingPanel({ salt: SG_SALT },
    summaryBlob({ batch: { status: "salting", litres: 40, remainingLitres: 40,
                           mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } } }));
  panel._activeTab = "mixing";
  let html = panel._mixingTab();
  assert(html.includes("Measured salinity (SG)"), "the salting input did not speak SG");
  assert(html.includes('step="0.001"'), "the SG input lost its 0.001 step");
  assert(html.includes("1.0264"), "the SG placeholder lost the converted target");
  assert(html.includes("1.0264 SG"), "the dose header did not convert to SG");
  const stored = await mixingPanel({ salt: SG_SALT, batch: { state: "storing", type: "salt", litres: 40 } },
    summaryBlob({ batch: { status: "storing", type: "salt", litres: 40, remainingLitres: 40,
                           loggedPpt: 35.1, loggedSg: 1.0265 } }));
  stored._activeTab = "mixing";
  html = stored._mixingTab();
  assert(html.includes("1.0265 SG"), "a stored batch's tested line did not speak SG");
  noPlaceholders(html, "sg tab");
  const badge = stored._mixingDiagramSvg(mixConfig({ salt: SG_SALT }),
    { status: "ready", type: "salt", loggedPpt: 35.1, loggedSg: 1.0265 }, summaryBlob().levels);
  assert(badge.includes("1.0265"), "the diagram badge did not convert to SG");
});

test("a ppt keeper sees exactly what they always saw", async () => {
  const panel = await mixingPanel({},
    summaryBlob({ batch: { status: "salting", litres: 40, remainingLitres: 40,
                           mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } } }));
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("Measured salinity (ppt)"), "ppt keepers lost their ppt input");
  assert(html.includes("35.0 ppt"), "the dose header stopped speaking ppt");
});

test("settings offers the unit picker and converts the target box for SG", async () => {
  const panel = await mixingPanel();
  const ppt = panel._mixingSettingsBody(mixConfig());
  assert(ppt.includes('data-field="unit"'), "settings lost the salinity unit picker");
  assert(ppt.includes("Target salinity (ppt)"), "ppt settings lost the ppt target box");
  const sg = panel._mixingSettingsBody(mixConfig({ salt: SG_SALT }));
  assert(sg.includes("Target salinity (SG)"), "sg settings did not convert the target box");
  assert(sg.includes('value="1.0264"'), "the stored 35 ppt did not render as 1.0264 SG");
  noPlaceholders(sg, "sg settings");
});

test("the stir schedule shows its face — next stir, the self-flipping Store chip, and the off switch", async () => {
  const vesselSlice = (h) => h.slice(h.indexOf('id="or-mixing-vessel"'), h.indexOf('id="or-mixing-filters"'));
  const saltLevels = {
    rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
    mix: { litres: 15, volumeLitres: 50, percent: 30, contents: "salt", estimated: true },
  };
  const readyBatch = (over = {}) => ({
    status: "ready", contents: "salt", litres: 15, remainingLitres: 15, loggedPpt: 35,
    stages: ["heating", "salting", "ready", "storing"], circulating: false, ...over,
  });

  // Ready: the next stir has a clock, and the chip explains itself — the
  // first stir flips the batch to Store with nothing to press.
  const soon = new Date(Date.now() + 5 * 60 * 1000).toISOString();
  const ready = await mixingPanel({ batch: { state: "ready" } }, summaryBlob({
    batch: readyBatch({ nextCirculateAt: soon }), levels: saltLevels }));
  ready._activeTab = "mixing";
  let slice = vesselSlice(ready._mixingTab());
  assert(slice.includes("Next stir"), "ready lost the next-stir clock");
  assert(slice.includes("flips the batch to Store by itself"), "ready must explain the self-flipping chip");
  assert(slice.includes("Nothing to press"), "ready must say no button is waiting");
  noPlaceholders(slice, "ready stir hint");

  // Storing keeps the cadence in view but drops the chip lesson.
  const storing = await mixingPanel({ batch: { state: "storing" } }, summaryBlob({
    batch: readyBatch({ status: "storing", nextCirculateAt: soon }), levels: saltLevels }));
  storing._activeTab = "mixing";
  slice = vesselSlice(storing._mixingTab());
  assert(slice.includes("Next stir") && slice.includes("every 6 h"), "storing lost its schedule line");
  assert(!slice.includes("flips the batch"), "storing must not re-teach the Store chip");

  // A stir days out carries a day marker — a bare clock time would lie.
  const farOut = new Date(Date.now() + 72 * 3600 * 1000).toISOString();
  const far = await mixingPanel({ batch: { state: "storing" } }, summaryBlob({
    batch: readyBatch({ status: "storing", nextCirculateAt: farOut }), levels: saltLevels }));
  far._activeTab = "mixing";
  slice = vesselSlice(far._mixingTab());
  assert(slice.includes("Next stir") && !slice.includes("Next stir at"),
    "a stir on another day must not read as today's clock time");

  // Mid-burst: the live story, not the schedule.
  const bursting = await mixingPanel({ batch: { state: "storing" } }, summaryBlob({
    batch: readyBatch({ status: "storing", circulating: true }), levels: saltLevels }));
  bursting._activeTab = "mixing";
  assert(vesselSlice(bursting._mixingTab()).includes("Stirring now"), "a running burst must say so");

  // Cadence 0: circulation reads as off, and settings names 0 as the switch.
  const off = await mixingPanel({
    batch: { state: "ready" },
    storage: { circulateEveryH: 0, circulateForMin: 10, retestAfterDays: 7 },
  }, summaryBlob({ batch: readyBatch(), levels: saltLevels }));
  off._activeTab = "mixing";
  assert(vesselSlice(off._mixingTab()).includes("Storage circulation is off"),
    "cadence 0 must read as circulation off");
  const settings = (await mixingPanel())._mixingSettingsBody(mixConfig());
  assert(settings.includes("Circulate every (h, 0 = off)"),
    "settings must name 0 as the off switch");
});

test("settings accepts real-world numbers — 2 dp rates, by-the-minute fill cap", async () => {
  const body = (await mixingPanel())._mixingSettingsBody(mixConfig({ rodi: {
    rateLph: 4.93, fillCapMin: 120, alertPct: 80, externalVolumeL: 0, filters: [],
  } }));
  const rate = body.match(/<input[^>]*data-field="rateLph"[^>]*>/)[0];
  assert(rate.includes('step="0.01"'),
    "the rate input must accept 2 dp (a real 4.93 L/h was refused by step=0.5)");
  assert(rate.includes('value="4.93"'), "the stored 2 dp rate did not render");
  const cap = body.match(/<input[^>]*data-field="fillCapMin"[^>]*>/)[0];
  assert(cap.includes('step="1"'),
    "the fill cap must move by the minute (120 sat off the min=1 step=5 grid)");
});

test("the auto-flush is a setting, a calibration hint, and never water", async () => {
  const body = (await mixingPanel())._mixingSettingsBody(mixConfig({ rodi: {
    rateLph: 4.93, fillCapMin: 120, alertPct: 80, externalVolumeL: 0, flushSeconds: 45, filters: [],
  } }));
  const flush = body.match(/<input[^>]*data-field="flushSeconds"[^>]*>/);
  assert(flush, "settings lost the auto-flush field");
  assert(flush[0].includes('value="45"'), "the stored flush did not render");
  assert(body.includes("discounted from calibration"), "the hint must explain the discount");
  // The prep card names the flush before any water moves; a running card
  // counts it down live as the Flushing phase.
  const calRodi = (flushSeconds, calibration) => ({
    rateLph: 0, calibratedAt: "", litresProcessed: 0, filters: [], filterDue: false,
    draw: null, flushSeconds, calibration,
  });
  const prep = await mixingPanel({}, summaryBlob({ rodi: calRodi(45, null) }));
  prep._mixingCalPrep = true;
  prep._activeTab = "mixing";
  assert(prep._mixingTab().includes("auto-flushes for 45 s"),
    "the prep card must name the flush discount");
  const cal = await mixingPanel({}, summaryBlob({ rodi: calRodi(45, {
    startedAt: new Date().toISOString(), elapsedMin: 0.0,
    stopped: false, elapsedSeconds: 0, productionSeconds: 0,
  }) }));
  cal._activeTab = "mixing";
  assert(cal._mixingTab().includes("Flushing —"),
    "a running card inside the flush window must say Flushing");
  clearInterval(cal._mixingCalTimer); cal._mixingCalTimer = null;
  // No flush configured: no phantom flush talk anywhere.
  const plain = await mixingPanel({}, summaryBlob({ rodi: calRodi(0, {
    startedAt: new Date().toISOString(), elapsedMin: 0.0,
    stopped: false, elapsedSeconds: 0, productionSeconds: 0,
  }) }));
  plain._activeTab = "mixing";
  assert(!plain._mixingTab().includes("Flushing"), "no flush set must mean no flush phase");
  clearInterval(plain._mixingCalTimer); plain._mixingCalTimer = null;
});

test("calibration is a ceremony — prep first, live clock, stop before the jug", async () => {
  // Idle: the button PREPARES; nothing may start water from the idle card.
  const idle = await mixingPanel();
  idle._activeTab = "mixing";
  const idleHtml = idle._mixingTab();
  assert(idleHtml.includes('data-action="mixing-cal-prep"'), "Calibrate flow must open the prep card");
  assert(!idleHtml.includes('data-action="mixing-cal-start"'), "idle must not offer a direct start");
  // Prep: the steps, the promise, Start the water, Back.
  idle._mixingCalPrep = true;
  const prepHtml = idle._mixingTab();
  assert(prepHtml.includes("Calibrate the flow"), "prep lost its heading");
  assert(prepHtml.includes("Nothing runs until you say so"), "prep must promise no surprise water");
  assert(prepHtml.includes('data-action="mixing-cal-start"') && prepHtml.includes('data-action="mixing-cal-back"'),
    "prep must offer Start the water and Back");
  // Running: a live clock, Stop the water, no litres input yet — and the old
  // rate predicting litres so the jug gets to argue with it.
  const run = await mixingPanel({}, summaryBlob({ rodi: {
    rateLph: 4.93, calibratedAt: "", litresProcessed: 0, filters: [], filterDue: false, draw: null,
    flushSeconds: 0,
    calibration: { startedAt: new Date(Date.now() - 90 * 1000).toISOString(), elapsedMin: 1.5,
                   stopped: false, elapsedSeconds: 90, productionSeconds: 90 },
  } }));
  run._activeTab = "mixing";
  const runHtml = run._mixingTab();
  assert(runHtml.includes("data-mixing-cal-clock"), "running lost its live clock");
  assert(runHtml.includes('data-action="mixing-cal-stop"'), "running must offer Stop the water");
  assert(!runHtml.includes("data-mixing-cal-litres"), "no litres input while water runs");
  assert(runHtml.includes("the jug is the judge"), "the old rate must argue with the jug");
  clearInterval(run._mixingCalTimer); run._mixingCalTimer = null;
  // Stopped: frozen window told in production seconds, Read the jug, a
  // 10 ml-honest litres input, Set the rate.
  const stop = await mixingPanel({}, summaryBlob({ rodi: {
    rateLph: 4.93, calibratedAt: "", litresProcessed: 0, filters: [], filterDue: false, draw: null,
    flushSeconds: 45,
    calibration: { startedAt: "", elapsedMin: 10.0, stopped: true,
                   elapsedSeconds: 600, productionSeconds: 555 },
  } }));
  stop._activeTab = "mixing";
  const stopHtml = stop._mixingTab();
  assert(stopHtml.includes("Read the jug"), "stopped state must say Read the jug");
  assert(stopHtml.includes("9 min 15 s of production"), "the frozen production window must be told");
  const litres = stopHtml.match(/<input[^>]*data-mixing-cal-litres[^>]*>/)[0];
  assert(litres.includes('step="0.01"'), "jugs read to 10 ml — the litres input must accept it");
  assert(stopHtml.includes('data-action="mixing-cal-finish"') && stopHtml.includes("Set the rate"),
    "stopped must offer Set the rate");
  noPlaceholders(stopHtml, "calibration ceremony");
});

test("the dose guide tells the top-up story in plain words", async () => {
  const guideOver = {
    full: { available: true, grams: 1950, gPerL: 39.0 }, fullLitres: 50,
    heldLitres: 15, topUp: { available: true, grams: 1365, gPerL: 39.0 },
    topUpLitres: 35, standingRodi: null, run: null, runLitres: 0,
  };
  const blob = summaryBlob({ batch: { status: "ready", contents: "salt", litres: 15,
    remainingLitres: 15, loggedPpt: 35 } });
  blob.doseGuide = guideOver;
  const panel = await mixingPanel({ batch: { state: "ready" } }, blob);
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("Fresh full batch:") && html.includes("50 L from empty"),
    "the full-batch line must follow the configured volume");
  assert(html.includes("Top back up to full:"), "the top-up story lost its headline");
  assert(html.includes("adding 35 L of fresh RODI") && (html.includes("1,365") || html.includes("1365")),
    "the top-up line must give the RODI litres and the extra grams");
  assert(html.includes("The water already standing keeps its own"),
    "the top-up line must say the standing water needs nothing");
  assert(html.includes("assume the standing water tested at target"),
    "the top-up caveat must be spoken");
  // The what-if row: 10 L default at the engine's 39 g/L reads 390 g live.
  assert(html.includes("Your own top-up:"), "the what-if row lost its headline");
  assert(html.includes("data-mixing-dose-whatif") && html.includes(">390 g<"),
    "the what-if row must price the default 10 L at the engine's g/L");
  // A keeper-typed figure survives re-renders, and over-room speaks up:
  // 40 L into 35 L of free space names the ceiling.
  panel._mixingDoseWhatIfL = 40;
  const big = panel._mixingTab();
  assert(big.includes('value="40"') && big.includes(">1560 g<"),
    "the typed what-if litres must survive a re-render");
  assert(big.includes("more than the vessel has room for"),
    "an over-room what-if must name the ceiling");
  // Standing RODI flips the second story to a straight dose.
  blob.doseGuide = { ...guideOver, topUp: null, topUpLitres: 0, heldLitres: 20,
    standingRodi: { available: true, grams: 780, gPerL: 39.0 } };
  blob.batch = { ...blob.batch, contents: "rodi", status: "idle" };
  const rodiPanel = await mixingPanel({}, blob);
  rodiPanel._activeTab = "mixing";
  const rodiHtml = rodiPanel._mixingTab();
  assert(rodiHtml.includes("Salting what's on hand:") && rodiHtml.includes("780"),
    "standing RODI must get its straight dose");
  assert(!rodiHtml.includes("Top back up"), "no phantom top-up on RODI contents");
  assert(!rodiHtml.includes("Your own top-up"), "no what-if row on RODI contents — RODI into RODI needs no salt");
  noPlaceholders(rodiHtml, "dose guide");
});

// --- salt on hand (V3, 2026-09-05) -----------------------------------------------

test("the salt card reads the backend's stock state and never invents a figure", async () => {
  const untracked = { tracked: false, kg: 0, bucketKg: 0, perBatchKg: 1.95, batchesLeft: null, kgPerWeek: null, weeksLeft: null,
    low: false, empty: false, updatedAt: "", text: "Not tracked — set what is in the bucket and every salted batch debits it." };
  const panel = await mixingPanel({}, { ...summaryBlob(), saltStock: untracked });
  const card = panel._mixingSaltStockCard(panel._mixingSummary);
  assert(card.includes('id="or-mixing-salt"') && card.includes("<h3>Not tracked</h3>") && card.includes('class="pill unknown">set it<'), `untracked card: ${card.slice(0, 500)}`);
  assert(card.includes('data-action="mixing-salt-bucket" disabled'), "no bucket size, no New bucket");
  assert(card.includes("≈1.95 kg for a full vessel"), "the per-batch debit is explained");
  noPlaceholders(card, "salt card");
  assert(panel._mixingTab().includes('id="or-mixing-salt"'), "the tab carries the card");
  const low = { ...untracked, tracked: true, kg: 1.2, bucketKg: 6.7, batchesLeft: 0.6, weeksLeft: 3, low: true, updatedAt: "2026-09-05T10:00:00+00:00",
    text: "1.2 kg on hand · ≈0.6 batches of 50 L · ≈3 weeks at your water-change rate — time to order." };
  const lowCard = panel._mixingSaltStockCard({ saltStock: low });
  assert(lowCard.includes("<h3>1.2 kg</h3>") && lowCard.includes('class="pill warning">order soon<') && lowCard.includes("time to order."), lowCard);
  assert(lowCard.includes("+ New bucket (6.7 kg)") && !lowCard.includes('data-action="mixing-salt-bucket" disabled'), "a saved bucket size arms New bucket");
  const out = panel._mixingSaltStockCard({ saltStock: { ...low, kg: 0, empty: true, low: false, text: "Out of salt — no batch can be mixed until a bucket arrives." } });
  assert(out.includes('class="pill critical">out<'), "empty is critical");
  assert(panel._mixingSaltStockCard({}) === "", "no state, no card");
});

test("a 57 ml draw reads as millilitres — the input, the guard and the readout (0.7.159)", async () => {
  const panel = await mixingPanel({}, summaryBlob({ rodi: { ...summaryBlob().rodi, rateLph: 9.21 } }));
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  // The input takes millilitre-scale decimals, floored at 10 ml.
  assert(/data-mixing-draw-litres/.test(html), "the draw input is missing");
  assert(html.includes('min="0.01" step="any"'), "the draw input still floors at whole litres");
  assert(html.includes("57 ml is about 22 s at this rate"), "the hint lost the small-draw ETA");
  // The millilitre box (0.7.160): one number in two units, both seeded from
  // the remembered draw size, kept in step by the pure sync helper.
  assert(html.includes('data-mixing-draw-ml value="10000"'), "the ml box is missing or unseeded");
  assert(html.includes('data-mixing-draw-litres value="10"'), "the litres box lost its default");
  panel._mixingDrawL = 0.057;
  const small = panel._mixingTab();
  assert(small.includes('data-mixing-draw-litres value="0.057"'), "a remembered 57 ml did not seed the litres box");
  assert(small.includes('data-mixing-draw-ml value="57"'), "a remembered 57 ml did not seed the ml box");
  assert(JSON.stringify(panel._mixingDrawSync("ml", "57")) === JSON.stringify({ litres: 0.057, ml: 57 }), "57 ml -> 0.057 L");
  assert(JSON.stringify(panel._mixingDrawSync("litres", "0.125")) === JSON.stringify({ litres: 0.125, ml: 125 }), "0.125 L -> 125 ml");
  assert(JSON.stringify(panel._mixingDrawSync("litres", "10")) === JSON.stringify({ litres: 10, ml: 10000 }), "10 L -> 10000 ml");
  assert(panel._mixingDrawSync("ml", "") === null, "a blank box syncs to nothing");
  assert(panel._mixingDrawSync("ml", "abc") === null, "junk syncs to nothing");
  // The sentence helper: ml under a litre, litres above.
  assert(panel._formatLitres(0.057) === "57 ml", `0.057 -> ${panel._formatLitres(0.057)}`);
  assert(panel._formatLitres(0.028) === "28 ml", "half-way reads in ml");
  assert(panel._formatLitres(10) === "10.0 L", "whole litres keep their decimal");
  assert(panel._formatLitres(0) === "0.0 L", "zero is litres, not ml");
  // A live 57 ml run: ml of ml, and "under a minute" instead of "about 0 min".
  const live = await mixingPanel({}, summaryBlob({ rodi: {
    rateLph: 9.21, calibratedAt: "", litresProcessed: 0, filterRatedL: 0,
    filterChangedAt: "", filterDue: false, calibration: null,
    draw: { litres: 0.057, destination: "store", litresDone: 0.028, percent: 49, minutesLeft: 0 },
  } }));
  live._activeTab = "mixing";
  const liveHtml = live._mixingTab();
  assert(liveHtml.includes("28 ml of 57 ml"), "the live draw rounded the millilitres away");
  assert(liveHtml.includes("under a minute left"), "a seconds-long run said 'about 0 min'");
  assert(!liveHtml.includes("0.1 L"), "the run still reads as 0.1 L somewhere");
  noPlaceholders(liveHtml, "rodi card small draw");
});

// --- §32 top-up a stored batch + fill to full by the rate (0.7.187) ---------------

const SINGLE_RODI = {
  rateLph: 9.21, calibratedAt: "2026-08-31T10:00:00+00:00", flushSeconds: 0, litresProcessed: 203,
  filters: [], filterDue: false, draw: null, calibration: null,
};

function singleLevels(mixOver = {}) {
  return { mix: { litres: 4.1, volumeLitres: 35, percent: 12, contents: "rodi", freshLitres: 0, estimated: true, ...mixOver } };
}

test("the fill button names the litres to full and its stop switches between float valve and the rate", async () => {
  const panel = await mixingPanel({ layout: "single", rodi: { rateLph: 9.21, fillCapMin: 240, fillStop: "float" } },
    summaryBlob({ layout: "single", batch: { status: "idle", contents: "rodi", remainingLitres: 4.1 },
      levels: singleLevels(), rodi: SINGLE_RODI }));
  panel._activeTab = "mixing";
  let html = panel._mixingTab();
  assert(html.includes(">Fill until full<"), "float mode lost its button");
  assert(html.includes("30.9 L short") && html.includes("about 3 h 21 min"),
    "float mode must still state the litres to full and the ETA");
  assert(html.includes("data-mixing-fill-stop"), "the stop selector is missing");
  assert(html.includes('value="float" selected'), "the setting's default must be selected");
  assert(html.includes("30.9 L to full"), "the timed option must carry the litres");
  // The card's own pick for this fill: the rate.
  panel._mixingFillStop = "timed";
  html = panel._mixingTab();
  assert(html.includes(">Fill 30.9 L to full<"), "timed mode must put the litres on the button");
  assert(html.includes("stops itself") && html.includes("about 3 h 21 min at 9.21 L/h"),
    "timed mode must say the run stops itself, with the ETA");
  assert(html.includes('value="timed" selected'), "the timed pick must be selected");
  assert(panel._mixingFillStopMode() === "timed", "the helper must read the card's pick");
  noPlaceholders(html, "fill to full card");
  // The setting alone flips the default.
  const setDefault = await mixingPanel({ layout: "single", rodi: { rateLph: 9.21, fillCapMin: 240, fillStop: "timed" } },
    summaryBlob({ layout: "single", levels: singleLevels(), rodi: SINGLE_RODI }));
  assert(setDefault._mixingFillStopMode() === "timed", "the stored setting must be the default");
  assert(setDefault._mixingTab().includes(">Fill 30.9 L to full<"), "the stored setting must shape the button");
  // No rate: the hint points at calibration or the float valve, never a guess.
  const noRate = await mixingPanel({ layout: "single", rodi: { rateLph: 0, fillCapMin: 240, fillStop: "timed" } },
    summaryBlob({ layout: "single", levels: singleLevels() }));
  noRate._activeTab = "mixing";
  const noRateHtml = noRate._mixingTab();
  assert(noRateHtml.includes("needs a flow rate"), "timed mode without a rate must say so");
  assert(noRateHtml.includes(">Fill 30.9 L to full<"), "the litres to full are known without a rate");
  assert(noRateHtml.includes("Flow rate unknown"), "an unknown rate must still say so");
  noPlaceholders(noRateHtml, "fill to full without a rate");
  // A brim-full vessel says so instead of offering litres.
  const full = await mixingPanel({ layout: "single", rodi: { rateLph: 9.21, fillCapMin: 240, fillStop: "timed" } },
    summaryBlob({ layout: "single", levels: singleLevels({ litres: 35, percent: 100 }), rodi: SINGLE_RODI }));
  const fullHtml = full._mixingTab();
  assert(fullHtml.includes("already stands full") && fullHtml.includes(">Fill until full<"),
    "a full vessel must say so and fall back to the plain label");
  // The T-off has no level to fill to.
  const tee = await mixingPanel({ layout: "single", rodi: { rateLph: 9.21, fillCapMin: 240, fillStop: "timed" } },
    summaryBlob({ layout: "single", levels: singleLevels(), rodi: SINGLE_RODI }));
  tee._mixingDrawDest = "external";
  assert(tee._mixingTab().includes("no level to fill to"), "a T-off fill to full must say why not");
  // ETA wording.
  assert(panel._mixingEtaText(0.4) === "under a minute" && panel._mixingEtaText(45) === "about 45 min"
    && panel._mixingEtaText(201.3) === "about 3 h 21 min" && panel._mixingEtaText(120) === "about 2 h",
    "the ETA text must read in minutes and hours");
});

test("the draw destination is remembered across renders — a poll can never snap it back to the store", async () => {
  const dual = await mixingPanel();
  dual._activeTab = "mixing";
  assert(dual._mixingDrawDestination() === "store", "dual defaults to the store");
  assert(dual._mixingTab().includes('value="store" selected'), "the default must be selected");
  dual._mixingDrawDest = "mix";
  const html = dual._mixingTab();
  assert(html.includes('value="mix" selected') && !html.includes('value="store" selected'),
    "the remembered destination must be the selected option");
  assert(dual._mixingDrawDestination() === "mix", "the helper must read the remembered pick");
  assert(html.includes("the mix vessel is about 50.0 L short"), "the hint must follow the destination");
  const single = await mixingPanel({ layout: "single" });
  assert(single._mixingDrawDestination() === "mix", "single defaults to the vessel");
});

test("a fill onto the stored batch says top-up out loud — dilution while salting does not", async () => {
  const stored = await mixingPanel({ layout: "single", batch: { state: "storing" }, rodi: { rateLph: 9.21, fillCapMin: 240 } },
    summaryBlob({ layout: "single", batch: { status: "storing", contents: "salt", remainingLitres: 4.1, loggedPpt: 35 },
      levels: singleLevels({ contents: "salt" }), rodi: SINGLE_RODI }));
  stored._activeTab = "mixing";
  const html = stored._mixingTab();
  assert(html.includes(">Top up until full<"), "the fill button must say top-up on a stored batch");
  assert(html.includes(">Top up the litres<"), "the draw button must say top-up on a stored batch");
  assert(html.includes("data-mixing-topup-note") && html.includes("Topping up the stored batch"),
    "the top-up note is missing");
  assert(html.includes("4.1 L of tested saltwater") && html.includes("the batch closes"),
    "the note must name the water at stake and what happens to the batch");
  assert(stored._mixingDrawIsTopUp("mix") === true, "the helper must flag the top-up");
  assert(stored._mixingDrawIsTopUp("external") === false, "a T-off draw is never a top-up");
  noPlaceholders(html, "top-up rodi card");
  // With the rate as the stop, the litres ride on the top-up button.
  stored._mixingFillStop = "timed";
  assert(stored._mixingTab().includes(">Top up 30.9 L to full<"), "timed top-up must carry the litres");
  // Idle saltwater (already topped up, or unfinished): still a top-up, worded for what it is.
  const idleSalt = await mixingPanel({ layout: "single", rodi: { rateLph: 9.21, fillCapMin: 240 } },
    summaryBlob({ layout: "single", batch: { status: "idle", contents: "salt", remainingLitres: 14.1 },
      levels: singleLevels({ litres: 14.1, percent: 40, contents: "salt", freshLitres: 10 }), rodi: SINGLE_RODI }));
  const idleHtml = idleSalt._mixingTab();
  assert(idleHtml.includes("Topping up the standing saltwater") && idleHtml.includes("owed its salt"),
    "idle saltwater must get its own top-up wording");
  // Salting: dilution, not a top-up — plain labels.
  const salting = await mixingPanel({ layout: "single", batch: { state: "salting", litres: 35 } },
    summaryBlob({ layout: "single",
      batch: { status: "salting", contents: "salt", litres: 35, remainingLitres: 35, mix: { percent: 50, hoursLeft: 1, testUnlocked: false } },
      levels: singleLevels({ litres: 35, percent: 100, contents: "salt" }), rodi: SINGLE_RODI }));
  assert(salting._mixingDrawIsTopUp("mix") === false, "dilution while salting is not a top-up");
  assert(salting._mixingTab().includes(">Fill until full<"), "salting keeps the plain fill label");
  // Plain RODI or an empty vessel: never a top-up.
  const rodiWater = await mixingPanel({ layout: "single" }, summaryBlob({ layout: "single", levels: singleLevels() }));
  assert(rodiWater._mixingDrawIsTopUp("mix") === false, "RODI water is not a top-up");
});

test("topped-up saltwater gets Salt & mix, the fresh litres named, and the dose for them", async () => {
  const dualLevels = (mixOver) => ({
    rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
    mix: { litres: 35, volumeLitres: 35, percent: 100, contents: "salt", freshLitres: 30.9, estimated: true, ...mixOver },
  });
  const guide = {
    full: { available: true, grams: 1365, gPerL: 39.0 }, fullLitres: 35, heldLitres: 35,
    topUp: null, topUpLitres: 0, standingRodi: null, run: null, runLitres: 0, runDoseLitres: 0, runTopUp: false,
    fresh: { available: true, grams: 1205, gPerL: 39.0 }, freshLitres: 30.9,
  };
  const blob = summaryBlob({ batch: { status: "idle", contents: "salt", remainingLitres: 35 }, levels: dualLevels() });
  blob.doseGuide = guide;
  const vessels = (mixOver = {}) => ({
    rodi: { volumeLitres: 50, estimatedLitres: 40, levelSensorEntity: "" },
    mix: { volumeLitres: 35, estimatedLitres: 35, contents: "salt", freshLitres: 30.9, levelSensorEntity: "", ...mixOver },
  });
  const panel = await mixingPanel({ vessels: vessels() }, blob);
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes('data-action="mixing-start"') && html.includes("Salt & mix 35.0 L"),
    "topped-up saltwater must offer Salt & mix");
  assert(html.includes("Topped up — salt it back"), "the card head must say topped up");
  assert(html.includes("30.9 L of it fresh RODI"), "the fresh litres must be named on the run card");
  assert(html.includes("Salt the top-up:") && html.includes("1205"), "the dose guide must price the fresh litres");
  assert(html.includes("Topped up with 30.9 L of fresh RODI"), "the hero must say topped up");
  assert(!html.includes("Top back up to full"), "a brim-full vessel has no rest-of-the-way line");
  assert(html.includes("Discard batch"), "topped-up saltwater keeps its discard");
  assert(html.includes("Your own top-up:"), "the what-if row stays on standing saltwater");
  noPlaceholders(html, "topped-up tab");
  const hub = panel._hubTab("water");
  assert(hub.includes("35.0 L salt") && hub.includes("topped up"), "the hub must read the topped-up vessel");
  // Short of full: the fresh story and the rest-of-the-way line stack.
  const partBlob = summaryBlob({ batch: { status: "idle", contents: "salt", remainingLitres: 14.1 },
    levels: dualLevels({ litres: 14.1, percent: 40, freshLitres: 10 }) });
  partBlob.doseGuide = { ...guide, heldLitres: 14.1, topUp: { available: true, grams: 815, gPerL: 39.0 },
    topUpLitres: 20.9, fresh: { available: true, grams: 390, gPerL: 39.0 }, freshLitres: 10 };
  const part = await mixingPanel({ vessels: vessels({ estimatedLitres: 14.1, freshLitres: 10 }) }, partBlob);
  part._activeTab = "mixing";
  const partHtml = part._mixingTab();
  assert(partHtml.includes("Salt the top-up:") && partHtml.includes("Top the rest up:") && partHtml.includes("the last 21 L"),
    "both stories must stack when short of full");
  assert(partHtml.includes("Salt & mix 14.1 L"), "a part-full topped-up vessel still mixes");
  noPlaceholders(partHtml, "part-full topped-up tab");
  // Unfinished saltwater with nothing fresh: still mixable, worded as such.
  const plainBlob = summaryBlob({ batch: { status: "idle", contents: "salt", remainingLitres: 35 },
    levels: dualLevels({ freshLitres: 0 }) });
  plainBlob.doseGuide = { ...guide, fresh: null, freshLitres: 0 };
  const plain = await mixingPanel({ vessels: vessels({ freshLitres: 0 }) }, plainBlob);
  plain._activeTab = "mixing";
  const plainHtml = plain._mixingTab();
  assert(plainHtml.includes("Saltwater standing") && plainHtml.includes("Salt & mix 35.0 L")
    && plainHtml.includes("no tested batch behind it"), "unfinished saltwater must be salted back, not stuck");
  assert(plainHtml.includes("Unfinished saltwater standing — mix or discard"), "the hero keeps the unfinished line");
  assert(!plainHtml.includes("Salt the top-up:"), "nothing fresh, no fresh story");
  assert(plain._hubTab("water").includes("saltwater standing"), "the hub must read unfinished saltwater");
});

test("the run story says when only the fresh litres were dosed — or when no new salt was owed", async () => {
  const runBlob = summaryBlob({ batch: { status: "salting", contents: "salt", litres: 35, remainingLitres: 35,
    mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } },
    levels: { rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
              mix: { litres: 35, volumeLitres: 35, percent: 100, contents: "salt", freshLitres: 0, estimated: true } } });
  runBlob.doseGuide = {
    full: { available: true, grams: 1365, gPerL: 39.0 }, fullLitres: 35, heldLitres: 35,
    topUp: null, topUpLitres: 0, standingRodi: null,
    run: { available: true, grams: 1205, gPerL: 39.0 }, runLitres: 35, runDoseLitres: 30.9, runTopUp: true,
    fresh: null, freshLitres: 0,
  };
  const panel = await mixingPanel({ batch: { state: "salting", litres: 35 } }, runBlob);
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("This run:") && html.includes("the salt for the 31 L of fresh RODI topped up"),
    "a top-up re-salt must say which litres it dosed");
  assert(!html.includes("Your own top-up:"), "no what-if row mid-run");
  noPlaceholders(html, "top-up run story");
  runBlob.doseGuide = { ...runBlob.doseGuide, run: { available: false, grams: null, gPerL: null }, runDoseLitres: 0 };
  const reSalt = await mixingPanel({ batch: { state: "salting", litres: 35 } }, runBlob);
  reSalt._activeTab = "mixing";
  const reHtml = reSalt._mixingTab();
  assert(reHtml.includes("needed no new salt"), "a re-salt with nothing fresh must say no salt was owed");
  noPlaceholders(reHtml, "re-salt run story");
  // A plain full run reads as before.
  runBlob.doseGuide = { ...runBlob.doseGuide, run: { available: true, grams: 1365, gPerL: 39.0 }, runDoseLitres: 35, runTopUp: false };
  const fullRun = await mixingPanel({ batch: { state: "salting", litres: 35 } }, runBlob);
  fullRun._activeTab = "mixing";
  const fullHtml = fullRun._mixingTab();
  assert(fullHtml.includes("mixing now took roughly") && !fullHtml.includes("topped up"), "a full run keeps its plain line");
});

test("a live fill to full says it stops itself; settings carries the stored stop", async () => {
  const live = await mixingPanel({ layout: "single" }, summaryBlob({ layout: "single", levels: singleLevels(),
    rodi: { ...SINGLE_RODI, draw: { litres: 30.9, destination: "mix", toFull: true, openEnded: false, litresDone: 12.3, percent: 40, minutesLeft: 121 } } }));
  live._activeTab = "mixing";
  const html = live._mixingTab();
  assert(html.includes("12.3 L of 30.9 L") && html.includes("filling to full by the rate, it stops itself"),
    "a live fill to full must say so");
  assert(html.includes('data-action="mixing-rodi-stop"'), "a live fill to full keeps its Stop");
  noPlaceholders(html, "live fill to full");
  const panel = await mixingPanel();
  const body = panel._mixingSettingsBody(mixConfig({ rodi: { rateLph: 9.21, fillCapMin: 240, fillStop: "timed" } }));
  assert(body.includes('data-field="fillStop"'), "settings lost the fill stop field");
  assert(/value="timed"[^>]*selected/.test(body), "the stored timed stop must be selected in settings");
  const floatBody = panel._mixingSettingsBody(mixConfig({ rodi: { rateLph: 9.21, fillCapMin: 240 } }));
  assert(/value="float"[^>]*selected/.test(floatBody), "an unset stop must default to the float valve in settings");
});

// --- §33 the keeper's measure — jugs, beakers, scoops (0.7.188) ------------------

// The same rows as MEASURE_TABLE in test_mixing.py: the JS mirror and the Python
// must say the same words for the same grams.
const MEASURE_TABLE = [
  [1205, "jug", 1000, 1100, "1 level jug + about 100 ml"],
  [1365, "jug", 1000, 1100, "1 level jug + about 240 ml"],
  [2200, "jug", 1000, 1100, "2 level jugs"],
  [47, "jug", 1000, 1100, "about 40 ml in your jug"],
  [3, "jug", 1000, 1100, "under 10 ml in your jug"],
  [1099, "jug", 1000, 1100, "1 level jug"],
  [580, "beaker", 250, 290, "2 level beakers"],
  [600, "beaker", 250, 290, "2 level beakers + about 20 ml"],
  [1450, "glass", 250, 290, "5 level glasses"],
  [300, "box", 250, 290, "1 level box + about 10 ml"],
];

test("the panel's measure maths cannot drift from mixing.py — same rows, same words", async () => {
  const panel = await mixingPanel();
  for (const [grams, label, ml, gEach, text] of MEASURE_TABLE) {
    const out = panel._mixingMeasure(grams, { label, ml, gramsPerMeasure: gEach, estimated: false });
    assert(out && out.text === text, `${grams} g in a ${ml} ml ${label}: expected "${text}", got "${out && out.text}"`);
  }
  const py = fs.readFileSync(path.join(ROOT, "custom_components", "openreef", "mixing.py"), "utf8");
  const pyRows = [...py.matchAll(/\((\d+), "(\w+)", (\d+), (\d+), "([^"]+)"\)/g)]
    .map((m) => [Number(m[1]), m[2], Number(m[3]), Number(m[4]), m[5]]);
  // The Python suite keeps its table in test_mixing.py — read it there.
  const pyTest = fs.readFileSync(path.join(ROOT, "tests", "test_mixing.py"), "utf8");
  const rows = [...pyTest.matchAll(/\((\d+), "(\w+)", (\d+), (\d+), "([^"]+)"\)/g)]
    .map((m) => [Number(m[1]), m[2], Number(m[3]), Number(m[4]), m[5]]);
  assert(rows.length === MEASURE_TABLE.length, `the Python table has ${rows.length} rows, this one ${MEASURE_TABLE.length}`);
  rows.forEach((row, i) => assert(row.join("|") === MEASURE_TABLE[i].join("|"), `row ${i} differs from the Python table: ${row}`));
  assert(pyRows.length === 0, "mixing.py must not carry test rows");
  const density = Number(py.match(/SALT_BULK_DENSITY_G_PER_ML\s*=\s*([\d.]+)/)?.[1]);
  assert(density > 0.8 && density < 1.5, `could not read SALT_BULK_DENSITY_G_PER_ML: ${density}`);
  assert(panel._mixingMeasureEstimateG(1000) === Math.round(1000 * density)
    && panel._mixingMeasureEstimateG(250) === Math.round(250 * density),
    "the panel's density estimate drifted from the Python");
  assert(panel._mixingMeasure(0, { label: "jug", ml: 1000, gramsPerMeasure: 1100 }) === null
    && panel._mixingMeasure(100, null) === null
    && panel._mixingMeasure(100, { label: "jug", ml: 1000, gramsPerMeasure: 0 }) === null,
    "no grams or no measure must say nothing");
  assert(panel._mixingMeasure(1365, { label: "jug", ml: 1000, gramsPerMeasure: 1100, estimated: true }).estimated === true,
    "the estimate flag must ride along");
});

test("a jug keeper reads every dose in jugs — and is told when the jug is an estimate", async () => {
  const measure = { label: "jug", ml: 1000, gramsPerMeasure: 1100, gPerMl: 1.1, estimated: true };
  const withM = (grams, text) => ({ available: true, grams, gPerL: 39.0,
    measure: { text, wholes: 0, remainderMl: 0, totalMl: 0, estimated: true } });
  const blob = summaryBlob({ batch: { status: "ready", contents: "salt", litres: 15, remainingLitres: 15, loggedPpt: 35 } });
  blob.saltMeasure = measure;
  blob.doseGuide = { full: withM(1950, "1 level jug + about 770 ml"), fullLitres: 50, heldLitres: 15,
    topUp: withM(1365, "1 level jug + about 240 ml"), topUpLitres: 35, standingRodi: null,
    run: null, runLitres: 0, runDoseLitres: 0, runTopUp: false, fresh: null, freshLitres: 0 };
  const saltCfg = (gEach) => ({ brand: "nyos_pure", targetPpt: 35, mixHours: 0, customGPerL: 0,
    measure: { mode: "measure", label: "jug", ml: 1000, gramsPerMeasure: gEach } });
  const panel = await mixingPanel({ batch: { state: "ready" }, salt: saltCfg(0) }, blob);
  panel._activeTab = "mixing";
  const html = panel._mixingTab();
  assert(html.includes("1950 g</strong> (39.0 g/L; ≈ 1 level jug + about 770 ml)"), "the full batch must read in jugs");
  assert(html.includes("1365 g</strong> (≈ 1 level jug + about 240 ml) more salt"), "the top-up must read in jugs");
  assert(html.includes("estimated at 1100 g") && html.includes("weigh one on kitchen scales"),
    "an estimated jug must say so and ask to be weighed");
  assert(html.includes("level, not heaped"), "measures must be said to be level");
  // The what-if row prices the default 10 L live in jugs too: 390 g → about 350 ml.
  assert(html.includes("data-mixing-dose-whatif-measure") && html.includes("(≈ about 350 ml in your jug)"),
    "the what-if row must speak the jug");
  noPlaceholders(html, "jug keeper tab");
  // Weighed: the caveat flips to the keeper's own figure.
  blob.saltMeasure = { ...measure, gramsPerMeasure: 1150, estimated: false };
  const weighed = await mixingPanel({ batch: { state: "ready" }, salt: saltCfg(1150) }, blob);
  weighed._activeTab = "mixing";
  const weighedHtml = weighed._mixingTab();
  assert(weighedHtml.includes("holds 1150 g, as you weighed it") && !weighedHtml.includes("estimated at"),
    "a weighed jug must be credited, not estimated");
  // The run and fresh stories carry it; the legacy dose line too.
  const runBlob = summaryBlob({ batch: { status: "salting", contents: "salt", litres: 50, remainingLitres: 50,
    mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } } });
  runBlob.saltMeasure = measure;
  runBlob.doseGuide = { ...blob.doseGuide, run: withM(1365, "1 level jug + about 240 ml"), runLitres: 50, runDoseLitres: 35, runTopUp: true };
  const runPanel = await mixingPanel({ batch: { state: "salting", litres: 50 }, salt: saltCfg(0) }, runBlob);
  runPanel._activeTab = "mixing";
  assert(runPanel._mixingTab().includes("1365 g</strong> (≈ 1 level jug + about 240 ml) — the salt for the 35 L"),
    "the run story must read in jugs");
  const legacy = summaryBlob({ batch: { status: "idle" } });
  legacy.saltMeasure = measure;
  legacy.dose = withM(1950, "1 level jug + about 770 ml");
  delete legacy.doseGuide;
  const legacyPanel = await mixingPanel({ salt: saltCfg(0) }, legacy);
  legacyPanel._activeTab = "mixing";
  assert(legacyPanel._mixingTab().includes("1950 g</strong> (≈ 1 level jug + about 770 ml) (39.0 g/L)"),
    "an old summary's one dose line must read in jugs too");
  // Grams keepers: nothing changes.
  const plainBlob = summaryBlob({ batch: { status: "ready", contents: "salt", litres: 15, remainingLitres: 15, loggedPpt: 35 } });
  plainBlob.saltMeasure = null;
  plainBlob.doseGuide = { ...blob.doseGuide, full: { available: true, grams: 1950, gPerL: 39.0 },
    topUp: { available: true, grams: 1365, gPerL: 39.0 } };
  const plain = await mixingPanel({ batch: { state: "ready" } }, plainBlob);
  plain._activeTab = "mixing";
  const plainHtml = plain._mixingTab();
  assert(!plainHtml.includes("level jug") && !plainHtml.includes("not heaped") && !plainHtml.includes("≈"),
    "a grams keeper must see no measures");
  noPlaceholders(plainHtml, "grams keeper tab");
});

test("settings offers the measure, and the correction speaks it", async () => {
  const panel = await mixingPanel();
  let body = panel._mixingSettingsBody(mixConfig());
  assert(body.includes('data-field="mode"') && /value="grams"[^>]*selected/.test(body), "grams must be the default dose unit");
  assert(!body.includes('data-field="gramsPerMeasure"'), "the measure fields hide in grams mode");
  const salt = (measure) => ({ brand: "nyos_pure", targetPpt: 35, mixHours: 0, customGPerL: 0, measure });
  body = panel._mixingSettingsBody(mixConfig({ salt: salt({ mode: "measure", label: "beaker", ml: 250, gramsPerMeasure: 0 }) }));
  assert(body.includes('data-field="label"') && body.includes('data-field="ml"') && body.includes('data-field="gramsPerMeasure"'),
    "measure mode must offer its three fields");
  assert(/value="measure"[^>]*selected/.test(body), "the stored mode must be selected");
  assert(body.includes('value="beaker"') && body.includes('value="250"'), "the stored measure must fill the fields");
  assert(body.includes("estimated at ~275 g") && body.includes("weigh it once"), "the hint must show the beaker's estimate and how to fix it");
  body = panel._mixingSettingsBody(mixConfig({ salt: salt({ mode: "measure", label: "beaker", ml: 250, gramsPerMeasure: 290 }) }));
  assert(body.includes("holds 290 g, as you weighed it"), "a weighed beaker must be credited in settings");
  noPlaceholders(body, "measure settings");
  // The correction message carries the backend's own words for the measure.
  const p = await mixingPanel();
  p._render = () => {};
  p._callWS = async () => ({ correction: { status: "low", addGrams: 89, diluteLitres: null, addMeasure: { text: "about 80 ml in your jug" } } });
  await p._mixingAction({ type: "openreef/mixing_log_salinity", ppt: 33 });
  assert(p._mixingMessage === "Low — add about 89 g of salt (about 80 ml in your jug), let it dissolve, retest.", p._mixingMessage);
  p._callWS = async () => ({ correction: { status: "low", addGrams: 89, diluteLitres: null, addMeasure: null } });
  await p._mixingAction({ type: "openreef/mixing_log_salinity", ppt: 33 });
  assert(p._mixingMessage === "Low — add about 89 g of salt, let it dissolve, retest.", p._mixingMessage);
  p._callWS = async () => ({ correction: { status: "high", addGrams: null, diluteLitres: 2.3, addMeasure: null } });
  await p._mixingAction({ type: "openreef/mixing_log_salinity", ppt: 37 });
  assert(p._mixingMessage === "High — dilute with about 2.3 L of RODI and retest.", p._mixingMessage);
});

// --- §34 the Salt & mix card says the dose itself (0.7.189) -----------------------

test("the Salt & mix card states the dose for whatever the vessel holds — grams and the jug", async () => {
  const withM = (grams, text) => ({ available: true, grams, gPerL: 39.0,
    measure: { text, wholes: 0, remainderMl: 0, totalMl: 0, estimated: true } });
  const measure = { label: "jug", ml: 1000, gramsPerMeasure: 1100, gPerMl: 1.1, estimated: true };
  const saltCfg = { brand: "nyos_pure", targetPpt: 35, mixHours: 0, customGPerL: 0,
    measure: { mode: "measure", label: "jug", ml: 1000, gramsPerMeasure: 0 } };
  const vessels = (mixOver) => ({ rodi: { volumeLitres: 50, estimatedLitres: 40, levelSensorEntity: "" },
    mix: { volumeLitres: 35, estimatedLitres: 24.1, contents: "salt", freshLitres: 20, levelSensorEntity: "", ...mixOver } });
  const levels = (mixOver) => ({ rodi: { litres: 40, volumeLitres: 50, percent: 80, estimated: true },
    mix: { litres: 24.1, volumeLitres: 35, percent: 69, contents: "salt", freshLitres: 20, estimated: true, ...mixOver } });
  const baseGuide = { full: withM(1365, "1 level jug + about 240 ml"), fullLitres: 35, heldLitres: 24.1,
    topUp: withM(426, "about 390 ml in your jug"), topUpLitres: 10.9, standingRodi: null,
    run: null, runLitres: 0, runDoseLitres: 0, runTopUp: false, fresh: withM(780, "about 710 ml in your jug"), freshLitres: 20 };
  const cardSlice = (h) => h.slice(h.indexOf('id="or-mixing-vessel"'), h.indexOf('id="or-mixing-filters"'));
  // Topped up: the fresh litres' own dose, on the card.
  const topped = summaryBlob({ batch: { status: "idle", contents: "salt", remainingLitres: 24.1 }, levels: levels() });
  topped.saltMeasure = measure; topped.doseGuide = baseGuide;
  let panel = await mixingPanel({ vessels: vessels(), salt: saltCfg }, topped);
  panel._activeTab = "mixing";
  let card = cardSlice(panel._mixingTab());
  assert(card.includes('data-mixing-vessel-dose'), "the card lost its dose line");
  assert(card.includes("Salt &amp; mix needs roughly <strong>780 g</strong> (≈ about 710 ml in your jug) — the dose for the 20.0 L of fresh RODI"),
    `the topped-up card must state the fresh dose in grams and jugs: ${card}`);
  assert(!card.includes("the dose guide has the grams"), "the card must not point at the guide any more");
  noPlaceholders(card, "topped-up dose line");
  // RODI on hand: the straight dose for what stands.
  const rodi = summaryBlob({ batch: { status: "idle", contents: "rodi", remainingLitres: 40 },
    levels: levels({ litres: 40, percent: 100, contents: "rodi", freshLitres: 0 }) });
  rodi.saltMeasure = measure;
  rodi.doseGuide = { ...baseGuide, fresh: null, freshLitres: 0, topUp: null, topUpLitres: 0, heldLitres: 40,
    standingRodi: withM(1560, "1 level jug + about 420 ml") };
  panel = await mixingPanel({ vessels: vessels({ estimatedLitres: 40, contents: "rodi", freshLitres: 0 }), salt: saltCfg }, rodi);
  panel._activeTab = "mixing";
  card = cardSlice(panel._mixingTab());
  assert(card.includes("Salt &amp; mix needs roughly <strong>1560 g</strong> (≈ 1 level jug + about 420 ml) for the 40.0 L of RODI"),
    "RODI on hand must state its straight dose");
  // Heating a top-up run: the dose waits for temperature, and says which litres it is for.
  const heating = summaryBlob({ batch: { status: "heating", contents: "salt", litres: 24.1, remainingLitres: 24.1,
    stages: ["heating", "salting", "ready", "storing"] }, levels: levels() });
  heating.saltMeasure = measure;
  heating.doseGuide = { ...baseGuide, fresh: null, freshLitres: 20, run: withM(780, "about 710 ml in your jug"), runLitres: 24.1, runDoseLitres: 20, runTopUp: true };
  panel = await mixingPanel({ vessels: vessels(), salt: saltCfg, batch: { state: "heating", litres: 24.1 } }, heating);
  panel._activeTab = "mixing";
  card = cardSlice(panel._mixingTab());
  assert(card.includes("Once at temperature, add roughly <strong>780 g</strong> (≈ about 710 ml in your jug) — the dose for the 20.0 L of fresh RODI topped up"),
    "heating must say the dose waits for temperature and which litres it is for");
  assert(card.includes("topped-up saltwater to temperature"), "heating a top-up run must not call the water RODI");
  // Salting a plain run: this run's salt, for all the litres.
  const salting = summaryBlob({ batch: { status: "salting", contents: "salt", litres: 35, remainingLitres: 35,
    mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } }, levels: levels({ litres: 35, percent: 100, freshLitres: 0 }) });
  salting.saltMeasure = null;
  salting.doseGuide = { ...baseGuide, fresh: null, freshLitres: 0, run: { available: true, grams: 1365, gPerL: 39.0 }, runLitres: 35, runDoseLitres: 35, runTopUp: false };
  panel = await mixingPanel({ vessels: vessels({ estimatedLitres: 35, freshLitres: 0 }), batch: { state: "salting", litres: 35 } }, salting);
  panel._activeTab = "mixing";
  card = cardSlice(panel._mixingTab());
  assert(card.includes("This run's salt: roughly <strong>1365 g</strong> for the 35.0 L."), `a plain run must state its dose without a jug: ${card}`);
  assert(!card.includes("≈"), "a grams keeper sees no measure on the card");
  // A re-salt with nothing fresh: no new salt, said plainly.
  salting.doseGuide = { ...salting.doseGuide, run: { available: false, grams: null, gPerL: null }, runDoseLitres: 0, runTopUp: true };
  panel = await mixingPanel({ vessels: vessels({ estimatedLitres: 35, freshLitres: 0 }), batch: { state: "salting", litres: 35 } }, salting);
  panel._activeTab = "mixing";
  assert(cardSlice(panel._mixingTab()).includes("No new salt to add"), "a 0 g re-salt must say no salt is owed");
  // No brand figure (custom blend without g/L): the card says so instead of a number.
  topped.doseGuide = { ...baseGuide, full: { available: false, grams: null, gPerL: null }, fresh: { available: false, grams: null, gPerL: null, measure: null } };
  panel = await mixingPanel({ vessels: vessels(), salt: saltCfg }, topped);
  panel._activeTab = "mixing";
  card = cardSlice(panel._mixingTab());
  assert(card.includes("No dose figure yet"), "a missing brand figure must be said, never guessed");
  noPlaceholders(card, "no-figure dose line");
  // Empty vessel and a stored batch: no dose line at all.
  const empty = await mixingPanel();
  empty._activeTab = "mixing";
  assert(!cardSlice(empty._mixingTab()).includes("data-mixing-vessel-dose"), "an empty vessel has no dose to state");
  const stored = await mixingPanel({ batch: { state: "storing", litres: 40 } },
    summaryBlob({ batch: { status: "storing", contents: "salt", litres: 40, remainingLitres: 40, loggedPpt: 35 } }));
  stored._activeTab = "mixing";
  assert(!cardSlice(stored._mixingTab()).includes("data-mixing-vessel-dose"), "a stored batch has no dose to state");
});

// --- §35 Mix now — the stir on demand (0.7.190) -----------------------------------

test("Mix now sits beside the stir schedule — and steps aside while the pumps run", async () => {
  const storing = (over = {}) => summaryBlob({ batch: { status: "storing", contents: "salt", litres: 40,
    remainingLitres: 40, circulating: false, nextCirculateAt: "", ...over } });
  const still = await mixingPanel({ batch: { state: "storing", type: "salt", litres: 40 } }, storing());
  still._activeTab = "mixing";
  let html = still._mixingTab();
  assert(html.includes('data-action="mixing-stir-now"') && html.includes(">Mix now<"), "quiet storage lost Mix now");
  assert(/stir 10 min every 6 h/.test(html), "the cadence line must stay beside the button");
  const stirring = await mixingPanel({ batch: { state: "storing", type: "salt", litres: 40 } },
    storing({ circulating: true, stirMinutesLeft: 7 }));
  stirring._activeTab = "mixing";
  html = stirring._mixingTab();
  assert(html.includes("Stirring now") && html.includes("about 7 min left"), "a live burst must say how long is left");
  assert(!html.includes('data-action="mixing-stir-now"'), "Mix now must step aside while the pumps run");
  noPlaceholders(html, "stirring card");
  // An old summary without the minutes still reads cleanly.
  const oldStir = await mixingPanel({ batch: { state: "storing", type: "salt", litres: 40 } }, storing({ circulating: true }));
  oldStir._activeTab = "mixing";
  html = oldStir._mixingTab();
  assert(html.includes("running their burst.") && !html.includes("min left"), "no minutes means no minutes");
  noPlaceholders(html, "stirring card without minutes");
  // Circulation off: Mix now still offered, and the line says the burst length.
  const off = await mixingPanel({ batch: { state: "storing", type: "salt", litres: 40 },
    storage: { circulateEveryH: 0, circulateForMin: 15, retestAfterDays: 7 } }, storing());
  off._activeTab = "mixing";
  html = off._mixingTab();
  assert(html.includes("Storage circulation is off") && html.includes("Mix now still runs the pumps for 15 min")
    && html.includes('data-action="mixing-stir-now"'), "circulation off must still offer a one-off stir");
  // A ready batch gets it too; idle and salting never do.
  const ready = await mixingPanel({ batch: { state: "ready", type: "salt", litres: 40 } },
    summaryBlob({ batch: { status: "ready", contents: "salt", litres: 40, remainingLitres: 40, circulating: false, nextCirculateAt: "" } }));
  ready._activeTab = "mixing";
  assert(ready._mixingTab().includes('data-action="mixing-stir-now"'), "a ready batch lost Mix now");
  const idle = await mixingPanel();
  idle._activeTab = "mixing";
  assert(!idle._mixingTab().includes("mixing-stir-now"), "an empty vessel offered a stir");
  const salting = await mixingPanel({ batch: { state: "salting", litres: 40 } },
    summaryBlob({ batch: { status: "salting", contents: "salt", litres: 40, remainingLitres: 40,
      mix: { percent: 50, hoursLeft: 1.0, testUnlocked: false } } }));
  salting._activeTab = "mixing";
  assert(!salting._mixingTab().includes("mixing-stir-now"), "a salting run offered a stir its pumps already give");
  // The tap calls the command, nothing else.
  const calls = [];
  still._render = () => {};
  still._callWS = async (msg) => { calls.push(msg); return {}; };
  await still._mixingAction({ type: "openreef/mixing_stir_now" });
  assert(calls.length === 1 && calls[0].type === "openreef/mixing_stir_now", "Mix now must call mixing_stir_now");
});

runTests();
