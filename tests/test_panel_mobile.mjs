/**
 * The mobile pass: phone layout contracts that regress silently.
 *
 * Every case here pins something that WAS broken on a real iPhone 15 Pro Max
 * and that no other suite would notice, because the failures are layout, not
 * logic — the panel renders "fine", it is just unusable:
 *
 *   - the tab list was fourteen full-width buttons, 787px of chrome on a 932px
 *     screen, so no card was reachable without scrolling past the whole menu;
 *   - every settings section defaulted open, making that page a 25,000px scroll;
 *   - a two-class selector (.manual-batch-row.has-unit) quietly outranked the
 *     phone tier's single-class reset and kept its desktop three-column grid,
 *     squeezing a label into 50px.
 *
 * The stylesheet lives in a JS template literal, so these read it as text. That
 * is deliberate: the point is to catch a future edit that drops the phone
 * override or reintroduces the specificity trap, and only the source shows that.
 *
 * Run standalone:  node tests/test_panel_mobile.mjs
 */

import { assert, assertEqual, makePanel, runTests, test } from "./_panel_harness.mjs";

// --- stylesheet helpers ----------------------------------------------------

/** Split the sheet into its @media blocks by brace matching (regex cannot). */
function mediaBlocks(css) {
  const blocks = [];
  let i = 0;
  while ((i = css.indexOf("@media", i)) !== -1) {
    const open = css.indexOf("{", i);
    if (open === -1) break;
    const query = css.slice(i + 6, open).trim();
    let depth = 1;
    let j = open + 1;
    for (; j < css.length && depth > 0; j++) {
      if (css[j] === "{") depth++;
      else if (css[j] === "}") depth--;
    }
    blocks.push({ query, body: css.slice(open + 1, j - 1) });
    i = j;
  }
  return blocks;
}

/** Media blocks that apply at or below `px` wide — i.e. the phone/tablet tiers. */
function tiersUpTo(css, px) {
  return mediaBlocks(css).filter((b) => {
    const m = /max-width:\s*(\d+)px/.exec(b.query);
    return m && Number(m[1]) <= px;
  });
}

async function sheet() {
  const panel = await makePanel({});
  return panel._styles();
}

// --- the nav rail ----------------------------------------------------------

test("phones get a scrolling nav rail, not a wall of stacked buttons", async () => {
  const css = await sheet();
  const rail = tiersUpTo(css, 1024).find((b) => /\.tabs\s*\{[^}]*overflow-x:\s*auto/.test(b.body));
  assert(rail, "no phone/tablet tier turns .tabs into a horizontal scroller");
  const rule = /\.tabs\s*\{([^}]*)\}/.exec(rail.body)[1];
  assert(/display:\s*flex/.test(rule), "the rail must be a flex row, not the desktop grid");
  assert(/flex-wrap:\s*nowrap/.test(rule), "wrapping would rebuild the wall it replaces");
  assert(/position:\s*sticky/.test(rule), "the rail stays reachable down a long page");
  // A grid template surviving here would fight the flex layout.
  const chip = /\.tabs button\s*\{([^}]*)\}/.exec(rail.body);
  assert(chip && /flex:\s*0 0 auto/.test(chip[1]), "chips must not shrink to fit — that is the wall again");
  assert(chip && /min-height:\s*4\dpx/.test(chip[1]), "chips need a finger-sized target");
});

test("the active chip is scrolled back into view after a re-render", async () => {
  const panel = await makePanel({});
  const active = { offsetLeft: 900, offsetWidth: 100 };
  const rail = {
    scrollWidth: 1500, clientWidth: 400, scrollLeft: 0,
    querySelector: (sel) => (sel === "button.active" ? active : null),
  };
  panel.shadowRoot = { querySelector: (sel) => (sel === ".tabs" ? rail : null) };
  panel._keepActiveTabInView();
  // Centred: 900 - (400 - 100) / 2
  assertEqual(rail.scrollLeft, 750, "active chip should be centred in the rail");

  // A chip near the left edge must not scroll to a negative offset.
  rail.scrollLeft = 0;
  active.offsetLeft = 10;
  panel._keepActiveTabInView();
  assertEqual(rail.scrollLeft, 0, "no negative scroll for the first chip");
});

test("the desktop grid is left alone — nothing to scroll, nothing to move", async () => {
  const panel = await makePanel({});
  const rail = {
    scrollWidth: 1200, clientWidth: 1200, scrollLeft: 42,
    querySelector: () => ({ offsetLeft: 800, offsetWidth: 100 }),
  };
  panel.shadowRoot = { querySelector: () => rail };
  panel._keepActiveTabInView();
  assertEqual(rail.scrollLeft, 42, "an unscrollable grid must not be touched");
});

test("a missing tab strip never throws", async () => {
  const panel = await makePanel({});
  panel.shadowRoot = { querySelector: () => null };
  panel._keepActiveTabInView();  // must not throw
  panel.shadowRoot = { querySelector: () => ({ scrollWidth: 900, clientWidth: 400, querySelector: () => null }) };
  panel._keepActiveTabInView();  // no active chip yet
});

// --- Home Assistant's own menu --------------------------------------------

test("a button opens Home Assistant's menu, only when Home Assistant shows none", async () => {
  const panel = await makePanel({});
  let there = null;
  panel.toggleAttribute = (name, on) => { assertEqual(name, "data-ha-menu", "the attribute the sheet reads"); there = on; };
  const shown = (narrow, hass) => { panel._hass = { dockedSidebar: "auto", ...hass }; panel.narrow = narrow; return there; };
  assertEqual(shown(true, {}), true, "on a phone Home Assistant hides its menu, and this is the way to it");
  assertEqual(shown(false, {}), false, "its menu is on show as a strip of icons");
  assertEqual(shown(false, { dockedSidebar: "docked" }), false, "its menu is on show");
  assertEqual(shown(false, { dockedSidebar: "always_hidden" }), true, "a computer whose owner has hidden the menu");
  assertEqual(shown(true, { kioskMode: true }), false, "a kiosk has no menu to open");
  assertEqual(shown(true, { auth: { external: { config: { hasSidebar: true } } } }), false, "the app around it has a menu of its own");
  // A change of Home Assistant's own setting arrives with hass, not with narrow.
  panel._narrow = false; panel._config = null;
  panel._subscribeConfigEvents = panel._renderLoading = panel._loadConfig = () => {};
  panel.hass = { dockedSidebar: "always_hidden" };
  assertEqual(there, true, "the menu was hidden while OpenReef was open");
});

