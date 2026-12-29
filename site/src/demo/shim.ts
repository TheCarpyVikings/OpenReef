/*
 * The demo-tank hass shim.
 *
 * The marketing site mounts the REAL OpenReef panel (openreef-panel.js, copied
 * verbatim from the integration) and hands it this object instead of Home
 * Assistant's. Every read is answered from fixtures the actual backend handlers
 * recorded (site/tools/demo-fixtures.py), so a new read needs nothing here. A
 * small ocean model keeps the sensors breathing.
 *
 * Honesty rule: a press either changes the tank's own records in this page, and
 * lasts until a reload, or it says kindly that it did nothing. Nothing here
 * reports a success it didn't have.
 */
import { Calendar, holdShowroomTime } from "./calendar";

interface Fixtures {
  generatedAt: string;
  source: string;
  ws: Record<string, any>;
  /** Reads that depend on what was asked, one entry per recorded question. */
  asked?: Array<{ type: string; params: Record<string, unknown>; payload: any }>;
  /** Parts of a question that never change the answer. */
  ignore?: Record<string, string[]>;
  states: Record<string, any>;
  curves?: Record<string, RecordedCurve>;
}

/** Sensor history as demo_tank.py defines it: seconds, not milliseconds. */
interface RecordedCurve {
  base: number;
  dp: number;
  waves: Array<[amp: number, periodS: number, phase: number]>;
  bumps?: Array<[amp: number, peak: string, widthS: number]>;
}

export interface DemoHass {
  states: Record<string, any>;
  callWS(msg: Record<string, any>): Promise<any>;
  callApi(method: string, path: string): Promise<any>;
  connection: {
    subscribeMessage(cb: (msg: any) => void, sub: any): Promise<() => void>;
    subscribeEvents(cb: (ev: any) => void, type?: string): Promise<() => void>;
    sendMessagePromise(msg: any): Promise<any>;
  };
  user: { name: string; is_admin: boolean };
}

const clone = <T,>(v: T): T => structuredClone(v);

/* ------------------------------------------------------------------------- *
 * The ocean model: value(entity, t) is a pure function of time, so the live
 * tick and every trend window (1 h or 30 d) tell one story. The seeded tank
 * brings its own curves, the same ones its reports were compiled from.
 * ------------------------------------------------------------------------- */

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

type Curve = {
  base: number;
  dp: number;
  parts: Array<[amp: number, periodMs: number, phase: number]>;
  bumps: Array<[amp: number, peakMs: number, widthMs: number]>;
};

const recordedCurve = ({ base, dp, waves, bumps = [] }: RecordedCurve): Curve => ({
  base,
  dp,
  parts: waves.map(([amp, periodS, phase]) => [amp, periodS * 1000, phase]),
  bumps: bumps.map(([amp, peak, widthS]) => [amp, Date.parse(peak), widthS * 1000]),
});

/** A recording of a real tank (demo-record.mjs) carries no curves, so shape
 * plausible ones around each sensor's recorded value. */
function curveFor(entityId: string, st: any): Curve | null {
  const base = Number.parseFloat(st?.state);
  if (!Number.isFinite(base)) return null;
  const unit = String(st?.attributes?.unit_of_measurement ?? "").toLowerCase();
  const id = entityId.toLowerCase();
  const dp = (String(st?.state).split(".")[1] ?? "").length;
  if (unit.includes("°") || st?.attributes?.device_class === "temperature") {
    return { base, dp, parts: [[0.22, DAY, -0.6], [0.05, 3.7 * HOUR, 1.3], [0.02, 0.7 * HOUR, 0.2]], bumps: [] };
  }
  if (id.includes("ph") && base > 6 && base < 9.5) {
    return { base, dp: Math.max(dp, 2), parts: [[0.09, DAY, -0.9], [0.012, 2.1 * HOUR, 0.8]], bumps: [] };
  }
  if (unit === "ppt" || id.includes("salin")) {
    return { base, dp, parts: [[0.06, 7 * DAY, 0.4], [0.02, 5.3 * HOUR, 2.6]], bumps: [] };
  }
  if (unit === "mv" || id.includes("orp")) {
    return { base, dp, parts: [[6, DAY, 2.0], [2.5, 1.7 * HOUR, 0.3]], bumps: [] };
  }
  // Generic gentle wobble: ±0.5 % of the baseline over the day.
  const amp = Math.abs(base) * 0.005 || 0.05;
  return { base, dp, parts: [[amp, DAY, 0.9], [amp * 0.4, 2.3 * HOUR, 1.7]], bumps: [] };
}

