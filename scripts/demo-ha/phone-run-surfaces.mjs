// What the phone run-through opens: everything an owner can open in OpenReef, and where they
// open it from. phone-run.mjs opens each one on each phone and measures it; `--list` prints
// this list. `open` gets helpers: tab(id), act(action, data), press(selector), state(js),
// eval(js), details(), wait(ms), waitFor(selector). In state() and eval(), `p` is the panel.
//
// The made-up tank (site/public/demo/fixtures.json, plus madeUp() below) has every feature
// switched on, so every page exists. A state that changes a page's shape is its own entry.
//
// When the panel gains a page, a settings section, a setup step, a window or a Present face,
// add it here. `missing()` at the bottom is run in the page and fails the run-through if the
// panel has a page, a settings section, a setup step or a Present face that this list does not
// open, or draws a different number of windows than this list was written for.

const page = (id, from, extra = {}) => ({ id: `page:${id}`, from, layer: "page", open: (t) => t.tab(id), ...extra });
/** The same page with every disclosure on it opened. */
const opened = (id) => ({
  id: `page:${id}+open`, from: `${id} page, every "show more" opened`, layer: "page", shootEnd: true,
  open: async (t) => { await t.tab(id); await t.wait(250); await t.details(); },
});
const win = (id, from, open, extra = {}) => ({ id: `window:${id}`, from, layer: "window", shootEnd: true, open, ...extra });
const FIRST = {
  coral: "Object.keys(p._config.livestock.corals)[0]",
  jar: "Object.keys(p._config.nps.cultures.jars)[0]",
};

const PAGES = [
  page("mission", "Home chip in the nav rail"),
  page("diagram", "Home › Diagram"),
  page("corals", "Home › Corals"),
  page("log", "Home › Log"),
  page("water", "Water chip in the nav rail"),
  page("awc", "Water › Water Change"),
  page("mixing", "Water › Mixing Station"),
  page("dosing", "Water › Dosing"),
  page("maintenance", "Water › Maintenance"),
  page("icp", "Water › ICP"),
  page("manual", "Water › Manual Tests"),
  page("feeding", "Feeding chip in the nav rail"),
  page("nps", "Feeding › NPS"),
  page("hatchery", "Feeding › Brine hatchery"),
  page("cultures", "Feeding › Cultures"),
  page("spawning", "Feeding › Spawning"),
  page("watch", "Watch chip in the nav rail"),
  page("cameras", "Watch › Cameras"),
  page("live", "Watch › Live Stats"),
  page("energy", "Watch › Energy"),
  page("vision", "Watch › Vision"),
  page("system", "System chip in the nav rail"),
  page("controls", "System › Controls"),
  page("settings", "System › Settings"),
];
const PAGE_IDS = PAGES.map((s) => s.id.slice(5));
const WITH_DISCLOSURES = ["mission", "awc", "mixing", "dosing", "maintenance", "icp", "manual", "nps", "hatchery", "cultures",
  "spawning", "cameras", "live", "energy", "vision", "controls", "corals"];

// Every section of Settings, opened on its own (a phone starts them all closed).
export const SETTINGS_SECTIONS = ["profile", "mission", "sensors", "manualTests", "maintenance", "mixing", "equipment", "modes",
  "alerts", "lighting", "leakResponse", "interlocks", "energy", "pulse", "system", "guide", "live-stats", "overlay", "diagram", "corals",
  "cooling", "dosing", "awc", "nps", "hatchery", "cultures", "cameras", "capture", "timelapse", "feedwatch", "vision",
  "small-screens", "backup"];
const settingsSection = (id) => ({
  id: `settings:${id}`, from: `Settings › ${id} › Show`, layer: "page", shootEnd: true,
  open: async (t) => {
    await t.tab("settings");
    await t.state(`for (const k of p._allSettingsSectionIds()) p._settingsSections[k] = false; p._settingsSections[${JSON.stringify(id)}] = true`);
    await t.eval(`p.shadowRoot.getElementById("or-section-${id}")?.scrollIntoView({ block: "start", behavior: "instant" })`);
  },
});