test("the menu button is on every page, asks Home Assistant to open its menu, and keeps its corner", async () => {
  const panel = await makePanel({});
  assert(/<nav class="tabs">\s*<button class="ha-menu" data-action="ha-menu" aria-label=/.test(panel._tabs()), "it comes first in the row of page buttons, which every page has");
  const root = { innerHTML: "", addEventListener(type, fn) { if (type === "click") this.click = fn; } };
  panel.shadowRoot = root;
  panel._renderLoading();
  assert(root.innerHTML.includes('data-action="ha-menu"'), "a page that is stuck loading needs the way out most");
  const sent = [];
  panel._eventsAttached = false;
  panel.addEventListener = () => {};
  panel.dispatchEvent = (event) => sent.push(event);
  panel._attachEvents();
  const button = { dataset: { action: "ha-menu" }, closest: () => button, matches: () => false };
  await root.click({ target: button, preventDefault() {}, stopPropagation() {} });
  assertEqual(sent.length, 1, "one press, one event");
  assertEqual(sent[0].type, "hass-toggle-menu", "what Home Assistant listens for, 2026.2 to 2026.12");
  assert(sent[0].bubbles && sent[0].composed, "it has to leave the panel's shadow root to be heard");

  const css = bare(await sheet());
  assert(/display:\s*none/.test(baseRule(css, ".ha-menu") || ""), "hidden unless it is wanted");
  const box = baseRule(css, ":host([data-ha-menu]) .ha-menu");
  assert(px(box, "width") >= 44 && px(box, "height") >= 44, "a finger needs 44px");
  const rail = lastPhoneRule(css, ":host([data-ha-menu]) .tabs .ha-menu", "position");
  assert(/position:\s*sticky;\s*left:/.test(rail?.body || ""), "the page buttons slide sideways on a phone, and it must not go with them");
  // Centred in what the pinned button leaves: 900 - 48 - (400 - 48 - 100) / 2
  const strip = { scrollWidth: 1500, clientWidth: 400, scrollLeft: 0,
    querySelector: (sel) => (sel === ".ha-menu" ? { offsetWidth: 48 } : { offsetLeft: 900, offsetWidth: 100 }) };
  panel.shadowRoot = { querySelector: () => strip };
  panel._keepActiveTabInView();
  assertEqual(strip.scrollLeft, 726, "the active page button must not sit under the menu button");
});

// --- settings sections -----------------------------------------------------

function withViewport(matches, fn) {
  const real = globalThis.matchMedia;
  globalThis.matchMedia = () => ({ matches });
  try { return fn(); } finally { globalThis.matchMedia = real; }
}

test("settings sections default closed on a phone, open on a desktop", async () => {
  const panel = await makePanel({});
  panel._settingsSections = {};
  assertEqual(withViewport(true, () => panel._settingsSectionOpen("profile")), false,
    "an untouched section must start closed on a phone");
  assertEqual(withViewport(false, () => panel._settingsSectionOpen("profile")), true,
    "desktop behaviour is unchanged");
});

test("an explicit choice beats the viewport default in both directions", async () => {
  const panel = await makePanel({});
  panel._settingsSections = { profile: true, dosing: false };
  // A deep-link writes true before rendering; it must survive the phone default.
  assertEqual(withViewport(true, () => panel._settingsSectionOpen("profile")), true,
    "a deep-linked section stays open on a phone");
  assertEqual(withViewport(false, () => panel._settingsSectionOpen("dosing")), false,
    "a section the user closed stays closed");
});

test("no matchMedia (server-side or an old webview) falls back to open", async () => {
  const panel = await makePanel({});
  panel._settingsSections = {};
  const real = globalThis.matchMedia;
  globalThis.matchMedia = undefined;
  try {
    assertEqual(panel._settingsSectionOpen("profile"), true, "unknown viewport must not hide settings");
  } finally { globalThis.matchMedia = real; }
});

// --- the specificity trap --------------------------------------------------

test("the phone tier resets .manual-batch-row.has-unit by name, not by hope", async () => {
  const css = await sheet();
  const tiers = tiersUpTo(css, 700);
  const reset = tiers.some((b) =>
    /\.manual-batch-row\s*,\s*\.manual-batch-row\.has-unit\s*\{[^}]*grid-template-columns:\s*1fr/.test(b.body));
  assert(reset,
    "a bare .manual-batch-row reset loses to the two-class .has-unit rule above it; name both");
});

test("phone touch targets clear the finger threshold", async () => {
  const css = await sheet();
  const tiers = tiersUpTo(css, 700);
  const sized = (selector, min) => tiers.some((b) => {
    const m = new RegExp(`${selector}\\s*\\{([^}]*)\\}`).exec(b.body);
    if (!m) return false;
    const px = /(?:min-height|height|width):\s*(\d+)px/.exec(m[1]);
    return px && Number(px[1]) >= min;
  });
  assert(sized("\\.coral-swatch", 32), "coral swatches rendered at 26px — below a fingertip");
  assert(sized("\\.inline-btn", 32), "inline Go buttons rendered 104x22");
});

// --- the full-screen diagram ----------------------------------------------

test("full screen is a portrait-phone rotation, and only there", async () => {
  const css = await sheet();
  const rotate = mediaBlocks(css).find((b) =>
    /orientation:\s*portrait/.test(b.query) && /rotate\(90deg\)/.test(b.body));
  assert(rotate, "no portrait rule rotates the full-screen scene onto the long axis");
  assert(/max-width:\s*(\d{3})px/.test(rotate.query),
    "rotation must stay bounded to phones — a sideways iPad is not the fix");
  // Rotating a box sized to the OTHER axis is what makes it fill the screen.
  assert(/width:\s*100dvh/.test(rotate.body) && /height:\s*100dvw/.test(rotate.body),
    "the rotated svg must be sized against the swapped axes");
});

