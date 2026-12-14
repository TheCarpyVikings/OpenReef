/**
 * Build planner logic (site/src/planner/plan.ts) against the real catalogue.
 * Node 22.23.4 strips TypeScript types itself, so this imports the .ts file directly.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { buildPlan, answersFromQuery, answersToQuery, EMPTY_ANSWERS, REFERENCE_ANSWERS } from '../site/src/planner/plan.ts';

const cat = JSON.parse(fs.readFileSync(new URL('../catalogue/catalogue.json', import.meta.url), 'utf8'));

const answers = (over) => ({ ...EMPTY_ANSWERS, ...over });
const counts = (plan) => Object.fromEntries(plan.modules.map((m) => [m.id, m.count]));
const line = (plan, id) => plan.buy.find((b) => b.id === id);

const REFERENCE = answers({ liquids: 4, slow: 1, readings: ['temperature', 'ph'], co2: true, battery: true });

let passed = 0;
let total = 0;
function test(name, fn) {
  total++;
  fn();
  passed++;
  console.log(`PASS ${name}`);
}

test('reference build: modules and counts', () => {
  const plan = buildPlan(cat, REFERENCE);
  assert.deepEqual(counts(plan), {
    'hive-mind': 1,
    'standard-pump': 3,
    'stepper-pump': 1,
    'sensor-node': 1,
    temperature: 1,
    'sensor-board': 1,
    ph: 1,
    co2: 1,
    'battery-backup': 1,
    'wall-board': 1,
    'sleeves-covers': 1,
  });
  const hm = plan.modules.find((m) => m.id === 'hive-mind');
  assert.equal(hm.role, 'pulled-in');
  assert.deepEqual(hm.neededBy, ['standard-pump', 'stepper-pump', 'battery-backup']);
  assert.deepEqual(plan.modules.find((m) => m.id === 'sensor-node').neededBy, ['temperature', 'ph', 'co2']);
  assert.equal(plan.modules.find((m) => m.id === 'wall-board').role, 'always');
});

test('reference build: part lines', () => {
  const plan = buildPlan(cat, REFERENCE);
  const m3 = line(plan, 'screw-m3x8');
  assert.equal(m3.units, 16);
  assert.equal(m3.packs, 1);
  assert.equal(m3.pick.pack, 20);
  const wago = line(plan, 'wago-221-pocket-pack');
  // HIVE MIND 2 × 5-way; each standard pump 1 × 5-way (12 V) + 2 × 3-way; the stepper 2 × 3-way.
  assert.deepEqual(wago.sizes, { '5-way': 5, '3-way': 8 });
  assert.equal(wago.packs, 1, 'a pocket pack holds 5 × 5-way and 10 × 3-way');
  assert.equal(line(plan, 'esp32-s3-zero').units, 2);
  assert.equal(line(plan, 'esp32-s3-zero').packs, 1);
  assert.equal(line(plan, 'usb-c-charger').units, 2);
  assert.equal(line(plan, 'usb-c-charger').packs, 2);
  assert.equal(line(plan, 'usb-c-cable').units, 2);
  assert.equal(line(plan, 'usb-c-cable').packs, 2);
  assert.equal(line(plan, 'cell-18650').units, 3);
  assert.equal(line(plan, 'cell-18650').packs, 3);
  // Shared parts: one pack for the build.
  for (const id of ['wire-22awg', 'wire-18awg', 'heat-shrink', 'dupont-leads', 'resistor-kit', 'm4-bolt-kit']) {
    assert.equal(line(plan, id).packs, 1, id);
    assert.equal(line(plan, id).group, 'shared', id);
  }
  assert.equal(line(plan, 'kamoer-kphm100-brushed').units, 3);
  assert.equal(line(plan, 'kamoer-kphm100-brushed').group, 'standard-pump');
  // The first listing is the pick, even when a later one is cheaper.
  assert.equal(line(plan, 'probe-ph').pick.shop, 'Amazon UK');
});

test('reference build: totals by currency, sensor board not priced', () => {
  const plan = buildPlan(cat, REFERENCE);
  assert.deepEqual(plan.totals, { GBP: 440.89, USD: 45.99 });
  assert.deepEqual(plan.unpriced, ['sensor-board']);
  assert.equal(line(plan, 'sensor-board').cost, null);
  assert.deepEqual(line(plan, 'ezo-ph').cost, { amount: 45.99, currency: 'USD' });
});

test('reference build: prints and filament', () => {
  const plan = buildPlan(cat, REFERENCE);
  const p = Object.fromEntries(plan.prints.map((x) => [x.id, x]));
  assert.equal(p['pump-tub'].count, 4);
  assert.equal(p['pump-face'].count, 4);
  assert.equal(p['brushed-insert'].count, 3);
  assert.equal(p['stepper-insert'].count, 1);
  assert.equal(p['hive-mind-tub'].count, 1);
  assert.equal(p['battery-socket-sleeves'].count, 1);
  for (const id of ['wall-tile', 'joining-sleeve', 'port-cover', 'edge-plug']) {
    assert.equal(p[id].count, null, id);
    assert.equal(p[id].grams, null, id);
  }
  const [petg] = plan.filament;
  // 102 HIVE MIND + 3 x 100 standard + 97 stepper + 382 sensors + 238 battery
  assert.equal(petg.grams, 1119);
  assert.equal(petg.reels, 2);
  assert.deepEqual(petg.layoutPrints, ['wall-tile', 'joining-sleeve', 'port-cover', 'edge-plug']);
  assert(petg.inlayPrints.includes('pump-face'));
});

test('4 liquids, none slow: 2 HIVE MINDs, so 2 power supplies', () => {
  const plan = buildPlan(cat, answers({ liquids: 4 }));
  assert.equal(counts(plan)['hive-mind'], 2);
  assert.equal(counts(plan)['standard-pump'], 4);
  assert.equal(counts(plan)['stepper-pump'], undefined);
  assert.equal(line(plan, 'psu-12v-3a').units, 2);
  assert.equal(line(plan, 'psu-12v-3a').packs, 2);
  // 2 HIVE MINDs × 2 + 4 pumps × 1 = 8 × 5-way: more than one pocket pack's 5.
  const wago = line(plan, 'wago-221-pocket-pack');
  assert.deepEqual(wago.sizes, { '5-way': 8, '3-way': 8 });
  assert.equal(wago.packs, 2);
});

test('3 liquids, none slow: still 1 HIVE MIND', () => {
  assert.equal(counts(buildPlan(cat, answers({ liquids: 3 })))['hive-mind'], 1);
});

test('2 slow liquids: 2 HIVE MINDs', () => {
  const plan = buildPlan(cat, answers({ liquids: 2, slow: 2 }));
  assert.equal(counts(plan)['hive-mind'], 2);
  assert.equal(counts(plan)['stepper-pump'], 2);
  assert.equal(counts(plan)['standard-pump'], undefined);
});

test('temperature only: a sensor node, no HIVE MIND, no sensor board', () => {
  const c = counts(buildPlan(cat, answers({ readings: ['temperature'] })));
  assert.equal(c['sensor-node'], 1);
  assert.equal(c['hive-mind'], undefined);
  assert.equal(c['sensor-board'], undefined);
});

test('pH and ORP: one sensor board, not two', () => {
  const plan = buildPlan(cat, answers({ readings: ['ph', 'orp'] }));
  assert.equal(counts(plan)['sensor-board'], 1);
  assert.equal(line(plan, 'sensor-board').units, 1);
  assert.equal(plan.totals.USD, 45.99 * 2 + 91.99);
});

test('"I already have this" lowers the totals by that line', () => {
  const before = buildPlan(cat, REFERENCE);
  const after = buildPlan(cat, REFERENCE, ['scd30', 'ezo-ph']);
  assert.equal(after.totals.GBP, 380.89);
  assert.equal(after.totals.USD ?? 0, 0);
  assert.equal(line(after, 'scd30').cost.amount, 60, 'the line still shows its price');
  assert.equal(before.totals.GBP, 440.89);
});

test('battery is dropped when nothing is dosed', () => {
  const plan = buildPlan(cat, answers({ battery: true, readings: ['temperature'] }));
  assert.equal(counts(plan)['battery-backup'], undefined);
  assert.equal(counts(plan)['hive-mind'], undefined);
});

test('answers round-trip through the URL query', () => {
  const q = answersToQuery({ ...REFERENCE, homeAssistant: false });
  assert.deepEqual(answersFromQuery(q), { ...REFERENCE, homeAssistant: false });
  assert.equal(answersFromQuery(''), null);
  // Bad values are clamped, not trusted.
  const bad = answersFromQuery('liquids=99&slow=50&readings=ph,nope&battery=1');
  assert.equal(bad.liquids, 12);
  assert.equal(bad.slow, 12);
  assert.deepEqual(bad.readings, ['ph']);
});

test('the exported reference build matches this file', () => {
  assert.deepEqual(REFERENCE_ANSWERS, REFERENCE);
});

test('hub cup: not picked, the reference build is unchanged', () => {
  const plan = buildPlan(cat, REFERENCE);
  assert.equal(counts(plan)['hub-cup'], undefined);
  assert.equal(plan.prints.some((p) => p.id.startsWith('hub-')), false);
  assert.deepEqual(plan.totals, { GBP: 440.89, USD: 45.99 });
  assert.equal(plan.filament[0].grams, 1119);
});

test('hub cup: picked, adds the module and its three prints, no parts', () => {
  const before = buildPlan(cat, REFERENCE);
  const plan = buildPlan(cat, { ...REFERENCE, hub: true });
  const hub = plan.modules.find((m) => m.id === 'hub-cup');
  assert.equal(hub.count, 1);
  assert.equal(hub.role, 'pick');
  const p = Object.fromEntries(plan.prints.map((x) => [x.id, x]));
  assert.deepEqual(
    ['hub-tub', 'hub-face', 'hub-insert-m1s'].map((id) => [id, p[id]?.count, p[id]?.grams, p[id]?.status]),
    [
      ['hub-tub', 1, 144, 'in-test'],
      ['hub-face', 1, 53, 'in-test'],
      ['hub-insert-m1s', 1, 28, 'in-test'],
    ],
  );
  assert.equal(p['hub-face'].inlay, 'green');
  assert.match(p['hub-insert-m1s'].note, /other hosts need their own insert/);
  // No parts to buy: the host isn't on the list, so the totals don't move.
  assert.deepEqual(plan.buy.map((b) => b.id), before.buy.map((b) => b.id));
  assert.deepEqual(plan.totals, before.totals);
  assert.equal(plan.filament[0].grams, 1119 + 144 + 53 + 28);
});

test('hub cup: round-trips through the URL query', () => {
  const q = answersToQuery({ ...REFERENCE, hub: true });
  assert.match(q, /(^|&)hub=1(&|$)/);
  assert.equal(answersFromQuery(q).hub, true);
  assert.equal(answersFromQuery(answersToQuery(REFERENCE)).hub, false);
  assert.doesNotMatch(answersToQuery(REFERENCE), /hub=/);
  // A hub on its own is a build.
  assert.equal(answersFromQuery('hub=1').hub, true);
  assert.deepEqual(counts(buildPlan(cat, answersFromQuery('hub=1')))['hub-cup'], 1);
});

console.log(`${passed}/${total} passed`);
