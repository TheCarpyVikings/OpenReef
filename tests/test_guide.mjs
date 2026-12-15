/**
 * Build guide: the content files against the format (site/src/guide/FORMAT.md),
 * and the guide logic (site/src/guide/guide.ts) against the real catalogue.
 *
 * The build scenarios run on the real hardware pack (site/src/guide/guide.hardware.json)
 * and on tests/fixtures/guide-pack-fixture.json, a small pack of the same shape.
 * Node 22.23.4 strips TypeScript types itself, so this imports the .ts files directly.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { buildPlan, answersFromQuery, EMPTY_ANSWERS, REFERENCE_ANSWERS } from '../site/src/planner/plan.ts';
import {
  guideFor,
  guideProgress,
  isTapHint,
  nextStep,
  parseInline,
  parseText,
  tickKey,
  validateGuide,
} from '../site/src/guide/guide.ts';
import { imageSize } from '../site/src/guide/imageSize.ts';

const read = (rel) => fs.readFileSync(new URL(rel, import.meta.url), 'utf8');
const cat = JSON.parse(read('../catalogue/catalogue.json'));
const HARDWARE_TEXT = read('../site/src/guide/guide.hardware.json');
const SOFTWARE_TEXT = read('../site/src/guide/guide.software.json');
const hardware = JSON.parse(HARDWARE_TEXT);
const software = JSON.parse(SOFTWARE_TEXT);
const fixture = JSON.parse(read('./fixtures/guide-pack-fixture.json'));
const IMG_DIR = new URL('../site/public/guide/img/', import.meta.url);
const imageExists = (name) => fs.existsSync(new URL(name, IMG_DIR));
const clone = (x) => JSON.parse(JSON.stringify(x));

const answers = (over) => ({ ...EMPTY_ANSWERS, ...over });
const guide = (a, files) => guideFor(cat, buildPlan(cat, a), files);
const stepIds = (g) => g.flatMap((c) => c.steps.map((s) => s.id));

let passed = 0;
let total = 0;
function test(name, fn) {
  total++;
  fn();
  passed++;
  console.log(`PASS ${name}`);
}

/* ------------------------------------------------------------------ format */

test('format: both content files and the fixture pass the validator', () => {
  assert.deepEqual(validateGuide([hardware, software], cat, imageExists), []);
  assert.deepEqual(validateGuide([fixture], cat, () => true), []);
});

test('format: required fields are required', () => {
  const f = clone(software);
  delete f.chapters[0].title;
  delete f.chapters[0].steps[0].text;
  f.chapters[1].steps = [];
  const errors = validateGuide([f], cat, imageExists);
  assert(errors.some((e) => /chapter firmware: title is required/.test(e)), errors.join('\n'));
  assert(errors.some((e) => /text is required/.test(e)), errors.join('\n'));
  assert(errors.some((e) => /home-assistant: needs at least one step/.test(e)), errors.join('\n'));
});

test('format: chapter and step ids are unique across both files', () => {
  const ids = [...hardware.chapters, ...software.chapters].map((c) => c.id);
  assert.equal(new Set(ids).size, ids.length);
  const steps = [...hardware.chapters, ...software.chapters].flatMap((c) => c.steps.map((s) => s.id));
  assert.equal(new Set(steps).size, steps.length);
  // And the validator catches a clash between files.
  const h = clone(hardware);
  h.chapters[0].steps[0].id = software.chapters[0].steps[0].id;
  assert(validateGuide([h, software], cat, imageExists).some((e) => /id is not unique/.test(e)));
});

test('format: every image exists in site/public/guide/img/ and has alt text', () => {
  const steps = [...hardware.chapters, ...software.chapters].flatMap((c) => c.steps);
  const withImages = steps.filter((s) => s.image);
  assert(withImages.length >= 2, 'the placeholder pack has a picture in each chapter');
  for (const s of withImages) {
    assert(imageExists(s.image), `${s.id}: ${s.image} is missing`);
    assert(typeof s.alt === 'string' && s.alt.trim(), `${s.id}: no alt`);
  }
  const h = clone(hardware);
  delete h.chapters[0].steps[0].alt;
  h.chapters[1].steps[0].image = 'not-there.webp';
  const errors = validateGuide([h], cat, imageExists);
  assert(errors.some((e) => /alt is required/.test(e)), errors.join('\n'));
  assert(errors.some((e) => /not-there\.webp is not in img/.test(e)), errors.join('\n'));
});

