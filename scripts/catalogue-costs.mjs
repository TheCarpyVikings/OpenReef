/**
 * What three example builds cost, from the parts catalogue, worked out by the
 * build planner itself (site/src/planner/plan.ts). Nothing is summed by hand.
 *
 *   node scripts/catalogue-costs.mjs                  the current catalogue
 *   node scripts/catalogue-costs.mjs --before main    before (a git ref) and after, with the lines that changed
 *
 * The builds are examples for costing only: the planner has no tiers.
 * tests/test_planner.mjs imports EXAMPLE_BUILDS and buildCosts from here.
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
import { buildPlan, EMPTY_ANSWERS } from '../site/src/planner/plan.ts';

/**
 * Pounds per dollar and per euro, used only for the rough "about" column: the Wise
 * mid-market rate and the ECB reference rate, both read on 15 Dec 2026.
 */
export const USD_GBP = 0.7787;
export const EUR_GBP = 0.83685;
const toGbp = (m) => (m.currency === 'USD' ? m.amount * USD_GBP : m.currency === 'EUR' ? m.amount * EUR_GBP : m.amount);

export const EXAMPLE_BUILDS = {
  doser: {
    name: 'A 3-pump doser',
    answers: { ...EMPTY_ANSWERS, liquids: 3 },
  },
  monitor: {
    name: 'Doser + stepper, temperature, pH and battery',
    answers: { ...EMPTY_ANSWERS, liquids: 4, slow: 1, readings: ['temperature', 'ph'], battery: true },
  },
  everything: {
    name: 'Everything',
    answers: {
      ...EMPTY_ANSWERS,
      liquids: 4,
      slow: 1,
      readings: ['temperature', 'ph', 'orp', 'salinity'],
      co2: true,
      battery: true,
      hub: true,
    },
  },
};

const round2 = (n) => Math.round(n * 100) / 100;

/** One build's costs: parts by currency, filament in whole reels, and a rough total in pounds. */
export function buildCosts(cat, answers) {
  const plan = buildPlan(cat, answers);
  const gbp = plan.totals.GBP ?? 0;
  const usd = plan.totals.USD ?? 0;
  const eur = plan.totals.EUR ?? 0;
  const filament = round2(plan.filament.reduce((s, f) => s + (f.cost?.amount ?? 0), 0));
  return {
    plan,
    gbp,
    usd,
    eur,
    filament,
    filamentGrams: plan.filament.reduce((s, f) => s + f.grams, 0),
    about: round2(gbp + filament + usd * USD_GBP + eur * EUR_GBP),
    unpriced: plan.unpriced,
  };
}

/** The rough £ of lines priced now that had no price before, so a change can be read like for like. */
export function newlyPriced(before, after) {
  const unpriced = new Set(before.plan.unpriced);
  return round2(
    after.plan.buy
      .filter((b) => unpriced.has(b.id) && b.cost)
      .reduce((s, b) => s + toGbp(b.cost), 0),
  );
}

/** Buy lines that differ between two plans: added, removed, or bought differently. */
export function lineChanges(before, after) {
  const key = (b) => (b.cost ? `${b.cost.currency} ${b.cost.amount}` : 'unpriced');
  const what = (b) =>
    b.purchases.map((p) => `${p.packs} × ${p.entry.pack === 1 ? '1' : `pack of ${p.entry.pack}`}`).join(' + ') || 'not priced';
  const b0 = new Map(before.buy.map((b) => [b.id, b]));
  const a0 = new Map(after.buy.map((b) => [b.id, b]));
  const out = [];
  for (const [id, b] of b0) {
    if (!a0.has(id)) out.push({ id, change: 'removed', name: b.name, before: b.cost, after: null, beforeBuy: what(b), afterBuy: '' });
  }
  for (const [id, a] of a0) {
    const b = b0.get(id);
    if (!b) out.push({ id, change: 'added', name: a.name, before: null, after: a.cost, beforeBuy: '', afterBuy: what(a) });
    else if (key(a) !== key(b) || what(a) !== what(b) || a.pick?.url !== b.pick?.url) {
      out.push({ id, change: 'changed', name: a.name, before: b.cost, after: a.cost, beforeBuy: what(b), afterBuy: what(a) });
    }
  }
  return out;
}