test("the full-screen stage outranks the panel chrome but never Reef Pulse", async () => {
  const css = await sheet();
  const rule = /\.panel\.diagram-stage\.is-full\s*\{([^}]*)\}/.exec(css);
  assert(rule, "no .is-full stage rule");
  assert(/position:\s*fixed/.test(rule[1]) && /inset:\s*0/.test(rule[1]), "full screen must cover the viewport");
  assert(/aspect-ratio:\s*auto/.test(rule[1]), "the 16/10 stage ratio has to be released to fill the screen");
  const z = Number(/z-index:\s*(\d+)/.exec(rule[1])[1]);
  const pulseZ = Number(/\.pulse-root\s*\{[^}]*z-index:\s*(\d+)/.exec(css)[1]);
  assert(z < pulseZ, `full screen (${z}) must sit below Reef Pulse (${pulseZ})`);
  assert(z > 100, "z-index must clear Home Assistant's own chrome, like the Pulse root does");
});

test("the Diagram tab offers full screen, and the overlay carries its own exit", async () => {
  const panel = await makePanel({
    equipment: { ret: { label: "Return", type: "return_pump", switch_entity_id: "switch.ret", armed: true } },
    diagram: { systemType: "sump", allowControls: true, layout: {} },
  });
  panel._hass = { states: { "switch.ret": { state: "on", attributes: {} } } };
  panel._diagramArranging = false;
  panel._pulseFocus = null;
  panel._coralFocus = null;

  panel._diagramFull = false;
  const normal = panel._diagramTab();
  assert(normal.includes('data-action="diagram-full"'), "no way into full screen from the tab");
  assert(!/class="panel diagram-stage\s+is-full/.test(normal), "stage must not start full screen");
  assert(!normal.includes("diag-full-close"), "no exit button while not full screen");

  panel._diagramFull = true;
  const full = panel._diagramTab();
  assert(/diagram-stage\s+is-full/.test(full), "full screen must mark the stage");
  assert(full.includes("diag-full-close"), "a full-screen overlay with no exit is a trap");
  assert(full.includes("diag-full-hint"), "the rotated view needs to explain itself");
});

test("Show all / Hide all reach every section that rendered, not just the stored ones", async () => {
  const panel = await makePanel({});
  panel._settingsSections = { profile: false };
  // Sections register themselves as they render.
  panel._settingsPanel("diagram", "Diagram", "", "");
  panel._settingsPanel("dosing", "Dosing", "", "");
  const ids = panel._allSettingsSectionIds().sort();
  assertEqual(ids, ["diagram", "dosing", "profile"],
    "an id with no stored default must still be reachable by Show all");
});

// --- a 360 px phone --------------------------------------------------------

/** A base rule's declarations: the first match outside every @media block. */
function baseRule(css, selector) {
  let base = css;
  for (const block of mediaBlocks(css)) base = base.replace(block.body, "");
  const escaped = selector.replace(/[.*+?^${}()|[\]\\>]/g, "\\$&");
  const hit = new RegExp(`(?:^|[};\\s])${escaped}\\s*\\{([^}]*)\\}`).exec(base);
  return hit ? hit[1] : null;
}

test("the test-entry grid never asks for more width than the phone has", async () => {
  const rule = baseRule(await sheet(), ".manual-batch-grid");
  assert(rule, "no .manual-batch-grid rule");
  const floor = /minmax\(\s*([^,]+(?:\([^)]*\))?)\s*,\s*1fr\s*\)/.exec(rule);
  assert(floor, "the grid's column floor was not found");
  // A bare 320px floor is wider than the card on a 360 px phone and pushes the page sideways.
  assert(/^min\(\s*320px\s*,\s*100%\s*\)$/.test(floor[1].trim()),
    `the column floor must give way to a narrow card, got ${floor[1]}`);
});

test("a chart cannot make its frame wider than the dialog", async () => {
  const rule = baseRule(await sheet(), ".chart-wrap");
  assert(rule, "no .chart-wrap rule");
  assert(/grid-template-columns:\s*minmax\(0,\s*1fr\)/.test(rule),
    "an auto column grows to the chart's own width and runs it off the card");
});

test("a long entity id stays inside the energy total card", async () => {
  const css = await sheet();
  const card = baseRule(css, ".energy-total-card");
  assert(card && /grid-template-columns:\s*minmax\(0,\s*1fr\)/.test(card),
    "the card's column must not grow to an unbreakable entity id");
  const note = baseRule(css, ".energy-total-card > small");
  assert(note && /overflow-wrap:\s*anywhere/.test(note),
    "the cost-source line must wrap an id that has no spaces");
});

test("the energy total card shows the whole of a sensor's name", async () => {
  // Every other reading's foot is one line with "…". That rule comes later in the sheet, so this one names both classes to win.
  const foot = baseRule(await sheet(), ".energy-total-card.live-stat .stat-foot small");
  assert(/white-space:\s*normal/.test(foot || "") && /overflow-wrap:\s*anywhere/.test(foot), "the name ends in … where it could wrap");
});

test("words keep off the coloured line beside them", async () => {
  const css = bare(await sheet());
  const card = baseRule(css, '.setting-card[style*="border-left"]');
  assert(card && Number(/padding:\s*\d+px \d+\w* \d+px (\d+)px/.exec(card)?.[1]) >= 8, "the water-change status words touch the line");
  // .warning is also the yellow button's class, which draws a box round the alert-history row.
  const row = baseRule(css, ".activity-item.warning");
  assert(row && Number(/padding:\s*\d+px (\d+)px/.exec(row)?.[1]) >= 8, "the words of a warning row touch its box");
});

test("every button that confirms has a style of its own", async () => {
  const { readFileSync } = await import("node:fs");
  const source = readFileSync(new URL("../custom_components/openreef/frontend/openreef-panel.js", import.meta.url), "utf8");
  const confirms = [...source.matchAll(/<button\b[^>]*data-action="[\w-]*confirm[\w-]*"[^>]*>/g)].map((m) => m[0]);
  assert(confirms.length >= 3, "the confirm buttons were not found");
  for (const button of confirms) assert(/class="[^"]+"/.test(button), `${button.slice(0, 90)} is the browser's own grey button`);
});

// --- the strips: clock, home bar, cutout ----------------------------------
//
// The second phone pass. On an iPhone 15 Pro Max the clock strip is 59px and
// the home bar 34px, and every full-screen layer started at the very top: the
// cross that closes Present sat under the battery. These read the sheet the
// same way as the cases above, so that a later edit which drops the room, or
// adds a layer without it, fails here and not on somebody's phone.