test('format: pictures are kebab-case .webp (≤ 1600 px wide, ≤ 300 KB) or .svg, sized from their headers', () => {
  const names = fs.readdirSync(IMG_DIR);
  assert(names.length > 0);
  for (const name of names) {
    assert.match(name, /^[a-z0-9]+(-[a-z0-9]+)*\.(webp|svg)$/, name);
    const bytes = fs.readFileSync(new URL(name, IMG_DIR));
    const size = imageSize(name, bytes);
    assert(size && size.width > 0 && size.height > 0, `${name}: can't read its size`);
    if (name.endsWith('.webp')) {
      assert(size.width <= 1600, `${name}: ${size.width} px wide`);
      assert(bytes.length <= 300 * 1024, `${name}: ${bytes.length} bytes`);
    }
  }
});

test('format: every module, part and print id is in the catalogue', () => {
  for (const f of [hardware, software, fixture]) {
    for (const c of f.chapters) {
      for (const m of [...c.show_for, ...(c.repeat_for ? [c.repeat_for] : [])]) assert(m in cat.modules, `${c.id}: ${m}`);
      for (const n of c.you_need) {
        if (n.part) assert(n.part in cat.parts, `${c.id}: ${n.part}`);
        if (n.print) assert(n.print in cat.prints, `${c.id}: ${n.print}`);
      }
      for (const s of c.steps) for (const m of s.show_for ?? []) assert(m in cat.modules, `${s.id}: ${m}`);
    }
  }
  const f = clone(software);
  f.chapters[0].show_for.push('no-such-module');
  f.chapters[0].you_need.push({ part: 'no-such-part', qty: 1 }, { print: 'no-such-print', qty: 1 });
  f.chapters[0].steps[0].show_for = ['nope'];
  const errors = validateGuide([f], cat, imageExists);
  for (const bad of ['no-such-module', 'no-such-part', 'no-such-print', 'nope']) {
    assert(errors.some((e) => e.includes(bad)), `validator missed ${bad}`);
  }
});

test('format: software chapters use order 100–150; hardware 10–95', () => {
  for (const c of software.chapters) assert(c.order >= 100 && c.order <= 150, c.id);
  for (const c of hardware.chapters) assert(c.order >= 10 && c.order <= 95, c.id);
});

test('hardware pack: the real guide.hardware.json passes the validator on its own', () => {
  assert.equal(hardware.schema, 1);
  assert.deepEqual(validateGuide([hardware], cat, imageExists), []);
  assert.equal(hardware.chapters.length, 14);
  assert.equal(hardware.chapters.flatMap((c) => c.steps).length, 85);
});

test('hardware pack: every image it names is in site/public/guide/img/, and every file there is used', () => {
  const named = new Set([...hardware.chapters, ...software.chapters].flatMap((c) => c.steps.map((s) => s.image)).filter(Boolean));
  for (const name of named) assert(imageExists(name), `${name} is missing`);
  const files = fs.readdirSync(IMG_DIR);
  assert.deepEqual(files.filter((f) => !named.has(f)), [], 'files no step uses');
  assert(!files.some((f) => f.startsWith('placeholder-')), 'placeholder pictures are gone');
});

test('hardware pack: step ids are unique across the hardware and software files', () => {
  const hw = hardware.chapters.flatMap((c) => c.steps.map((s) => s.id));
  const sw = software.chapters.flatMap((c) => c.steps.map((s) => s.id));
  assert.equal(new Set(hw).size, hw.length, 'within hardware');
  assert.equal(new Set(sw).size, sw.length, 'within software');
  assert.deepEqual(hw.filter((id) => sw.includes(id)), [], 'shared between the files');
});

test("content: no print-file downloads are linked (the files aren't published yet)", () => {
  for (const text of [HARDWARE_TEXT, SOFTWARE_TEXT]) assert.doesNotMatch(text, /\.(stl|3mf)\b/i);
  for (const rel of ['../site/src/pages/guide.tsx', '../site/src/pages/planner.tsx']) assert.doesNotMatch(read(rel), /\.(stl|3mf)\b/i, rel);
});

