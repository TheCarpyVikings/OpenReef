#!/usr/bin/env node
// The phone run-through: open everything an owner can open in OpenReef, on a set of phones, and
// measure what is hidden, cut off, overlapping, too small to press, stuck or zooming. The same
// run does tablets, laptops, monitors and a half-width window with --screen.
//
//   scripts/demo-ha/phone-run                      every phone, every page and window
//   scripts/demo-ha/phone-run --phone iphone-15-pro-max --page present
//   scripts/demo-ha/phone-run --screen all --jobs 3    every tablet, laptop, monitor and window
//   scripts/demo-ha/phone-run --list               the phones, the screens and what gets opened
//
// Options:
//   --phone ID[,ID]    only these phones (see --list). "all" adds the sideways, Safari, keyboard-up,
//                      larger-text and unpadded-container runs.
//   --screen ID[,ID]   these bigger screens in place of the phones ("all" for every one). A screen
//                      wide enough for Home Assistant to keep its menu on show is there twice:
//                      laptop-1280 has that menu as its strip of icons, laptop-1280-menu has it open
//                      and laptop-1280-menu-hidden has it set to hidden.
//   --mode light|dark  what Home Assistant and the computer are set to (default light)
//   --page TEXT[,TEXT] only what is opened whose id contains TEXT
//   --shots DIR        save a picture of each, with the phone's strips drawn over it
//   --whole            with --shots, picture the whole length of a page and not its first screen
//   --out FILE         write every finding as JSON
//   --panel-from REV   serve the panel as it was at a git revision (for before and after)
//   --short-names      keep the recorded tank's short names. Without it every plug and sensor has
//                      a long name with nowhere to break, as on a real tank
//   --desktop          no phone: 1280x800, 1920x1080 and 820x1180, pictures only (needs --shots)
//   --jobs N           phones run side by side (1 to 3, default 2)
//
// It prints what is wrong and exits 1 if anything is. It opens the demo Home Assistant and
// nothing else: the target is refused unless it is 127.0.0.1:<demo port>, and every request
// the page makes to any other host is aborted. Run it through the wrapper, which finds the port.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { demoBase, login } from "./lib.mjs";
import { SURFACES, ALLOWED, KNOWN, longNames, madeUp, missing } from "./phone-run-surfaces.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "../..");

// Playwright is not a dependency of this repo. It comes from the proof skill that AGENTS.md
// already uses for screenshots, or from PLAYWRIGHT_FROM (a folder with node_modules/playwright).
const playwrightHome = process.env.PLAYWRIGHT_FROM || path.join(os.homedir(), ".claude/skills/proof");
const { chromium, webkit, firefox } = createRequire(path.join(playwrightHome, "/"))("playwright");

const IOS_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Home Assistant/2026.12.1 (io.robbie.HomeAssistant; build:2026.1300; iOS 18.5.0)";
const SAFARI_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1";
const ANDROID_UA = "Mozilla/5.0 (Linux; Android 15; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36 Home Assistant/2026.12.1-full (Android 15)";
const island = (top) => `left:50%;top:${top}px;width:126px;height:37px;margin-left:-63px;border-radius:19px;`;
const hole = (top, d) => `left:50%;top:${top}px;width:${d}px;height:${d}px;margin-left:-${d / 2}px;border-radius:50%;`;