export const SETUP_STEPS = ["Profile", "Sensors", "Manual Tests", "Equipment", "Safety", "Review"];
const setupStep = (name, index) => win(`setup-${index + 1}-${name.toLowerCase().replace(/\s+/g, "-")}`,
  `Setup button in the header, step ${index + 1} of ${SETUP_STEPS.length}`,
  (t) => t.state(`p._setupOpen = true; p._setupStep = ${index}`));

// Present (Reef Pulse): each face, then each card a tap on the wall opens.
export const PULSE_FACES = ["datawall", "photoframe", "minimal", "diagram", "command"];
const present = (id, from, body, extra = {}) => ({
  id: `present:${id}`, from, layer: "pulse", settle: 700,
  open: async (t) => { await t.eval(body); await t.act("open-pulse"); }, ...extra,
});
/** `then` runs once the card is open; `first` runs before Present opens. */
const presentCard = (key, from, face = "datawall", name = key, { first, then } = {}) => ({
  id: `present-card:${name.replace(/[^a-z0-9+]+/gi, "-")}`, from, layer: "pulse-card", settle: 600, shootEnd: true,
  open: async (t) => {
    if (first) await first(t);
    await t.eval(`p._pulseDeviceFace = ${JSON.stringify(face)}`);
    await t.act("open-pulse");
    await t.wait(300);
    await t.eval(`p._openPulseFocus(${key.startsWith("=") ? key.slice(1) : JSON.stringify(key)})`);
    if (then) { await t.wait(200); await then(t); }
  },
});

// A job that is running, made up in the answers the panel is given. The clock in the page is
// fixed, so "three minutes ago" stays three minutes ago.
const at = (minutes) => `new Date(Date.now() + ${minutes} * 60000).toISOString()`;
const waterChange = (status, more = "") => (t) => t.answer("openreef/awc_summary",
  `Object.assign(a.state, { status: ${JSON.stringify(status)}, method: "sequential", targetLitres: 12, movedMl: { drain: 4200, fill: 0 }, startedAt: ${at(-3)}, legStartedAt: ${at(-3)}, legEndsAt: ${at(6)}${more} })`,
  "p._awcLoadSummary()");
const rodiDraw = (t) => t.answer("openreef/mixing_summary",
  `a.summary.rodi.draw = { active: true, destination: "store", litres: 20, litresDone: 7.5, minutesLeft: 125, openEnded: false, toFull: false }; a.summary.batch.status = "heating"`,
  "p._mixingLoadSummary(true)");
