#!/usr/bin/env node
/*
 * Demo smoke test — the verification gate of `pnpm demo:refresh`.
 *
 * Serves the built site, opens /demo/ headless as two visitors (a desktop today
 * and a phone six weeks from now), and clicks through EVERY tab the panel
 * renders, the Reef Report and Reef Pulse. Fails (exit 1), naming the tab or the
 * command and the file to change, when a visitor would see:
 *
 *   - no panel, a tab that can't be reached, or a tab with nothing on it
 *   - a tab without the made-up tank on it (FACTS below)
 *   - an error box, or something still loading after five seconds
 *   - a console or page error
 *   - a read the demo has no answer for (window.__demoUnrouted)
 *
 * The tab list is discovered from the live DOM, not hard-coded, so a new tab
 * in the panel is automatically part of the sweep.
 *
 * Usage:  node tools/demo-smoke.mjs [--shots <dir>]
 * Requires a prior `vite build` (serves dist/ via `vite preview`).
 */
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PORT = 4181;
const DEMO = `http://127.0.0.1:${PORT}/demo/`;
const shotsIdx = process.argv.indexOf("--shots");
const SHOTS = shotsIdx > -1 ? resolve(process.argv[shotsIdx + 1]) : null;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

const VISITORS = [
  { name: "desktop", viewport: { width: 1440, height: 900 }, daysLater: 0 },
  { name: "phone", viewport: { width: 430, height: 932, isMobile: true, hasTouch: true }, daysLater: 45 },
];
const STORY = "The made-up tank is site/tools/demo_story.py.";

/* Something the made-up tank puts on each screen: its own names and numbers,
 * not the panel's wording. An answer that changed shape leaves a tab full of
 * polite "nothing here yet" text, and only this notices. Screens left out are
 * menus and settings, or empty on this tank (Cameras). */
const FACTS = {
  mission: [/7\/7/, /[1-9]\d*\/100/],
  water: [/[1-9]\d*\.\d L\b/],
  feeding: [/Pellets/, /Live phytoplankton/],
  diagram: [/2\d\.\d+\s*°C/, /3\d\.\d+\s*ppt/],
  corals: [/Blue-tip staghorn/],
  log: [/Pellets/],
  dosing: [/All-For-Reef/, /[1-9][\d.]* \/ 45 ml/],
  live: [/24 h 2\d\.\d/, /8\.\d\d/],
  controls: [/Return pump/],
  energy: [/[1-9]\d* Wh/, /[1-9]\d*%/],
  maintenance: [/Clean glass/],
  awc: [/5 L at 09:00/, /5\.0 L · /],
  mixing: [/35\.1 ppt/, /[1-9]\d*\.\d L/],
  icp: [/Triton/, /419/],
  manual: [/8\.\d/],
  nps: [/Pellets/, /[1-9]\d*\.\d ppm NO₃/],
  hatchery: [/Hatchery 1/, /High-hatch premium cysts/],
  cultures: [/Rotifers \(L-type\)/, /Nannochloropsis/],
  spawning: [/Great Barrier Reef/, /\d\d:\d\d/],
  "Reef Report": [/condition [1-9]/, /[1-9]\d\.\d L/],
  "Reef Pulse": [/2\d\.\d/, /dew point \d/],
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// --- serve dist/ ---------------------------------------------------------- //
// detached, so the whole process GROUP can be killed at the end. Killing the
// npx wrapper alone leaves vite running, squatting the port and making the next
// local run fail silently against --strictPort.
const server = spawn("npx", ["vite", "preview", "--host", "127.0.0.1", "--port", String(PORT), "--strictPort"], {
  cwd: SITE,
  stdio: "ignore",
  detached: true,
});
const stopServer = () => {
  try { process.kill(-server.pid); } catch { server.kill(); }
};
let up = false;
for (let i = 0; i < 40 && !up; i++) {
  await sleep(250);
  up = await fetch(DEMO).then((r) => r.ok).catch(() => false);
}
if (!up) {
  stopServer();
  console.error("FAIL: preview server never came up (did you run `vite build`?)");
  process.exit(1);
}

// --- in the page ---------------------------------------------------------- //

/** What a visitor would call broken on the open tab. */
function troubles() {
  const root = document.querySelector("openreef-panel").shadowRoot;
  const shown = (el) => el.getClientRects().length > 0;
  const text = (el) => el.textContent.trim().replace(/\s+/g, " ").slice(0, 200);
  const errors = [...root.querySelectorAll(".notice.error, .error, .error-text")]
    .filter((el) => shown(el) && text(el)).map((el) => `shows an error: “${text(el)}”`);
  const waiting = [...root.querySelectorAll("*")]
    .filter((el) => shown(el) && (el.classList.contains("spinner")
      || (!el.children.length && /^(loading|fetching|reading the ledgers)\b/i.test(el.textContent.trim()))))
    .map((el) => `is stuck loading: “${text(el.closest("section, .card, .center-card") ?? el).slice(0, 80)}”`);
  return { errors, waiting };
}

const tabsOnShow = () => {
  const root = document.querySelector("openreef-panel").shadowRoot;
  return [...new Set([...root.querySelectorAll('[data-action="tab"][data-id]')].map((el) => el.dataset.id))];
};

/** Dispatch rather than .click(): some tab links live in SVG, which has no click(). */
const press = (selector) => {
  const el = document.querySelector("openreef-panel").shadowRoot.querySelector(selector);
  el?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, composed: true }));
  return Boolean(el);
};