// Width and height are CSS pixels, upright. strips = what the clock and battery take at the top
// and the home bar at the bottom. iPhone figures: useyourloaf.com "iPhone 13/15/16 Screen Sizes"
// (UIKit safe-area insets). Android strips differ by maker and Android version and are the
// phone app's own reading on a real phone; these are typical figures.
export const PHONES = [
  { id: "iphone-se-3", name: "iPhone SE (3rd)", engine: "webkit", w: 375, h: 667, dpr: 2, ua: IOS_UA, strips: { top: 20, bottom: 0 } },
  { id: "iphone-13-mini", name: "iPhone 13 mini", engine: "webkit", w: 375, h: 812, dpr: 3, ua: IOS_UA, strips: { top: 50, bottom: 34 },
    cutout: "left:50%;top:0;width:162px;height:33px;margin-left:-81px;border-radius:0 0 18px 18px;" },
  { id: "iphone-15-pro", name: "iPhone 15 Pro", engine: "webkit", w: 393, h: 852, dpr: 3, ua: IOS_UA, strips: { top: 59, bottom: 34 }, cutout: island(11) },
  { id: "iphone-15-pro-max", name: "iPhone 15 Pro Max", engine: "webkit", w: 430, h: 932, dpr: 3, ua: IOS_UA, strips: { top: 59, bottom: 34 }, cutout: island(11),
    keyboard: 335 },
  { id: "iphone-17-pro-max", name: "iPhone 17 Pro Max", engine: "webkit", w: 440, h: 956, dpr: 3, ua: IOS_UA, strips: { top: 62, bottom: 34 }, cutout: island(14) },
  { id: "galaxy-s24", name: "Galaxy S24", engine: "chromium", w: 360, h: 780, dpr: 3, ua: ANDROID_UA, strips: { top: 32, bottom: 24 }, cutout: hole(10, 12) },
  { id: "pixel-9", name: "Pixel 9", engine: "chromium", w: 412, h: 923, dpr: 2.625, ua: ANDROID_UA, strips: { top: 40, bottom: 24 }, cutout: hole(12, 22) },
  { id: "android-small", name: "Small older Android", engine: "chromium", w: 360, h: 640, dpr: 3, ua: ANDROID_UA, strips: { top: 24, bottom: 0 } },
  // Sideways.
  { id: "iphone-15-pro-max-sideways", name: "iPhone 15 Pro Max, sideways", engine: "webkit", w: 932, h: 430, dpr: 3, ua: IOS_UA, extra: true,
    strips: { top: 0, bottom: 21, left: 59, right: 59 }, cutout: "left:11px;top:50%;width:37px;height:126px;margin-top:-63px;border-radius:19px;" },
  { id: "galaxy-s24-sideways", name: "Galaxy S24, sideways", engine: "chromium", w: 780, h: 360, dpr: 3, ua: ANDROID_UA, extra: true,
    strips: { top: 24, bottom: 24, left: 32, right: 0 }, cutout: "left:10px;top:50%;width:12px;height:12px;margin-top:-6px;border-radius:50%;" },
  { id: "pixel-9-sideways", name: "Pixel 9, sideways", engine: "chromium", w: 923, h: 412, dpr: 2.625, ua: ANDROID_UA, extra: true,
    strips: { top: 24, bottom: 24, left: 40, right: 0 }, cutout: "left:12px;top:50%;width:22px;height:22px;margin-top:-11px;border-radius:50%;" },
  // The iPhone 15 Pro Max as Safari shows it: no strips, a shorter page.
  { id: "iphone-15-pro-max-safari", name: "iPhone 15 Pro Max in Safari", engine: "webkit", w: 430, h: 739, dpr: 3, ua: SAFARI_UA, extra: true, strips: {} },
  // ... with the keyboard up: about 335px off the bottom, over the home bar. Windows only.
  { id: "iphone-15-pro-max-keyboard", name: "iPhone 15 Pro Max, keyboard up", engine: "webkit", w: 430, h: 597, dpr: 3, ua: IOS_UA, extra: true,
    strips: { top: 59, bottom: 0 }, cutout: island(11), only: /^(window|feedback|present-card)/ },
  // ... on a Home Assistant that does not pad a custom panel by the strips (2026.2 does not,
  // 2026.10 does). The demo is the newer one, so its padding is taken off in the page.
  { id: "iphone-15-pro-max-bare", name: "iPhone 15 Pro Max, panel not padded by Home Assistant", engine: "webkit", w: 430, h: 932, dpr: 3, ua: IOS_UA, extra: true,
    strips: { top: 59, bottom: 34 }, cutout: island(11), bareContainer: true },
  // ... and with the phone's text size set 20% larger.
  { id: "iphone-15-pro-max-large-text", name: "iPhone 15 Pro Max, text 20% larger", engine: "webkit", w: 430, h: 932, dpr: 3, ua: IOS_UA, extra: true,
    strips: { top: 59, bottom: 34 }, cutout: island(11), textScale: 1.2 },
];

