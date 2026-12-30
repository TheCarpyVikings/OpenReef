/**
 * When Home Assistant refuses something, the panel says why.
 *
 * A refused command arrives as a plain {code, message}, not an Error. Water
 * Change and Mixing printed that as "[object Object]", and a refused save only
 * said "Could not save OpenReef".
 *
 * Run standalone:  node tests/test_panel_refusals.mjs
 */

import { readFileSync } from "node:fs";

import { assert, makePanel, runTests, test } from "./_panel_harness.mjs";

const WHY = "switch.pump is shared by dosing pump Food and mixing pump 1. Give each its own";

async function refusing(error) {
  const panel = await makePanel({});
  panel._render = () => {};
  panel._callWS = async () => { throw error; };
  return panel;
}

test("a refused save gives the reason, and says nothing was saved", async () => {
  const panel = await refusing({ code: "automation_safety", message: WHY });
  await panel._saveConfig();
  assert(panel._error === `Not saved. ${WHY}`, panel._error);
  assert(!panel._busy, "the page can be used again");
});

test("a save that fails without a reason keeps the page's own words", async () => {
  for (const error of [{ code: "unknown_error", message: "Unknown error" }, {}, undefined]) {
    const panel = await refusing(error);
    await panel._saveConfig();
    assert(panel._error === "Could not save OpenReef", panel._error);
  }
});

test("Water Change and Mixing give the reason, never [object Object]", async () => {
  for (const [ask, field] of [
    [(p) => p._awcAction("openreef/awc_resume"), "_awcMessage"],
    [(p) => p._mixingAction({ type: "openreef/mixing_start_mix" }), "_mixingMessage"],
  ]) {
    const panel = await refusing({ code: "hazard_active", message: "The leak sensor is wet" });
    await ask(panel);
    assert(panel[field] === "Failed: The leak sensor is wet", `${field}: ${panel[field]}`);
    const silent = await refusing({ code: "unknown_error", message: "Unknown error" });
    await ask(silent);
    assert(silent[field] === "Failed: Home Assistant gave no reason.", `${field}: ${silent[field]}`);
  }
});

test("every shape an error comes in is read", async () => {
  const panel = await makePanel({});
  const read = (error) => panel._errorText(error, "own words");
  assert(read(new Error("a real Error")) === "a real Error");
  assert(read({ code: "x", message: "refused" }) === "refused");
  assert(read({ type: "result", success: false, error: { code: 3, message: "Connection lost" } }) === "Connection lost");
  assert(read("just words") === "just words");
  for (const nothing of [null, undefined, 3, {}, { message: "" }, { message: { a: 1 } }]) assert(read(nothing) === "own words");
});

test("no message on the panel is made from an error any other way", () => {
  const source = readFileSync(new URL("../custom_components/openreef/frontend/openreef-panel.js", import.meta.url), "utf8");
  for (const [what, pattern] of [
    ["instanceof Error", /err(or)? instanceof Error/],
    ["an error added to text", /["`]\s*\+\s*\(?err\b(?!or)/],
    ["an error in a template", /\$\{\s*err\s*\}/],
    ["String(err)", /String\(err\)/],
  ]) assert(!pattern.test(source), what);
});

await runTests();
