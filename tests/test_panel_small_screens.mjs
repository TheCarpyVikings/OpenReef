/**
 * The "Small screens" settings card: make a key, see it once, copy it, remove it.
 * And what an open panel does when a small screen logs something: it only reads.
 *
 * Run standalone:  node tests/test_panel_small_screens.mjs
 */

import { assert, assertEqual, makePanel, runTests, test } from "./_panel_harness.mjs";

const KEY = "openreef_made-up-key-for-this-test";
const desk = { id: "a1", name: "Desk <b>clock</b>", madeAt: "2026-06-01T10:00:00+00:00", usedAt: "" };

async function prep({ screens = [desk], admin = true, answers = {} } = {}) {
  const panel = await makePanel({ mode: {} });
  panel._smallScreens = { list: screens, max: 8, at: Date.now(), busy: false, name: "", made: null, copied: false, error: "" };
  panel._settingsSections = { "small-screens": true };
  panel._hass = { user: { is_admin: admin } };
  panel.renders = 0;
  panel._render = () => { panel.renders += 1; };
  panel._isEditingFormControl = () => false;
  panel.calls = [];
  panel._callWS = async (payload) => {
    panel.calls.push(payload);
    const answer = answers[payload.type];
    if (answer instanceof Error) throw answer;
    return answer;
  };
  return panel;
}

test("it says what a key can and can't do, and lists each screen", async () => {
  const panel = await prep();
  const html = panel._smallScreensSettings();
  assert(html.includes("look at your tank, tick off jobs and save test results. It can't switch anything or change a setting."));
  assert(html.includes("Desk &lt;b&gt;clock&lt;/b&gt;") && !html.includes("<b>clock"), "the name is escaped");
  assert(html.includes("not used yet") && html.includes('data-action="small-screen-remove" data-id="a1"'));
  panel._smallScreens.list = [{ ...desk, usedAt: "2026-06-02T10:00:00+00:00" }];
  assert(panel._smallScreensSettings().includes("last used "));
});

test("a new key is shown until Done, then nowhere, and never enters the config", async () => {
  const panel = await prep({ screens: [], answers: { "openreef/small_screens_create": { screen: { ...desk, name: "Desk" }, key: KEY } } });
  panel._smallScreens.name = " Desk ";
  await panel._smallScreenMake();
  assertEqual(JSON.stringify(panel.calls), JSON.stringify([{ type: "openreef/small_screens_create", name: "Desk" }]));
  const html = panel._smallScreensSettings();
  assert(html.includes(KEY) && html.includes("won't show it again") && html.includes("Copy key"));
  assert(!html.includes("data-small-screen-name"), "one key at a time");
  panel._smallScreens.made = null;
  assert(!panel._smallScreensSettings().includes(KEY));
  assert(!JSON.stringify([panel._config, panel._smallScreens, panel._settingsSections]).includes(KEY));
});

test("no name is refused here, and a refusal is shown on the card", async () => {
  const panel = await prep({ answers: { "openreef/small_screens_create": new Error("Another screen already has that name.") } });
  await panel._smallScreenMake();
  assertEqual(panel.calls.length, 0);
  assert(panel._smallScreensSettings().includes("Give the screen a name first."));
  panel._smallScreens.name = "Desk";
  await panel._smallScreenMake();
  assert(panel._smallScreensSettings().includes("Another screen already has that name."));
  assert(panel._smallScreensSettings().includes('value="Desk"'), "what was typed is kept");
});

test("removing asks first, and only a yes removes", async () => {
  const panel = await prep({ answers: { "openreef/small_screens_remove": { removed: true } } });
  const asked = [];
  globalThis.confirm = (text) => { asked.push(text); return asked.length > 1; };
  await panel._smallScreenRemove("a1");
  assertEqual(panel.calls.length, 0);
  await panel._smallScreenRemove("a1");
  assertEqual(JSON.stringify(panel.calls), JSON.stringify([{ type: "openreef/small_screens_remove", screenId: "a1" }]));
  assert(asked[0].includes("stops working at once") && panel._smallScreensSettings().includes("No screens yet."));
});

test("a full list says so, and someone who is not an administrator sees no list", async () => {
  const full = await prep({ screens: Array.from({ length: 8 }, (_, i) => ({ ...desk, id: `s${i}` })) });
  assert(full._smallScreensSettings().includes("You can have 8 screens.") && !full._smallScreensSettings().includes("small-screen-make"));
  const reader = await prep({ admin: false });
  reader._smallScreens.at = 0;
  const html = reader._smallScreensSettings();
  assert(html.includes("Only a Home Assistant administrator") && !html.includes("clock"));
  assertEqual(reader.calls.length, 0);
});

test("the list loads when the card is open, once a minute at most", async () => {
  const panel = await prep({ screens: null, answers: { "openreef/small_screens_list": { screens: [desk], max: 8 } } });
  panel._smallScreens.at = 0;
  panel._settingsSections["small-screens"] = false;
  panel._smallScreensSettings();
  assertEqual(panel.calls.length, 0);
  panel._settingsSections["small-screens"] = true;
  panel._smallScreensSettings();
  await new Promise((done) => setTimeout(done, 0));
  panel._smallScreensSettings();
  assertEqual(panel.calls.length, 1);
  assertEqual(panel._smallScreens.list.length, 1);
});

test("a small screen's save makes an open panel read, never sync", async () => {
  const panel = await prep({ answers: { "openreef/get_config": { config: { mode: {} } } } });
  let run = null;
  globalThis.setTimeout = ((real) => { globalThis.realTimeout = real; return (fn) => { run = fn; return 1; }; })(globalThis.setTimeout);
  try {
    panel._canRefreshFromConfigEvent = () => true;
    panel._activeTab = "feeding";
    panel._feedingUi = {};
    panel._feedingLoad = () => { throw new Error("only the settings are read"); };
    panel._handleConfigUpdatedEvent({ event: { data: {} } }, true);
    run();
    assertEqual(JSON.stringify(panel.calls), JSON.stringify([{ type: "openreef/get_config", quiet: true }]));
    await new Promise((done) => globalThis.realTimeout(done, 0));
    panel._feedingLoad = () => {};
    // An ordinary save close by still gets its full refresh.
    panel._handleConfigUpdatedEvent({ event: { data: {} } }, false);
    panel._handleConfigUpdatedEvent({ event: { data: {} } }, true);
    run();
    assertEqual(JSON.stringify(panel.calls[1]), JSON.stringify({ type: "openreef/get_config" }));
  } finally {
    globalThis.setTimeout = globalThis.realTimeout;
  }
});

runTests();