function money(m) {
  if (!m) return '–';
  if (m.currency === 'USD') return `US$${m.amount.toFixed(2)}`;
  if (m.currency === 'EUR') return `€${m.amount.toFixed(2)}`;
  return `£${m.amount.toFixed(2)}`;
}

function catalogueAt(ref) {
  return JSON.parse(execFileSync('git', ['show', `${ref}:catalogue/catalogue.json`], { encoding: 'utf8' }));
}

function report(before, after) {
  const out = [];
  out.push('| Build | Before: parts £ | US$ | filament £ | ≈ total £ | After: parts £ | US$ | € | filament £ | ≈ total £ | Change ≈ £ | Like for like ≈ £ |');
  out.push('|---|---|---|---|---|---|---|---|---|---|---|---|');
  for (const b of Object.values(EXAMPLE_BUILDS)) {
    const x = buildCosts(before, b.answers);
    const y = buildCosts(after, b.answers);
    out.push(
      `| ${b.name} | ${x.gbp.toFixed(2)} | ${x.usd.toFixed(2)} | ${x.filament.toFixed(2)} | **${x.about.toFixed(2)}** | ` +
        `${y.gbp.toFixed(2)} | ${y.usd.toFixed(2)} | ${y.eur.toFixed(2)} | ${y.filament.toFixed(2)} | **${y.about.toFixed(2)}** | ${(y.about - x.about).toFixed(2)} | ` +
        `**${(y.about - x.about - newlyPriced(x, y)).toFixed(2)}** |`,
    );
  }
  out.push('');
  out.push(`≈ total: pounds + filament (whole reels) + dollars at ${USD_GBP} £/US$ + euros at ${EUR_GBP} £/€, before UK import VAT and postage on the US and EU parts. For the EU shop both are assumed on top: it doesn't say whether its prices include VAT for UK buyers, and it works out shipping at checkout. Like for like leaves out parts that had no price before.`);
  for (const b of Object.values(EXAMPLE_BUILDS)) {
    const x = buildCosts(before, b.answers);
    const y = buildCosts(after, b.answers);
    if (x.unpriced.length || y.unpriced.length) {
      out.push(`${b.name}: not priced before: ${x.unpriced.join(', ') || 'none'}; after: ${y.unpriced.join(', ') || 'none'}.`);
    }
  }
  for (const b of Object.values(EXAMPLE_BUILDS)) {
    const x = buildCosts(before, b.answers);
    const y = buildCosts(after, b.answers);
    out.push('', `### ${b.name}`, '', '| Part | Change | Before | After |', '|---|---|---|---|');
    for (const c of lineChanges(x.plan, y.plan)) {
      const bb = c.beforeBuy ? `${money(c.before)} (${c.beforeBuy})` : '–';
      const aa = c.afterBuy ? `${money(c.after)} (${c.afterBuy})` : '–';
      out.push(`| ${c.name} (\`${c.id}\`) | ${c.change} | ${bb} | ${aa} |`);
    }
    if (x.filament !== y.filament) {
      out.push(`| PETG, ${y.filamentGrams} g | changed | £${x.filament.toFixed(2)} | £${y.filament.toFixed(2)} |`);
    }
  }
  return out.join('\n');
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const after = JSON.parse(fs.readFileSync(new URL('../catalogue/catalogue.json', import.meta.url), 'utf8'));
  const i = process.argv.indexOf('--before');
  const before = i > 0 ? catalogueAt(process.argv[i + 1]) : after;
  console.log(report(before, after));
}