function makeValueAt(fixtures: Fixtures, calendar: Calendar) {
  const curves: Record<string, Curve> = {};
  if (fixtures.curves) {
    for (const [id, curve] of Object.entries(fixtures.curves)) curves[id] = recordedCurve(curve);
  } else {
    for (const [id, st] of Object.entries(fixtures.states)) {
      const curve = id.startsWith("sensor.") && curveFor(id, st);
      if (curve) curves[id] = curve;
    }
  }
  return {
    curves,
    valueAt(entityId: string, visitorMs: number): string {
      const curve = curves[entityId];
      const t = calendar.recordedMs(visitorMs);
      let v = curve.base;
      for (const [amp, period, phase] of curve.parts) v += amp * Math.sin((2 * Math.PI * t) / period + phase);
      for (const [amp, peak, width] of curve.bumps) v += amp * Math.exp(-(((t - peak) / width) ** 2));
      return v.toFixed(curve.dp);
    },
  };
}

/* ------------------------------------------------------------------------- */

const demoBlocked = (what: string): never => {
  throw new Error(
    `Demo tank: ${what} needs real hardware behind it. On your own reef this button does the thing — that's rather the point.`,
  );
};

const demoOnlyAtHome = (): never => {
  throw new Error(
    "Demo tank: this one needs OpenReef running at home, so nothing changed here. On your own reef it does the job and keeps the record.",
  );
};

/** Finds the recorded answer to a question, or undefined when nobody asked the
 * backend that. A parameter the recording never saw is a new question. */
function recordedAnswers(raw: Fixtures, calendar: Calendar) {
  const byPeriod = (items: any[]) => items.map((item) => calendar.move(item, item.kind));
  const moveAnswer = (type: string, period: "week" | "month" | undefined, payload: any) => {
    if (type === "openreef/generate_spawning_program") { // real moons, real dates, and a countdown to them
      const answer = clone(payload);
      const spawn = answer.program.spawnPrediction;
      for (const key of ["nightsUntilWindowStart", "nightsUntilWindowEnd"]) {
        if (Number.isFinite(spawn?.[key])) spawn[key] -= calendar.days;
      }
      return answer;
    }
    const moved = calendar.move(payload, period);
    if (type === "openreef/report_list") moved.items = byPeriod(payload.items);
    if (moved.config?.reports) moved.config.reports.items = byPeriod(payload.config.reports.items);
    return moved;
  };
  const recorded = [
    ...Object.entries(raw.ws).map(([type, payload]) => ({ type, params: {}, payload })),
    ...(raw.asked ?? []),
  ].map(({ type, params, payload }) => {
    const period = (params as { period?: "week" | "month" }).period;
    return { type, params: calendar.move(params, period), answer: moveAnswer(type, period, payload) };
  });
  return (msg: Record<string, any>): any => {
    const { type, ...question } = msg;
    const ignored = raw.ignore?.[type] ?? [];
    const found = recorded.find((entry) =>
      entry.type === type
      && Object.entries(entry.params).every(([key, value]) => question[key] === value)
      && Object.keys(question).every((key) => key in entry.params || ignored.includes(key)));
    return found && clone(found.answer);
  };
}

/** The recording. demo.tsx asks for it before the panel has arrived, so a phone
 * loads the two side by side. */
export const loadFixtures = async (): Promise<Fixtures> => (await fetch("/demo/fixtures.json")).json();

