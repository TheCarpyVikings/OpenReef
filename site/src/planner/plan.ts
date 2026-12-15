/*
 * The build planner's logic: answers in, a plan out. Pure, no React, no DOM.
 *
 * Every rule here comes from catalogue/catalogue.json (see catalogue/README.md).
 * tests/test_planner.mjs imports this file straight into Node, so it must stay
 * erasable TypeScript: no enums, no namespaces, no parameter properties.
 */

import type { BuyEntry, Catalogue, Part, PartLine } from "./catalogue.ts";

export const READINGS = ["temperature", "ph", "orp", "salinity"] as const;
export type Reading = (typeof READINGS)[number];

export const MAX_LIQUIDS = 12;

export interface Answers {
  /** How many liquids are dosed; each needs its own pump. */
  liquids: number;
  /** How many of those need slow, steady doses (stepper pumps). */
  slow: number;
  readings: Reading[];
  co2: boolean;
  battery: boolean;
  /** Already runs Home Assistant? null = not answered. */
  homeAssistant: boolean | null;
  /** Keep the Home Assistant host in the hive, in the hub cup. */
  hub: boolean;
}

export const EMPTY_ANSWERS: Answers = {
  liquids: 0,
  slow: 0,
  readings: [],
  co2: false,
  battery: false,
  homeAssistant: null,
  hub: false,
};

/**
 * The planner's reference build: four liquids (one slow), temperature, pH,
 * room CO2 and battery backup. The build guide shows it when no plan is given.
 */
export const REFERENCE_ANSWERS: Answers = {
  ...EMPTY_ANSWERS,
  liquids: 4,
  slow: 1,
  readings: ["temperature", "ph"],
  co2: true,
  battery: true,
};

/** Clamp answers into range and drop the ones that no longer apply. */
export function normalizeAnswers(a: Answers): Answers {
  const liquids = clampInt(a.liquids, 0, MAX_LIQUIDS);
  const slow = clampInt(a.slow, 0, liquids);
  const readings = READINGS.filter((r) => a.readings.includes(r));
  return {
    liquids,
    slow,
    readings,
    co2: Boolean(a.co2),
    // The battery keeps HIVE MIND on; with nothing dosed there is no HIVE MIND.
    battery: liquids > 0 && Boolean(a.battery),
    homeAssistant: a.homeAssistant === null ? null : Boolean(a.homeAssistant),
    hub: Boolean(a.hub),
  };
}

function clampInt(n: number, lo: number, hi: number): number {
  const v = Math.floor(Number(n));
  if (!Number.isFinite(v)) return lo;
  return Math.min(hi, Math.max(lo, v));
}

/* ---------------------------------------------------------------- URL query */

/** Answers as URL query parameters, so a build can be bookmarked or shared. */
export function answersToQuery(a: Answers): string {
  const n = normalizeAnswers(a);
  const p = new URLSearchParams();
  p.set("liquids", String(n.liquids));
  if (n.slow) p.set("slow", String(n.slow));
  if (n.readings.length) p.set("readings", n.readings.join(","));
  if (n.co2) p.set("co2", "1");
  if (n.battery) p.set("battery", "1");
  if (n.homeAssistant !== null) p.set("ha", n.homeAssistant ? "1" : "0");
  if (n.hub) p.set("hub", "1");
  return p.toString();
}

/** Read answers back from a query string. Returns null when there are none. */
export function answersFromQuery(query: string): Answers | null {
  const p = new URLSearchParams(query);
  if (!p.has("liquids") && !p.has("readings") && !p.has("co2") && !p.has("hub")) return null;
  const readings = (p.get("readings") ?? "")
    .split(",")
    .filter((r): r is Reading => (READINGS as readonly string[]).includes(r));
  const ha = p.get("ha");
  return normalizeAnswers({
    liquids: Number(p.get("liquids") ?? 0),
    slow: Number(p.get("slow") ?? 0),
    readings,
    co2: p.get("co2") === "1",
    battery: p.get("battery") === "1",
    homeAssistant: ha === "1" ? true : ha === "0" ? false : null,
    hub: p.get("hub") === "1",
  });
}

/* --------------------------------------------------------------------- plan */

export interface ModuleEntry {
  id: string;
  name: string;
  summary: string;
  role: "pick" | "pulled-in" | "always";
  count: number;
  /** Picked modules that pulled this one in (pulled-in modules only). */
  neededBy: string[];
}