test('format: banned strings appear in neither file', () => {
  for (const [name, text] of [['hardware', HARDWARE_TEXT], ['software', SOFTWARE_TEXT]]) {
    for (const banned of [/digital probe/i, /Reece/i, /Hannah/i, /ts\.net/i, /\/home\//i]) {
      assert.doesNotMatch(text, banned, `${name}: ${banned}`);
    }
    // No addresses from a home network either.
    assert.doesNotMatch(text, /\b(192\.168|10\.\d+\.\d+)\.\d+\b/, name);
  }
});

test('format: only bold, italic and https links: backticks and other links are refused', () => {
  const f = clone(software);
  f.chapters[0].steps[0].text = 'Run `esphome` and see [this](http://example.com).';
  const errors = validateGuide([f], cat, imageExists);
  assert(errors.some((e) => /backticks/.test(e)), errors.join('\n'));
  assert(errors.some((e) => /links must be https/.test(e)), errors.join('\n'));
});

/* --------------------------------------------------------------- scenarios */

/**
 * The build scenarios, written in module terms so they hold for any pack shaped
 * like the hardware pack: chapters keyed by show_for / repeat_for, sensor steps
 * keyed by their own show_for.
 */
function scenarios(label, files) {
  const chapters = files.flatMap((f) => f.chapters);
  const byId = new Map(chapters.map((c) => [c.id, c]));
  const stepById = new Map(chapters.flatMap((c) => c.steps.map((s) => [s.id, s])));
  const repeatFor = (g, mod) => g.find((c) => c.repeatFor === mod);
  const shownFor = (g, mod) => g.filter((c) => byId.get(c.id).show_for.includes(mod));
  const stepsFor = (g, mod) => g.flatMap((c) => c.steps).filter((s) => (stepById.get(s.id).show_for ?? []).includes(mod));
  // Steps for that module alone; a step shared with another module may show for the other one.
  const onlyFor = (g, mod) => stepsFor(g, mod).filter((s) => stepById.get(s.id).show_for.every((m) => m === mod));

  test(`${label}: reference build shows HIVE MIND ×1, standard pump ×3, stepper ×1, sensors, battery; no hub`, () => {
    const g = guide(REFERENCE_ANSWERS, files);
    assert.equal(repeatFor(g, 'hive-mind')?.units, 1);
    assert.equal(repeatFor(g, 'standard-pump')?.units, 3);
    assert.deepEqual(repeatFor(g, 'standard-pump').unitLabels, ['Pump 1', 'Pump 2', 'Pump 3']);
    assert.equal(repeatFor(g, 'stepper-pump')?.units, 1);
    // A single unit ticks "Done", not "HIVE MIND 1".
    assert.deepEqual(repeatFor(g, 'hive-mind').unitLabels, ['Done']);
    assert(shownFor(g, 'sensor-node').length > 0, 'a sensors chapter');
    for (const mod of ['temperature', 'ph', 'co2']) assert(stepsFor(g, mod).length > 0, `${mod} steps`);
    for (const mod of ['orp', 'salinity']) assert.equal(onlyFor(g, mod).length, 0, `no ${mod} steps`);
    assert(shownFor(g, 'battery-backup').length > 0, 'a battery chapter');
    assert.equal(shownFor(g, 'hub-cup').length, 0, 'no hub chapter');
    // Sorted by order.
    const orders = g.map((c) => c.order);
    assert.deepEqual(orders, [...orders].sort((x, y) => x - y));
  });

  test(`${label}: temperature only has no HIVE MIND, pump or battery chapters, and no pH steps`, () => {
    const g = guide(answers({ readings: ['temperature'] }), files);
    const pumpSide = ['hive-mind', 'standard-pump', 'stepper-pump', 'battery-backup'];
    // Chapters and steps for the pump side alone; ones shared with the sensors may show.
    const pumpOnly = (showFor) => showFor.length > 0 && showFor.every((m) => pumpSide.includes(m));
    for (const mod of pumpSide) assert.equal(repeatFor(g, mod), undefined, `${mod} repeat chapter`);
    assert.deepEqual(g.filter((c) => pumpOnly(byId.get(c.id).show_for)).map((c) => c.id), [], 'pump-side chapters');
    const steps = g.flatMap((c) => c.steps).filter((st) => pumpOnly(stepById.get(st.id).show_for ?? []));
    assert.deepEqual(steps.map((st) => st.id), [], 'pump-side steps');
    const sensors = shownFor(g, 'sensor-node');
    assert(sensors.length > 0, 'a sensors chapter');
    assert(stepsFor(g, 'temperature').length > 0);
    assert.equal(onlyFor(g, 'ph').length, 0, 'no pH steps');
  });

  test(`${label}: 4 liquids, none slow: standard pump ×4, HIVE MIND ×2`, () => {
    const g = guide(answers({ liquids: 4 }), files);
    assert.equal(repeatFor(g, 'standard-pump')?.units, 4);
    assert.equal(repeatFor(g, 'hive-mind')?.units, 2);
    assert.deepEqual(repeatFor(g, 'hive-mind').unitLabels, ['HIVE MIND 1', 'HIVE MIND 2']);
    assert.equal(repeatFor(g, 'stepper-pump'), undefined);
  });

  test(`${label}: hub picked shows the hub chapter`, () => {
    const g = guide({ ...REFERENCE_ANSWERS, hub: true }, files);
    assert(shownFor(g, 'hub-cup').length > 0, 'a hub chapter');
  });
}

scenarios('fixture pack', [fixture, software]);
scenarios('hardware pack', [hardware, software]);

test('hardware pack: one standard pump and nothing else shows only that build', () => {
  const g = guide(answers({ liquids: 1 }), [hardware, software]);
  assert.deepEqual(g.map((c) => c.id), [
    'before-you-start', 'print', 'plan-your-wall', 'wall-board', 'hive-mind', 'standard-pump',
    'hang-the-cups', 'join-the-cups', 'wiring', 'face-plates', 'firmware', 'home-assistant', 'first-run',
  ]);
  assert.equal(g.find((c) => c.id === 'standard-pump').units, 1);
  const ids = stepIds(g);
  for (const id of ['hang-the-cups-04', 'wiring-03', 'hang-the-cups-06']) assert(ids.includes(id), id);
  for (const id of ['hang-the-cups-05', 'hang-the-cups-07', 'hang-the-cups-08', 'hang-the-cups-09', 'join-the-cups-03',
    'join-the-cups-04', 'wiring-04', 'wiring-06', 'wiring-07', 'wiring-08', 'firmware-sensor-config', 'run-calibrate-stepper']) {
    assert(!ids.includes(id), id);
  }
});

test('hardware pack: the reference build shows every chapter but the hub', () => {
  const g = guide(REFERENCE_ANSWERS, [hardware, software]);
  assert.deepEqual(g.map((c) => c.id).filter((id) => !software.chapters.some((c) => c.id === id)),
    hardware.chapters.map((c) => c.id).filter((id) => id !== 'hub-cup'));
});

test('fixture pack: "you need" uses catalogue names, multiplied by the units', () => {
  const g = guide(REFERENCE_ANSWERS, [fixture]);
  const pumps = g.find((c) => c.id === 'fx-standard-pump');
  assert.deepEqual(pumps.needs, [
    { kind: 'part', id: 'screw-m3x8', name: 'M3 x 8 button-head screws', qty: 12 },
    { kind: 'print', id: 'pump-tub', name: 'Pump cup', qty: 3 },
  ]);
  const hub = guide({ ...REFERENCE_ANSWERS, hub: true }, [fixture]).find((c) => c.id === 'fx-hub');
  assert.deepEqual(hub.needs.map((n) => n.name), ['Hub cup (three hexes)', 'Hub insert for an ODROID-M1S']);
});

test('hardware pack: "you need" leaves out parts the plan does not buy', () => {
  // With battery backup the 5 V route powers the ESP32s, so the plan buys no charger.
  const withBattery = guide(REFERENCE_ANSWERS, [hardware]);
  for (const id of ['hive-mind', 'sensors']) {
    const ids = withBattery.find((c) => c.id === id).needs.map((n) => n.id);
    assert(!ids.includes('usb-c-charger'), id);
    assert(ids.includes('esp32-s3-zero'), id);
  }
  const noBattery = guide({ ...REFERENCE_ANSWERS, battery: false }, [hardware]);
  assert(noBattery.find((c) => c.id === 'hive-mind').needs.some((n) => n.id === 'usb-c-charger'));
});

test('fixture pack: a step shows only for its own modules', () => {
  const ref = stepIds(guide(REFERENCE_ANSWERS, [fixture]));
  assert(ref.includes('fx-hm-02'), 'battery lead step with a battery');
  assert(!stepIds(guide({ ...REFERENCE_ANSWERS, battery: false }, [fixture])).includes('fx-hm-02'));
  assert(ref.includes('fx-se-board'), 'sensor board step, pulled in by pH');
  assert(!stepIds(guide(answers({ readings: ['temperature'] }), [fixture])).includes('fx-se-board'));
});

test('software: the reference build gets all three chapters, in order', () => {
  const g = guide(REFERENCE_ANSWERS, [hardware, software]).filter((c) => c.order >= 100);
  assert.deepEqual(g.map((c) => c.id), ['firmware', 'home-assistant', 'first-run']);
});

test('software: the battery package step shows only with battery backup', () => {
  assert(stepIds(guide(REFERENCE_ANSWERS, [software])).includes('firmware-battery-package'));
  assert(!stepIds(guide({ ...REFERENCE_ANSWERS, battery: false }, [software])).includes('firmware-battery-package'));
});

test('software: temperature only keeps the sensor steps and drops every pump step', () => {
  const ids = stepIds(guide(answers({ readings: ['temperature'] }), [software]));
  for (const id of ['firmware-sensor-config', 'ha-map-sensors', 'run-temperature', 'ha-install']) assert(ids.includes(id), id);
  for (const id of ['firmware-hive-mind-config', 'run-out-of-tank', 'run-calibrate-stepper', 'run-calibrate-ph', 'ha-dosing-tab']) {
    assert(!ids.includes(id), id);
  }
});

test('software: ORP and salinity steps appear only when picked', () => {
  const ref = stepIds(guide(REFERENCE_ANSWERS, [software]));
  for (const id of ['firmware-sensor-orp', 'firmware-sensor-salinity', 'run-calibrate-orp', 'run-calibrate-salinity']) {
    assert(!ref.includes(id), id);
  }
  const all = stepIds(guide({ ...REFERENCE_ANSWERS, readings: ['temperature', 'ph', 'orp', 'salinity'] }, [software]));
  for (const id of ['firmware-sensor-orp', 'firmware-sensor-salinity', 'run-calibrate-orp', 'run-calibrate-salinity']) {
    assert(all.includes(id), id);
  }
});

test('software: with no controllers, only the Home Assistant chapter shows', () => {
  const g = guide(answers({ hub: true }), [software]);
  assert.deepEqual(g.map((c) => c.id), ['home-assistant']);
});

/* ------------------------------------------------------------------- ticks */

test('ticks: keyed by step and unit; progress and "continue" follow them', () => {
  const g = guide(REFERENCE_ANSWERS, [fixture]);
  const all = guideProgress(g, {});
  // 1 wall + 2 HIVE MIND + 2×3 pumps + 1 stepper + 5 sensor steps + 1 battery
  assert.equal(all.total, 1 + 2 + 6 + 1 + 5 + 1);
  assert.deepEqual(nextStep(g, {}), { chapter: 'fx-wall', step: 'fx-wall-01', unit: 1 });
  const ticks = { [tickKey('fx-wall-01', 1)]: true, [tickKey('fx-hm-01', 1)]: true, [tickKey('fx-hm-02', 1)]: true, [tickKey('fx-sp-01', 1)]: true };
  assert.equal(guideProgress(g, ticks).done, 4);
  // Pump 2 of the first pump step is next.
  assert.deepEqual(nextStep(g, ticks), { chapter: 'fx-standard-pump', step: 'fx-sp-01', unit: 2 });
  // A tick for a step this build doesn't show doesn't count.
  assert.equal(guideProgress(g, { ...ticks, [tickKey('fx-se-orp', 1)]: true }).done, 4);
  const done = Object.fromEntries(g.flatMap((c) => c.steps.flatMap((s) => c.unitLabels.map((_, i) => [tickKey(s.id, i + 1), true]))));
  assert.equal(nextStep(g, done), null);
});

/* -------------------------------------------------------------------- text */

test('text: bold, italic, https links, paragraphs and bullets; nothing else', () => {
  assert.deepEqual(parseInline('Press **Save** then *wait* for [docs](https://example.com/a).'), [
    { t: 'text', v: 'Press ' },
    { t: 'b', v: 'Save' },
    { t: 'text', v: ' then ' },
    { t: 'i', v: 'wait' },
    { t: 'text', v: ' for ' },
    { t: 'a', v: 'docs', href: 'https://example.com/a' },
    { t: 'text', v: '.' },
  ]);
  // Not https, or not a link at all: left as plain text.
  assert.deepEqual(parseInline('[x](javascript:alert(1))'), [{ t: 'text', v: '[x](javascript:alert(1))' }]);
  assert.deepEqual(parseInline('<img src=x onerror=alert(1)>'), [{ t: 'text', v: '<img src=x onerror=alert(1)>' }]);
  const blocks = parseText('One\nline.\n\nIntro:\n- first\n- **second**\n\nLast.');
  assert.deepEqual(blocks.map((b) => b.t), ['p', 'p', 'ul', 'p']);
  assert.deepEqual(blocks[0], { t: 'p', spans: [{ t: 'text', v: 'One line.' }] });
  assert.deepEqual(blocks[2].items[1], [{ t: 'b', v: 'second' }]);
});

test('text: every software step parses, and every link in it is https', () => {
  for (const c of software.chapters) {
    for (const s of c.steps) {
      for (const field of [s.text, s.warning, s.check].filter(Boolean)) {
        const spans = parseText(field).flatMap((b) => (b.t === 'p' ? b.spans : b.items.flat()));
        for (const sp of spans) {
          if (sp.t === 'a') assert.match(sp.href, /^https:\/\//);
          if (sp.t === 'text') assert.doesNotMatch(sp.v, /\]\(|\*\*/, `${s.id}: unparsed formatting in "${sp.v}"`);
        }
      }
    }
  }
});

test('text: "Tap to enlarge." is a hint, other captions are not', () => {
  assert(isTapHint('Tap to enlarge.'));
  assert(isTapHint('tap to enlarge'));
  assert(!isTapHint('The reference wall. Your plan may have fewer cups.'));
  assert(!isTapHint(undefined));
});

test('query: the guide reads the planner query with the planner parser', () => {
  const a = answersFromQuery('liquids=4&slow=1&readings=temperature,ph&co2=1&battery=1&hub=1');
  const g = guide(a, [fixture]);
  assert(g.some((c) => c.id === 'fx-hub'));
  assert.equal(g.find((c) => c.id === 'fx-standard-pump').units, 3);
});

test('content: the TRIG and J1 checks live only in the hardware chapters', () => {
  // The builder does these checks at the bench; the software chapters point back to them.
  const steps = (file) => file.chapters.flatMap((c) => c.steps);
  const hw = steps(hardware);
  assert(hw.some((s) => /TRIG unconnected/.test(s.text) && s.check), 'hardware TRIG check is missing');
  assert(hw.some((s) => /\bJ1\b/.test(s.title)), 'hardware J1 check is missing');
  for (const s of steps(software)) {
    const all = [s.title, s.text, s.warning, s.check].filter(Boolean).join(' ');
    assert.doesNotMatch(all, /10 kΩ|TRIG to GND/, `${s.id} repeats the TRIG check`);
    assert(!/\bJ1\b/.test(s.warning ?? '') && !/\bJ1\b/.test(s.check ?? ''), `${s.id} repeats the J1 check`);
    assert.doesNotMatch(s.text, /pin 8/, `${s.id} repeats the J1 measurement`);
  }
});

console.log(`${passed}/${total} passed`);
if (passed !== total) process.exit(1);