const SIDES = ["top", "right", "bottom", "left"];
const bare = (css) => css.replace(/\/\*[\s\S]*?\*\//g, "");

/** Every innermost rule in sheet order as { selectors, body }; tiers flattened. */
function rules(css) {
  const out = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(bare(css)))) {
    const selectors = m[1].split(",").map((part) => part.trim()).filter(Boolean);
    if (selectors.length && !selectors[0].startsWith("@")) out.push({ selectors, body: m[2], at: m.index });
  }
  return out;
}
const rulesFor = (css, selector) => rules(css).filter((r) => r.selectors.includes(selector));
/** The sheet in order, as stretches outside any @media (query "") and the blocks between them. */
function stretches(css) {
  const out = [];
  let rest = bare(css);
  for (const block of mediaBlocks(rest)) {
    const at = rest.indexOf(`@media ${block.query}`);
    out.push({ query: "", body: rest.slice(0, at) }, block);
    rest = rest.slice(rest.indexOf(block.body, at) + block.body.length + 1);
  }
  return [...out, { query: "", body: rest }];
}
/** Every rule an upright phone reads, in sheet order: those for every screen, the tablet tiers and the phone's own. */
const phoneRules = (css) => stretches(css).filter((b) => !b.query || /^\(max-width: \d+px\)$/.test(b.query) || tiersUpTo(`@media ${b.query} {${b.body}}`, 700).length)
  .flatMap((b) => rules(b.body).map((r) => ({ ...r, query: b.query })));
/** Every rule a tablet or a computer reads, whatever its width: those for every screen, and the block at the end. */
const NOT_A_PHONE = "(min-width: 1001px), (min-width: 701px) and (min-height: 451px), (min-width: 701px) and (pointer: fine)";
const bigRules = (css) => stretches(css).filter((b) => !b.query || b.query === NOT_A_PHONE)
  .flatMap((b) => rules(b.body).map((r) => ({ ...r, query: b.query })));
const lastBigRule = (css, selector, property) => bigRules(css)
  .filter((r) => r.selectors.includes(selector) && new RegExp(`(?<![-\\w])${property}:`).test(r.body)).pop();
const lastPhoneRule = (css, selector, property) => phoneRules(css)
  .filter((r) => r.selectors.includes(selector) && new RegExp(`(?<![-\\w])${property}:`).test(r.body)).pop();
const px = (body, property) => {
  const m = new RegExp(`(?<![-\\w])${property}:\\s*(\\d+(?:\\.\\d+)?)px`).exec(body);
  return m ? Number(m[1]) : NaN;
};
const readsSides = (text, sides = SIDES) => sides.every((side) => text.includes(`var(--or-safe-${side}`));

async function betaSheet() {
  const { readFileSync } = await import("node:fs");
  const source = readFileSync(new URL("../custom_components/openreef/frontend/openreef-beta.js", import.meta.url), "utf8");
  return source.slice(source.indexOf("<style>", source.indexOf("_styles()")), source.lastIndexOf("</style>"));
}

test("the phone's strips are read in one place, Home Assistant's figure first", async () => {
  const css = bare(await sheet());
  for (const side of SIDES) {
    const defined = css.split(`--or-safe-${side}: var(--safe-area-inset-${side}, env(safe-area-inset-${side}, 0px));`).length - 1;
    assertEqual(defined, 1, `--or-safe-${side} must be Home Assistant's --safe-area-inset-${side} with env() behind it, defined once`);
  }
  assertEqual(css.split("env(").length - 1, SIDES.length,
    "a rule that reads env() itself gets 0 inside the phone app; read --or-safe-* instead");
  // The feedback button lives in its own sheet and inherits the four values.
  const beta = bare(await betaSheet());
  for (const m of beta.matchAll(/env\(safe-area-inset-(\w+)/g)) {
    assert(beta.slice(0, m.index).endsWith(`var(--or-safe-${m[1]}, `),
      `the feedback sheet reads env(safe-area-inset-${m[1]}) on its own; put --or-safe-${m[1]} in front of it`);
  }
});

test("every full-screen layer and window leaves room for the strips", async () => {
  const css = await sheet();
  // Where each fixed layer keeps its room. A new fixed layer has to be added
  // here, which is the point: it cannot ship without deciding.
  const room = {
    ".pulse-root": () => rulesFor(css, ".pulse-root").some((r) => /border-width:/.test(r.body) && readsSides(r.body)),
    ".modal": () => rulesFor(css, ".modal").filter((r) => /(?<![-\w])padding:/.test(r.body)).every((r) => readsSides(r.body)),
    ".panel.diagram-stage.is-full": () => readsSides(rulesFor(css, ".diag-full-close")[0].body, ["top", "right"])
      && rulesFor(css, ".diag-full-hint").some((r) => readsSides(r.body, ["bottom"])),
    ".page::before": () => /height:\s*var\(--or-safe-top\)/.test(rulesFor(css, ".page::before")[0].body),
  };
  const fixed = rules(css).filter((r) => /position:\s*fixed/.test(r.body)).flatMap((r) => r.selectors);
  assert(fixed.includes(".pulse-root") && fixed.includes(".modal"), "Present and the windows are the fixed layers this is about");
  for (const selector of fixed) {
    assert(room[selector], `${selector} is a new fixed layer: say where it leaves room for the strips`);
    assert(room[selector](), `${selector} does not leave room for all of the phone's strips`);
  }
  // A later rule that sets Present's border again would take the room away on a phone.
  for (const rule of rulesFor(css, ".pulse-root").filter((r) => /(?<![-\w])border(-width)?:/.test(r.body))) {
    assert(readsSides(rule.body), `a .pulse-root rule sets "${rule.body.trim().slice(0, 60)}" and drops the room for the strips`);
  }
  // The phone tier sets the window padding again; that override is where the room was lost.
  assert(rulesFor(css, ".modal").filter((r) => /(?<![-\w])padding:/.test(r.body)).length >= 2, "the phone tier's .modal padding went missing");
  const tall = lastPhoneRule(css, ".wizard", "max-height");
  assert(tall && readsSides(tall.body, ["top", "bottom"]), "a phone window must stop short of the clock strip and the home bar");
  // The full-screen camera is a window that pads itself.
  const cam = rulesFor(css, ".cam-fullscreen-modal .cam-dialog").filter((r) => /(?<![-\w])padding:/.test(r.body));
  assert(cam.length >= 2 && cam.every((r) => readsSides(r.body)), "the full-screen camera must pad by all four strips in every tier");
  const camClose = rulesFor(css, ".cam-fullscreen-modal .close");
  assert(camClose.length >= 2 && camClose.every((r) => readsSides(r.body, ["top", "right"])),
    "the full-screen camera's cross sits in the corner of the screen, so it needs the room itself");
  const beta = await betaSheet();
  assert(readsSides(rulesFor(beta, ".orb-scrim")[0].body), "the feedback window must clear the strips");
  assert(readsSides(rulesFor(beta, ".orb-fab")[0].body, ["bottom", "right"]), "the feedback button must clear the home bar");
});

test("a pinned bar stops under the clock strip, in every tier", async () => {
  const css = await sheet();
  const bars = [".notice.dirty-bar", ".settings-pinned", ".settings-save", ".sticky-save-warning", ".maint-notice", ".tabs",
    ":host([data-ha-menu]) .tabs .ha-menu"]; // held at the left of the page buttons, which pin themselves
  const sticky = [...new Set(rules(css).filter((r) => /position:\s*sticky/.test(r.body)).flatMap((r) => r.selectors))].sort();
  assertEqual(sticky.join(" "), [...bars].sort().join(" "), "a new pinned bar: add it here and give its top the strip");
  for (const rule of rules(css)) {
    if (!rule.selectors.some((selector) => bars.includes(selector))) continue;
    const top = /(?<![-\w])top:\s*([^;}]+)/.exec(rule.body);
    if (top) assert(top[1].includes("var(--or-safe-top)"), `${rule.selectors.join(", ")} pins at "${top[1].trim()}", which is behind the clock`);
  }
  // On a phone the nav rail is pinned too, 58px tall: a bar pins under it, not behind it.
  for (const bar of [".notice.dirty-bar", ".settings-save", ".sticky-save-warning"]) {
    const top = /(?<![-\w])top:\s*calc\((\d+)px \+ var\(--or-safe-top\)\)/.exec(lastPhoneRule(css, bar, "top")?.body || "");
    assert(top && Number(top[1]) >= 58, `${bar} pins behind the nav rail on a phone`);
  }
  // The jump row does not pin on a phone, and what it jumps to lands below the strip and the rail.
  assert(/display:\s*contents/.test(lastPhoneRule(css, ".settings-pinned", "display")?.body || ""), "the Settings jump row must scroll with the page on a phone");
  for (const target of [".settings-group", ".settings-section"]) {
    const margin = /scroll-margin-top:\s*calc\((\d+)px \+ var\(--or-safe-top\)\)/.exec(lastPhoneRule(css, target, "scroll-margin-top")?.body || "");
    assert(margin && Number(margin[1]) >= 58, `${target} is scrolled to behind the strip and the rail on a phone`);
  }
});