export interface Money {
  amount: number;
  currency: string;
}

/** One listing bought, and how many packs of it. */
export interface Purchase {
  entry: BuyEntry;
  packs: number;
}

export interface BuyLine {
  id: string;
  name: string;
  spec: string;
  /** "shared" for parts more than one module uses, else the one module's id. */
  group: string;
  /** Module ids that use this part. */
  usedBy: string[];
  /** Units needed; for a mixed pack (uses), the count by size instead. */
  units: number | null;
  sizes: Record<string, number> | null;
  /** True when one pack covers the whole build. */
  shared: boolean;
  /** Packs to buy, over every listing bought. */
  packs: number;
  /** The first listing bought. */
  pick: BuyEntry | null;
  /**
   * What to buy. One listing, except for a part marked cheapest_mix, which can
   * mix pack sizes, e.g. a 2-pack and a single for three boards.
   */
  purchases: Purchase[];
  /** The cost of the purchases, in the pick's currency; null when not priced yet. */
  cost: Money | null;
  /** Listings not bought, for reference. */
  alternatives: BuyEntry[];
  /** What the modules use the part for, from the catalogue's line notes. */
  notes: string[];
}

export interface PrintLineOut {
  id: string;
  name: string;
  status: string;
  colour: string;
  inlay: string | null;
  note: string | null;
  usedBy: string[];
  /** null when the planner will count it from the wall layout later. */
  count: number | null;
  /** count × grams_estimate; null for layout-counted prints. */
  grams: number | null;
  /** The catalogue's grams_estimate for one piece. */
  gramsEach: number;
  /** What gramsEach weighs when it isn't the whole print, e.g. "100 x 75 mm test tile". */
  gramsPer: string | null;
}

export interface Filament {
  material: string;
  name: string;
  grams: number;
  gramsPerPack: number;
  reels: number;
  pick: BuyEntry | null;
  cost: Money | null;
  /** Prints with a green inlay for the face lettering. */
  inlayPrints: string[];
  /** Prints counted from the layout, whose grams are not in this total. */
  layoutPrints: string[];
}

export interface Plan {
  answers: Answers;
  modules: ModuleEntry[];
  buy: BuyLine[];
  prints: PrintLineOut[];
  filament: Filament[];
  /** Totals by currency, leaving out unpriced lines and lines already owned. */
  totals: Record<string, number>;
  /** Part ids with no checked price yet. */
  unpriced: string[];
}

/** Which modules the answers pick, with their counts. */
export function pickedModules(a: Answers): Map<string, number> {
  const n = normalizeAnswers(a);
  const picked = new Map<string, number>();
  const standard = n.liquids - n.slow;
  if (standard > 0) picked.set("standard-pump", standard);
  if (n.slow > 0) picked.set("stepper-pump", n.slow);
  for (const r of n.readings) picked.set(r, 1);
  if (n.co2) picked.set("co2", 1);
  if (n.battery) picked.set("battery-backup", 1);
  if (n.hub) picked.set("hub-cup", 1);
  return picked;
}

/**
 * How many of a module a build needs. A module with `capacity` (HIVE MIND)
 * covers that many of each counted module, so the count is the size that runs
 * out first, and at least 1 since something needs it.
 */
function countFor(cat: Catalogue, id: string, counts: Map<string, number>): number {
  const cap = cat.modules[id]?.capacity;
  if (!cap) return 1;
  let n = 1;
  for (const [mod, per] of Object.entries(cap)) {
    n = Math.max(n, Math.ceil((counts.get(mod) ?? 0) / per));
  }
  return n;
}

