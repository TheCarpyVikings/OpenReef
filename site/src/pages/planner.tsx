import { useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { GITHUB_URL } from "../copy";
import catalogueJson from "../../../catalogue/catalogue.json";
import type { BuyEntry, Catalogue } from "../planner/catalogue.ts";
import {
  answersFromQuery,
  answersToQuery,
  buildPlan,
  EMPTY_ANSWERS,
  MAX_LIQUIDS,
  normalizeAnswers,
} from "../planner/plan.ts";
import type { Answers, BuyLine, Money, Plan, PrintLineOut, Reading } from "../planner/plan.ts";
import "../styles.css";
import "./deepdive.css";
import "./planner.css";

/*
 * /planner/ — the DIY build planner. Answers in the URL, ticks in localStorage,
 * everything else from catalogue/catalogue.json via the pure planner module.
 */

const cat = catalogueJson as unknown as Catalogue;

/* ------------------------------------------------------------------ storage */

const STORE_KEY = "openreef-planner-v1";

interface Ticks {
  /** Part ids the keeper already has. */
  owned: Record<string, boolean>;
  /** Keyed "part:<id>" or "print:<id>"; steps are bought/printed and fitted. */
  steps: Record<string, { got?: boolean; fitted?: boolean }>;
}

function loadTicks(): Ticks {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_KEY) ?? "null");
    if (raw && typeof raw === "object") {
      return { owned: { ...(raw.owned ?? {}) }, steps: { ...(raw.steps ?? {}) } };
    }
  } catch {
    /* private window or bad JSON: start empty */
  }
  return { owned: {}, steps: {} };
}

function saveTicks(t: Ticks) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(t));
  } catch {
    /* storage blocked: ticks last for this visit only */
  }
}

/* ------------------------------------------------------------------- copy */

const READING_COPY: Record<Reading, { label: string; line: string }> = {
  temperature: { label: "Temperature", line: "Shows a stuck heater or a hot day before your corals do." },
  ph: { label: "pH", line: "Shows the daily swing, and how your alkalinity dosing lands." },
  orp: { label: "ORP", line: "A rough guide to water quality; it falls when waste builds up." },
  salinity: { label: "Salinity", line: "Catches top-off trouble, when salt creeps up or down." },
};

/** Why a module that wasn't picked is in the build. */
const WHY: Record<string, string> = {
  "hive-mind": "runs your pumps",
  "sensor-node": "reads your sensors",
  "sensor-board": "holds your probe circuits",
  "wall-board": "holds the cups on the wall",
  "sleeves-covers": "join the cups and close spare ports",
};

const STATUS: Record<string, string> = {
  tested: "Tested",
  printed: "Printed",
  "in-test": "In test",
  "not-designed": "Not drawn yet",
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function niceDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return `${d} ${MONTHS[m - 1]} ${y}`;
}

function money(m: Money): string {
  if (m.currency === "GBP") return `£${m.amount.toFixed(2)}`;
  if (m.currency === "USD") return `US$${m.amount.toFixed(2)}`;
  if (m.currency === "EUR") return `€${m.amount.toFixed(2)}`;
  return `${m.amount.toFixed(2)} ${m.currency}`;
}

function moduleName(id: string): string {
  return cat.modules[id]?.name ?? id;
}

/* -------------------------------------------------------------- questions */

function Help({ children }: { children: React.ReactNode }) {
  return (
    <details className="pl-help">
      <summary>Do I need this?</summary>
      <p>{children}</p>
    </details>
  );
}

function YesNo({ value, onChange, label }: { value: boolean | null; onChange: (v: boolean) => void; label: string }) {
  return (
    <div className="seg pl-seg" role="group" aria-label={label}>
      <button type="button" className={value === true ? "on" : ""} aria-pressed={value === true} onClick={() => onChange(true)}>
        Yes
      </button>
      <button type="button" className={value === false ? "on" : ""} aria-pressed={value === false} onClick={() => onChange(false)}>
        No
      </button>
    </div>
  );
}

function Counter({ value, max, onChange, label }: { value: number; max: number; onChange: (n: number) => void; label: string }) {
  return (
    <div className="pl-counter" role="group" aria-label={label}>
      <button type="button" onClick={() => onChange(value - 1)} disabled={value <= 0} aria-label={`Fewer: ${label}`}>
        −
      </button>
      <output aria-live="polite">{value}</output>
      <button type="button" onClick={() => onChange(value + 1)} disabled={value >= max} aria-label={`More: ${label}`}>
        +
      </button>
    </div>
  );
}

