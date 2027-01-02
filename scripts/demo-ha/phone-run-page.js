// Runs INSIDE the demo page (phone-run.mjs injects it before any page script). It adds
// window.__orRun: the phone's strips, made-up reef data for the panel, and the measurements.
// Nothing here talks to Home Assistant: the measurements only read the page, and the made-up
// data replaces the panel's backend calls with answers held in this page.
(() => {
  if (window.__orRun) return;

  // ---- finding things through shadow roots -------------------------------------------------
  const deepQuery = (root, sel) => {
    const hit = root.querySelector?.(sel);
    if (hit) return hit;
    for (const el of root.querySelectorAll?.("*") || []) {
      if (el.shadowRoot) {
        const inner = deepQuery(el.shadowRoot, sel);
        if (inner) return inner;
      }
    }
    return null;
  };
  const panel = () => deepQuery(document, "openreef-panel");
  const root = () => panel().shadowRoot;
  /** What is really drawn at a point, looking inside every shadow root. */
  const deepHit = (x, y) => {
    let el = document.elementFromPoint(x, y);
    for (;;) {
      const inner = el?.shadowRoot?.elementFromPoint(x, y);
      if (!inner || inner === el) return el;
      el = inner;
    }
  };
  const parentOf = (el) => el.parentElement || el.getRootNode()?.host || null;
  const containsDeep = (outer, inner) => {
    for (let n = inner; n; n = parentOf(n)) if (n === outer) return true;
    return false;
  };

  // ---- the strips ----------------------------------------------------------------------------
  // Home Assistant's phone app writes these four properties on the root element; its own pages
  // read them through --safe-area-inset-*. The test browsers have no strips, so we write them.
  let strips = { top: 0, right: 0, bottom: 0, left: 0 };
  const applyStrips = () => {
    const el = document.documentElement;
    if (!el) return false;
    for (const side of ["top", "right", "bottom", "left"]) {
      el.style.setProperty(`--app-safe-area-inset-${side}`, `${strips[side]}px`);
    }
    return true;
  };
  const setStrips = (next) => {
    strips = { ...strips, ...next };
    if (!applyStrips()) {
      new MutationObserver((_, obs) => { if (applyStrips()) obs.disconnect(); }).observe(document, { childList: true });
    }
  };
  /** What the panel itself resolves for Home Assistant's four values (proof the strips arrive). */
  const readStrips = () => {
    const cs = getComputedStyle(panel());
    const out = {};
    for (const side of ["top", "right", "bottom", "left"]) out[side] = cs.getPropertyValue(`--safe-area-inset-${side}`).trim();
    return out;
  };
  /** Draw the strips over the page for a picture. pointer-events:none keeps hit tests honest. */
  const drawStrips = (cutout) => {
    document.getElementById("or-run-strips")?.remove();
    const host = document.createElement("div");
    host.id = "or-run-strips";
    host.style.cssText = "position:fixed;inset:0;z-index:2147483647;pointer-events:none;";
    const band = (css) => {
      const b = document.createElement("div");
      b.style.cssText = `position:absolute;background:rgba(255,45,85,.38);outline:1px solid rgba(255,45,85,.9);${css}`;
      host.appendChild(b);
    };
    if (strips.top) band(`left:0;right:0;top:0;height:${strips.top}px;`);
    if (strips.bottom) band(`left:0;right:0;bottom:0;height:${strips.bottom}px;`);
    if (strips.left) band(`left:0;top:0;bottom:0;width:${strips.left}px;`);
    if (strips.right) band(`right:0;top:0;bottom:0;width:${strips.right}px;`);
    if (cutout) {
      const c = document.createElement("div");
      c.style.cssText = `position:absolute;background:#000;${cutout}`;
      host.appendChild(c);
    }
    document.body.appendChild(host);
  };
  const clearStrips = () => document.getElementById("or-run-strips")?.remove();

  // ---- made-up reef data ---------------------------------------------------------------------
  // The demo Home Assistant has six fake switches and ten fake sensors. For every feature it has
  // no data for, the panel is handed recorded answers instead (the marketing site's showroom
  // tank). From then on the panel's backend calls are answered here and never leave the page, so
  // no button can switch anything, fake or not.
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const showroom = async (fx) => {
    const p = panel();
    const recorded = [
      ...Object.entries(fx.ws).map(([type, payload]) => ({ type, params: {}, payload })),
      ...(fx.asked || []),
    ];
    const ask = (msg) => {
      const { type, ...question } = msg;
      const ignored = fx.ignore?.[type] || [];
      const found = recorded.find((entry) => entry.type === type
        && Object.entries(entry.params).every(([k, v]) => question[k] === v)
        && Object.keys(question).every((k) => k in entry.params || ignored.includes(k) || k === "quiet"))
        || recorded.find((entry) => entry.type === type);
      return found && clone(found.payload);
    };
    const calls = { answered: new Set(), refused: new Set() };
    const fake = async (msg) => {
      const answer = window.__orRun.answers?.[msg?.type]?.(msg) ?? ask(msg || {});
      if (answer === undefined) {
        calls.refused.add(msg?.type);
        throw new Error("Phone run-through: nothing recorded for this, so nothing changed.");
      }
      calls.answered.add(msg.type);
      return answer;
    };
    const wrap = (hass) => ({
      ...hass,
      states: { ...hass.states, ...fx.states },
      callWS: fake,
      callService: async () => undefined,
      callApi: async () => { throw new Error("Phone run-through: nothing recorded for this."); },
      connection: {
        sendMessagePromise: fake,
        subscribeMessage: async () => () => {},
        subscribeEvents: async () => () => {},
        addEventListener() {}, removeEventListener() {},
      },
    });
    const own = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(p), "hass");
    Object.defineProperty(p, "hass", {
      configurable: true,
      get: () => p._hass,
      set(next) { own.set.call(p, wrap(next)); },
    });
    p.hass = p._hass;
    p._busy = false;
    await p._loadConfig();
    window.__orRun.calls = calls;
    // One screen may change what is answered to one request, such as a water change that is
    // running. `change` is handed a copy of the recorded answer, and `again` asks the panel to
    // fetch it anew. unchange() takes every change away and fetches the recorded answers back.
    const again = [];
    window.__orRun.change = async (type, change, reload) => {
      window.__orRun.answers[type] = (msg) => { const a = ask(msg || {}); change(a); return a; };
      again.push(reload);
      await reload(p);
    };
    window.__orRun.unchange = async () => {
      window.__orRun.answers = {};
      for (const reload of again.splice(0)) await reload(p);
    };
    return { tank: p._config?.tank?.name, version: p._integrationVersion };
  };

  // ---- Home Assistant's own menu -------------------------------------------------------------
  /** Home Assistant shows no menu of its own: it is narrow, or its menu is set to hidden. */
  const menuHidden = () => window.matchMedia("(max-width: 870px)").matches || panel()._hass?.dockedSidebar === "always_hidden";
  /** Whether the menu is open as a drawer over the page. */
  const menuOpen = () => { const d = deepQuery(document, "ha-drawer"); return Boolean(d && (d.open === true || d.hasAttribute("open"))); };

  // ---- driving the panel ---------------------------------------------------------------------
  /** Press a data-action the way the panel's own click handler hears it. */
  const act = (action, data = {}) => {
    const b = document.createElement("button");
    b.dataset.action = action;
    for (const [k, v] of Object.entries(data)) b.dataset[k] = v;
    b.style.display = "none";
    root().appendChild(b);
    b.click();
    b.remove();
  };
  /** Click the first element in the panel that matches. Returns false when there is none. */
  const press = (selector, index = 0) => {
    const el = root().querySelectorAll(selector)[index];
    if (!el) return false;
    el.click();
    return true;
  };
  const openDetails = (scope) => {
    let n = 0;
    for (const d of (scope || root()).querySelectorAll("details:not([open])")) { d.open = true; n++; }
    return n;
  };

  // ---- the measurements ----------------------------------------------------------------------
  const CLOSER_TEXT = /^(✕|×|x|close|back|cancel|save|save settings|stop|done|exit|dismiss|not now|keep|discard|confirm|←.*|‹.*)$/i;
  const CLOSER_ACTION = /(^|-)(close|cancel|exit|dismiss|back|prev|save|stop|abort|confirm)(-|$)/;
  // Actions that switch equipment, or start and stop a job that runs pumps.
  const SWITCH_ACTIONS = new Set(["toggle-equipment", "confirm-toggle-equipment", "toggle-armed", "set-mode", "apply-mode",
    "pulse-mode-pick", "pulse-mode-apply", "awc-run", "awc-abort", "awc-resume", "awc-cal-run", "awc-focus-run",
    "doser-dose-now", "doser-prime", "doser-cal-run", "doser-verify-dose", "doser-resume",
    "mixing-start", "mixing-abort", "mixing-stir-now", "mixing-rodi-draw", "mixing-rodi-fill", "mixing-rodi-stop",
    "mixing-cal-start", "mixing-cal-stop", "cultures-rodi-draw", "cultures-rodi-stop", "cooling-dehum", "cooling-vent",
    "nps-enrich-dose", "nps-enrich-second-dose", "nps-timeline-dosenow", "spawn-exec-resume"]);

  const describe = (el) => {
    if (!el) return "(nothing)";
    const cls = typeof el.className === "string" && el.className.trim()
      ? "." + el.className.trim().split(/\s+/).slice(0, 3).join(".") : "";
    const action = el.dataset?.action ? `[${el.dataset.action}]` : "";
    const text = (el.getAttribute?.("aria-label") || el.textContent || el.getAttribute?.("placeholder") || "")
      .replace(/\s+/g, " ").trim().slice(0, 28);
    return `${el.localName}${cls}${action}${text ? ` "${text}"` : ""}`;
  };

  const layer = () => {
    const r = root();
    const scrim = r.querySelector("openreef-beta-fab")?.shadowRoot?.querySelector(".orb-scrim");
    if (scrim) return { kind: "feedback", el: scrim };
    const pulse = r.querySelector(".pulse-root");
    if (pulse) {
      const focus = pulse.querySelector(".pulse-focus");
      return focus ? { kind: "pulse-card", el: focus } : { kind: "pulse", el: pulse };
    }
    const full = r.querySelector(".panel.diagram-stage.is-full");
    if (full) return { kind: "fullscreen", el: full };
    const modals = r.querySelectorAll(".modal");
    if (modals.length) return { kind: "window", el: modals[modals.length - 1] };
    return { kind: "page", el: r.querySelector(".page") || r };
  };

  const all = (scope, sel) => {
    const out = [...scope.querySelectorAll(sel)];
    for (const el of scope.querySelectorAll("*")) if (el.shadowRoot) out.push(...all(el.shadowRoot, sel));
    return out;
  };
  const shown = (el) => {
    if (!el.getClientRects().length) return false;
    // What sits inside a closed disclosure still has a box in today's browsers, but is not drawn.
    if (el.checkVisibility && !el.checkVisibility()) return false;
    for (let d = el.closest?.("details:not([open])"); d; d = d.parentElement?.closest("details:not([open])")) {
      if (!(el.closest("summary")?.parentElement === d)) return false;
    }
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.pointerEvents === "none" && el.localName !== "h1" && el.localName !== "h2" && el.localName !== "h3") return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    for (let n = el; n; n = parentOf(n)) if (Number(getComputedStyle(n).opacity) === 0) return false;
    return true;
  };
  const scrollsY = (el) => {
    const cs = getComputedStyle(el);
    return /(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 1;
  };
  const scrollsX = (el) => /(auto|scroll)/.test(getComputedStyle(el).overflowX) && el.scrollWidth > el.clientWidth + 1;
  // The strips that are made to be swiped sideways. Anything else that slides is a fault.
  const SWIPED = ".tabs, .subnav, .cooling-grid-wrap, .cooling-strip, .report-table-wrap, .feed-overview-chart, .feed-timeline-desktop, [style*=\"overflow-x:auto\"], [style*=\"overflow-x: auto\"]";
  const pageScroller = () => {
    // Home Assistant scrolls the document for a panel; fall back to whatever ancestor scrolls.
    for (let n = parentOf(panel()); n; n = parentOf(n)) if (scrollsY(n)) return n;
    return document.scrollingElement;
  };
  const scrollers = (lay) => {
    const list = all(lay.el, "*").filter(scrollsY);
    if (scrollsY(lay.el)) list.unshift(lay.el);
    if (lay.kind === "page") list.unshift(pageScroller());
    return list;
  };
  const pinnedBy = (el, stop) => {
    for (let n = el; n && n !== stop; n = parentOf(n)) {
      const cs = getComputedStyle(n);
      if (cs.position === "fixed") return n;
      // A sticky bar is pinned only while it is held at its offset; before that it scrolls with the page.
      if (cs.position === "sticky" && Math.abs(n.getBoundingClientRect().top - (parseFloat(cs.top) || 0)) < 1.5) return n;
    }
    return null;
  };
  const insideXScroller = (el) => {
    for (let n = parentOf(el); n; n = parentOf(n)) if (scrollsX(n)) return n;
    return null;
  };
  const inDrawing = (el) => el.namespaceURI === "http://www.w3.org/2000/svg";
  const isCloser = (el) => {
    if (!el.matches("button, a, [role=button], [data-action]")) return false;
    const text = (el.textContent || "").replace(/\s+/g, " ").trim();
    const label = el.getAttribute("aria-label") || el.getAttribute("title") || "";
    return el.matches(".close, .pulse-close, .diag-full-close, .orb-icon")
      || CLOSER_ACTION.test(el.dataset.action || "")
      || (CLOSER_TEXT.test(text) && !(text.toLowerCase() === "done" && el.closest(".page"))) || /^(close|back|cancel|exit)/i.test(label);
  };
  const isSwitch = (el) => el.matches("button, [role=button], [data-action], input[type=checkbox]")
    && (SWITCH_ACTIONS.has(el.dataset.action || "") || el.closest?.(".control-switch, .arm-switch") != null);
  /** The box a finger actually presses: a checkbox or radio is pressed through its label. */
  const pressBox = (el) => {
    if (el.matches("input[type=checkbox], input[type=radio]")) {
      const label = el.closest("label");
      if (label) return label.getBoundingClientRect();
    }
    return el.getBoundingClientRect();
  };
  const textLines = (el) => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const tops = new Set();
    for (const r of range.getClientRects()) if (r.width > 1) tops.add(Math.round(r.top / 4));
    return tops.size;
  };

  /**
   * Measure whatever is open. `opts.keyboard` is the height the on-screen keyboard takes off
   * the bottom (the caller has already shortened the page by it on Android-style phones).
   * `opts.screen` is a tablet or a computer: no zooming, and the faults of a wide screen are
   * looked for too. `opts.touch` is false when it is worked with a mouse.
   */
  const audit = (opts = {}) => {
    const findings = [];
    const add = (check, level, what, el, extra = "") => findings.push({
      check, level, what, el: el ? describe(el) : "", extra,
    });
    const lay = layer();
    const W = window.innerWidth;
    const H = window.innerHeight;
    const clear = { top: strips.top, bottom: H - strips.bottom, left: strips.left, right: W - strips.right };
    const INTERACTIVE = "button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [data-action], [tabindex]:not([tabindex='-1'])";
    const HEADING = "h1, h2, h3";
    const scope = lay.kind === "page" ? root() : lay.el;
    const inLayer = (el) => lay.kind === "page"
      ? !el.closest?.(".modal, .pulse-root") : true;
    // A backdrop that closes the layer fills the screen behind it; its middle is the layer itself.
    const backdrop = (el) => {
      const r = el.getBoundingClientRect(); const strips = readStrips(); const px = (side) => parseFloat(strips[side]) || 0;
      return r.width >= (W - px("left") - px("right")) * 0.9 && r.height >= (H - px("top") - px("bottom")) * 0.9;
    };
    const candidates = () => all(scope, `${INTERACTIVE}, ${HEADING}`).filter((el) => shown(el) && inLayer(el) && !backdrop(el));
    /** The words of something, not the box they sit in. Null when it has none. */
    const wordsBox = (el) => {
      const range = document.createRange();
      range.selectNodeContents(el);
      const rects = [...range.getClientRects()].filter((r) => r.width > 1);
      if (!rects.length) return null;
      const left = Math.min(...rects.map((r) => r.left)); const top = Math.min(...rects.map((r) => r.top));
      const right = Math.max(...rects.map((r) => r.right)); const bottom = Math.max(...rects.map((r) => r.bottom));
      return { left, top, right, bottom, width: right - left, height: bottom - top };
    };
    /** The words of a heading, not the full-width box it sits in. */
    const inkBox = (el) => (el.matches(HEADING) && wordsBox(el)) || el.getBoundingClientRect();
    const sc = scrollers(lay);
    const saved = sc.map((s) => [s, s.scrollTop, s.scrollLeft]);
    const setAll = (frac) => { for (const s of sc) s.scrollTop = Math.round((s.scrollHeight - s.clientHeight) * frac); };

    const stripOf = (r) => {
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      if (cy < clear.top && r.bottom > 0) return "top";
      if (cy > clear.bottom && r.top < H) return "bottom";
      if (cx < clear.left && r.right > 0) return "left";
      if (cx > clear.right && r.left < W) return "right";
      return "";
    };
    /** The part of a box that is really drawn: what is left after every scrolling ancestor clips it. */
    const drawn = (el) => {
      const r = el.getBoundingClientRect();
      let box = { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
      for (let n = parentOf(el); n && n !== document.documentElement; n = parentOf(n)) {
        const cs = getComputedStyle(n);
        if (cs.overflowX === "visible" && cs.overflowY === "visible") continue;
        const c = n.getBoundingClientRect();
        box = { left: Math.max(box.left, c.left), top: Math.max(box.top, c.top), right: Math.min(box.right, c.right), bottom: Math.min(box.bottom, c.bottom) };
      }
      const width = Math.max(0, box.right - box.left); const height = Math.max(0, box.bottom - box.top);
      return { ...box, width, height, share: r.width * r.height ? (width * height) / (r.width * r.height) : 0 };
    };
    const hitOk = (el) => {
      const r = drawn(el);
      const x = Math.min(Math.max(r.left + r.width / 2, 1), W - 1);
      const y = Math.min(Math.max(r.top + r.height / 2, 1), H - 1);
      const got = deepHit(x, y);
      if (!got) return { ok: false, by: null };
      if (got === el || containsDeep(el, got)) return { ok: true };
      // A label hands its press to the box inside it, and a heading is only read.
      const label = got.closest?.("label");
      if (label && label.contains(el)) return { ok: true };
      if (containsDeep(got, el) && !got.matches(INTERACTIVE)) return { ok: true };
      return { ok: false, by: got };
    };

    // 1. Hidden or unreachable. Bring each thing to the middle of the screen, as a thumb would,
    //    and ask the page what is really there.
    const seen = new Set();
    const rail = lay.kind === "page" ? root().querySelector(".tabs") : null;
    const railAt = rail?.scrollLeft;
    for (const el of candidates()) {
      if (el.disabled) continue;
      el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      const r = el.getBoundingClientRect();
      const key = describe(el);
      const offScreen = r.bottom <= 0 || r.top >= H || r.right <= 0 || r.left >= W;
      if (offScreen) {
        if (insideXScroller(el)) continue;
        if (!seen.has("off" + key)) add("hidden", "error", "cannot be brought onto the screen", el, `at ${Math.round(r.left)},${Math.round(r.top)}`);
        seen.add("off" + key);
        continue;
      }
      const strip = stripOf(r);
      if (strip && !(insideXScroller(el) && (strip === "left" || strip === "right"))) {
        if (!seen.has("strip" + key)) add("hidden", "error", `stays under the ${strip} strip`, el, `box ${Math.round(r.left)},${Math.round(r.top)} ${Math.round(r.width)}x${Math.round(r.height)}`);
        seen.add("strip" + key);
        continue;
      }
      // A heading is only read; a spot in a drawing is pressed on its own shape, not its box.
      if (el.matches(HEADING) || inDrawing(el)) continue;
      const hit = hitOk(el);
      if (!hit.ok && !seen.has("cover" + key)) {
        add("hidden", "error", `covered by ${describe(hit.by)}`, el);
        seen.add("cover" + key);
      }
    }
    if (rail) rail.scrollLeft = railAt; // as the page left it, with the page an owner is on in view

    // The same again at the top, the middle and the end, for what does not move with the page
    // (a cross pinned to a corner, a sticky bar) and for what the page starts and ends with.
    const closers = new Map();
    for (const [name, frac] of [["top", 0], ["middle", 0.5], ["end", 1]]) {
      setAll(frac);
      for (const el of candidates()) {
        const r = el.getBoundingClientRect();
        if (r.bottom <= 0 || r.top >= H) continue;
        // Scrolled most of the way out of an inner list: not on show, so nothing to press yet.
        if (drawn(el).share < 0.5) continue;
        const pin = pinnedBy(el, lay.kind === "page" ? null : lay.el);
        const still = pin || !sc.some((s) => s === document.scrollingElement || containsDeep(s, el));
        const strip = stripOf(r);
        const sideways = strip === "left" || strip === "right";
        const atEdge = (name === "top" && strip === "top") || (name === "end" && strip === "bottom");
        if (strip && (still || atEdge || sideways) && !(sideways && insideXScroller(el))) {
          // One finding for a pinned bar, not one for each button in it.
          const owner = pin && pin !== el ? pin : el;
          const key = `strip${strip}${describe(owner)}`;
          const pb = owner.getBoundingClientRect();
          if (!seen.has(key) && !seen.has(`strip${describe(el)}`)) add("hidden", "error", `${pin ? "pinned " : ""}under the ${strip} strip with the page at its ${name}`, owner, `box ${Math.round(pb.left)},${Math.round(pb.top)} ${Math.round(pb.width)}x${Math.round(pb.height)}`);
          seen.add(key);
        } else if (still && !el.matches(HEADING) && !el.disabled && !inDrawing(el)) {
          const hit = hitOk(el);
          const key = `pin${describe(el)}`;
          // The page buttons slide under the pinned menu button; the one an owner is on must not be there.
          const slid = hit.by?.closest?.(".ha-menu") && el.matches(".tabs button:not(.active)");
          if (!hit.ok && !slid && !seen.has(key)) {
            add("hidden", "error", `pinned, and covered by ${describe(hit.by)} with the page at its ${name}`, el);
            seen.add(key);
          }
        }
        if (isCloser(el)) {
          const c = closers.get(describe(el)) || { el, states: [] };
          if (!strip && (el.disabled || hitOk(el).ok)) c.states.push(name);
          closers.set(describe(el), c);
        }
      }
    }
    if (lay.kind !== "page" && closers.size === 0) add("hidden", "error", "nothing on this layer closes it", lay.el);

    // 2. Sideways.
    setAll(0);
    const sideScroll = (lay.kind === "page" ? [document.scrollingElement, pageScroller()] : [lay.el, ...sc])
      .filter((s, i, list) => s && list.indexOf(s) === i && s.scrollWidth > s.clientWidth + 1);
    // A box that is not a strip made to be swiped, and has more in it than its width, is cut off at
    // its edge. A window that is short enough not to scroll up and down is only seen here.
    for (const el of all(lay.el, "*")) {
      if (scrollsX(el) && shown(el) && !el.matches(SWIPED) && !sideScroll.includes(el)) sideScroll.push(el);
    }
    if (lay.kind !== "page" && scrollsX(lay.el) && !sideScroll.includes(lay.el)) sideScroll.push(lay.el);
    for (const box of sideScroll) {
      const edge = box === document.scrollingElement ? W : box.getBoundingClientRect().right;
      const wide = all(box === document.scrollingElement ? scope : box, "*").filter((el) => shown(el) && inLayer(el) && (insideXScroller(el) || box) === box)
        .map((el) => ({ el, over: Math.round(el.getBoundingClientRect().right - edge) }))
        .filter((x) => x.over > 1).sort((a, b) => b.over - a.over);
      // The innermost offenders are the cause; their ancestors only follow.
      const causes = wide.filter((x) => !wide.some((y) => y !== x && x.el.contains(y.el))).slice(0, 4);
      add("sideways", "error", `slides sideways by ${box.scrollWidth - box.clientWidth}px`, box,
        causes.map((x) => `${describe(x.el)} +${x.over}px`).join("; "));
    }

    // 3. Cut off or overlapping.
    const texty = all(scope, "button, strong, b, span, small, h1, h2, h3, h4, p, label, td, th, a, em, div")
      .filter((el) => shown(el) && inLayer(el) && el.childElementCount === 0 && (el.textContent || "").trim());
    for (const el of texty) {
      const cs = getComputedStyle(el);
      const text = el.textContent.replace(/\s+/g, " ").trim();
      if (/(hidden|clip)/.test(cs.overflowX) && el.scrollWidth > el.clientWidth + 1) {
        const dots = cs.textOverflow === "ellipsis";
        add("cutoff", dots ? "note" : "error", dots ? "shortened with …" : "words cut off at the edge", el, `${el.scrollWidth - el.clientWidth}px lost`);
      }
      // A reading and its unit belong on one line.
      if (text.length <= 14 && /^[<>~≈±+−-]?\s?\d[\d.,:]*\s?[^\d\s]{0,6}$/.test(text) && textLines(el) > 1) {
        // In a sentence the words wrap where they fall; only a space that does not break would hold them,
        // which is wording and not layout. A reading that stands alone is the fault.
        const inSentence = getComputedStyle(el).display === "inline" && (el.parentElement?.textContent || "").trim().length > text.length + 12;
        add("cutoff", inSentence ? "note" : "error", `a number or its unit wraps onto a second line${inSentence ? ", in a sentence" : ""}`, el);
      }
      if (el.localName === "button" && textLines(el) > 2) add("cutoff", "note", "button label on three or more lines", el);
    }
    // A card that hides what sticks out of it keeps the page from sliding, so neither check above
    // sees it: its words and buttons just stop at its edge.
    const lost = new Map();
    for (const el of new Set([...texty, ...candidates()])) {
      if (inDrawing(el)) continue;
      const r = el.matches("input, select, textarea") ? el.getBoundingClientRect() : wordsBox(el);
      if (!r) continue;
      for (let n = parentOf(el); n && n !== panel(); n = parentOf(n)) {
        const cs = getComputedStyle(n);
        // A finger can bring it into view, or it fades out at the edge on purpose.
        if (/(auto|scroll)/.test(cs.overflowX) || (cs.maskImage || "none") !== "none") break;
        if (!/(hidden|clip)/.test(cs.overflowX)) continue;
        const edge = n.getBoundingClientRect();
        const over = Math.round(Math.max(r.right - edge.right, edge.left - r.left));
        if (over > 2 && over > (lost.get(n)?.over || 0)) lost.set(n, { over, el });
      }
    }
    for (const [box, { over, el }] of lost) add("cutoff", "error", `runs off the edge of ${describe(box)}`, el, `${over}px lost`);
    // Words wider than the box they were given lie over whatever is beside it. Nothing slides and
    // nothing is cut, so only measuring the words against the box shows it.
    for (const el of texty) {
      if (inDrawing(el)) continue;
      let box = el;
      while (box && box !== panel() && getComputedStyle(box).display === "inline") box = parentOf(box);
      const words = wordsBox(el);
      if (!words || !box || box === panel() || getComputedStyle(box).overflowX !== "visible") continue;
      const edge = box.getBoundingClientRect();
      const over = Math.round(Math.max(words.right - edge.right, edge.left - words.left));
      if (over > 2) add("cutoff", "error", `words spill out of their box`, el, `${over}px over`);
    }
    // Only the part that is drawn counts: a tile half scrolled out of its list does not touch what lies past the list's edge.
    const clip = (r, d) => ({ left: Math.max(r.left, d.left), top: Math.max(r.top, d.top), right: Math.min(r.right, d.right), bottom: Math.min(r.bottom, d.bottom) });
    const boxes = candidates().map((el) => ({ el, d: drawn(el) })).filter((b) => b.d.share >= 0.5).map((b) => ({ el: b.el, r: clip(inkBox(b.el), b.d) }))
      .filter((b) => b.r.bottom > 0 && b.r.top < H);
    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i]; const b = boxes[j];
        if (containsDeep(a.el, b.el) || containsDeep(b.el, a.el)) continue;
        // A drawing's spots sit where the drawing puts them, and a floating button passes over
        // the page as it scrolls: the press test above says whether either is ever in the way.
        if (inDrawing(a.el) || inDrawing(b.el)) continue;
        if ([a.el, b.el].some((el) => el.matches(".ha-menu")) && [a.el, b.el].some((el) => el.matches(".tabs button:not(.ha-menu)"))) continue; // the page buttons slide under it
        if (Boolean(pinnedBy(a.el, null)) !== Boolean(pinnedBy(b.el, null))) continue;
        // Words in a sentence that wrap: each one's box spans both lines though the words never touch.
        if ([a.el, b.el].some((el) => getComputedStyle(el).display === "inline" && el.getClientRects().length > 1)) continue;
        const ox = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
        const oy = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
        if (ox > 4 && oy > 4) {
          const key = `lap${describe(a.el)}${describe(b.el)}`;
          if (!seen.has(key)) add("overlap", "error", `overlaps ${describe(b.el)} by ${Math.round(ox)}x${Math.round(oy)}px`, a.el);
          seen.add(key);
        }
      }
    }

    // 4. Too small or too close.
    const pressables = candidates().filter((el) => !el.matches(HEADING) && !el.matches("summary") || el.matches("summary"))
      .filter((el) => el.matches(INTERACTIVE));
    const small = [];
    for (const el of pressables) {
      const r = pressBox(el);
      // offsetWidth is the size as laid out: a card that is still easing in is drawn a few percent smaller for a moment.
      const min = Math.round(Math.min(Math.max(r.width, el.offsetWidth || 0), Math.max(r.height, el.offsetHeight || 0)) * 10) / 10;
      const vital = isCloser(el) || isSwitch(el);
      if (opts.screen && !opts.touch) continue; // a mouse can press something small
      if (vital && min < 43.5) { // half a pixel of grace: a card that is still easing in measures 43.9
        const key = `small${describe(el)}`;
        if (!seen.has(key)) add("small", "error", `${isSwitch(el) ? "switches equipment" : "closes, goes back or saves"}, but is ${Math.round(r.width)}x${Math.round(r.height)}px`, el);
        seen.add(key);
      } else if (!vital && min < 32 && !el.matches("input[type=range], a[href]")) small.push({ el, min, r });
    }
    if (small.length) {
      small.sort((a, b) => a.min - b.min);
      const kinds = new Map();
      for (const s of small) {
        const key = describe(s.el).replace(/ ".*$/, "");
        if (!kinds.has(key)) kinds.set(key, { ...s, n: 0 });
        kinds.get(key).n++;
      }
      for (const [key, s] of [...kinds].slice(0, 12)) {
        add("small", "note", `${Math.round(s.r.width)}x${Math.round(s.r.height)}px to press (${s.n} like it)`, s.el, key);
      }
    }
    const switches = pressables.filter(isSwitch).map((el) => ({ el, r: pressBox(el) }));
    for (let i = 0; i < switches.length; i++) {
      for (let j = i + 1; j < switches.length; j++) {
        const a = switches[i]; const b = switches[j];
        if (containsDeep(a.el, b.el) || containsDeep(b.el, a.el)) continue;
        const gx = Math.max(a.r.left, b.r.left) - Math.min(a.r.right, b.r.right);
        const gy = Math.max(a.r.top, b.r.top) - Math.min(a.r.bottom, b.r.bottom);
        const sameRow = gy < 0 && gx >= 0;
        const sameCol = gx < 0 && gy >= 0;
        if ((!opts.screen || opts.touch) && ((sameRow && gx < 6) || (sameCol && gy < 6))) {
          const key = `close${describe(a.el)}${describe(b.el)}`;
          if (!seen.has(key)) add("small", "error", `only ${Math.round(sameRow ? gx : gy)}px from ${describe(b.el)}; a slip switches the wrong one`, a.el);
          seen.add(key);
        }
      }
    }

    // 5. Stuck.
    // A box that scrolls, squeezed to no height: everything inside it is there and cannot be seen.
    for (const el of all(scope, "*")) {
      if (!inLayer(el) || inDrawing(el) || el.clientHeight > 3 || el.scrollHeight < 16 || !el.checkVisibility?.()) continue;
      const cs = getComputedStyle(el);
      if (cs.display === "inline" || !/(auto|scroll|hidden)/.test(cs.overflowY) || !el.getBoundingClientRect().width) continue;
      // Words kept for a screen reader only are clipped to a dot on purpose.
      if (cs.clipPath !== "none" || el.offsetWidth <= 1) continue;
      add("hidden", "error", `squeezed to nothing: ${el.scrollHeight}px of content inside cannot be seen`, el);
    }
    // A camera picture bigger than its frame loses an edge: the frame hides what sticks out.
    for (const el of opts.screen ? all(scope, ".cam-dialog .cam-stage > :is(img, video)") : []) {
      if (!el.checkVisibility?.()) continue;
      const f = el.parentElement.getBoundingClientRect(); const r = el.getBoundingClientRect();
      const lost = Math.round(Math.max(f.top - r.top, r.bottom - f.bottom, f.left - r.left, r.right - f.right));
      if (lost > 2) add("cutoff", "error", "the picture is bigger than its frame", el, `${lost}px lost`);
    }
    if (lay.kind !== "page") {
      if (sc.length > 1 && sc.some((a) => sc.some((b) => a !== b && a.contains(b)))) {
        add("stuck", "error", "two scrolling areas, one inside the other", sc[0], sc.map(describe).join(" > "));
      }
      // A finger dragged on this layer must not move the page behind it. That holds when the
      // drag lands in something that scrolls and keeps its overscroll, or the layer refuses drags.
      // This reads the styles only. On the Chromium phones phone-run.mjs also drags a real
      // finger across the layer; WebKit here cannot be handed one, so an iPhone has this alone.
      const behind = pageScroller() || document.scrollingElement;
      if (behind && behind.scrollHeight > behind.clientHeight + 1) {
        const leaks = [];
        for (const [x, y, where] of [[W / 2, H / 2, "its middle"], [3, H / 2, "its edge"]]) {
          let held = false;
          for (let n = deepHit(x, y); n; n = parentOf(n)) {
            const cs = getComputedStyle(n);
            if (scrollsY(n) && /(contain|none)/.test(cs.overscrollBehaviorY)) { held = true; break; }
            if (cs.touchAction === "none" || cs.touchAction === "pan-x") { held = true; break; }
            if (n === lay.el) break;
          }
          if (!held) leaks.push(where);
        }
        if (leaks.length) add("stuck", "error", `a drag on ${leaks.join(" or ")} scrolls the page behind instead`, lay.el);
      }
      const box = (lay.el.querySelector(".wizard, .orb-sheet, .pulse-focus-card") || lay.el).getBoundingClientRect();
      if (!sc.length && (box.height > H + 1 || box.bottom > H + 1 || box.top < -1)) {
        add("stuck", "error", `taller than the phone (${Math.round(box.height)}px in ${H}px) and does not scroll`, lay.el);
      }
    }

    // 6. Zooming. An iPhone zooms in on any box whose text is under 16px, and stays zoomed. Only an
    //    iPhone does: an iPad and a computer do not.
    const boxesSeen = new Set();
    for (const el of opts.screen ? [] : all(scope, "input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=range]):not([type=color]):not([type=file]):not([type=button]):not([type=submit]), select, textarea")) {
      if (!shown(el) || !inLayer(el)) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      const key = describe(el).replace(/ ".*$/, "");
      if (size < 16 && !boxesSeen.has(key)) {
        add("zoom", "error", `text in this box is ${Math.round(size * 10) / 10}px, so an iPhone zooms in`, el);
        boxesSeen.add(key);
      }
    }

    // 7. The way out: Home Assistant's own menu, from every page, when Home Assistant itself shows
    //    no menu. When it does, a second button for it would only be in the way.
    if (lay.kind === "page") {
      const menu = root().querySelector("[data-action='ha-menu']");
      const there = Boolean(menu && shown(menu));
      if (!menuHidden() && there) add("wayout", "error", "a button for Home Assistant's menu, which is on show already", menu);
      // Up to 1024px the page buttons are pinned, and it is one of them; above that they scroll away with the page.
      if (menuHidden()) for (const [name, frac] of W <= 1024 ? [["top", 0], ["middle", 0.5], ["end", 1]] : [["top", 0]]) {
        setAll(frac);
        const r = there && menu.getBoundingClientRect();
        if (there && frac === 0 && (r.top >= H || stripOf(r) === "bottom")) continue; // messages can push the page buttons below a low screen: one scroll away
        if (!there || stripOf(r) || r.bottom <= 0 || !hitOk(menu).ok) { add("wayout", "error", `no button opens Home Assistant's own menu with the page at its ${name}`, menu); break; }
        if (Math.min(r.width, r.height) < 43.5) add("wayout", "error", `the button for Home Assistant's menu is ${Math.round(r.width)}x${Math.round(r.height)}px`, menu);
        const near = candidates().filter((el) => isSwitch(el) && !pinnedBy(el, null)).find((el) => {
          const b = el.getBoundingClientRect();
          return frac === 0 && Math.max(b.left - r.right, r.left - b.right) < 12 && Math.max(b.top - r.bottom, r.top - b.bottom) < 12;
        });
        if (near) add("wayout", "error", "the button for Home Assistant's menu crowds one that switches equipment", near);
      }
      setAll(0);
    }

    // 8. What any screen can do wrong beside a coloured line or a browser's own button.
    for (const el of texty) {
      if (inDrawing(el) || el.localName === "button") continue;
      const words = wordsBox(el);
      if (!words) continue;
      for (let n = el, up = 0; n && up < 4 && n !== panel(); n = parentOf(n), up++) {
        const cs = getComputedStyle(n);
        const line = parseFloat(cs.borderLeftWidth) || 0;
        const inset = /inset/.test(cs.boxShadow) ? parseFloat(/(-?[\d.]+)px 0px 0px 0px inset/.exec(cs.boxShadow)?.[1]) || 0 : 0;
        const coloured = (line >= 2 && line > (parseFloat(cs.borderRightWidth) || 0) ? line : 0) || inset;
        if (!coloured) continue;
        const gap = words.left - n.getBoundingClientRect().left - coloured;
        const key = `line${describe(n)}`;
        if (gap < 5 && gap > -coloured - 2 && !seen.has(key)) { add("cramped", "error", `${Math.round(gap)}px from the coloured line beside it`, el, describe(n)); seen.add(key); }
        break;
      }
      // The same inside a box drawn all the way round: its words keep off its edge.
      for (let n = el, up = 0; n && up < 3 && n !== panel(); n = parentOf(n), up++) {
        const cs = getComputedStyle(n);
        if (!["Left", "Top", "Bottom"].every((side) => parseFloat(cs[`border${side}Width`]) >= 0.5 && cs[`border${side}Style`] !== "none")) continue;
        if (n.matches("button, summary, [role=button], svg *") || cs.textAlign === "center") break;
        const gap = words.left - n.getBoundingClientRect().left - parseFloat(cs.borderLeftWidth);
        const key = `edge${describe(n).replace(/ ".*$/, "")}`;
        if (gap < 4 && gap > -3 && !seen.has(key)) { add("cramped", "error", `${Math.round(gap)}px from the edge of the box it is in`, el, describe(n)); seen.add(key); }
        break;
      }
    }
    // A pill or a word that lies under a window's own cross.
    if (lay.kind !== "page") {
      setAll(0);
      const cross = all(lay.el, ".close, .pulse-focus-close, .orb-icon").find((el) => shown(el));
      const c = cross?.getBoundingClientRect();
      if (c) for (const el of texty) {
        if (containsDeep(cross, el)) continue;
        const w = el.matches(".pill") ? el.getBoundingClientRect() : wordsBox(el);
        if (w && Math.min(w.right, c.right) - Math.max(w.left, c.left) > 3 && Math.min(w.bottom, c.bottom) - Math.max(w.top, c.top) > 3) add("overlap", "error", "lies under the cross that closes this window", el);
      }
    }
    const plain = document.createElement("button");
    plain.style.cssText = "all:revert;position:absolute";
    root().append(plain);
    const plainFill = getComputedStyle(plain).backgroundColor;
    plain.remove();
    for (const el of all(scope, "button")) {
      const cs = getComputedStyle(el);
      if (shown(el) && inLayer(el) && cs.borderTopStyle === "outset" && cs.backgroundColor === plainFill && !seen.has(`bare${describe(el)}`)) {
        add("bare", "error", "a button with no style of its own", el); seen.add(`bare${describe(el)}`);
      }
    }

    if (opts.screen) {
      // 9. What only a wide screen does.
      const innerWidth_ = (el) => { const cs = getComputedStyle(el); return el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight); };
      // One short thing stretched right across.
      for (const el of candidates()) {
        if (!el.matches("button, input:not([type=range]), select") || inDrawing(el)) continue;
        const r = el.getBoundingClientRect();
        const key = `stretch${describe(el).replace(/ ".*$/, "")}`;
        if (r.width <= 700 || seen.has(key)) continue;
        if (el.localName === "button" && (wordsBox(el)?.width || 0) > r.width * 0.4) continue;
        if (el.localName === "button" && el.childElementCount > 1) continue; // a row or a card that is pressed whole
        add("wide", "note", `${Math.round(r.width)}px wide for a short ${el.localName === "button" ? "label" : "answer"}`, el); seen.add(key);
      }
      // Lines too long to read easily: the eye loses its place past about 100 letters.
      const long = new Map();
      for (const el of all(scope, "p, li, small, span, strong, div, td, summary")) {
        if (!shown(el) || !inLayer(el) || inDrawing(el)) continue;
        const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 20);
        const text = (el.textContent || "").replace(/\s+/g, " ").trim();
        if (!own || text.length < 110 || /^(inline)/.test(getComputedStyle(el).display) && parentOf(el)?.matches?.("p, li, small")) continue;
        const lines = Math.max(1, textLines(el));
        const letters = Math.round(lines === 1 ? text.length : (wordsBox(el).width / (parseFloat(getComputedStyle(el).fontSize) * 0.48)));
        if (letters > 125) { const key = describe(el).replace(/ ".*$/, ""); if (!long.has(key) || long.get(key).letters < letters) long.set(key, { el, letters }); }
      }
      for (const { el, letters } of long.values()) add("wide", "note", `about ${letters} letters to a line`, el);
      // A grid whose every row stops well short of the right: a hole where nothing is.
      for (const el of all(scope, "*")) {
        if (!inLayer(el) || inDrawing(el) || !/^(grid|flex)$/.test(getComputedStyle(el).display) || !shown(el)) continue;
        const cs = getComputedStyle(el);
        const width = innerWidth_(el);
        const kids = [...el.children].filter((k) => shown(k) && !/(fixed|absolute)/.test(getComputedStyle(k).position));
        if (width < 560 || kids.length < 2) continue;
        const left = el.getBoundingClientRect().left + parseFloat(cs.borderLeftWidth) + parseFloat(cs.paddingLeft);
        const right = Math.max(...kids.map((k) => k.getBoundingClientRect().right)) - left;
        const cards = kids.filter((k) => k.matches(".panel, .stat, .mapping-card, .mode-editor, article, section, .summary-card") || k.getBoundingClientRect().height > 120);
        if (cards.length && right < width * 0.6) add("wide", "note", `its ${kids.length} parts stop at ${Math.round((right / width) * 100)}% of ${Math.round(width)}px`, el);
        // A card stretched to match a tall neighbour, and empty below.
        for (const k of cards) {
          const kr = k.getBoundingClientRect();
          const inner = all(k, "*").filter((c) => c.childElementCount === 0 && shown(c)).map((c) => c.getBoundingClientRect().bottom);
          if (!inner.length || kr.width < 200) continue;
          const empty = Math.round(kr.bottom - Math.max(...inner));
          const key = `empty${describe(k)}`;
          if (empty > 240 && empty > kr.height * 0.5 && !seen.has(key)) { add("wide", "note", `${empty}px of its ${Math.round(kr.height)}px is empty`, k); seen.add(key); }
        }
      }
      // A window lost to one side. Its middle belongs in the middle of the screen, or of what
      // Home Assistant's menu leaves of it.
      if (lay.kind !== "page") {
        const card = lay.el.querySelector(".wizard, .orb-sheet, .pulse-focus-card");
        if (card) {
          const c = card.getBoundingClientRect(); const held = panel().getBoundingClientRect();
          const middle = c.left + c.width / 2;
          const off = Math.round(Math.min(Math.abs(middle - W / 2), Math.abs(middle - (held.left + held.right) / 2)));
          if (off > 40) add("wide", "error", `this window sits ${off}px off the middle of the screen`, card);
        }
      }
      // Words with "…" although the line they are on has room for them.
      for (const el of texty) {
        const cs = getComputedStyle(el);
        const lost_ = el.scrollWidth - el.clientWidth;
        if (cs.textOverflow !== "ellipsis" || !/(hidden|clip)/.test(cs.overflowX) || lost_ < 2) continue;
        const row = parentOf(el); const rr = row.getBoundingClientRect();
        const used = [...row.children].filter(shown).reduce((sum, k) => sum + (k === el ? 0 : (wordsBox(k)?.width || k.getBoundingClientRect().width)), 0);
        const free = Math.round(innerWidth_(row) - used - el.clientWidth);
        if (getComputedStyle(row).display === "flex" && free > lost_ + 10 && rr.width > 0) add("cutoff", "error", "shortened with … although its line has room", el, `${lost_}px lost, ${free}px free`);
      }
    }
    // The note that says there are changes to save, without the button that saves them.
    if (lay.kind === "page") {
      const note = root().querySelector(".sticky-save-warning");
      if (note && shown(note)) for (const [name, frac] of [["middle", 0.5], ["end", 1]]) {
        setAll(frac);
        const on = (el) => { const r = el.getBoundingClientRect(); return shown(el) && r.bottom > 0 && r.top < H && hitOk(el).ok; };
        const save = all(scope, "[data-action=save-settings], [data-action=save]").some(on);
        const n = note.getBoundingClientRect();
        if (n.bottom > 0 && n.top < H && !save) { add("stuck", "error", `says there are changes, and with the page at its ${name} no Save is on the screen`, note); break; }
      }
      setAll(0);
    }

    for (const [s, top, left] of saved) { s.scrollTop = top; s.scrollLeft = left; }
    return {
      layer: lay.kind,
      scrollers: sc.map(describe),
      closers: [...closers.values()].map((c) => ({ el: describe(c.el), pressable: c.states, box: (() => { const r = c.el.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })() })),
      findings,
    };
  };

  /** The phone's larger-text setting: every font size in the panel, times `scale`. */
  const growText = (scale) => {
    const grow = (scope) => {
      const els = [...scope.querySelectorAll("*")].filter((el) => !el.closest("svg") && el.localName !== "style");
      const sizes = els.map((el) => parseFloat(getComputedStyle(el).fontSize));
      els.forEach((el, i) => {
        if (el.dataset.orGrown) return;
        el.style.fontSize = `${sizes[i] * scale}px`;
        el.dataset.orGrown = "1";
        if (el.shadowRoot) grow(el.shadowRoot);
      });
    };
    grow(root());
  };

  /** Scroll whatever is open to a fraction of its length (for the pictures). */
  const scrollTo = (frac) => {
    const lay = layer();
    for (const s of scrollers(lay)) s.scrollTop = Math.round((s.scrollHeight - s.clientHeight) * frac);
  };
  /** The page behind a layer: how far it is scrolled (and set it, given a figure), and how far it can go. */
  const behindScroll = (to) => {
    const s = pageScroller() || document.scrollingElement;
    if (to != null) s.scrollTop = to;
    return s.scrollTop;
  };
  const behindRoom = () => { const s = pageScroller() || document.scrollingElement; return s.scrollHeight - s.clientHeight; };

  window.__orRun = {
    panel, root, deepQuery, deepHit, describe,
    setStrips, readStrips, drawStrips, clearStrips,
    showroom, act, press, openDetails, layer: () => layer().kind,
    audit, scrollTo, behindScroll, behindRoom, growText, menuHidden, menuOpen,
    answers: {},
  };
})();