// Most of the tank's equipment ticked; with `holding`, a leak that holds it off, one plug of it
// still on and one not answering.
const leak = async (t, holding = true) => {
  await t.state(`const eq = Object.entries(p._config.equipment).filter(([, e]) => e.switch_entity_id);
    p._config.leakResponse = { enabled: true, waitSeconds: 10, stopMixing: true, stopDosing: true, hold: null,
      equipment: Object.fromEntries([...eq.map(([id, e]) => [id, e.label]), ["old_pump", "Old return pump"]]) }`);
  await t.answer("openreef/leak_status", `const p = window.__orRun.panel(); const eq = Object.entries(p._config.equipment).filter(([, e]) => e.switch_entity_id);
    a.rows = [...eq.map(([id, e], i) => ({ id, label: e.label, entityId: e.switch_entity_id, kind: e.type, would: ["switch_off", "switch_off", "already_off", "unavailable"][i % 4] })),
      { id: "old_pump", label: "Old return pump", entityId: "", kind: "", would: "gone" }];
    a.hold = ${holding} ? { since: ${at(-95)}, wet: [{ id: "water", label: "Water change leak sensor", entityId: "binary_sensor.leak", at: ${at(-95)} }],
      items: eq.map(([id, e], i) => ({ id, label: e.label, entityId: e.switch_entity_id, wasOn: true, offAt: ${at(-95)}, byHand: false, comesBack: i % 2 ? "at its next schedule window" : "", yours: i % 2 === 0 })),
      mixing: true, dosing: true, dosingRunning: [], resumes: ["Dosing follows its own schedule again."], waterChange: true, cannotClear: "Water change leak sensor is not answering, so OpenReef can't tell whether it is dry. If it is broken, take it off in Settings first." } : null`,
    "p._loadLeak()");
};
const feedbackView = (view) => ({
  id: `feedback:window+${view}`, from: `the feedback window once enrolled, its "${view}" view`, layer: "feedback", settle: 500, shootEnd: true,
  open: (t) => t.eval(`const fab = p.shadowRoot.querySelector("openreef-beta-fab");
    fab.shadowRoot.querySelector(".orb-fab").click();
    fab._state = { madeUp: true, enrolled: true, items: [{ id: "1", kind: "bug", title: "The dosing page shows the wrong unit after a save", status: "open", unread: true, createdAt: ${at(-900)}, replies: [] }],
      announcements: [{ id: "n1", title: "A new beta is out", body: "Thank you for testing. This one tidies the phone layout.", unread: true, publishedAt: ${at(-300)} }], settings: {} };
    fab._view = ${JSON.stringify(view)}; fab._render();`),
});