/** Nothing of the page around the panel lies over this button. */
const uncovered = (selector) => {
  const panel = document.querySelector("openreef-panel");
  const box = panel.shadowRoot.querySelector(selector)?.getBoundingClientRect();
  return !box || document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2) === panel;
};

const tabButton = (id) => `[data-action="tab"][data-id="${id}"]`;

function comeBackLater(days) {
  const Today = Date;
  const later = days * 86_400_000;
  window.Date = class extends Today {
    constructor(...args) {
      if (args.length) super(...args);
      else super(Today.now() + later);
    }
    static now() {
      return Today.now() + later;
    }
  };
}

// --- one visit ------------------------------------------------------------ //

async function visit(browser, visitor) {
  const failures = [];
  const at = { where: "the start page" };
  const context = await browser.createBrowserContext();
  await sweep(context, visitor, failures, at).catch((err) => {
    failures.push(`the page stopped answering at ${at.where} (${err.message}). Look in site/src/demo/shim.ts first.`);
  });
  await context.close().catch(() => {});
  return failures.map((failure) => `${visitor.name}: ${failure}`);
}

async function sweep(context, { name, viewport, daysLater }, failures, at) {
  const page = await context.newPage();
  await page.setViewport(viewport);
  // Suppress the scripted opener so the sweep exercises the panel directly;
  // the opener gets its own check.
  await page.evaluateOnNewDocument(() => localStorage.setItem("openreef:demo:opener", "1"));
  if (daysLater) await page.evaluateOnNewDocument(comeBackLater, daysLater);
  const consoleErrors = [];
  page.on("pageerror", (err) => consoleErrors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });

  const unanswered = new Set();
  /** Look at what is on screen once it has settled, and put a name to anything wrong. */
  const inspect = async (where, facts = []) => {
    at.where = where;
    await sleep(500);
    let seen = await page.evaluate(troubles);
    for (let i = 0; i < 18 && seen.waiting.length; i++) {
      await sleep(250);
      seen = await page.evaluate(troubles);
    }
    for (const trouble of new Set([...seen.errors, ...seen.waiting])) failures.push(`${where} ${trouble}. ${STORY}`);
    for (const error of consoleErrors.splice(0)) {
      failures.push(`${where} logged an error: ${error}. Look in site/src/demo/shim.ts first.`);
    }
    const questions = await page.evaluate(() => window.__demoUnrouted ?? []);
    for (const question of questions) {
      if (unanswered.has(question)) continue;
      unanswered.add(question);
      const { type, ...params } = JSON.parse(question);
      failures.push(`${where} asked ${type} ${JSON.stringify(params)} and the demo has no answer. `
        + (type.startsWith("openreef/") ? "If it only reads, add that question to ASK in site/tools/demo-fixtures.py. "
          + "If it changes something, answer it in site/src/demo/shim.ts." : "Home Assistant itself answers that one, so do it in site/src/demo/shim.ts."));
    }
    const text = await page.evaluate(() => {
      const root = document.querySelector("openreef-panel").shadowRoot;
      return [...root.children].filter((el) => el.tagName !== "STYLE").map((el) => el.innerText).join("\n");
    });
    for (const fact of facts.filter((wanted) => !wanted.test(text))) {
      failures.push(`${where} doesn't show ${fact}, which the made-up tank has. Either its answer changed shape `
        + "(see site/src/demo/shim.ts) or the panel says it another way now (change FACTS in site/tools/demo-smoke.mjs).");
    }
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}-${where.replace(/\W+/g, "-")}.png` });
  };

  await page.goto(DEMO, { waitUntil: "domcontentloaded" });
  const ready = await page
    .waitForSelector('.demo-host[data-ready="true"]', { timeout: 20000 })
    .then(() => true)
    .catch(() => false);
  if (!ready) {
    failures.push(`the demo never started: ${consoleErrors.join(" | ") || "no error logged"}. Start at site/src/pages/demo.tsx.`);
    return;
  }
  await sleep(1000);

  // Tab discovery is a breadth-first crawl: the Helm nav groups (Home / Water /
  // Feeding / Watch / System) only render their pages' tab buttons once the
  // group is open, so a single scan of the initial DOM would miss every page
  // behind a hub. Click each discovered tab, rescan, repeat until no new ids
  // appear. A button can also vanish once the crawl has wandered into another
  // group, so fall back to opening each landing-page group until it is back.
  const landing = await page.evaluate(tabsOnShow);
  const openTab = async (id) => {
    if (await page.evaluate(press, tabButton(id))) return;
    for (const group of landing) {
      await page.evaluate(press, tabButton(group));
      await sleep(300);
      if (await page.evaluate(press, tabButton(id))) return;
    }
  };
  const tabs = [...landing];
  for (const id of tabs) {
    await openTab(id);
    await inspect(`tab "${id}"`, FACTS[id]);
    const { active, words } = await page.evaluate(() => {
      const panel = document.querySelector("openreef-panel");
      const main = panel.shadowRoot.querySelector("main") ?? panel.shadowRoot;
      const nav = [...main.querySelectorAll("nav")].reduce((sum, el) => sum + el.innerText.length, 0);
      return { active: panel._activeTab, words: main.innerText.length - nav };
    });
    if (active !== id) failures.push(`tab "${id}" could not be opened ("${active}" stayed open). Its button is in the pinned panel.`);
    if (words < 100) failures.push(`tab "${id}" is as good as empty (${words} characters). ${STORY}`);
    tabs.push(...(await page.evaluate(tabsOnShow)).filter((found) => !tabs.includes(found)));
  }
  if (tabs.length < 5) failures.push(`only ${tabs.length} tabs found, so the panel's own navigation is missing.`);
  console.log(`${name}: ${tabs.length} tabs swept: ${tabs.join(", ")}`);

  // Neither of these is a tab, and both are opened from the landing page.
  for (const [what, open, close] of [
    ["Reef Report", "report-open", "report-close"],
    ["Reef Pulse", "open-pulse", "close-pulse"],
  ]) {
    await openTab(landing[0]);
    await sleep(500);
    if (await page.evaluate(press, `[data-action="${open}"]`)) await inspect(what, FACTS[what]);
    if (!(await page.evaluate(uncovered, `[data-action="${close}"]`))) {
      failures.push(`${what} has its close button covered by the page. Look in site/src/pages/demo.css.`);
    }
    if (!(await page.evaluate(press, `[data-action="${close}"]`))) {
      failures.push(`${what} did not open. The gate presses "${open}" on tab "${landing[0]}" (site/tools/demo-smoke.mjs).`);
    }
  }
}