export function createDemoHass(
  raw: Fixtures,
  onMutate: () => void,
  onRefused: (message: string) => void,
): { hass: DemoHass; stop: () => void } {
  holdShowroomTime(raw.generatedAt);
  const calendar = new Calendar(raw.generatedAt);
  const answers = recordedAnswers(raw, calendar);
  const states: Record<string, any> = calendar.move(raw.states);

  // The live, session-local config. Reads clone it; interactive writes mutate it.
  const envelope = answers({ type: "openreef/get_config" });
  let config = envelope.config;
  const { curves, valueAt } = makeValueAt(raw, calendar);

  const nowIso = () => new Date().toISOString();

  const touchState = (entityId: string, state: string) => {
    const st = states[entityId];
    if (!st) return;
    st.state = state;
    st.last_changed = nowIso();
    st.last_updated = st.last_changed;
  };

  const configEnvelope = () => ({
    ...clone(envelope),
    config: clone(config),
    settings: clone(config),
  });

  const routes: Record<string, (msg: Record<string, any>) => any> = {
    "openreef/get_config": () => configEnvelope(),

    "openreef/save_config": (msg) => {
      if (msg.config && typeof msg.config === "object") config = clone(msg.config);
      return configEnvelope();
    },

    "openreef/toggle_equipment": (msg) => {
      const equipment = config?.equipment?.[msg.equipment_id];
      if (!equipment) throw new Error("Unknown equipment.");
      const label = equipment.label || msg.equipment_id;
      if (!equipment.armed) {
        throw new Error(
          `${label} is locked: it has never been armed. In OpenReef you map an outlet, then arm it yourself — until then the software cannot touch it. That rule holds even in the demo.`,
        );
      }
      const entityId = equipment.switch_entity_id;
      const current = states[entityId]?.state === "on";
      touchState(entityId, current ? "off" : "on");
      const meter = equipment.power_entity_id;
      if (meter) touchState(meter, current ? "0" : raw.states[meter].state);
      return { config: clone(config) };
    },

    "openreef/search_entities": (msg) => {
      const terms: string[] = [
        ...(msg.target?.keywords ?? []),
        ...(msg.target?.prefer ?? []),
      ].map((t: string) => t.toLowerCase());
      const domains: string[] = msg.target?.domains ?? [];
      const candidates = Object.entries(states)
        .filter(([id]) => domains.length === 0 || domains.includes(id.split(".")[0]))
        .map(([id, st]) => ({
          entity_id: id,
          name: st.attributes?.friendly_name || id,
          score: terms.reduce(
            (n, t) => n + (id.includes(t) || String(st.attributes?.friendly_name ?? "").toLowerCase().includes(t) ? 1 : 0),
            0,
          ),
        }))
        .sort((a, b) => b.score - a.score)
        .slice(0, msg.limit ?? 10)
        .map(({ entity_id, name }) => ({ entity_id, name }));
      return { candidates };
    },

    // The filters pick what to show from one recorded answer. Both of this tank's
    // reports are from one lab and under 90 days old, so no filter drops either.
    "openreef/icp_dashboard": (msg) => {
      const answer = answers(msg);
      const symbols: string[] = answer.groups.find((group: any) => group.id === msg.settings.group).symbols;
      const { symbol } = msg.settings;
      const shown = symbols.includes(symbol) ? symbol : symbols[0];
      return { ...answer, settings: { ...msg.settings, symbol: shown ?? symbol }, selectedSeries: answer.series[shown] ?? null };
    },

    "openreef/generate_spawning_program": (msg) => {
      const answer = answers(msg);
      if (answer) return answer;
      throw new Error(
        "Demo tank: your choice is kept, but the demo only has each reef's tables as they first open: in °C, with no month offset. At home OpenReef works them out for any setting.",
      );
    },

    // Home Assistant's own long-term statistics, from the same curves as the history.
    "recorder/statistics_during_period": ({ start_time, end_time, statistic_ids, period }) => {
      const size = period === "day" ? DAY : HOUR;
      const buckets = (id: string) => {
        const rows = [];
        for (let start = Math.ceil(Date.parse(start_time) / size) * size; start + size <= Date.parse(end_time); start += size) {
          const seen = Array.from({ length: 12 }, (_, i) => Number(valueAt(id, start + (i * size) / 12)));
          const mean = seen.reduce((sum, value) => sum + value, 0) / seen.length;
          rows.push({ start, end: start + size, mean, min: Math.min(...seen), max: Math.max(...seen) });
        }
        return rows;
      };
      return Object.fromEntries((statistic_ids as string[]).filter((id) => curves[id]).map((id) => [id, buckets(id)]));
    },

    // The tank's own records: these change, and stay changed until a reload.
    "openreef/maintenance_take_back": (msg) => {
      const completions: Record<string, any[]> = config.maintenance?.completions ?? {};
      const taskId = Object.keys(completions).find((id) => completions[id].some((entry) => entry.id === msg.entryId));
      const logged = taskId && completions[taskId].find((entry) => entry.id === msg.entryId);
      if (!taskId || !logged) throw new Error("Nothing is logged under that entry id.");
      if (logged.source) throw new Error("OpenReef logged that job itself, so it can't be taken back.");
      completions[taskId] = completions[taskId].filter((entry) => entry !== logged);
      const label = config.maintenance.tasks?.[taskId]?.label || taskId;
      const result = { entry_id: msg.entryId, label, timestamp: logged.timestamp, taken_back: true, litres_returned: 0 };
      return { ...configEnvelope(), result: { ...result, message: `${label} taken back.` } };
    },

    "openreef/report_score_stamp": ({ date, total, parts }) => {
      const log = (config.reports?.scoreLog ?? []).filter((row: any) => row.date !== date);
      config.reports = { ...config.reports, scoreLog: [{ date, at: nowIso(), total, parts }, ...log] };
      return { scoreLog: clone(config.reports.scoreLog.slice(0, 14)) };
    },

    // Quiet, safe empties — tabs that list media simply have none in the demo.
    "openreef/list_timelapse_frames": () => ({ frames: [] }),
    "openreef/list_feed_sessions": () => ({ sessions: [] }),
    "openreef/list_feed_frames": () => ({ frames: [] }),

    // Friendly refusals for hardware actions, named so the message reads well.
    "openreef/awc_run_now": () => demoBlocked("running a water change"),
    "openreef/awc_calibrate": () => demoBlocked("pump calibration"),
    "openreef/awc_calibration_run": () => demoBlocked("pump calibration"),
    "openreef/capture_now": () => demoBlocked("camera capture"),
    "openreef/capture_timelapse_frame": () => demoBlocked("camera capture"),
    "openreef/test_notification": () => demoBlocked("sending a phone notification"),
    "openreef/dosing_dose_now": () => demoBlocked("firing a dosing pump"),

    // Not a hardware limit — an honesty one: nothing in the demo persists, so
    // an uploaded photo would vanish on reload. The glyph picker works fine.
    "openreef/coral_photo_upload": () => {
      throw new Error(
        "Demo tank: photo uploads need somewhere to live, and nothing here persists — a reload is a fresh tank. On your reef the photo stays on the coral.",
      );
    },
    "openreef/dosing_prime": () => demoBlocked("priming a dosing pump"),
    "openreef/dosing_calibrate_start": () => demoBlocked("dosing calibration"),
  };

  // For tools/demo-smoke.mjs: every command that has neither a
  // recorded answer nor a route. The sweep presses nothing that writes, so
  // anything in here is a read the demo can't answer yet.
  const unrouted: string[] = ((window as any).__demoUnrouted = []);

  const hass: DemoHass = {
    states,
    callWS: async (msg) => {
      // Home Assistant never answers before the browser has drawn again. Without
      // this, a panel that keeps asking after a refusal freezes the page.
      await new Promise((done) => setTimeout(done));
      const answer = routes[msg.type] ? undefined : answers(msg);
      if (answer !== undefined) return answer;
      try {
        if (routes[msg.type]) return routes[msg.type](msg);
        unrouted.push(JSON.stringify(msg));
        return demoOnlyAtHome();
      } catch (err) {
        onRefused((err as Error).message);
        throw err;
      }
    },
    callApi: async (_method, path) => {
      // The only REST the panel uses: /api/history/period/<start>?...&filter_entity_id=<id>
      const m = /^history\/period\/([^?]+)\?(.*)$/.exec(path);
      if (!m) return [];
      const params = new URLSearchParams(m[2]);
      const entityId = params.get("filter_entity_id") ?? "";
      const start = Date.parse(decodeURIComponent(m[1]));
      const end = Date.parse(params.get("end_time") ?? "") || Date.now();
      if (!curves[entityId] || !Number.isFinite(start)) return [[]];
      const steps = 240;
      const stepMs = Math.max((end - start) / steps, 30_000);
      const points = [];
      for (let t = start; t <= end; t += stepMs) {
        points.push({
          entity_id: entityId,
          state: valueAt(entityId, t),
          last_changed: new Date(t).toISOString(),
        });
      }
      return [points];
    },
    connection: {
      subscribeMessage: async () => () => {},
      subscribeEvents: async () => () => {},
      sendMessagePromise: async (msg) => hass.callWS(msg),
    },
    user: { name: "Demo visitor", is_admin: true },
  };

  // The tide: every 5 s the modelled sensors move a little and the panel is
  // nudged the way HA nudges it (a fresh hass assignment). The panel's own
  // guards decide whether it's safe to re-render.
  const tick = window.setInterval(() => {
    const t = Date.now();
    for (const entityId of Object.keys(curves)) {
      touchState(entityId, valueAt(entityId, t));
    }
    onMutate();
  }, 5000);

  return { hass, stop: () => window.clearInterval(tick) };
}