export const SURFACES = [
  ...PAGES,
  ...WITH_DISCLOSURES.map(opened),

  // ---- states that change a page's shape -----------------------------------------------------
  { id: "page:mission+messages", from: "any page, after a save and after a failure (the two messages under the header)", layer: "page",
    open: (t) => t.state(`p._message = "Settings saved. The controller picked up the new schedule and will apply it at the next window."; p._error = "Could not reach the doser: the device did not answer within 10 seconds. Nothing was changed."`) },
  { id: "page:mission+long-names", from: "Mission Control with a long tank and owner name", layer: "page",
    open: (t) => t.state(`p._config.tank.name = "The Really Rather Long Named Mixed Reef Display Tank"; p._config.tank.owner = "An owner with a very long name indeed, and a subtitle"; p._activeTab = "mission"`) },
  { id: "page:controls+alert", from: "Controls, with a leak alert showing and Feed mode running", layer: "page",
    open: async (t) => { await t.tab("controls"); await t.state(`p._config.mode = { ...(p._config.mode || {}), active: "feed", startedAt: new Date(Date.now() - 120000).toISOString(), endsAt: new Date(Date.now() + 480000).toISOString() }; p._error = "Leak sensor is wet: return pump held off."`); } },
  { id: "page:mission+leak", from: "any page, while a leak holds things off (the card under the header)", layer: "page",
    open: async (t) => { await t.tab("mission"); await leak(t); } },
  { id: "present:datawall+leak", from: "Present, while a leak holds things off", layer: "pulse", settle: 700,
    open: async (t) => { await leak(t); await t.eval(`p._pulseDeviceFace = "datawall"`); await t.act("open-pulse"); } },
  { id: "page:settings+leak-try", from: "Settings › When there's a leak › Try it", layer: "page", shootEnd: true,
    open: async (t) => {
      await leak(t, false);
      await t.tab("settings");
      await t.state(`for (const k of p._allSettingsSectionIds()) p._settingsSections[k] = false; p._settingsSections.leakResponse = true; p._healthSections["how-leak"] = true`);
      await t.eval(`p._tryLeak()`);
      await t.wait(200);
      await t.eval(`p.shadowRoot.getElementById("or-section-leakResponse")?.scrollIntoView({ block: "start", behavior: "instant" })`);
    } },
  { id: "page:corals+unsaved", from: "any page but Settings, with a change not yet saved (the pinned Save bar)", layer: "page",
    open: async (t) => { await t.tab("corals"); await t.state(`p._setDirty(true)`); } },
  { id: "page:settings+unsaved", from: "Settings, after changing a field (the unsaved-changes bar)", layer: "page",
    open: async (t) => { await t.tab("settings"); await t.state(`p._settingsSections.profile = true; p._setDirty(true)`); } },
  { id: "page:settings+all-open", from: "Settings › Show all", layer: "page", settle: 900,
    open: async (t) => { await t.tab("settings"); await t.state(`for (const k of p._allSettingsSectionIds()) p._settingsSections[k] = true`); } },
  ...SETTINGS_SECTIONS.map(settingsSection),

  // ---- full-screen views -----------------------------------------------------------------------
  { id: "fullscreen:diagram", from: "Diagram › Full screen", layer: "fullscreen", settle: 600,
    open: async (t) => { await t.tab("diagram"); await t.act("diagram-full"); } },
  { id: "page:diagram+arrange", from: "Diagram › Arrange", layer: "page", settle: 500,
    open: async (t) => { await t.tab("diagram"); await t.act("diagram-arrange"); } },
  win("diagram-coral", "Diagram › tap a coral", async (t) => { await t.tab("diagram"); await t.state(`p._coralFocus = ${FIRST.coral}`); }),
  win("camera", "Cameras › tap a camera", async (t) => { await t.tab("cameras"); await t.act("focus-camera", { id: "display" }); }, { settle: 700 }),
  win("camera-fullscreen", "Cameras › tap a camera › Full screen", async (t) => {
    await t.tab("cameras"); await t.act("focus-camera", { id: "display" }); await t.wait(300);
    await t.state(`p._cameraFullscreenFallback = true`);
  }, { settle: 700 }),
  win("recording", "Cameras › Recordings › tap a clip", async (t) => { await t.tab("cameras"); await t.act("open-recording", { id: "clip-1" }); }),
  win("feed-session", "Cameras › Feed watch › tap a feed", async (t) => { await t.tab("cameras"); await t.act("open-feed", { id: "feed-1" }); }, { settle: 700 }),

  // ---- the pop-up windows ------------------------------------------------------------------------
  ...SETUP_STEPS.map(setupStep),
  win("trend", "Mission Control or Live Stats › tap a reading", (t) => t.eval(`p._loadTrend("temp")`), { settle: 900 }),
  win("cooling", "Mission Control › Cooling headroom row", (t) => t.act("cooling-open"), { settle: 700 }),
  win("report", "Mission Control › Reef Report", (t) => t.act("report-open"), { settle: 900 }),
  win("awc-pumps", "Water Change › Pumps & calibration", async (t) => { await t.tab("awc"); await t.act("awc-pumps-open"); }),
  win("system-check", "Mission Control › System check", (t) => t.act("system-check-open")),
  win("reef-layer", "Diagram › Reef layer", async (t) => { await t.tab("diagram"); await t.act("coral-open"); }),
  win("coral-diary", "Corals › tap a coral", async (t) => { await t.tab("corals"); await t.eval(`window.__orRun.act("coral-diary-open", { id: ${FIRST.coral} })`); }, { settle: 700 }),
  win("coral-checkin", "Corals › a coral › Check in", async (t) => { await t.tab("corals"); await t.eval(`window.__orRun.act("coral-checkin-open", { id: ${FIRST.coral} })`); }),
  win("coral-feed", "Corals › Log a feed", async (t) => { await t.tab("corals"); await t.eval(`window.__orRun.act("coral-feed-open", { id: ${FIRST.coral} })`); }),
  win("culture-photo-index", "Cultures › a jar › Photo index", async (t) => { await t.tab("cultures"); await t.wait(400); await t.eval(`window.__orRun.act("cultures-index-open", { id: ${FIRST.jar} })`); }),
  win("brine-where-did-it-go", "Brine hatchery › Empty the container", async (t) => {
    await t.tab("hatchery"); await t.wait(300);
    await t.state(`p._brineResolve = { source: "container", fed: "", colony: "", discard: "", discardTyped: false, eggs: "", eggsInGrams: false, guided: false, error: "", busy: false }`);
  }),
  win("species-and-shelf", "NPS › Species & shelf", async (t) => { await t.tab("nps"); await t.act("nps-library-open"); }),
  win("manage-tasks", "Maintenance › Manage tasks", async (t) => { await t.tab("maintenance"); await t.act("maintenance-tasks-open"); }),
  win("mode-confirm", "Mission Control › Feed (the confirmation before a mode switches equipment)", (t) => t.state(`p._modeConfirm = "feed"`)),
  win("equipment-detail", "Controls or Energy › a device's Details, and Diagram › tap a device", async (t) => { await t.tab("controls"); await t.act("show-equipment-detail", { id: "return_pump" }); }),
  win("control-confirm", "Controls › a device's switch (the confirmation before it switches)", async (t) => { await t.tab("controls"); await t.state(`p._controlConfirm = "return_pump"`); }),

  // ---- windows in the states that change their shape --------------------------------------------
  win("report+error", "Reef Report when it could not be compiled", async (t) => { await t.act("report-open"); await t.wait(400); await t.state(`p._report.error = "Could not compile the report: the recorder did not answer. Try again in a minute."`); }),
  win("control-confirm+long-name", "a switch confirmation for a device with a long name", async (t) => {
    await t.tab("controls");
    await t.state(`p._config.equipment.return_pump.label = "Main display return pump (left-hand sump chamber, on the smart strip)"; p._controlConfirm = "return_pump"`);
  }),
  win("trend+keyboard-field", "a reading's window with its range picker in use", (t) => t.eval(`p._loadTrend("ph", "7d")`), { settle: 900 }),
  win("trend+hand-logged", "Manual Tests › a test's Trend (readings logged by hand)", async (t) => { await t.tab("manual"); await t.wait(300); await t.press('[data-action="show-manual-trend"]'); }, { settle: 700 }),
  win("brine-trace", "Brine hatchery › Empty the container, when only a trace is left", async (t) => {
    await t.tab("hatchery"); await t.wait(300);
    await t.state(`p._nps.summary.hatchery.resolve = { container: { remainingMl: 0.04, pastWindow: true, soaking: false } };
      p._brineResolve = { source: "container", fed: "", colony: "", discard: "", discardTyped: false, eggs: "", eggsInGrams: false, guided: false, error: "", busy: false }`);
  }),

  // ---- a job running: every Stop ---------------------------------------------------------------
  { id: "page:awc+running", from: "Water Change while a change is draining (its Stop)", layer: "page",
    open: async (t) => { await waterChange("draining")(t); await t.tab("awc"); } },
  { id: "page:awc+paused", from: "Water Change while a change is paused (Resume now, Stop)", layer: "page",
    open: async (t) => { await waterChange("paused", `, pausedReason: "Paused: the fresh saltwater reservoir reads empty. It resumes by itself when the float clears."`)(t); await t.tab("awc"); } },
  { id: "page:awc+fault", from: "Water Change after a safety fault (Acknowledge & clear)", layer: "page",
    open: async (t) => { await waterChange("fault", `, fault: "The leak sensor under the sump went wet during the fill leg.", leakStop: true`)(t); await t.tab("awc"); } },
  { id: "page:mixing+running", from: "Mixing Station while the RODI unit draws and a batch heats (Stop draw, Stop heating)", layer: "page",
    open: async (t) => { await rodiDraw(t); await t.tab("mixing"); await t.waitFor('[data-action="mixing-rodi-stop"]'); } },
  { id: "page:cultures+rodi-draw", from: "Cultures › a jar, while its RODI draw runs (Stop RODI draw)", layer: "page", shootEnd: true,
    open: async (t) => { await rodiDraw(t); await t.tab("cultures"); await t.wait(400); await t.details(); } },

  // ---- forms that open inside a page -----------------------------------------------------------
  { id: "page:live+mark", from: "Live Stats › Mark now (the box that names the mark)", layer: "page",
    open: async (t) => { await t.tab("live"); await t.state(`p._liveMarkOpen = true`); } },
  { id: "page:feeding+log", from: "Feeding › Log a feed (the form under the buttons)", layer: "page",
    open: async (t) => { await t.tab("feeding"); await t.wait(400); await t.act("feeding-overview-add"); } },
  { id: "page:feeding+food", from: "Feeding › Add a food", layer: "page",
    open: async (t) => { await t.tab("feeding"); await t.wait(400); await t.act("feeding-overview-food"); } },
  { id: "page:feeding+rotation", from: "Feeding › Set rotation", layer: "page",
    open: async (t) => { await t.tab("feeding"); await t.wait(400); await t.act("feeding-overview-rotation"); } },
  { id: "page:maintenance+row-open", from: "Maintenance › tap a job (it opens in place)", layer: "page",
    open: async (t) => { await t.tab("maintenance"); await t.wait(300); await t.press(".maint-row-main"); } },
  { id: "page:maintenance+undo", from: "Maintenance, just after logging a job (the note with Undo), with a change not yet saved", layer: "page",
    open: async (t) => { await t.tab("maintenance"); await t.state(`p._maintenanceNotice = { text: "Logged: clean the skimmer cup. Next due in 7 days.", undo: "made-up" }; p._setDirty(true)`); } },
  { id: "page:heater+reset", from: "a heater's health card › Heater replaced (the question before it relearns)", layer: "page",
    open: async (t) => { await t.tab("energy"); await t.wait(400); await t.details(); await t.press('[data-action="heater-reset"]'); } },

  // ---- the feedback window ---------------------------------------------------------------------
  { id: "feedback:window", from: "the round feedback button, bottom right of every page", layer: "feedback", settle: 700, shootEnd: true,
    open: (t) => t.eval(`p.shadowRoot.querySelector("openreef-beta-fab").shadowRoot.querySelector(".orb-fab").click()`) },
  ...["send", "list", "news", "settings"].map(feedbackView),

  // ---- Present ---------------------------------------------------------------------------------
  present("data-wall", "Present button, Data Wall face", `p._pulseDeviceFace = "datawall"`),
  present("photo-frame", "Present, Photo Frame face (live camera behind)", `p._pulseDeviceFace = "photoframe"`),
  present("minimal-night", "Present, Minimal Night face", `p._pulseDeviceFace = "minimal"`),
  present("living-diagram", "Present, Living Diagram face", `p._pulseDeviceFace = "diagram"`),
  present("command-centre", "Present, Command Centre face", `p._pulseDeviceFace = "command"`),
  present("timelapse", "Present with the timelapse backdrop", `p._pulseDeviceFace = ""; p._config.pulse = { ...p._config.pulse, backdrop: "timelapse" }`),
  present("living-diagram+arrange", "Present, Living Diagram › Arrange", `p._pulseDeviceFace = "diagram"; p._diagramArranging = true`),
  present("data-wall+alert", "Present with a critical alert showing", `p._pulseDeviceFace = "datawall"; p._pulseAlertState = () => ({ status: "critical", label: "Leak detected — return pump held off" })`),
  present("data-wall+long-name", "Present with a long tank name", `p._pulseDeviceFace = "datawall"; p._config.tank.name = "The Really Rather Long Named Mixed Reef Display Tank"`),
  present("data-wall+across-the-room", "Present, text sized for across the room", `p._pulseDeviceFace = "datawall"; p._config.pulse = { ...p._config.pulse, sizePreset: "far" }`),
  presentCard("health", "Present › tap the health ring"),
  presentCard("equipment", "Present › tap the equipment block"),
  presentCard("today", "Present › tap Today"),
  presentCard("insights", "Present › tap the insight card"),
  presentCard("modes", "Present › tap the mode chip (Feed, Maintenance, Running)"),
  presentCard("doser-station", "Present, Living Diagram › tap the dosing station", "diagram"),
  presentCard("awc-station", "Present, Living Diagram › tap the water-change station", "diagram"),
  presentCard("equip:return_pump", "Present, Living Diagram › tap a device", "diagram"),
  presentCard("sensor:temp", "Present › tap a reading"),
  presentCard(`="coral:" + ${FIRST.coral}`, "Present, Living Diagram › tap a coral", "diagram", "coral"),
  presentCard("modes", "Present › the mode chip › Feed (the plan, with Back and Apply)", "datawall", "modes+plan",
    { then: (t) => t.act("pulse-mode-pick", { id: "feed" }) }),
  presentCard("equip:return_pump", "Present, Living Diagram › a device › its switch, pressed once (Tap again to confirm)", "diagram", "equip:return_pump+confirm",
    { then: (t) => t.state(`p._pulseDiagArm = { id: "return_pump", at: Date.now() }`) }),
  presentCard("awc-station", "Present, Living Diagram › the water-change station while a change runs (Stop this water change)", "diagram", "awc-station+running",
    { first: waterChange("draining") }),
];