test("up to 1024px a bar that pins stops under the row of page buttons, not behind it", async () => {
  // On a tablet the jump row, the unsaved bar and the maintenance note all pinned at the top edge,
  // where the page buttons are pinned already and lie over them.
  const rail = tiersUpTo(bare(await sheet()), 1024).filter((b) => b.query === "(max-width: 1024px)").flatMap((b) => rules(b.body));
  const pad = /padding:\s*(\d+)px [^;]*?(\d+)px;/.exec(rail.find((r) => r.selectors.includes(".tabs") && /position:\s*sticky/.test(r.body)).body);
  const tall = Number(pad[1]) + px(rail.find((r) => r.selectors.includes(".tabs button")).body, "min-height") + Number(pad[2]);
  for (const bar of [".notice.dirty-bar", ".settings-pinned", ".settings-save", ".maint-notice"]) {
    const top = /(?<![-\w])top:\s*calc\((\d+)px \+ var\(--or-safe-top\)\)/.exec(rail.filter((r) => r.selectors.includes(bar)).pop()?.body || "");
    assert(top && Number(top[1]) >= tall, `${bar} pins at ${top?.[1]}px on a tablet, behind page buttons ${tall}px tall`);
  }
  for (const target of [".settings-group", ".settings-section"]) {
    const margin = /scroll-margin-top:\s*calc\((\d+)px/.exec(rail.find((r) => r.selectors.includes(target))?.body || "");
    assert(margin && Number(margin[1]) >= tall + 44, `${target} is scrolled to behind the page buttons and the jump row`);
  }
});

test("the note that says there are changes carries the Save, and never covers the jump row", async () => {
  const panel = await makePanel({});
  panel._settingsGroups = () => [{ id: "home", icon: "", label: "Home", sections: () => [] }];
  panel._configDirty = true;
  const html = panel._settings();
  const note = /<div class="[^"]*sticky-save-warning[^"]*">[\s\S]*?<\/div>/.exec(html)?.[0] || "";
  assert(/<button class="primary[^"]*" data-action="save"/.test(note), "the Save in the heading scrolls away while the note stays");
  const pinned = html.slice(html.indexOf('<div class="settings-pinned">'), html.indexOf("settings-group"));
  assert(pinned.includes("sticky-save-warning") && pinned.includes("settings-jump"), "two bars that pin on their own lie over each other");
  panel._configDirty = false;
  assert(!panel._settings().includes("sticky-save-warning"), "nothing to save, nothing to say");
});

test("the page adds only the room its container has not kept", async () => {
  const css = bare(await sheet());
  for (const side of SIDES) {
    assert(css.includes(`--or-gap-${side}: max(0px, var(--or-safe-${side}) - var(--or-held-${side}, 0px));`),
      `--or-gap-${side} must be the strip less what the container holds`);
  }
  const page = rulesFor(css, ".page").find((r) => /min-height/.test(r.body)).body;
  assert(SIDES.every((side) => page.includes(`var(--or-gap-${side})`)), "the page must add the missing room on all four sides");
  const panel = await makePanel({});
  const measure = (top, bottomGap, scrolled = 0) => {
    const set = {};
    panel.getBoundingClientRect = () => ({ top: top - scrolled, left: 0, right: 430, bottom: 2000 - scrolled });
    panel.style = { getPropertyValue: (name) => set[name] || "", setProperty: (name, value) => { set[name] = value; } };
    const realDocument = globalThis.document;
    globalThis.document = { ...realDocument, documentElement: { clientWidth: 430, scrollHeight: 2000 + bottomGap } };
    globalThis.scrollY = scrolled;
    try { panel._measureHeldRoom(); } finally { globalThis.document = realDocument; delete globalThis.scrollY; }
    return set;
  };
  // A Home Assistant that pads the panel by the strips: nothing left to add.
  const padded = measure(59, 34);
  assertEqual(padded["--or-held-top"], "59px", "the container's top room");
  assertEqual(padded["--or-held-bottom"], "34px", "the container's bottom room");
  // An older one that does not: the page has to leave all of it.
  const bareHost = measure(0, 0);
  assertEqual(bareHost["--or-held-top"], "0px", "no room held at the top");
  assertEqual(bareHost["--or-held-bottom"], "0px", "no room held at the bottom");
  // Measured with the page scrolled, the answer is the same.
  const scrolled = measure(59, 34, 300);
  assertEqual(scrolled["--or-held-top"], "59px", "the container's top room, measured while scrolled");
  assertEqual(scrolled["--or-held-bottom"], "34px", "the container's bottom room, measured while scrolled");
  // The container can change after the panel is drawn, so it is measured again when it does.
  const seen = [];
  const realObserver = globalThis.ResizeObserver;
  globalThis.ResizeObserver = class { constructor(again) { this.again = again; } observe(el) { seen.push([el, this.again]); } disconnect() {} };
  try {
    const fresh = await makePanel({});
    fresh._heldRoomObserver = null;
    for (const name of ["_attachEvents", "_renderLoading", "_loadConfig", "_subscribeConfigEvents"]) fresh[name] = () => {};
    let measured = 0;
    fresh._measureHeldRoom = () => { measured += 1; };
    const realWindow = globalThis.window;
    globalThis.window = { ...(realWindow || {}), setInterval: () => 1, clearInterval() {}, addEventListener() {}, removeEventListener() {} };
    try { fresh.connectedCallback(); } finally { globalThis.window = realWindow; }
    assert(seen.some(([el]) => el === fresh), "the panel must watch its own box for changes");
    const before = measured;
    seen.find(([el]) => el === fresh)[1]();
    assertEqual(measured, before + 1, "a change to the box must measure the room again");
  } finally { globalThis.ResizeObserver = realObserver; }
});

// --- light mode -----------------------------------------------------------

test("the browser is told once that OpenReef is dark", async () => {
  // With Home Assistant in light mode, Chrome drew a date box's calendar dark on dark and a number
  // box's arrows white. The feedback window is inside the panel and inherits this.
  const panel = await makePanel({});
  const css = bare(panel._styles());
  assert(/(?<![-\w])color-scheme:\s*dark/.test(baseRule(css, ":host") || ""), "the lists, ticks and scroll bars follow Home Assistant's light mode");
  const { readFileSync } = await import("node:fs");
  const source = readFileSync(new URL("../custom_components/openreef/frontend/openreef-panel.js", import.meta.url), "utf8");
  assertEqual(source.match(/color-scheme:\s*\w+/g).length, 1, "said once, for everything");
  // Home Assistant's colours for words and lines turn dark in light mode.
  const host = baseRule(css, ":host");
  for (const name of new Set([...source.matchAll(/var\((--(?:secondary-text|divider|primary-text|card-background)-color)/g)].map((m) => m[1]))) {
    assert(host.includes(`${name}:`), `${name} is Home Assistant's, and dark on dark in light mode`);
  }
});

// --- fingers and the keyboard ---------------------------------------------

test("close buttons are 44px on a phone, and the Present cross can be seen", async () => {
  const css = await sheet();
  for (const selector of [".close", ".pulse-close", ".pulse-focus-close"]) {
    const rule = lastPhoneRule(css, selector, "width");
    assert(rule, `no phone tier sizes ${selector}`);
    assert(px(rule.body, "width") >= 44 && px(rule.body, "height") >= 44, `${selector} is under 44px on a phone`);
    assert(/max-height:\s*\d+px\)\s*and\s*\(pointer:\s*coarse\)/.test(rule.query),
      `${selector}: a phone on its side is wider than the phone tiers, so the tier must also match by height`);
  }
  const faint = Number(/opacity:\s*([\d.]+)/.exec(rulesFor(css, ".pulse-close")[0].body)[1]);
  const phone = Number(/opacity:\s*([\d.]+)/.exec(lastPhoneRule(css, ".pulse-close", "opacity").body)[1]);
  assert(faint < 0.5, "the wall keeps its faint cross");
  assert(phone >= 0.8, "on a phone the Present cross is the way out and has to be seen");
  // Close, Share and Arrange are stacked in one corner: 44px each, and apart.
  const tops = [".pulse-close", ".pulse-close.pulse-share", ".pulse-close.pulse-arrange"].map((s) => px(rulesFor(css, s)[0].body, "top"));
  assert(tops[1] - tops[0] >= 50 && tops[2] - tops[1] >= 50, "Share and Arrange must stay clear of the 44px cross above them");
  assert(px(rulesFor(css, ".diag-full-close")[0].body, "width") >= 44, "the full-screen diagram's cross is 44px everywhere");
  const beta = await betaSheet();
  const icon = rules(mediaBlocks(bare(beta)).filter((b) => b.query.startsWith("(max-width: 700px)")).map((b) => b.body).join("")).filter((r) => r.selectors.includes(".orb-icon"));
  icon.unshift(rulesFor(beta, ".orb-icon")[0]);
  assert(icon.length === 2 && px(icon[1].body, "width") >= 44 && px(icon[1].body, "height") >= 44,
    "the feedback window's cross must be 44px in a phone rule that comes after the base rule, or the base rule wins");
});

test("no box is under 16px on a phone, so an iPhone does not zoom into it", async () => {
  const css = await sheet();
  const rule = phoneRules(css).find((r) => r.selectors.includes("select") && r.selectors.includes("textarea"));
  assert(rule, "no phone tier sizes the words in input, select and textarea");
  assert(/font-size:\s*16px\s*!important/.test(rule.body), "under 16px an iPhone zooms in and stays zoomed; !important beats the per-field sizes");
  const input = rule.selectors.find((selector) => selector.startsWith("input"));
  const left = (input || "x").replace(/:not\(\[type="(checkbox|radio|range|color)"\]\)/g, "");
  assertEqual(left, "input", "only boxes with no words in them may be left out");
  assert(/max-height:\s*\d+px\)\s*and\s*\(pointer:\s*coarse\)/.test(rule.query), "a phone on its side zooms too");
  // The desktop keeps its own sizes: the base rule inherits and sets nothing.
  assert(/button, input, select \{ font: inherit; \}/.test(css), "the base rule must stay as it is");
  const box = rulesFor(await betaSheet(), ".orb-input");
  assert(box.length === 2 && px(box[1].body, "font-size") >= 16, "the feedback window's boxes must be 16px on a phone");
});

