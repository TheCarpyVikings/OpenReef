/**
 * Runs the panel's own Reef Health maths over tanks handed in on stdin and
 * prints its answers. Driven by tests/test_health.py, which compares them with
 * custom_components/openreef/health.py.
 */
import fs from "node:fs";
import { freezeTime, makePanel } from "./_panel_harness.mjs";

const { now, sensorMeta, tanks, series } = JSON.parse(fs.readFileSync(0, "utf8"));
freezeTime(now);

const answers = [];
for (const tank of tanks) {
  const panel = await makePanel(structuredClone(tank.config));
  Object.assign(panel, {
    _hass: { states: Object.fromEntries(Object.entries(tank.states).map(([id, state]) => [id, { state }])) },
    _sensorMeta: sensorMeta,
    _validation: tank.validation,
    _lightingWindow: { data: tank.lighting, loading: false, at: Date.now() },
    _nps: { loading: true, summary: tank.nps },
    _cultures: { loading: true, summary: tank.cultures },
  });
  const items = {};
  for (const [id, data] of Object.entries(tank.trends || {})) {
    items[id] = panel._analyseHealthTrend(id, panel._config.sensors[id], data);
  }
  panel._healthTrends = { checkedAt: "", items, error: "" };
  const health = panel._reefHealthScore();
  answers.push({
    score: health.score,
    grade: health.grade,
    status: health.status,
    cap: health.appliedCap ? health.appliedCap.limit : null,
    categories: Object.fromEntries(Object.entries(health.categories).map(([id, item]) => [id, item.score])),
    topReason: health.topReason,
    nextAction: health.nextAction,
    learning: health.learningCount,
    trends: items,
  });
}

// The points a trend is judged on: raw recorder rows in, thinned series out.
const reader = await makePanel({});
const points = series.map(({ kind, rows }) => (kind === "statistics"
  ? reader._statisticsPoints({ x: rows }, "x")
  : reader._historyPoints({ x: rows }, "x")));

process.stdout.write(JSON.stringify({ answers, points }));