// Findings that are known and accepted, each with its reason. Keep this short: a rule here is
// something the run-through will stop telling you about.
export const ALLOWED = [];

/**
 * Data the recorded tank does not have, made up here: two cameras, a clip, a feed session and
 * the Vision page. It only ever lives in the browser.
 */
export function madeUp(fixtures) {
  const fx = structuredClone(fixtures);
  const cfg = fx.ws["openreef/get_config"].config;
  const at = fx.generatedAt;
  const picture = "data:image/svg+xml;utf8," + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 900"><rect width="1600" height="900" fill="#0b3550"/><circle cx="520" cy="560" r="170" fill="#c2410c"/><circle cx="1050" cy="610" r="130" fill="#7c3aed"/><rect y="760" width="1600" height="140" fill="#3f3a2e"/></svg>`);
  cfg.cameras = {
    display: { label: "Display tank", entity_id: "camera.showroom_display", enabled: true },
    sump: { label: "Sump and refugium camera", entity_id: "camera.showroom_sump", enabled: true },
  };
  for (const [id, name] of [["camera.showroom_display", "Display tank"], ["camera.showroom_sump", "Sump"]]) {
    fx.states[id] = { entity_id: id, state: "idle", attributes: { friendly_name: name, entity_picture: picture }, last_changed: at, last_updated: at };
  }
  cfg.captures = [
    { id: "clip-1", cameraId: "display", cameraLabel: "Display tank", label: "Feed mode started", trigger: "mode", timestamp: at, video: "clip-1.mp4", thumbnail: "clip-1.jpg", durationSeconds: 20 },
    { id: "clip-2", cameraId: "sump", cameraLabel: "Sump and refugium camera", label: "High water alarm", trigger: "alert", timestamp: at, video: "clip-2.mp4", thumbnail: "clip-2.jpg", durationSeconds: 20 },
  ];
  cfg.vision = { ...(cfg.vision || {}), enabled: true };
  cfg.feedWatch = { ...(cfg.feedWatch || {}), enabled: true, cameraId: "display" };
  fx.ws["openreef/leak_status"] = { sensors: [{ id: "water", label: "Water change leak sensor", entityId: "binary_sensor.leak", reading: "dry", state: "off" }],
    rows: [], mixing: "ready", dosing: "ready", waterChange: false, hold: null };
  fx.ws["openreef/list_feed_sessions"] = { baseUrl: "/openreef_captures", sessions: [
    { id: "feed-1", startedAt: at, endedAt: at, cameraId: "display", frameCount: 3, trigger: "feed" }] };
  fx.ws["openreef/list_feed_frames"] = { baseUrl: "/openreef_captures", frames: [
    { file: "feed-1/0001.jpg", timestamp: at }, { file: "feed-1/0002.jpg", timestamp: at }, { file: "feed-1/0003.jpg", timestamp: at }] };
  return fx;
}