test("a window's rows keep their own height, on a phone and on a laptop", async () => {
  // Stretched rows made giant buttons on a phone, and a row that scrolls sideways (a wide table)
  // shrank to nothing. In a window 660px tall on a laptop the camera picture lay over its buttons.
  const css = await sheet();
  for (const last of [lastPhoneRule, lastBigRule]) {
    const rule = last(css, ".wizard", "align-content");
    assert(rule && /align-content:\s*start/.test(rule.body), "rows must not stretch to fill a tall window");
    assert(/grid-auto-rows:\s*max-content/.test(rule.body), "a row must keep its content's height");
  }
  assert(/max-height:/.test(lastBigRule(css, ".cam-dialog:not(.cam-dialog-fullscreen) .cam-stage", "max-height")?.body || ""),
    "a camera picture as tall as the window leaves its buttons below the fold");
  assert(/grid-template-rows:\s*minmax\(0, 1fr\)/.test(lastBigRule(css, ".cam-stage", "grid-template-rows")?.body || ""),
    "a camera picture taller than its frame, full screen or not, loses its bottom edge");
});

test("a finger drag stays on the layer it starts on, and a window is above the feedback button", async () => {
  const css = await sheet();
  const layers = [".modal", ".pulse-root", ".pulse-focus", ".panel.diagram-stage.is-full"];
  for (const layer of layers) {
    for (const last of [lastPhoneRule, lastBigRule]) {
      const rule = last(css, layer, "touch-action");
      assert(rule && /touch-action:\s*none/.test(rule.body) && /overscroll-behavior:\s*contain/.test(rule.body),
        `a drag on ${layer} scrolls the page behind it`);
    }
  }
  const beta = await betaSheet();
  const scrim = rulesFor(beta, ".orb-scrim").pop().body;
  assert(/touch-action:\s*none/.test(scrim) && /overscroll-behavior:\s*contain/.test(scrim), "a drag on the feedback window scrolls the page behind it");
  // The round feedback button floats over every page; a window fills a phone and must cover it.
  const fab = Number(/z-index:\s*(\d+)/.exec(rulesFor(beta, ".orb-fab")[0].body)[1]);
  const [phoneModal, modal] = [lastPhoneRule, lastBigRule].map((last) => Number(/z-index:\s*(\d+)/.exec(last(css, ".modal", "z-index")?.body || "")?.[1]));
  assertEqual(phoneModal, modal, "a window sits at one height on every screen");
  assert(modal > fab, `a window (z-index ${modal}) must be above the feedback button (${fab}), which otherwise covers its buttons`);
  const scrimZ = Number(/z-index:\s*(\d+)/.exec(rulesFor(beta, ".orb-scrim")[0].body)[1]);
  assert(scrimZ > modal, "the feedback window itself must still open above a window");
});