// Everything that is not a phone. Home Assistant keeps its menu on show above 870px: 56px of icons,
// or 256px when it is open. Those widths come off OpenReef's own, so each such screen is run both
// ways. One is also run with the menu set to hidden, where OpenReef draws a button for it. iPad strips: useyourloaf.com "iPad Screen Sizes". A tablet on a wall runs a browser that
// fills the screen, with no strips.
const IPAD_UA = IOS_UA.replace("iPhone; CPU iPhone OS", "iPad; CPU OS");
const MENU_ON_SHOW = 870;
const IPAD = { engine: "webkit", dpr: 2, ua: IPAD_UA, touch: true, strips: { top: 24, bottom: 20 } };
const WALL = { engine: "chromium", dpr: 1, touch: true, strips: {} };
const MOUSE = { engine: "chromium", dpr: 1, strips: {} };
export const SCREENS = [
  { ...IPAD, id: "ipad-mini", name: "iPad mini", w: 744, h: 1133 },
  { ...IPAD, id: "ipad-mini-sideways", name: "iPad mini, sideways", w: 1133, h: 744 },
  { ...IPAD, id: "ipad-pro-12", name: "iPad Pro 12.9 inch", w: 1024, h: 1366 },
  { ...IPAD, id: "ipad-pro-12-sideways", name: "iPad Pro 12.9 inch, sideways", w: 1366, h: 1024 },
  { ...WALL, id: "wall-tablet", name: "Wall tablet", w: 1280, h: 800 },
  { ...WALL, id: "wall-tablet-upright", name: "Wall tablet, upright", w: 800, h: 1280 },
  { ...MOUSE, id: "laptop-1280", name: "Small laptop 1280x720", w: 1280, h: 720 },
  { ...MOUSE, id: "laptop-1366", name: "Small laptop 1366x768", w: 1366, h: 768 },
  { ...MOUSE, id: "desktop-1920", name: "Desktop 1920x1080", w: 1920, h: 1080 },
  { ...MOUSE, id: "desktop-2560", name: "Desktop 2560x1440", w: 2560, h: 1440 },
  { ...MOUSE, id: "half-window", name: "Half-width window", engine: "firefox", w: 960, h: 1080 },
].flatMap((s) => [
  { ...s, screen: true },
  ...(s.w > MENU_ON_SHOW ? [{ ...s, screen: true, menu: "docked", id: `${s.id}-menu`, name: `${s.name}, Home Assistant's menu open` }] : []),
  ...(s.id === "laptop-1280" ? [{ ...s, screen: true, menu: "always_hidden", id: `${s.id}-menu-hidden`, name: `${s.name}, Home Assistant's menu set to hidden` }] : []),
]);
const DESKTOPS = [
  { id: "desktop-1280", name: "Computer 1280x800", engine: "chromium", w: 1280, h: 800, dpr: 1, desktop: true, strips: {} },
  { id: "desktop-1920", name: "Computer 1920x1080", engine: "chromium", w: 1920, h: 1080, dpr: 1, desktop: true, strips: {} },
  { id: "tablet-820", name: "Tablet 820x1180", engine: "chromium", w: 820, h: 1180, dpr: 1, desktop: true, strips: {}, touch: true },
];

// ---- arguments ---------------------------------------------------------------------------------
const args = { phone: null, screen: null, mode: "light", whole: false, page: null, shots: null, out: null, panelFrom: null, desktop: false, jobs: 2, list: false, shortNames: false, keyboard: true };
const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  const value = () => { if (i + 1 >= argv.length) die(`${a} needs a value`); return argv[++i]; };
  if (a === "--phone") args.phone = value().split(",");
  else if (a === "--screen") args.screen = value().split(",");
  else if (a === "--mode") { args.mode = value(); if (!/^(light|dark)$/.test(args.mode)) die("--mode is light or dark"); }
  else if (a === "--whole") args.whole = true;
  else if (a === "--page") args.page = value().split(",");
  else if (a === "--shots") args.shots = path.resolve(value());
  else if (a === "--out") args.out = path.resolve(value());
  else if (a === "--panel-from") args.panelFrom = value();
  else if (a === "--desktop") args.desktop = true;
  else if (a === "--jobs") args.jobs = Math.max(1, Math.min(3, Number(value()) || 2));
  else if (a === "--short-names") args.shortNames = true;
  else if (a === "--list") args.list = true;
  else if (a === "--help" || a === "-h") { console.log(usage()); process.exit(0); }
  else die(`unknown option ${a}\n\n${usage()}`);
}
function usage() {
  const lines = fs.readFileSync(fileURLToPath(import.meta.url), "utf8").split("\n").slice(1);
  return lines.slice(0, lines.findIndex((l) => !l.startsWith("//"))).map((l) => l.replace(/^\/\/ ?/, "")).join("\n");
}
function die(message) { console.error(message); process.exit(2); }