export function buildPlan(cat: Catalogue, answers: Answers, owned: Iterable<string> = []): Plan {
  const a = normalizeAnswers(answers);
  const ownedSet = new Set(owned);
  const picked = pickedModules(a);

  // Modules: picked, then everything they need (recursively), then always.
  const counts = new Map<string, number>(picked);
  const neededBy = new Map<string, Set<string>>();
  const queue = [...picked.keys()];
  while (queue.length) {
    const id = queue.shift()!;
    const mod = cat.modules[id];
    if (!mod) throw new Error(`catalogue has no module "${id}"`);
    for (const need of mod.needs) {
      const root = picked.has(id) ? [id] : [...(neededBy.get(id) ?? [])];
      const set = neededBy.get(need) ?? new Set<string>();
      root.forEach((r) => set.add(r));
      neededBy.set(need, set);
      if (!counts.has(need)) {
        queue.push(need);
        counts.set(need, 0); // counted below, once every picked count is known
      }
    }
  }
  for (const id of counts.keys()) {
    if (!picked.has(id)) counts.set(id, countFor(cat, id, counts));
  }
  for (const [id, mod] of Object.entries(cat.modules)) {
    if (mod.role === "always" && !counts.has(id)) counts.set(id, 1);
  }

  // Keep the catalogue's module order so the build reads the same every time.
  const order = Object.keys(cat.modules);
  const ids = [...counts.keys()].sort((x, y) => order.indexOf(x) - order.indexOf(y));
  const modules: ModuleEntry[] = ids.map((id) => {
    const m = cat.modules[id];
    return {
      id,
      name: m.name,
      summary: m.summary,
      role: picked.has(id) ? "pick" : m.role === "always" ? "always" : "pulled-in",
      count: counts.get(id)!,
      neededBy: [...(neededBy.get(id) ?? [])].sort((x, y) => order.indexOf(x) - order.indexOf(y)),
    };
  });

  // Part lines. A line with `with` or `without` counts only when the build has
  // (or hasn't) one of those modules, e.g. chargers only without battery backup.
  interface Acc {
    units: number;
    shared: boolean;
    sizes: Record<string, number> | null;
    usedBy: string[];
    notes: string[];
  }
  const inBuild = (ids: string[] | undefined) => (ids ?? []).some((m) => counts.has(m));
  const applies = (line: PartLine) =>
    (line.with === undefined || inBuild(line.with)) && (line.without === undefined || !inBuild(line.without));
  const acc = new Map<string, Acc>();
  for (const { id, count } of modules) {
    for (const line of cat.modules[id].parts) {
      if (!applies(line)) continue;
      const a2 = acc.get(line.part) ?? { units: 0, shared: false, sizes: null, usedBy: [], notes: [] };
      if (!a2.usedBy.includes(id)) a2.usedBy.push(id);
      if (line.note) a2.notes.push(`${cat.modules[id].name}: ${line.note}`);
      if (line.qty !== undefined) a2.units += line.qty * count;
      if (line.shared) a2.shared = true;
      if (line.uses) {
        a2.sizes ??= {};
        for (const [size, n] of Object.entries(line.uses)) {
          a2.sizes[size] = (a2.sizes[size] ?? 0) + n * count;
        }
      }
      acc.set(line.part, a2);
    }
  }

  const buy: BuyLine[] = [];
  const unpriced: string[] = [];
  const totals: Record<string, number> = {};
  for (const [id, x] of acc) {
    const part: Part | undefined = cat.parts[id];
    if (!part) throw new Error(`catalogue has no part "${id}"`);
    const purchases = purchasesFor(part, x);
    const pick = purchases[0]?.entry ?? null;
    const packs = purchases.reduce((n, p) => n + p.packs, 0);
    let cost: Money | null = null;
    if (pick && !part.to_price) {
      const amount = purchases.reduce((sum, p) => sum + p.entry.price * p.packs, 0);
      cost = { amount: round2(amount), currency: pick.currency ?? cat.currency };
    } else {
      unpriced.push(id);
    }
    if (cost && !ownedSet.has(id)) {
      totals[cost.currency] = round2((totals[cost.currency] ?? 0) + cost.amount);
    }
    buy.push({
      id,
      name: part.name,
      spec: part.spec,
      group: x.usedBy.length > 1 || x.shared ? "shared" : x.usedBy[0],
      usedBy: x.usedBy,
      units: x.sizes ? null : x.units || null,
      sizes: x.sizes,
      shared: x.shared && !x.units && !x.sizes,
      packs,
      pick,
      purchases,
      cost,
      alternatives: part.buy.filter((e) => !purchases.some((p) => p.entry === e)),
      notes: x.notes,
    });
  }

  // Print lines.
  const printAcc = new Map<string, { count: number | null; usedBy: string[] }>();
  for (const { id, count } of modules) {
    for (const line of cat.modules[id].prints) {
      const p = printAcc.get(line.print) ?? { count: 0, usedBy: [] };
      if (!p.usedBy.includes(id)) p.usedBy.push(id);
      if (line.from_layout) p.count = null;
      else if (p.count !== null) p.count += (line.qty ?? 0) * count;
      printAcc.set(line.print, p);
    }
  }
  const prints: PrintLineOut[] = [...printAcc].map(([id, p]) => {
    const pr = cat.prints[id];
    if (!pr) throw new Error(`catalogue has no print "${id}"`);
    return {
      id,
      name: pr.name,
      status: pr.status,
      colour: pr.colour,
      inlay: pr.inlay ?? null,
      note: pr.note ?? null,
      usedBy: p.usedBy,
      count: p.count,
      grams: p.count === null ? null : p.count * pr.grams_estimate,
      gramsEach: pr.grams_estimate,
      gramsPer: pr.grams_per ?? null,
    };
  });

  // Filament, by material.
  const filament: Filament[] = [];
  const materials = [...new Set(prints.map((p) => cat.prints[p.id].material))];
  for (const mat of materials) {
    const m = cat.materials[mat];
    if (!m) throw new Error(`catalogue has no material "${mat}"`);
    const mine = prints.filter((p) => cat.prints[p.id].material === mat);
    const grams = mine.reduce((s, p) => s + (p.grams ?? 0), 0);
    const reels = Math.ceil(grams / m.grams_per_pack);
    const pick = m.buy[0] ?? null;
    filament.push({
      material: mat,
      name: m.name,
      grams,
      gramsPerPack: m.grams_per_pack,
      reels,
      pick,
      cost: pick ? { amount: round2(pick.price * Math.ceil(reels / pick.pack)), currency: pick.currency ?? cat.currency } : null,
      inlayPrints: mine.filter((p) => p.inlay).map((p) => p.id),
      layoutPrints: mine.filter((p) => p.count === null).map((p) => p.id),
    });
  }

  return { answers: a, modules, buy, prints, filament, totals, unpriced };
}