test("Present's data wall follows its head on every screen", async () => {
  // The head grows with a long tank name or an alert; at a fixed distance the wall slid over it.
  const css = await sheet();
  for (const read of [phoneRules(css), bigRules(css)]) {
    const column = read.find((r) => r.selectors.includes(".pulse-root:has(> .pulse-wall)") && /flex-direction:\s*column/.test(r.body));
    assert(column, "no rule lays Present out as a column when it has a data wall");
    const wall = read.find((r) => r.selectors.includes(".pulse-root:has(> .pulse-wall) > .pulse-wall") && /position:\s*relative/.test(r.body));
    assert(wall && /inset:\s*auto/.test(wall.body) && /min-height:\s*0/.test(wall.body), "the wall must take the room under the head and scroll inside it");
    const head = read.find((r) => r.selectors.includes(".pulse-root:has(> .pulse-wall) > .pulse-head") && /position:\s*relative/.test(r.body));
    assert(head, "the head must be in the column, so the wall starts under it");
  }
  assert(/align-content:\s*safe center/.test(lastBigRule(css, ".pulse-wall", "align-content")?.body || ""), "a wall taller than a laptop loses its top, and cannot be scrolled to it");
  const upright = mediaBlocks(bare(css)).filter((b) => b.query === "(max-aspect-ratio: 1/1)").flatMap((b) => rules(b.body));
  assert(upright.some((r) => r.selectors.includes(".pulse-root.pulse-merged > .pulse-diagram-zone") && /position:\s*relative/.test(r.body)),
    "on an upright tablet the ring, Share and Arrange lie over Command Centre's tiles");
});

test("a long name on a Present tile is not broken inside a word", async () => {
  // Two tiles across, the name shared its line with "in range" and lost: TEMPERATUR, E.
  const css = await sheet();
  assert(/flex-wrap:\s*wrap/.test(lastPhoneRule(css, ".pulse-tile-head", "flex-wrap")?.body || ""), "the state must be free to drop under the name");
  assert(/white-space:\s*nowrap/.test(lastPhoneRule(css, ".pulse-tile-head .pill", "white-space")?.body || ""), "the state itself stays on one line");
});

test("a settings card stacks what does not fit side by side on a phone", async () => {
  // The card hides what sticks out of it, so the page never slides: the words just stop at its edge.
  const css = await sheet();
  for (const selector of [".alert-history .activity-item", ".grid.four:has(> .manual-schedule-card)"]) {
    const rule = lastPhoneRule(css, selector, "grid-template-columns");
    assert(/grid-template-columns:\s*minmax\(0, 1fr\)/.test(rule?.body || ""), `${selector} is not one column on a phone`);
  }
  assert(/overflow-wrap:\s*anywhere/.test(lastPhoneRule(css, "code", "overflow-wrap")?.body || ""), "a long file name cannot wrap, and pushes its card wide");
});