/** The opener must still appear for a first-time visitor, and a button the demo can't honour must say so. */
async function firstVisit(browser) {
  const context = await browser.createBrowserContext();
  const page = await context.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  await page.goto(DEMO, { waitUntil: "domcontentloaded" });
  const shown = await page.waitForSelector(".opener", { timeout: 20000 }).then(() => true).catch(() => false);
  if (SHOTS && shown) await page.screenshot({ path: `${SHOTS}/opener.png` });
  const told = await page.evaluate(async () => {
    const panel = document.querySelector("openreef-panel");
    const refused = await panel._hass.callWS({ type: "openreef/a_button_nobody_answered" }).then(() => false, () => true);
    await new Promise((done) => setTimeout(done, 800));
    return refused && document.querySelector(".demo-notice").textContent.startsWith("Demo tank:");
  }).catch(() => false);
  await context.close();
  return [
    ...(shown ? [] : ["the opener did not appear for a first-time visitor. It is site/src/demo/Opener.tsx."]),
    ...(told ? [] : ["a button the demo can't honour no longer says so. Look in site/src/demo/shim.ts and site/src/pages/demo.tsx."]),
  ];
}

// --- both visits at once -------------------------------------------------- //

const browser = await puppeteer.launch({
  executablePath: process.env.CHROME || "/usr/bin/google-chrome",
  headless: "new",
  args: ["--no-sandbox", "--enable-unsafe-swiftshader"],
  protocolTimeout: 60_000, // a page this quiet for this long has frozen
});
let failures;
try {
  failures = (await Promise.all([...VISITORS.map((visitor) => visit(browser, visitor)), firstVisit(browser)])).flat();
} finally {
  await browser.close();
  stopServer();
}

if (failures.length) {
  console.error(`\nDEMO SMOKE: FAIL (${failures.length})`);
  for (const f of failures) console.error(`  ✗ ${f}`);
  process.exit(1);
}
console.log("\nDEMO SMOKE: PASS — every tab, the report and Pulse opened with something in them.");