const wanted = (s) => !args.page || args.page.some((t) => s.id.includes(t));
const surfaces = SURFACES.filter(wanted);
let phones = args.desktop ? DESKTOPS : PHONES;
if (args.phone && !args.phone.includes("all")) {
  phones = phones.filter((p) => args.phone.includes(p.id));
  if (!phones.length) die(`no such phone: ${args.phone.join(", ")} (see --list)`);
}
if (args.screen) {
  const unknown = args.screen.filter((id) => id !== "all" && !SCREENS.some((s) => s.id === id));
  if (unknown.length) die(`no such screen: ${unknown.join(", ")} (see --list)`);
  const screens = args.screen.includes("all") ? SCREENS : SCREENS.filter((s) => args.screen.includes(s.id));
  phones = args.phone ? [...phones, ...screens] : screens;
}

if (args.list) {
  console.log("Phones:");
  for (const p of PHONES) console.log(`  ${p.id.padEnd(30)} ${p.name}, ${p.w}x${p.h}, strips ${JSON.stringify(p.strips)}`);
  console.log("\nScreens (--screen):");
  for (const p of SCREENS) console.log(`  ${p.id.padEnd(30)} ${p.name}, ${p.w}x${p.h}, ${p.engine}, ${p.touch ? "touch" : "mouse"}`);
  console.log(`\nWhat is opened (${SURFACES.length}), and where an owner opens it from:`);
  for (const s of SURFACES) console.log(`  ${s.id.padEnd(34)} ${s.from}`);
  process.exit(0);
}
if (args.desktop && !args.shots) die("--desktop takes pictures only: give it --shots DIR");
if (!surfaces.length) die(`nothing to open matches ${args.page}`);