type Need = { units: number; shared: boolean; sizes: Record<string, number> | null };

/**
 * What to buy for a part. Normally whole packs of the first listing. A part
 * marked cheapest_mix lists one part in different pack sizes, so for a counted
 * need the planner buys the cheapest mix of them that covers it.
 */
function purchasesFor(part: Part, x: Need): Purchase[] {
  const first = part.buy[0];
  if (!first) return [];
  if (part.cheapest_mix && part.buy.length > 1 && !x.sizes) {
    const mix = cheapestMix(part.buy, Math.max(x.units, x.shared ? 1 : 0));
    if (mix.length) return mix;
  }
  return [{ entry: first, packs: packsFor(part, first, x) }];
}

/** The cheapest packs that cover `units`; ties go to the listing given first. */
function cheapestMix(listings: BuyEntry[], units: number): Purchase[] {
  if (units < 1) return [];
  // best[n]: cheapest cost for at least n units, and the listing bought last.
  const best: { cost: number; last: number }[] = [{ cost: 0, last: -1 }];
  for (let n = 1; n <= units; n++) {
    let b = { cost: Infinity, last: -1 };
    listings.forEach((e, i) => {
      const c = best[Math.max(0, n - e.pack)].cost + e.price;
      if (c < b.cost - 1e-9) b = { cost: c, last: i };
    });
    best.push(b);
  }
  const packs = listings.map(() => 0);
  for (let n = units; n > 0; n = Math.max(0, n - listings[best[n].last].pack)) packs[best[n].last]++;
  return listings.map((entry, i) => ({ entry, packs: packs[i] })).filter((p) => p.packs > 0);
}

/** Whole packs: enough units, or for a mixed pack the size that runs out first. */
function packsFor(part: Part, pick: BuyEntry | null, x: Need): number {
  const perPack = pick?.pack ?? 1;
  let packs = x.units ? Math.ceil(x.units / perPack) : 0;
  if (x.sizes) {
    for (const [size, used] of Object.entries(x.sizes)) {
      const per = part.contains?.[size];
      if (!per) throw new Error(`part has no "${size}" in its pack`);
      packs = Math.max(packs, Math.ceil(used / (per * perPack)));
    }
  }
  if (x.shared) packs = Math.max(packs, 1);
  return packs;
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}