/**
 * The same tank with the names real ones have. Home Assistant names a plug after its maker and
 * serial number, and an owner names things in full, so a name on a real phone is often one long
 * word with nowhere to break. The recorded tank's are all short, which hid a page that did not fit.
 */
export function longNames(fixtures) {
  const ID = /\b(sensor|switch|binary_sensor|camera|light|weather|number|input_boolean|input_number)\.([a-z][a-z0-9_]+)\b/g;
  const long = (text) => text.replace(ID, "$1.smart_switch_0011223344556677889900aabbccddee_$2_outlet_1");
  const walk = (value) => {
    if (typeof value === "string") return long(value);
    if (Array.isArray(value)) return value.map(walk);
    if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [long(k), walk(v)]));
    return value;
  };
  const fx = walk(fixtures);
  const cfg = fx.ws["openreef/get_config"].config;
  const named = (items, field) => { for (const item of Object.values(items || {})) if (item?.[field]) item[field] += " - Saltwater Mixing Station"; };
  named(cfg.equipment, "label");
  named(cfg.sensors, "label");
  for (const items of [cfg.dosing?.channels, cfg.consumables?.products, cfg.maintenance?.tasks, cfg.livestock?.corals,
    cfg.nps?.cultures?.jars, cfg.feeding?.foods]) { named(items, "label"); named(items, "name"); }
  // Gear that is switched but not metered, and totals that have a cost of their own.
  for (const id of ["ato", "skimmer"]) for (const key of ["power_entity_id", "energy_entity_id"]) cfg.equipment[id][key] = "";
  for (const key of ["daily", "weekly", "monthly"]) cfg.energy[`${key}_cost_entity_id`] = cfg.energy[`${key}_energy_entity_id`];
  return fx;
}