// ---- the demo, and nothing else ----------------------------------------------------------------
const { base, port, clientId } = demoBase();
const tokens = await login();
const storageState = (phone) => ({
  cookies: [],
  origins: [{ origin: base, localStorage: [
    { name: "hassTokens", value: JSON.stringify({ access_token: tokens.access_token, token_type: tokens.token_type,
      expires_in: tokens.expires_in, refresh_token: tokens.refresh_token, clientId, hassUrl: base,
      expires: Date.now() + tokens.expires_in * 1000 }) },
    { name: "selectedLanguage", value: JSON.stringify("en") },
    { name: "dockedSidebar", value: JSON.stringify(phone.menu || "auto") },
  ] }],
});
const recorded = madeUp(JSON.parse(fs.readFileSync(path.join(REPO, "site/public/demo/fixtures.json"), "utf8")));
const fixtures = args.shortNames ? recorded : longNames(recorded);
const pageScript = fs.readFileSync(path.join(HERE, "phone-run-page.js"), "utf8");
const oldFiles = {};
if (args.panelFrom) {
  for (const name of ["openreef-panel.js", "openreef-beta.js"]) {
    oldFiles[name] = execFileSync("git", ["-C", REPO, "show", `${args.panelFrom}:custom_components/openreef/frontend/${name}`],
      { maxBuffer: 64 * 1024 * 1024 });
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function openPhone(phone) {
  const engine = { webkit, chromium, firefox }[phone.engine];
  // A computer has scroll bars, which the test browser otherwise leaves out.
  const browser = await engine.launch(phone.engine === "chromium" && phone.screen && !phone.touch ? { ignoreDefaultArgs: ["--hide-scrollbars"] } : {});
  const context = await browser.newContext({
    viewport: { width: phone.w, height: phone.h },
    deviceScaleFactor: phone.dpr,
    ...(phone.engine === "firefox" ? {} : { isMobile: phone.screen ? Boolean(phone.touch) : !phone.desktop }),
    hasTouch: phone.screen ? Boolean(phone.touch) : !phone.desktop || Boolean(phone.touch),
    userAgent: phone.ua,
    storageState: storageState(phone),
    colorScheme: args.mode,
    reducedMotion: "reduce",
    serviceWorkers: "block",
  });
  // Nothing but the demo. Anything else the page reaches for is aborted.
  await context.route((url) => url.host !== `127.0.0.1:${port}`, (route) => route.abort());
  if (args.panelFrom) {
    await context.route(/\/openreef-(panel|beta)\.js(\?|$)/, (route) => {
      const name = /openreef-(panel|beta)\.js/.exec(route.request().url())[0];
      route.fulfill({ status: 200, contentType: "text/javascript", body: oldFiles[name] });
    });
  }
  await context.addInitScript({ content: pageScript });
  await context.addInitScript((strips) => {
    window.__orRun.setStrips({ top: 0, right: 0, bottom: 0, left: 0, ...strips });
  }, phone.strips);
  const page = await context.newPage();
  // The recorded tank's own day, held still, so that two runs draw the same picture.
  await page.clock.setFixedTime(new Date(fixtures.generatedAt));
  const problems = [];
  page.on("pageerror", (err) => problems.push(String(err?.message || err?.stack || JSON.stringify(err) || err).slice(0, 200)));
  // Only Chromium can be handed a real finger, through its debugging protocol.
  const finger = phone.engine === "chromium" && !phone.desktop && (!phone.screen || phone.touch) ? await context.newCDPSession(page) : null;
  return { browser, context, page, problems, finger };
}

const PANEL = "window.__orRun.panel()";

async function loadPanel(page, phone) {
  await page.goto(`${base}/openreef`, { waitUntil: "load" });
  await page.waitForFunction(`${PANEL} && ${PANEL}._config`, null, { timeout: 90_000 });
  // seed.mjs confirms Home Assistant's HTTP settings. If its pop-up is up all the same, it covers
  // everything, and each page would be reported as hidden: say that instead.
  await sleep(600);
  if (await page.getByRole("button", { name: "Confirm", exact: true }).count()) {
    throw new Error("Home Assistant is asking to confirm its HTTP settings: run scripts/demo-ha/up.sh again, which confirms them");
  }
  const made = await page.evaluate((fx) => window.__orRun.showroom(fx), fixtures);
  if (phone.bareContainer) {
    const padding = await page.evaluate(() => {
      const p = window.__orRun.panel();
      p.parentElement.style.setProperty("padding", "0", "important");
      p._measureHeldRoom?.();
      return getComputedStyle(p.parentElement).padding;
    });
    if (padding !== "0px") throw new Error(`could not take Home Assistant's padding off the panel (still ${padding})`);
  }
  await sleep(400);
  return made;
}

/** Back to a plain page with nothing open and the tank as recorded, whatever the last thing left behind. */
async function reset(page) {
  await page.evaluate(async () => {
    const p = window.__orRun.panel();
    const fab = p.shadowRoot.querySelector("openreef-beta-fab");
    fab?.shadowRoot?.querySelector(".orb-scrim .orb-icon")?.click();
    if (p._pulseActive) p._closePulse();
    for (const key of Object.keys(p)) {
      if (!/^_(setupOpen|trend|modeConfirm|equipmentDetail|controlConfirm|brineResolve|cameraFocus|recordingFocus|coralFocus|pulseFocus|heaterReset|\w+DialogOpen|coral\w+Open|cultureIndexOpen|liveMarkOpen|pulseModePick|pulseDiagArm|maintenanceNotice|maintenanceExpanded)$/.test(key)) continue;
      if (p[key]) p[key] = typeof p[key] === "boolean" ? false : null;
    }
    if (p._report) { p._report.open = false; p._report.error = ""; }
    if (p._feedPlayer) p._feedPlayer.sessionId = "";
    delete p._pulseAlertState;
    if (p._feedingUi) p._feedingUi.draft = null;
    const fabEl = p.shadowRoot.querySelector("openreef-beta-fab");
    if (fabEl?._state?.madeUp) { fabEl._state = null; fabEl._view = "send"; }
    await window.__orRun.unchange();
    Object.assign(p, { _diagramFull: false, _diagramArranging: false, _cameraFullscreenFallback: false, _pulseDeviceFace: "",
      _settingsSections: {}, _message: "", _error: "", _activeTab: "mission", _busy: false });
    await p._loadConfig();
    window.scrollTo(0, 0);
  });
}

const helpers = (page) => ({
  page,
  /** Go to a page of the panel by its id, through the panel's own tab handler. */
  tab: (id, data = {}) => page.evaluate(([id, data]) => window.__orRun.act("tab", { id, ...data }), [id, data]),
  /** Press a data-action as the panel's click handler hears it. */
  act: (action, data = {}) => page.evaluate(([a, d]) => window.__orRun.act(a, d), [action, data]),
  /** Click the first match inside the panel; throws when it is not there. */
  press: async (selector, index = 0) => {
    const ok = await page.evaluate(([s, i]) => window.__orRun.press(s, i), [selector, index]);
    if (!ok) throw new Error(`nothing to press matches ${selector}`);
  },
  /** Change the panel's own state in the page, then redraw it. */
  state: (body) => page.evaluate(`(() => { const p = ${PANEL}; ${body}; p._render(); })()`),
  eval: (body) => page.evaluate(`(() => { const p = ${PANEL}; ${body} })()`),
  /** Change what the made-up tank answers to one request until the next screen: `a` is the recorded answer, `reload` fetches it. */
  answer: (type, body, reload) => page.evaluate(`window.__orRun.change(${JSON.stringify(type)}, (a) => { ${body} }, (p) => ${reload})`),
  details: () => page.evaluate(() => window.__orRun.openDetails()),
  wait: (ms) => sleep(ms),
  waitFor: (selector, timeout = 8000) => page.waitForFunction((s) => window.__orRun.root().querySelector(s), selector, { timeout }),
});

/**
 * Drag a real finger up and down a layer, at its middle and at its edge, with the page behind
 * scrolled part of the way. Returns where a drag moved that page, or "" when none did.
 */
async function dragMovesPageBehind(page, finger, phone) {
  const was = await page.evaluate(() => window.__orRun.behindScroll());
  const room = await page.evaluate(() => window.__orRun.behindRoom());
  if (room < 260) return "";
  let moved = "";
  for (const [x, where] of [[Math.round(phone.w / 2), "its middle"], [6, "its edge"]]) {
    for (const dy of [-220, 220]) {
      const y = Math.round(phone.h / 2);
      const touch = (yy) => [{ x, y: Math.round(yy), id: 1, radiusX: 8, radiusY: 8, force: 1 }];
      await page.evaluate(() => window.__orRun.behindScroll(130));
      await finger.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: touch(y) });
      for (let i = 1; i <= 10; i++) {
        await finger.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: touch(y + (dy * i) / 10) });
        await sleep(16);
      }
      await finger.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
      await sleep(120);
      const now = await page.evaluate(() => window.__orRun.behindScroll());
      if (Math.abs(now - 130) > 2 && !moved) moved = `${where} moved the page behind by ${Math.abs(Math.round(now - 130))}px`;
    }
  }
  await page.evaluate((to) => window.__orRun.behindScroll(to), was);
  return moved;
}

