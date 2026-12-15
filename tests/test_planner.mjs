/**
 * Build planner logic (site/src/planner/plan.ts) against the real catalogue.
 * Node 22.23.4 strips TypeScript types itself, so this imports the .ts file directly.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { buildPlan, answersFromQuery, answersToQuery, EMPTY_ANSWERS, REFERENCE_ANSWERS } from '../site/src/planner/plan.ts';
import { EXAMPLE_BUILDS, buildCosts, lineChanges } from '../scripts/catalogue-costs.mjs';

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
  // Two ESP32s: the 2-pack, which costs less than two singles.
  assert.equal(line(plan, 'esp32-s3-zero').units, 2);
  assert.equal(line(plan, 'esp32-s3-zero').packs, 1);
  assert.equal(line(plan, 'esp32-s3-zero').pick.pack, 2);
  // Battery backup: the UPS's 5 V feeds both ESP32s, so no chargers and one cable.
  assert.equal(line(plan, 'usb-c-charger'), undefined);
  assert.equal(line(plan, 'usb-c-cable').units, 1);
  assert.equal(line(plan, 'polyfuse-mfr075').units, 2);
  // 3 flybacks + 2 in the 5 V feeds, all 1N5819: one diode kit of 10.
  assert.equal(line(plan, 'flyback-diode').units, 5);
  assert.equal(line(plan, 'flyback-diode').packs, 1);
  assert.equal(line(plan, 'tmc2209').pick.pack, 1, 'one driver, not a 5-pack');
  assert.equal(line(plan, 'fuse-t3a15').pick.pack, 10);
  assert.equal(line(plan, 'cell-18650').units, 3);
  assert.equal(line(plan, 'cell-18650').packs, 3);
  // Shared parts: one pack for the build.
  for (const id of ['wire-22awg', 'wire-18awg', 'heat-shrink', 'dupont-leads', 'resistor-1k', 'm4-bolt-kit']) {
    assert.equal(line(plan, id).packs, 1, id);
    assert.equal(line(plan, id).group, 'shared', id);
  }
  assert.equal(line(plan, 'kamoer-kphm100-brushed').units, 3);
  assert.equal(line(plan, 'kamoer-kphm100-brushed').group, 'standard-pump');
  // The first listing is the pick, even when a later one is cheaper.
  assert.equal(line(plan, 'probe-ph').pick.shop, 'Amazon UK');
});

test('reference build: totals by currency, the sensor board priced as a Whitebox T1', () => {
  const plan = buildPlan(cat, REFERENCE);
  assert.deepEqual(plan.totals, { GBP: 398.45, USD: 45.99, EUR: 39.95 });
  assert.deepEqual(plan.unpriced, []);
  assert.deepEqual(line(plan, 'sensor-board').cost, { amount: 39.95, currency: 'EUR' });
  assert.match(line(plan, 'sensor-board').pick.note, /TEN-T1/);
  assert.match(line(plan, 'sensor-board').pick.note, /old stock/);
  assert.match(line(plan, 'sensor-board').pick.note, /Assumed/);
  // The fallback: an Atlas isolated carrier per probe.
  assert.deepEqual(line(plan, 'sensor-board').alternatives.map((e) => [e.price, e.currency]), [[32.99, 'USD']]);
  assert.match(line(plan, 'sensor-board').alternatives[0].note, /per probe/);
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
  assert.match(petg.pick.note, /^Sunlu PETG/);
  assert.equal(petg.cost.amount, 25.98);
  // The wall tile's grams are one test tile, not a wall.
  assert.equal(p['wall-tile'].gramsEach, 48);
  assert.equal(p['wall-tile'].gramsPer, '100 x 75 mm test tile');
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

test('pH, ORP and salinity: one sensor board, not three', () => {
  const plan = buildPlan(cat, answers({ readings: ['ph', 'orp', 'salinity'] }));
  assert.equal(counts(plan)['sensor-board'], 1);
  assert.equal(line(plan, 'sensor-board').units, 1);
  assert.equal(line(plan, 'sensor-board').packs, 1);
  assert.equal(plan.totals.EUR, 39.95);
  assert.equal(plan.totals.USD, Math.round((45.99 * 2 + 67.99 + 91.99 + 151.99) * 100) / 100);
});

test('pH, ORP and salinity: an SMA-to-BNC bulkhead lead per probe', () => {
  const plan = buildPlan(cat, answers({ readings: ['ph', 'orp', 'salinity'] }));
  const lead = line(plan, 'sma-bnc-lead');
  assert.equal(lead.units, 3);
  assert.deepEqual(lead.usedBy, ['ph', 'orp', 'salinity']);
  assert.equal(lead.group, 'shared');
  assert.equal(lead.pick.pack, 2);
  assert.equal(lead.packs, 2);
  assert.equal(lead.cost.amount, 15.96);
  assert.match(cat.parts['sma-bnc-lead'].spec, /no separate adapter/);
  // pH alone: one lead, one 2-pack. Temperature needs none.
  assert.equal(line(buildPlan(cat, answers({ readings: ['ph'] })), 'sma-bnc-lead').packs, 1);
  assert.equal(line(buildPlan(cat, answers({ readings: ['temperature'] })), 'sma-bnc-lead'), undefined);
});

test('"I already have this" lowers the totals by that line', () => {
  const before = buildPlan(cat, REFERENCE);
  const after = buildPlan(cat, REFERENCE, ['scd30', 'ezo-ph']);
  assert.equal(after.totals.GBP, 338.45);
  assert.equal(after.totals.USD ?? 0, 0);
  assert.equal(after.totals.EUR, 39.95);
  assert.equal(line(after, 'scd30').cost.amount, 60, 'the line still shows its price');
  assert.equal(before.totals.GBP, 398.45);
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
  assert.deepEqual(plan.totals, { GBP: 398.45, USD: 45.99, EUR: 39.95 });
  assert.equal(plan.filament[0].grams, 1119);
});

test('hub cup: picked, adds the module, its three prints and 4 × M3 × 8', () => {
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
  // Its screws come from the M3 × 8 pack the build already buys (16 + 4 = one 20-pack),
  // and the host isn't on the list, so the totals don't move.
  assert.deepEqual(plan.buy.map((b) => b.id), before.buy.map((b) => b.id));
  assert.equal(line(plan, 'screw-m3x8').units, line(before, 'screw-m3x8').units + 4);
  assert.equal(line(plan, 'screw-m3x8').packs, 1);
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

test('battery backup: no USB-C chargers, one cable to flash, a polyfuse and diode per ESP32', () => {
  // 6 liquids (one slow) = 2 HIVE MINDs, plus a sensor node: 3 ESP32s.
  const on = buildPlan(cat, answers({ liquids: 6, slow: 1, readings: ['ph'], battery: true }));
  assert.equal(counts(on)['hive-mind'], 2);
  assert.equal(line(on, 'esp32-s3-zero').units, 3);
  assert.equal(line(on, 'usb-c-charger'), undefined);
  assert.equal(line(on, 'usb-c-cable').units, 1);
  assert.deepEqual(line(on, 'usb-c-cable').usedBy, ['battery-backup']);
  assert.equal(line(on, 'polyfuse-mfr075').units, 3);
  // 5 brushed flybacks + 3 in the 5 V feeds.
  assert.equal(line(on, 'flyback-diode').units, 8);
  assert.match(line(on, 'flyback-diode').notes.join('\n'), /band to the ESP32/);
  // The leads are cores of the 22 AWG wire, with the CAD fit check and the fallback stated.
  const wire = line(on, 'wire-22awg').notes.join('\n');
  assert.match(wire, /4 cores x 0\.33 m/);
  assert.match(wire, /2 cores x 0\.45 m/);
  assert.match(wire, /24 AWG 4-core cable is the fallback/);

  // The same build without the battery: each ESP32 has its own charger and cable, no 5 V route.
  const off = buildPlan(cat, answers({ liquids: 6, slow: 1, readings: ['ph'] }));
  assert.equal(line(off, 'usb-c-charger').units, 3);
  assert.equal(line(off, 'usb-c-cable').units, 3);
  assert.equal(line(off, 'polyfuse-mfr075'), undefined);
  assert.equal(line(off, 'flyback-diode').units, 5);
  assert.doesNotMatch(line(off, 'wire-22awg').notes.join('\n'), /cores/);
});

test('battery with no sensor node: no 2-core lead to the sensors', () => {
  const plan = buildPlan(cat, answers({ liquids: 2, battery: true }));
  const wire = line(plan, 'wire-22awg').notes.join('\n');
  assert.match(wire, /4 cores x 0\.33 m/);
  assert.doesNotMatch(wire, /2 cores/);
  assert.equal(line(plan, 'polyfuse-mfr075').units, 1);
});

test('ESP32 boards: a single, a 2-pack, or the cheapest mix', () => {
  const zero = (a) => line(buildPlan(cat, answers(a)), 'esp32-s3-zero');
  const one = zero({ liquids: 3 });
  assert.equal(one.units, 1);
  assert.deepEqual(one.purchases.map((p) => [p.entry.pack, p.packs]), [[1, 1]]);
  assert.equal(one.cost.amount, 9.99);
  const two = zero({ liquids: 3, readings: ['temperature'] });
  assert.deepEqual(two.purchases.map((p) => [p.entry.pack, p.packs]), [[2, 1]]);
  assert.equal(two.cost.amount, 16.99);
  // Three boards: a single and a 2-pack, and the listing not bought is the alternative.
  const three = zero({ liquids: 6, slow: 1, readings: ['temperature'] });
  assert.deepEqual(three.purchases.map((p) => [p.entry.pack, p.packs]), [[1, 1], [2, 1]]);
  assert.equal(three.packs, 2);
  assert.equal(three.cost.amount, 26.98);
  assert.deepEqual(three.alternatives, []);
});

test('diodes: the kit of 10 up to 10, then the cheapest 100-pack', () => {
  const plan = buildPlan(cat, answers({ liquids: 12, readings: ['temperature'], battery: true }));
  const d = line(plan, 'flyback-diode');
  assert.equal(d.units, 12 + 5);
  assert.deepEqual(d.purchases.map((p) => [p.entry.pack, p.packs]), [[100, 1]]);
  assert.equal(d.cost.amount, 8.69);
  assert.equal(line(buildPlan(cat, answers({ liquids: 3 })), 'flyback-diode').cost.amount, 4.99);
});

test('22 AWG wire: the small pack only with no sensors and no battery', () => {
  const small = buildPlan(cat, answers({ liquids: 3 }));
  assert.equal(line(small, 'wire-22awg'), undefined);
  assert.equal(line(small, 'wire-22awg-small').packs, 1);
  for (const a of [{ liquids: 3, battery: true }, { liquids: 3, readings: ['temperature'] }, { readings: ['temperature'] }]) {
    const plan = buildPlan(cat, answers(a));
    assert.equal(line(plan, 'wire-22awg-small'), undefined, JSON.stringify(a));
    assert.equal(line(plan, 'wire-22awg').packs, 1, JSON.stringify(a));
  }
});

test('stepper: a 1 kohm bag, not the 600-piece kit; temperature needs no resistor', () => {
  const stepper = buildPlan(cat, answers({ liquids: 1, slow: 1 }));
  assert.equal(line(stepper, 'resistor-1k').pick.pack, 100);
  assert.deepEqual(line(stepper, 'resistor-1k').usedBy, ['stepper-pump']);
  const temp = buildPlan(cat, answers({ readings: ['temperature'] }));
  assert.equal(line(temp, 'resistor-1k'), undefined);
  assert.match(cat.parts.ds18b20.buy[0].note, /pull-up adapter board/);
});

test('example builds: costs worked out by the planner', () => {
  const got = Object.fromEntries(
    Object.entries(EXAMPLE_BUILDS).map(([id, b]) => {
      const c = buildCosts(cat, b.answers);
      return [id, [c.gbp, c.usd, c.eur, c.filament, c.unpriced]];
    }),
  );
  assert.deepEqual(got, {
    doser: [161.26, 0, 0, 12.99, []],
    monitor: [338.45, 45.99, 39.95, 25.98, []],
    everything: [406.43, 403.95, 39.95, 25.98, []],
  });
  // A catalogue compared with itself has no changed lines.
  const plan = buildPlan(cat, EXAMPLE_BUILDS.everything.answers);
  assert.deepEqual(lineChanges(plan, plan), []);
});

console.log(`${passed}/${total} passed`);