/**
 * Run in the page. What the panel has that this list does not open; an empty list is a pass.
 * It reads the panel's own registries, so a new page or section cannot be forgotten quietly.
 */
export const missing = ({ pages, settings, steps, faces, windows }) => `(() => {
  const p = window.__orRun.panel();
  const out = [];
  const have = (list, known, what) => { for (const id of list) if (!known.includes(id)) out.push(what + " " + id); };
  const groups = p._navGroups();
  have([...groups.map((g) => g.id === "home" ? "mission" : g.id), ...groups.flatMap((g) => g.pages.map(([id]) => id))], ${JSON.stringify(pages)}, "page");
  p._activeTab = "settings"; p._render();
  have(p._allSettingsSectionIds(), ${JSON.stringify(settings)}, "settings section");
  have(p._setupSteps(), ${JSON.stringify(steps)}, "setup step");
  have(Object.keys(p._pulseFaces()), ${JSON.stringify(faces)}, "Present face");
  const drawn = (p.constructor.toString().match(/<div class="modal/g) || []).length;
  if (drawn !== ${windows}) out.push("different count of pop-up windows (" + drawn + " in its source, ${windows} when this list was written), so a window");
  return out;
})()`;
// The panel's source draws 22 pop-up windows, and the "window:" entries above open each of them:
// setup, trend, cooling, report, awc-pumps, system-check, reef-layer, coral-diary, coral-checkin,
// coral-feed, culture-photo-index, brine-where-did-it-go, brine-trace, species-and-shelf,
// manage-tasks, mode-confirm, control-confirm, equipment-detail, diagram-coral, camera, recording
// and feed-session. A new window changes the count: open it above, then change the figure.
export const KNOWN = { pages: PAGE_IDS, settings: SETTINGS_SECTIONS, steps: SETUP_STEPS, faces: PULSE_FACES, windows: 22 };