async function shoot(page, phone, file, whole = false) {
  // A picture of a whole page is the page alone: the strips belong to the first screen of it.
  if (!whole) await page.evaluate((cutout) => window.__orRun.drawStrips(cutout), phone.cutout || "");
  // No browser here draws a picture taller than 32767 dots; a page that long is shown from its top.
  const fits = whole && await page.evaluate((dpr) => document.scrollingElement.scrollHeight * dpr < 32000, phone.dpr);
  await page.screenshot({ path: file, animations: "disabled", caret: "hide", fullPage: fits });
  await page.evaluate(() => window.__orRun.clearStrips());
}

async function runPhone(phone) {
  const { browser, page, problems, finger } = await openPhone(phone);
  const results = [];
  try {
    const made = await loadPanel(page, phone);
    const strips = await page.evaluate(() => window.__orRun.readStrips());
    const want = { top: 0, right: 0, bottom: 0, left: 0, ...phone.strips };
    const arrived = Object.entries(want).every(([side, px]) => parseFloat(strips[side]) === px);
    if (!arrived) results.push({ surface: "(strips)", findings: [{ check: "harness", level: "error", what: `the strips did not reach the panel: wanted ${JSON.stringify(want)}, it reads ${JSON.stringify(strips)}`, el: "" }] });
    const forgotten = await page.evaluate(missing(KNOWN));
    if (forgotten.length) results.push({ surface: "(the list)", findings: forgotten.map((what) => ({ check: "harness", level: "error", what: `the panel has a ${what} that phone-run-surfaces.mjs does not open`, el: "" })) });
    const t = helpers(page);
    for (const s of surfaces) {
      if (phone.only && !phone.only.test(s.id)) continue;
      const entry = { surface: s.id, findings: [] };
      try {
        await reset(page);
        await s.open(t);
        await sleep(s.settle ?? 350);
        // The test browsers have no text-size setting, so grow every piece of text by hand.
        if (phone.textScale) await page.evaluate((scale) => window.__orRun.growText(scale), phone.textScale);
        if (!phone.desktop) {
          const how = { screen: Boolean(phone.screen), touch: !phone.screen || Boolean(phone.touch) };
          let res = await page.evaluate((opts) => window.__orRun.audit(opts), how);
          // A card that is still fading in has nothing to press yet, and on a busy computer that takes a while.
          for (let wait = 0; wait < 6 && res.layer !== "page" && !res.closers.length; wait++) {
            await sleep(700);
            res = await page.evaluate((opts) => window.__orRun.audit(opts), how);
          }
          entry.layer = res.layer; entry.closers = res.closers; entry.findings = res.findings;
          if (s.layer && res.layer !== s.layer) {
            entry.findings.push({ check: "harness", level: "error", what: `expected a ${s.layer} to be open, found a ${res.layer}`, el: "" });
          }
          if (finger && res.layer !== "page") {
            const moved = await dragMovesPageBehind(page, finger, phone);
            if (moved) entry.findings.push({ check: "stuck", level: "error", what: `a real finger dragged on ${moved}`, el: "" });
          }
        }
        if (args.shots) {
          const dir = path.join(args.shots, phone.id);
          fs.mkdirSync(dir, { recursive: true });
          const name = s.id.replace(/[^a-z0-9]+/gi, "-");
          await page.evaluate(() => window.__orRun.scrollTo(0));
          const whole = args.whole && s.layer === "page";
          await shoot(page, phone, path.join(dir, `${name}.png`), whole);
          if (s.shootEnd && !whole) {
            await page.evaluate(() => window.__orRun.scrollTo(1));
            await shoot(page, phone, path.join(dir, `${name}--end.png`));
          }
        }
      } catch (err) {
        entry.findings.push({ check: "harness", level: "error", what: `could not open it: ${String(err.message || err).split("\n")[0].slice(0, 160)}`, el: "" });
      }
      results.push(entry);
    }
    void made;
    // Press the button for Home Assistant's menu, as an owner would, and see the menu open.
    if (!phone.desktop && surfaces.some((s) => s.layer === "page") && await page.evaluate(() => window.__orRun.menuHidden())) {
      const entry = { surface: "(Home Assistant's menu)", findings: [] };
      await reset(page);
      await page.evaluate(() => window.__orRun.press("[data-action='ha-menu']"));
      const opened = await page.waitForFunction(() => window.__orRun.menuOpen(), null, { timeout: 4000 }).then(() => true, () => false);
      if (!opened) entry.findings.push({ check: "wayout", level: "error", what: "pressing it does not open Home Assistant's menu", el: "" });
      else if (args.shots) { await sleep(400); await shoot(page, phone, path.join(args.shots, phone.id, "home-assistant-menu.png")); }
      results.push(entry);
    }
    // The way out is the same answer on every page: say it once.
    const wayout = results.filter((r) => r.findings.some((f) => f.check === "wayout"));
    if (wayout.length) {
      const said = wayout.flatMap((r) => r.findings.filter((f) => f.check === "wayout"));
      for (const r of wayout) r.findings = r.findings.filter((f) => f.check !== "wayout");
      results.push({ surface: `${wayout.length} of ${results.filter((r) => r.layer === "page").length} pages`, findings: said.filter((f, i) => said.findIndex((g) => g.what === f.what) === i) });
    }
  } finally {
    await browser.close();
  }
  return { phone, results, problems };
}