function Questions({ a, set }: { a: Answers; set: (patch: Partial<Answers>) => void }) {
  const toggleReading = (r: Reading) =>
    set({ readings: a.readings.includes(r) ? a.readings.filter((x) => x !== r) : [...a.readings, r] });
  let n = 0;
  return (
    <section className="pl-questions" aria-label="Questions">
      <div className="pl-q">
        <h2>
          <span className="pl-num">{++n}</span> How many liquids do you dose?
        </h2>
        <p className="pl-hint">For example two-part, magnesium, water changes or food.</p>
        <Counter value={a.liquids} max={MAX_LIQUIDS} onChange={(v) => set({ liquids: v })} label="liquids dosed" />
        <Help>
          Each liquid needs its own pump. One HIVE MIND runs three standard pumps and one stepper pump, so the planner adds
          another HIVE MIND when you go past that.
        </Help>
      </div>

      {a.liquids > 0 && (
        <div className="pl-q">
          <h2>
            <span className="pl-num">{++n}</span> How many of those need slow, steady doses?
          </h2>
          <p className="pl-hint">Like kalkwasser, dripped in through the day.</p>
          <Counter value={a.slow} max={a.liquids} onChange={(v) => set({ slow: v })} label="slow liquids" />
          <Help>
            Slow liquids get a stepper pump, which can run gently for hours. The rest get a standard pump, which is cheaper
            and fine for short doses.
          </Help>
        </div>
      )}

      <div className="pl-q">
        <h2>
          <span className="pl-num">{++n}</span> Which readings do you want?
        </h2>
        <div className="pl-checks">
          {(Object.keys(READING_COPY) as Reading[]).map((r) => (
            <label key={r} className={`pl-check${a.readings.includes(r) ? " on" : ""}`}>
              <input type="checkbox" checked={a.readings.includes(r)} onChange={() => toggleReading(r)} />
              <span>
                <strong>{READING_COPY[r].label}</strong>
                <small>{READING_COPY[r].line}</small>
              </span>
            </label>
          ))}
        </div>
        <Help>
          Temperature is a simple probe. pH, ORP and salinity each need a probe and its own circuit, and they share one
          sensor board.
        </Help>
      </div>

      <div className="pl-q">
        <h2>
          <span className="pl-num">{++n}</span> Track CO₂ in the room?
        </h2>
        <YesNo value={a.co2} onChange={(v) => set({ co2: v })} label="Track room CO₂" />
        <Help>High CO₂ in the room pulls tank pH down, so this explains a low pH reading. It also reads room temperature and humidity.</Help>
      </div>

      {a.liquids > 0 && (
        <div className="pl-q">
          <h2>
            <span className="pl-num">{++n}</span> Should the controller stay on in a power cut?
          </h2>
          <YesNo value={a.battery} onChange={(v) => set({ battery: v })} label="Battery backup" />
          <Help>
            The battery keeps HIVE MIND on so it can tell you about the cut and how much battery is left. The pumps stop
            until the power is back.
          </Help>
        </div>
      )}

      <div className="pl-q">
        <h2>
          <span className="pl-num">{++n}</span> Do you already run Home Assistant?
        </h2>
        <YesNo value={a.homeAssistant} onChange={(v) => set({ homeAssistant: v })} label="Already run Home Assistant" />
        {a.homeAssistant === false && (
          <p className="pl-note">
            OpenReef runs in Home Assistant, so you will need Home Assistant running at home first. Its own site explains the
            ways to install it:{" "}
            <a href="https://www.home-assistant.io/installation/" target="_blank" rel="noopener noreferrer">
              Installing Home Assistant ↗
            </a>
          </p>
        )}
        {a.homeAssistant === true && (
          <p className="pl-note">Good. OpenReef installs into it from the Marketplace (formerly HACS).</p>
        )}
        <Help>OpenReef is the brains: it runs in Home Assistant and talks to the parts on this list over your Wi-Fi.</Help>
      </div>

      <div className="pl-q">
        <h2>
          <span className="pl-num">{++n}</span> Keep your Home Assistant host in the hive?
        </h2>
        <YesNo value={a.hub} onChange={(v) => set({ hub: v })} label="Keep the Home Assistant host in the hive" />
        <Help>
          The hub cup holds a small single-board computer running Home Assistant, with its leads out of the bottom. The
          computer itself isn't on the buy list.
        </Help>
      </div>
    </section>
  );
}