test("two mode editors share a row only when both fit", async () => {
  // A tablet with Home Assistant's menu open is over 900px wide and has no room for two.
  const panel = await makePanel({});
  const rule = baseRule(panel._styles(), ".grid.mode-editors");
  const least = /auto-fit, minmax\(min\(100%, max\((\d+)px,/.exec(rule || "");
  assert(least, "the mode editors run off their card when it is narrow");
  // A 1280 laptop: less 256px of menu, a scroll bar, and the page's, the section's and its own edges.
  assert(Number(least[1]) * 2 + 16 <= 1280 - 256 - 15 - 48 - 38, "with Home Assistant's menu open a small laptop stacks them, half the width empty");
  assert(/flex-wrap:\s*wrap/.test(lastBigRule(panel._styles(), ".mode-editors .mode-timer-card", "flex-wrap")?.body || ""), "the timer row needs 440px side by side, and runs off an editor of 400");
  assert(panel._modePreviewSettings.toString().includes("grid mode-editors"), "the mode editors are not in that grid");
});

test("one long plug name does not push a page, a window or a card wide", async () => {
  // switch.smart_switch_0011223344556677889900aabbccddee_outlet_1 is one word. A grid with no
  // column set grows to fit it, and everything beside it on the page then runs off the screen.
  const css = await sheet();
  assert(/overflow-wrap:\s*break-word/.test(baseRule(css, ":host") || ""), "a long name spills over what is beside it");
  for (const selector of [".device-energy-card", ".mode-confirm-row div", ".pulse-focus-card"]) {
    assert(/grid-template-columns:\s*minmax\(0, 1fr\)/.test(baseRule(css, selector) || ""), `${selector} grows as wide as the longest name in it`);
  }
  for (const selector of [".card-head > div:first-child", ".dosing-card-head > :first-child"]) {
    const rule = baseRule(css, selector) || "";
    assert(/min-width:\s*0/.test(rule) && /overflow-wrap:\s*anywhere/.test(rule), `${selector} pushes the pill beside it off the card`);
  }
  assert(/white-space:\s*nowrap/.test(baseRule(css, ".dosing-card-head > strong:last-child") || ""), "a reading and its unit split over two lines");
  assert(/white-space:\s*normal/.test(baseRule(css, ".pulse-focus-row.is-name em") || ""), "the plug's name cannot wrap in Present's equipment card");
});

test("a switch that is on keeps its knob off its word", async () => {
  // Moved by a set distance, the knob landed on "On" and "Enabled" wherever the switch was wider or narrower.
  const css = await sheet();
  assert(/\.control-switch\.on, \.arm-switch\.on \{[^}]*flex-direction:\s*row-reverse/.test(css), "the knob must go to the other end of the switch");
  assert(!/(?:control|arm)-switch\.on (?:span|strong)[^{]*\{[^}]*translate/.test(css), "a set distance puts the knob on the word");
});

test("a tablet keeps a heading and its buttons side by side", async () => {
  // The tier for 900px and under stacks them in a stretched column: every pill became a bar.
  const css = await sheet();
  const tablet = stretches(css).filter((b) => !b.query || b.query === NOT_A_PHONE || Number(/^\(max-width: (\d+)px\)$/.exec(b.query)?.[1]) >= 800).flatMap((b) => rules(b.body));
  for (const selector of [".topbar", ".section-head", ".card-head", ".settings-section-head"]) {
    const last = tablet.filter((r) => r.selectors.includes(selector) && /flex-direction:/.test(r.body)).at(-1);
    assert(/flex-direction:\s*row/.test(last?.body || ""), `${selector} stacks at 800px`);
  }
});

test("a very wide monitor gets a page in the middle, and lines short enough to read", async () => {
  const css = await sheet();
  const page = lastBigRule(css, ".page", "padding-left")?.body || "";
  for (const side of ["left", "right"]) {
    assert(new RegExp(`padding-${side}:[^;]*\\(100% - 1820px\\) / 2`).test(page), `the page has no widest size on the ${side}`);
    assert(new RegExp(`padding-${side}:[^;]*--or-gap-${side}`).test(page), `the page forgets the strip a screen keeps on its ${side}`);
  }
  assert(/:is\(\.page, \.modal\) :is\(p, small, li\) \{[^}]*max-width:\s*100ch/.test(css), "a sentence runs the whole width of the monitor");
  assert(/max-width:\s*none/.test(lastBigRule(css, ".cam-dialog-fullscreen", "max-width")?.body || ""), "a full-screen camera is a column in the middle of a monitor");
  assert(/width:\s*min\(100%, calc\(74vh \* 1\.6\)\)/.test(lastBigRule(css, ".panel.diagram-stage:not(.is-full)", "width")?.body || ""), "the diagram is no wider than its height allows, and sits against the left edge");
});

test("a tablet pressed with a finger gets a phone's sizes for what closes, saves and switches", async () => {
  const css = await sheet();
  const touch = stretches(css).filter((b) => /^\(pointer: coarse\) and \(min-width: 1001px\)/.test(b.query)).flatMap((b) => rules(b.body));
  for (const selector of [".close", ".pulse-close", ".pulse-focus-close"]) {
    const rule = touch.find((r) => r.selectors.includes(selector));
    assert(rule && px(rule.body, "width") >= 44 && px(rule.body, "height") >= 44, `${selector} is under 44px on a touch tablet`);
  }
  for (const selector of ["button.primary", "button.secondary", "button.danger-text", '[data-action="heater-reset-confirm"]']) {
    assert(touch.some((r) => r.selectors.includes(selector) && px(r.body, "min-height") >= 44), `${selector} is under 44px on a touch tablet`);
  }
  const finger = mediaBlocks(bare(await betaSheet())).filter((b) => b.query === "(pointer: coarse)").flatMap((b) => rules(b.body));
  const cross = finger.find((r) => r.selectors.includes(".orb-icon"));
  assert(cross && px(cross.body, "width") >= 44 && px(cross.body, "height") >= 44, "the feedback window's cross is under 44px on a touch tablet");
});

await runTests();