// ---- run, side by side, and report ---------------------------------------------------------------
const queue = [...phones.filter((p) => !p.extra || (args.phone && (args.phone.includes("all") || args.phone.includes(p.id))))];
const done = [];
await Promise.all(Array.from({ length: Math.min(args.jobs, queue.length) }, async () => {
  for (let phone = queue.shift(); phone; phone = queue.shift()) {
    const started = Date.now();
    try { done.push(await runPhone(phone)); }
    catch (err) { done.push({ phone, results: [{ surface: "(start)", findings: [{ check: "harness", level: "error", what: String(err.message || err).split("\n")[0], el: "" }] }], problems: [] }); }
    console.error(`  ${phone.name}: ${Math.round((Date.now() - started) / 1000)}s`);
  }
}));
done.sort((a, b) => phones.indexOf(a.phone) - phones.indexOf(b.phone));

const allowed = (surface, f) => ALLOWED.find((rule) => rule.check === f.check
  && (!rule.surface || surface.includes(rule.surface)) && (!rule.match || `${f.what} ${f.el}`.includes(rule.match)));
let errors = 0;
let notes = 0;
const groups = new Map();
for (const { phone, results } of done) {
  for (const r of results) {
    for (const f of r.findings) {
      const rule = allowed(r.surface, f);
      const level = rule ? "allowed" : f.level;
      if (level === "error") errors++;
      if (level === "note") notes++;
      const key = `${level}|${f.check}|${r.surface}|${f.what.replace(/\d+(\.\d+)?/g, "N")}|${f.el}`;
      const g = groups.get(key) || { level, check: f.check, surface: r.surface, what: f.what, el: f.el, extra: f.extra, phones: [], why: rule?.why };
      g.phones.push(phone.id);
      groups.set(key, g);
    }
  }
}
if (args.out) {
  fs.mkdirSync(path.dirname(args.out), { recursive: true });
  fs.writeFileSync(args.out, JSON.stringify({ panelFrom: args.panelFrom || "worktree", phones: done.map((d) => ({ phone: d.phone.id, results: d.results, problems: d.problems })) }, null, 1));
}
if (!args.desktop) {
  const order = ["error", "note", "allowed"];
  const list = [...groups.values()].sort((a, b) => order.indexOf(a.level) - order.indexOf(b.level) || a.check.localeCompare(b.check) || a.surface.localeCompare(b.surface));
  for (const level of order) {
    const part = list.filter((g) => g.level === level);
    if (!part.length) continue;
    console.log(`\n${level === "error" ? "WRONG" : level === "note" ? "Worth a look (does not fail the run)" : "Known and accepted"} (${part.length})`);
    for (const g of part) {
      const who = g.phones.length === done.length ? (args.screen ? "every one" : "every phone") : g.phones.join(", ");
      console.log(`  [${g.check}] ${g.surface}: ${g.el ? g.el + " — " : ""}${g.what}${g.extra ? ` (${g.extra})` : ""}${g.why ? `  — accepted: ${g.why}` : ""}\n      on ${who}`);
    }
  }
  console.log(`\n${done.length} ${args.screen ? "screen" : "phone"}(s), ${surfaces.length} opened on each: ${errors} wrong, ${notes} worth a look.`);
  for (const d of done) if (d.problems.length) console.log(`  page errors on ${d.phone.id}: ${[...new Set(d.problems)].slice(0, 3).join(" | ")}`);
}
process.exit(errors ? 1 : 0);