/* ---------------------------------------------------------------- results */

function YourBuild({ plan }: { plan: Plan }) {
  return (
    <section className="pl-card" id="build">
      <h2>Your build</h2>
      <ul className="pl-build">
        {plan.modules.map((m) => {
          const why = m.role === "pick" ? null : WHY[m.id] ?? `needed by ${m.neededBy.map(moduleName).join(", ")}`;
          return (
            <li key={m.id} className={`pl-mod pl-mod-${m.role}`}>
              {m.role !== "always" && <span className="pl-mod-n">{m.count} ×</span>} {m.name}
              {why && <span className="pl-why">: {why}</span>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Totals({ plan, owned }: { plan: Plan; owned: Record<string, boolean> }) {
  const ownedCount = plan.buy.filter((b) => owned[b.id]).length;
  return (
    <section className="pl-totals" aria-label="Totals">
      <div className="pl-total">
        <span>Parts in pounds</span>
        <strong>{money({ amount: plan.totals.GBP ?? 0, currency: "GBP" })}</strong>
      </div>
      {plan.buy.some((b) => b.cost?.currency === "USD") && (
        <div className="pl-total">
          <span>Parts from the US</span>
          <strong>{money({ amount: plan.totals.USD ?? 0, currency: "USD" })}</strong>
          <small>plus UK import VAT and postage</small>
        </div>
      )}
      {plan.buy.some((b) => b.cost?.currency === "EUR") && (
        <div className="pl-total">
          <span>Parts from the EU</span>
          <strong>{money({ amount: plan.totals.EUR ?? 0, currency: "EUR" })}</strong>
          <small>plus UK import VAT and postage</small>
        </div>
      )}
      <ul className="pl-total-notes">
        {plan.unpriced.length > 0 && (
          <li>
            Not priced yet, so left out of the totals: {plan.unpriced.map((id) => cat.parts[id].name).join(", ")}.
          </li>
        )}
        {ownedCount > 0 && <li>{ownedCount} line{ownedCount === 1 ? "" : "s"} you already have, left out.</li>}
        <li>Filament is on the print list, not in these totals.</li>
      </ul>
    </section>
  );
}

function needText(b: BuyLine): string {
  const pack = b.pick?.pack ?? 1;
  if (b.sizes) {
    const sizes = Object.entries(b.sizes)
      .map(([size, n]) => `${n} × ${size}`)
      .join(", ");
    return `Need ${sizes} · buy ${b.packs} pack${b.packs === 1 ? "" : "s"}`;
  }
  if (b.units === null) return `One for the whole build · buy ${b.packs}`;
  if (b.purchases.length > 1) {
    const mix = b.purchases.map((p) => (p.entry.pack === 1 ? `${p.packs} single` : `${p.packs} pack of ${p.entry.pack}`)).join(" + ");
    return `Need ${b.units} · buy ${mix}`;
  }
  if (pack === 1) return `Need ${b.units} · buy ${b.packs}`;
  return `Need ${b.units} · buy ${b.packs} pack${b.packs === 1 ? "" : "s"} of ${pack}`;
}

function Listing({ e, cost }: { e: BuyEntry; cost: Money | null }) {
  return (
    <div className="pl-listing">
      <div className="pl-price">
        {cost ? <strong>{money(cost)}</strong> : <strong>{money({ amount: e.price, currency: e.currency ?? cat.currency })}</strong>}
        {(e.currency ?? cat.currency) !== "GBP" && <span className="pl-vat"> plus UK import VAT and postage</span>}
        <a href={e.url} target="_blank" rel="noopener noreferrer">
          {e.shop} ↗
        </a>
      </div>
      <div className="pl-checked">checked {niceDate(e.checked)}, signed out</div>
      {e.note && <div className="pl-entry-note">{e.note}</div>}
    </div>
  );
}

function BuyList({ plan, owned, toggleOwned }: { plan: Plan; owned: Record<string, boolean>; toggleOwned: (id: string) => void }) {
  const groups = [...plan.modules.map((m) => m.id), "shared"]
    .map((g) => ({ id: g, lines: plan.buy.filter((b) => b.group === g) }))
    .filter((g) => g.lines.length);
  return (
    <section className="pl-section" id="buy">
      <h2>Buy list</h2>
      <p className="pl-hint">
        Prices were read signed out, so they don't show Prime prices or delivery dates. Links carry no affiliate tags.
      </p>
      {groups.map((g) => (
        <div key={g.id} className="pl-group">
          <h3>{g.id === "shared" ? "Shared parts" : moduleName(g.id)}</h3>
          {g.lines.map((b) => (
            <article key={b.id} className={`pl-line${owned[b.id] ? " owned" : ""}`}>
              <div className="pl-line-head">
                <h4>{b.name}</h4>
                <span className="pl-need">{needText(b)}</span>
              </div>
              <p className="pl-spec">{b.spec}</p>
              {g.id === "shared" && <p className="pl-used">For {b.usedBy.map(moduleName).join(", ")}</p>}
              {b.notes.map((n) => (
                <p key={n} className="pl-used">
                  {n}
                </p>
              ))}
              {b.purchases.length > 1 ? (
                b.purchases.map((p) => <Listing key={p.entry.url} e={p.entry} cost={{ amount: Math.round(p.entry.price * p.packs * 100) / 100, currency: p.entry.currency ?? cat.currency }} />)
              ) : b.pick ? (
                <Listing e={b.pick} cost={b.cost} />
              ) : (
                <p className="pl-unpriced">Not priced yet: no part chosen. Left out of the totals.</p>
              )}
              {b.alternatives.length > 0 && (
                <details className="pl-alt">
                  <summary>Other listing{b.alternatives.length === 1 ? "" : "s"}</summary>
                  {b.alternatives.map((e) => (
                    <Listing key={e.url} e={e} cost={null} />
                  ))}
                </details>
              )}
              <label className="pl-own">
                <input type="checkbox" checked={!!owned[b.id]} onChange={() => toggleOwned(b.id)} /> I already have this
              </label>
            </article>
          ))}
        </div>
      ))}
    </section>
  );
}

function PrintList({ plan }: { plan: Plan }) {
  return (
    <section className="pl-section" id="print">
      <h2>Print list</h2>
      <p className="pl-hint">Everything prints in PETG. Grams are an upper bound from each part's solid volume.</p>
      <ul className="pl-prints">
        {plan.prints.map((p: PrintLineOut) => (
          <li key={p.id}>
            <span className="pl-print-n">{p.count === null ? "—" : `${p.count} ×`}</span>
            <span className="pl-print-name">
              {p.name}
              {p.count === null && (
                <small>
                  The planner will count this from your wall layout later
                  {p.gramsPer ? ` (${p.gramsEach} g per ${p.gramsPer})` : ""}.
                </small>
              )}
              {p.note && <small>{p.note}</small>}
            </span>
            <span className={`pl-badge pl-badge-${p.status}`}>{STATUS[p.status] ?? p.status}</span>
            <span className="pl-grams">{p.grams === null ? "" : `${p.grams} g`}</span>
          </li>
        ))}
      </ul>
      {plan.filament.map((f) => (
        <div key={f.material} className="pl-filament">
          <p>
            <strong>
              {f.grams.toLocaleString("en-GB")} g of black PETG: {f.reels} reel{f.reels === 1 ? "" : "s"} of{" "}
              {f.gramsPerPack / 1000} kg
            </strong>
            {f.cost && (
              <>
                {" "}
                · {money(f.cost)} from{" "}
                <a href={f.pick!.url} target="_blank" rel="noopener noreferrer">
                  {f.pick!.shop} ↗
                </a>
              </>
            )}
          </p>
          <p className="pl-hint">
            Plus a little green PETG for the lettering on the face plates. The wall tiles, sleeves and covers aren't in this
            total yet.
          </p>
        </div>
      ))}
      <p className="pl-licence">
        The print files will be published under{" "}
        <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" target="_blank" rel="noopener noreferrer">
          CC BY-NC-SA 4.0
        </a>
        : free to print and change, not to sell.
      </p>
    </section>
  );
}

function TickList({ plan, ticks, step }: { plan: Plan; ticks: Ticks; step: (key: string, which: "got" | "fitted") => void }) {
  const rows = [
    ...plan.buy.map((b) => ({ key: `part:${b.id}`, name: b.name, got: "Bought", owned: !!ticks.owned[b.id] })),
    ...plan.prints.map((p) => ({ key: `print:${p.id}`, name: p.name, got: "Printed", owned: false })),
  ];
  const done = rows.reduce((s, r) => {
    const t = ticks.steps[r.key] ?? {};
    return s + (t.got || r.owned ? 1 : 0) + (t.fitted ? 1 : 0);
  }, 0);
  return (
    <section className="pl-section" id="ticks">
      <h2>Tick list</h2>
      <p className="pl-hint">
        {done} of {rows.length * 2} ticks done. Ticks stay in this browser.
      </p>
      <ul className="pl-ticks">
        {rows.map((r, i) => {
          const t = ticks.steps[r.key] ?? {};
          const got = !!t.got || r.owned;
          const firstPrint = i === plan.buy.length;
          return (
            <li key={r.key} className={`${got && t.fitted ? "done" : ""}${firstPrint ? " pl-ticks-split" : ""}`}>
              <span className="pl-tick-name">{r.name}</span>
              <label>
                <input type="checkbox" checked={got} disabled={r.owned} onChange={() => step(r.key, "got")} />{" "}
                {r.owned ? "Have it" : r.got}
              </label>
              <label>
                <input type="checkbox" checked={!!t.fitted} onChange={() => step(r.key, "fitted")} /> Fitted
              </label>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/* ------------------------------------------------------------------- page */

function initialAnswers(): Answers {
  return answersFromQuery(window.location.search) ?? EMPTY_ANSWERS;
}

function Planner() {
  const [answers, setAnswers] = useState<Answers>(initialAnswers);
  const [ticks, setTicks] = useState<Ticks>(loadTicks);

  const set = (patch: Partial<Answers>) => setAnswers((a) => normalizeAnswers({ ...a, ...patch }));

  useEffect(() => {
    const q = answersToQuery(answers);
    window.history.replaceState(null, "", `${window.location.pathname}?${q}${window.location.hash}`);
  }, [answers]);

  useEffect(() => saveTicks(ticks), [ticks]);

  const ownedIds = useMemo(() => Object.keys(ticks.owned).filter((k) => ticks.owned[k]), [ticks.owned]);
  const plan = useMemo(() => buildPlan(cat, answers, ownedIds), [answers, ownedIds]);
  const hasBuild = plan.modules.some((m) => m.role === "pick");

  const toggleOwned = (id: string) => setTicks((t) => ({ ...t, owned: { ...t.owned, [id]: !t.owned[id] } }));
  const step = (key: string, which: "got" | "fitted") =>
    setTicks((t) => ({ ...t, steps: { ...t.steps, [key]: { ...t.steps[key], [which]: !t.steps[key]?.[which] } } }));

  return (
    <>
      <div className="static-bg" />
      <nav className="topnav pl-nav">
        <a className="topnav-brand" href="/">
          <img src="/logo.png" alt="" /> OpenReef
        </a>
        <div className="topnav-links">
          <a className="dd-back" href="/">
            ← The dive
          </a>
          <a href="/features/">Deep dives</a>
          <a className="pl-nav-gh" href={GITHUB_URL}>
            GitHub
          </a>
          <a className="btn btn-primary btn-small" href="/#cta">
            Join the beta
          </a>
        </div>
      </nav>
      <main className="dd pl">
        <article>
          <h1>Build planner</h1>
          <p className="dd-lede">
            Answer a few questions about your tank and get a buy list, a print list and a tick list for exactly that build.
            This is for building it yourself.
          </p>

          <Questions a={answers} set={set} />

          {hasBuild ? (
            <div className="pl-results">
              <YourBuild plan={plan} />
              <Totals plan={plan} owned={ticks.owned} />
              <a className="pl-guide-link" href={`/guide/?${answersToQuery(answers)}`}>
                Build guide for this plan →
              </a>
              <nav className="pl-jump" aria-label="Lists">
                <a href="#buy">Buy list</a>
                <a href="#print">Print list</a>
                <a href="#ticks">Tick list</a>
              </nav>
              <BuyList plan={plan} owned={ticks.owned} toggleOwned={toggleOwned} />
              <PrintList plan={plan} />
              <TickList plan={plan} ticks={ticks} step={step} />
              <a className="btn btn-primary pl-guide-btn" href={`/guide/?${answersToQuery(answers)}`}>
                Build guide for this plan →
              </a>
              <p className="pl-hint pl-share">
                Your answers are in this page's address, so you can bookmark it or send it to a friend. Prices from{" "}
                {niceDate(cat.updated)}, UK only for now.
              </p>
            </div>
          ) : (
            <p className="pl-empty">Pick at least one liquid or reading and your build appears here.</p>
          )}

          <footer className="dd-footer">
            <p>
              Built in the open by one reefer and a soldering iron. © 2026 OpenReef · <a href="/features/">Deep dives</a>
            </p>
          </footer>
        </article>
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Planner />);
